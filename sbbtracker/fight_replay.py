"""
Replays real fights from the game's log through the battle simulator, step by step, and finds where the simulator
first does something different. Odds against results (tools/sim_accuracy.py) say *that* the simulator is off; this
says *where*: at which attack, and which cards were involved. The command line is tools/fight_replay.py.

A fight is cut into **steps**: step 0 is everything before the first attack (start-of-fight triggers, spells), step N
is the Nth attack and everything up to the next one. For watching a fight more finely each step is cut again into
**beats** (Beat): its start (the attack itself, with its hits and the deaths they cause) and then each effect that
changed the board (a trigger, a spell), as the log's effect lines and the simulator's abilities show them. Beats are
only shown, never compared: the simulator may order effects within a step differently from the game. The log's steps come from its fight events (docs/data-sources.md),
the simulator's from its fight observer (sbbbattlesim.combat.fight(observer=...)). Each step is compared, in this
order, and the first difference is the fight's **divergence**:

    attack   who attacked whom
    summons  the characters that appeared (summons and transforms), each as player + slot + card
    deaths   the characters that died
    stats    every character's attack and health at the end of the step
and, after the last step, the result: the winner and the damage dealt. Damage (each hit's target and amount) is
compared too, but a difference there only is noted (Replay.damage_note), not counted: the simulator does some things
as a stat change that the game does as damage (Rotten Appletree), which comes to the same. The log credits damage from
treasures and spells to the hero, so a hit's source isn't compared.

Characters are told apart by player, slot (the simulator's position, 1-7) and card id, never by the log's uids,
since a summon gets a new uid and the simulator has none. Hero, treasure and spell effects are seen only through
what they do to characters.

The simulator's random choices are steered to what the log shows (ScriptedRandom): who attacks first on a tie, each
attack's target, and as far as can be told, random targets, summons and spells. A choice that can't be matched to the
log falls back to a seeded random choice, and the fight is replayed a few times with different seeds for those, so a
divergence is reported only if no try got past it. No Qt here, so it can be tested on its own.
"""
import copy
import dataclasses
import difflib
import itertools
import random
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser
from sbbtracker.utils import asset_utils

ASPECTS = ('attack', 'summons', 'deaths', 'stats')  # what counts as a divergence, in the order checked

# The same card under two ids: the log names them alike, the simulator tells them apart.
_ALIASES = {'SBB_CHARACTER_GOLDENSTATUE': 'SBB_CHARACTER_STATUE'}

_CARD = re.compile(r'(?P<name>\S+?)<(?P<uid>[0-9a-fA-F]{8})>')
_CARD_LINE = re.compile(r'(?P<name>\S+?)<(?P<uid>[0-9a-fA-F]{8})> (?P<player>.{10})<[Ux?]>:(?P<zone>\w+)\[(?P<slot>\d+)\]'
                        r'(?: (?P<attack>-?\d+)/(?P<health>-?\d+)(?:\((?P<damage>-?\d+)\))?)?')
_ARROW = re.compile(r'(?P<src>\S+?)<(?P<suid>[0-9a-fA-F]{8})> --> (?P<mid>\S+) --> (?P<dst>\S+)')

# Which of the characters an effect line (ActionPlayFX) names were random picks, for steering the replay's choices.
# An effect that names one character picked it; one that names several did something to all of them (an Earthquake,
# a Falling Stars), except where the game's effect for a card says otherwise. Here: how many of the characters named
# first were picked.
_PICKS_NAMED_FIRST = {
    'FX_LIGHTNINGBOLT_BACKGROUND': 0,  # a Lightning Bolt shows as two effects on its pick: the other one counts
    'FX_UNIQUE_TOILANDTROUBLE': 2,  # its one effect names both of the characters it picked
    'FX_UNIQUE_FIREBALL': 1,  # its pick, then the characters behind it (5 casts in the logs, every one so)
}


def card_id(name: str) -> str:
    """The simulator's id for a card name as the log writes it, or 'name:<Name>' if the card file doesn't know it."""
    found = asset_utils.content_id_lookup.get(asset_utils.skin_mapping.get(name, name))
    return _ALIASES.get(found['Id'], found['Id']) if found else f'name:{name}'


def sim_card_id(content_id: str) -> str:
    content_id = content_id.replace('GOLDEN_', '')
    if content_id.endswith('_GOLDEN'):
        content_id = content_id[:-len('_GOLDEN')]
    return _ALIASES.get(content_id, content_id)


CAPTAIN_CROC = 'SBB_CHARACTER_CAPTAINCROC'


def card_name(content_id: str) -> str:
    """A readable name for an id from card_id()/sim_card_id()."""
    if content_id.startswith('name:'):
        return content_id[5:]
    return asset_utils.name_of_id(content_id)


# --- what the log says ------------------------------------------------------------------------------------------

@dataclass
class Beat:
    """A part of a step: its start (the attack, or for step 0 the starting boards) or one effect after it that changed
    the board. Characters are keys, as in Step."""
    kind: str  # 'start', 'attack' or 'effect'
    source: str = ''  # (an effect) the card id of what acted: a character, hero, treasure or spell
    word: str = ''  # (an effect) what kind, when known: 'Last Breath', 'Slay' or 'Spell'
    line: int = 0  # (the log) the line where it starts; 0 for a step's first beat (it starts where the step does)
    summons: list = field(default_factory=list)
    deaths: list = field(default_factory=list)
    damage: list = field(default_factory=list)  # (target key, amount)
    stats: dict = field(default_factory=dict)  # at the end of the beat
    events: list = field(default_factory=list)  # (simulator only) as Step.events
    actor: object = field(default=None, repr=False, compare=False)  # (while reading) who acts, to merge its effects
    player: str = field(default='', repr=False, compare=False)  # (the log) the player of what acted


def _changed(beat: Beat, before: dict) -> bool:
    return bool(beat.summons or beat.deaths or beat.damage) or beat.stats != before


def _effect_word(fx: str, source_id: str) -> str:
    if 'LASTBREATH' in fx:
        return 'Last Breath'
    if 'SLAY' in fx:
        return 'Slay'
    return 'Spell' if '_SPELL_' in source_id else ''


@dataclass
class Step:
    """One step of a fight, from the log or the simulator. Characters are keys: (player id, slot 1-7, card id)."""
    index: int
    line: int = 0  # (the log's line number where the step starts; 0 for the simulator)
    attack: Optional[tuple] = None  # (attacker key, defender key)
    bonus: bool = False  # (log only) a bonus attack, out of turn: the log shows FX_GENERIC_ATTACK_EXTRA before it
    ranged: bool = False  # the attacker shoots (no hit back): the log's "Ranged!", the simulator's ranged attacker
    summons: list = field(default_factory=list)  # keys
    deaths: list = field(default_factory=list)  # keys
    damage: list = field(default_factory=list)  # (target key, amount, source card id)
    stats: dict = field(default_factory=dict)  # key -> (attack, health), at the end of the step
    tribes: dict = field(default_factory=dict)  # (simulator only) key of a character that arrived -> its tribes there
    # for steering random choices: characters the step's effects picked (in order), and card ids that appeared
    hints: list = field(default_factory=list)  # (key, source card id) of single-target effects (PlayFX, CastSpell)
    hint_ids: list = field(default_factory=list)  # (the cards created: summons, and spells cast at random)
    swallowed: list = field(default_factory=list)  # (player, card id, golden, attack, health, Croc's slot) of what a Captain Croc's Last Breath summoned
    casts: list = field(default_factory=list)  # (caster, or None if the log doesn't say; spell; the card picked's owner)
    causes: dict = field(default_factory=dict)  # key -> card ids that targeted it with an effect (PlayFX)
    events: list = field(default_factory=list)  # (simulator only) what happened, as tuples for sim_event_text()
    beats: list = field(default_factory=list)  # [Beat], the step cut finer (the first is the step's own start)


@dataclass
class LoggedFight:
    log: str
    index: int  # the fight's number in the log, from 0
    round: int
    me: Optional[str]
    data: dict  # the simulator's input (sim_input.to_sim_input)
    steps: list  # [Step]
    # player id -> the cards that came out of its hand, in that order (log_parser.FightArrivals), as simulator input
    from_hand: dict = field(default_factory=dict, kw_only=True)
    winner: Optional[str] = None  # player id, None for a draw
    damage: int = 0
    result: Optional[str] = None  # 'win', 'tie', 'loss' from your side, None if the log has none
    # where it sits in the log (1-based line numbers: to show the real events, and to cut the fight out)
    lines: list = field(default_factory=list, repr=False)  # every line of the log, shared by its fights
    brawl_line: int = 0  # the ActionEnterBrawlPhase line
    end_line: int = 0  # the last line of the fight's events
    game: int = 0  # which game of the log it is in, from 0
    game_info: dict = field(default_factory=dict, repr=False)  # that game's 'queue' and 'place', shared by its fights
    owners: dict = field(default_factory=dict, repr=False)  # card uid -> the player id it belongs to (every card seen)


class _LogCard:
    __slots__ = ('player', 'zone', 'slot', 'id', 'attack', 'health', 'alive', 'golden')

    def __init__(self, player, zone, slot, id, attack=0, health=0, golden=False):
        self.player, self.zone, self.slot, self.id = player, zone, int(slot), id
        self.golden = golden
        self.attack, self.health, self.alive = attack, health, True

    def key(self):
        return (self.player, self.slot + 1, self.id) if self.zone == 'Char' else None


class _FightReader:
    """Follows one fight's events in the log, keeping every card's player, slot and stats, and cuts it into steps."""

    def __init__(self, boards: dict, start_line: str):
        self.arrivals = log_parser.FightArrivals(boards)
        self.cards = {}
        for player, cards in boards.items():
            for card in cards:
                uid = getattr(card, 'card_uid', None)
                if not uid or card.zone == 'Hand':
                    continue
                self.cards[uid] = _LogCard(player, card.zone, card.slot or 0, card_id(card.content_id),
                                           int(card.cardattack or 0), int(card.cardhealth or 0))
        # the heroes on the fight's start line (the local player's hero isn't re-created, and keeps that uid)
        for part in start_line.split(' --> '):
            player = part[:10]
            heroes = _CARD.findall(part)
            if heroes and player in boards:
                name, uid = heroes[-1]
                self.cards.setdefault(uid, _LogCard(player, 'Hero', 0, card_id(name)))
        self.steps = [Step(0, beats=[Beat('start')])]
        self._before = self.snapshot()  # (the stats at the end of the last beat kept)
        self.extra_attacks = set()  # uids shown making a bonus attack (FX_GENERIC_ATTACK_EXTRA) since the last attack
        self.croc_breathing = None  # the Captain Croc whose Last Breath played last: what it summons is what it held

    def _card(self, uid):
        return self.cards.get(uid)

    def _key(self, uid):
        card = self.cards.get(uid)
        return card.key() if card else None

    def _id(self, name, uid):
        card = self.cards.get(uid)
        return card.id if card else card_id(name)

    def _close_beat(self):
        """Ends the step's last beat. An effect that changed nothing (a quest counter, gold) joins the one before."""
        beats = self.steps[-1].beats
        beats[-1].stats = self.snapshot()
        if beats[-1].kind == 'effect' and not _changed(beats[-1], self._before):
            beats.pop()
        else:
            self._before = beats[-1].stats

    def _effect(self, actor, source_id, word, line_no):
        """An effect line: a new beat, unless the same card is still at it (a buff on each of several targets)."""
        last = self.steps[-1].beats[-1]
        if last.kind == 'effect' and last.actor == actor:
            return
        self._close_beat()
        card = self.cards.get(actor) if isinstance(actor, str) else None
        self.steps[-1].beats.append(Beat('effect', source_id, word, line=line_no, actor=actor,
                                         player=card.player if card else ''))

    def _hint(self, key, source_id):
        if key is not None:
            self.steps[-1].hints.append((key, source_id))

    def event(self, kind: str, text: str, line_no: int):
        for action in log_parser.parse([f'[RECV] @0 [{kind}] {text}\n']):
            self.arrivals.observe(action)
        step = self.steps[-1]
        if kind == 'ActionAttack':
            m = _ARROW.match(text)
            if not m:
                return
            dst = _CARD.match(m['dst'])
            self._close_beat()
            self.steps[-1].stats = self.snapshot()
            step = Step(len(self.steps), line=line_no,
                        attack=(self._key(m['suid']), self._key(dst['uid']) if dst else None),
                        bonus=m['suid'] in self.extra_attacks, ranged=m['mid'].startswith('Ranged'),
                        beats=[Beat('attack')])
            self.extra_attacks = set()
            self.steps.append(step)
        elif kind in ('ActionCreateCard', 'ActionUpdateCard'):
            m = _CARD_LINE.match(text)
            if not m:
                return
            uid, zone, slot = m['uid'], m['zone'], int(m['slot'])
            card = self.cards.get(uid)
            if kind == 'ActionCreateCard' or card is None:
                card = self.cards[uid] = _LogCard(m['player'], zone, slot, card_id(m['name']),
                                                  golden='Flags:+G' in text)
                step.hint_ids.append(card.id)
                if zone == 'Char':
                    step.summons.append(card.key())
                    step.beats[-1].summons.append(card.key())
            else:
                card.zone, card.slot = zone, slot
            if m['attack'] is not None:
                card.attack, card.health = int(m['attack']), int(m['health'])
        elif kind == 'ActionDealDamage':
            m = _ARROW.match(text)
            if not m:
                return
            dst = _CARD.match(m['dst'])
            target = self._card(dst['uid']) if dst else None
            try:
                amount = int(m['mid'])
            except ValueError:
                return
            if target is not None:
                target.health -= amount
                if target.key() is not None and amount > 0:  # (the log has hits for 0; the simulator doesn't)
                    step.damage.append((target.key(), amount, self._id(m['src'], m['suid'])))
                    step.beats[-1].damage.append((target.key(), amount))
        elif kind == 'ActionDeath':
            m = _CARD.match(text)
            card = self._card(m['uid']) if m else None
            if card is not None and card.zone == 'Char' and card.alive:
                card.alive = False
                step.deaths.append(card.key())
                step.beats[-1].deaths.append(card.key())
        elif kind == 'ActionRemoveCard':
            m = _CARD.match(text)
            card = self._card(m['uid']) if m else None
            if card is not None:
                card.alive = False
        elif kind in ('ActionPlayFX', 'ActionCastSpell'):
            fx = ''
            if kind == 'ActionPlayFX':
                fx, _, text = text.partition(' ')
            src, _, dst = text.partition(' --> ')
            src = _CARD.match(src)
            if not src:
                return
            if fx == 'FX_UNIQUE_PIGOMORPH':  # (its source is the character the spell picked: see below)
                self._effect('SBB_SPELL_PIGOMORPH', 'SBB_SPELL_PIGOMORPH', 'Spell', line_no)
            elif fx != 'FX_GENERIC_ATTACK_EXTRA':  # (that one comes before a bonus attack: it belongs to that)
                source_id = self._id(src['name'], src['uid'])
                self._effect(src['uid'], source_id, 'Spell' if kind == 'ActionCastSpell' else
                             _effect_word(fx, source_id), line_no)
            step = self.steps[-1]
            if kind == 'ActionPlayFX' and fx == 'FX_GENERIC_LASTBREATH':
                card = self._card(src['uid'])
                if card is not None and card.id == CAPTAIN_CROC:
                    self.croc_breathing = card
            if kind == 'ActionPlayFX' and fx == 'FX_UNIQUE_CAPTAINCROC_SUMMON':
                swallowed = self._card(src['uid'])  # (the character the Croc swallowed, as it comes out)
                if swallowed is not None:
                    # (the Croc: the one whose Last Breath line came before it; Crocs don't change slots)
                    croc = self.croc_breathing
                    step.swallowed.append((swallowed.player, swallowed.id, swallowed.golden,
                                           swallowed.attack, swallowed.health, croc.slot if croc else None))
            if kind == 'ActionPlayFX' and fx == 'FX_GENERIC_ATTACK_EXTRA':
                self.extra_attacks.add(src['uid'])
            if kind == 'ActionPlayFX' and fx == 'FX_UNIQUE_PIGOMORPH':
                # "FX_UNIQUE_PIGOMORPH Medusa --> Pig": the source is the character the spell picked (and turns into
                # the Pig), not a card acting. At the start of a fight the Pig's CreateCard comes before the fight's
                # events are read, so the Pig isn't known here at all: the pick was left to chance.
                key = self._key(src['uid'])
                if key is not None:
                    step.casts.append((None, 'SBB_SPELL_PIGOMORPH', key[0]))
                    self._hint(key, 'SBB_SPELL_PIGOMORPH')
                    step.causes.setdefault(key, [])
                    if 'SBB_SPELL_PIGOMORPH' not in step.causes[key]:
                        step.causes[key].append('SBB_SPELL_PIGOMORPH')
                return
            source_id = self._id(src['name'], src['uid'])
            caster = self._card(src['uid'])
            if fx.startswith('FX_UNIQUE_') and '_SPELL_' in source_id and caster is not None:
                step.casts.append((caster.player, source_id, None))  # one such line per cast
            targets = _CARD.findall(dst)
            picks = _PICKS_NAMED_FIRST.get(fx, 1 if len(targets) == 1 else 0)
            for i, (name, uid) in enumerate(targets):
                key = self._key(uid)
                if key is not None and uid != src['uid']:
                    if i < picks:
                        self._hint(key, source_id)
                    step.causes.setdefault(key, [])
                    if source_id not in step.causes[key]:
                        step.causes[key].append(source_id)

    def snapshot(self):
        return {card.key(): (card.attack, card.health) for card in self.cards.values()
                if card.zone == 'Char' and card.alive}

    def finish(self, fight: 'LoggedFight', end_line: int = 0):
        """Gives the fight what was read of it."""
        self._close_beat()
        self.steps[-1].stats = self.snapshot()
        fight.steps, fight.end_line = self.steps, end_line
        fight.owners = {uid: card.player for uid, card in self.cards.items()}
        hands = {player: log_parser.assumed_cards(player, cards) for player, cards in self.arrivals.from_hands().items()}
        fight.from_hand = {player: board['hand'] for player, board in sim_input.to_sim_input(hands).items()}


_RECV = re.compile(r'^\[RECV\] @\d+ \[(Action\w+)\] ?(.*)$')


def read_fights(log) -> list:
    """Every fight in a game log (.log or .log.gz), as LoggedFight. The boards are read the tracker's own way
    (log_parser.LogState, sim_input), the fight's events by _FightReader."""
    return read_fights_text(read_log_text(log), Path(log).name)


def read_log_text(log) -> str:
    """A log file's text (.log or .log.gz)."""
    import gzip
    log = Path(log)
    data = log.read_bytes()
    if log.suffix == '.gz':
        data = gzip.decompress(data)
    return data.replace(b'\r\n', b'\n').decode('utf-8', errors='replace')


def read_fights_text(text: str, name: str = '') -> list:
    """read_fights for a log already in memory."""
    lines = text.splitlines()
    state = log_parser.LogState()
    fights, me, rnd, reader, start_line, brawl_line = [], None, 0, None, '', 0
    game_no, game_info, queue = -1, {}, None
    for line_no, line in enumerate(lines, 1):
        recv = _RECV.match(line) if line.startswith('[RECV]') else None
        if recv and recv.group(1) == log_parser.EVENT_ENTERBRAWLPHASE:
            start_line, brawl_line = recv.group(2), line_no
        state.tape.line(line)
        for action in log_parser.parse([line + '\n']):
            for update in state.handle(action):
                if update.job == log_parser.JOB_PLAYERINFO and update.state.current_player:
                    me = update.state.playerid
                elif update.job == log_parser.JOB_MATCHMAKING:
                    queue = getattr(update.state, 'queue', None)
                elif update.job == log_parser.JOB_NEWGAME:
                    game_no, game_info, queue = game_no + 1, {'queue': queue, 'place': None}, None
                elif update.job == log_parser.JOB_ENDGAME:
                    game_info['place'] = getattr(update.state, 'place', None)
                elif update.job == log_parser.JOB_ROUNDINFO:
                    rnd = update.state.round_num
                elif update.job == log_parser.JOB_BOARDINFO:
                    reader = _FightReader(update.state, start_line)
                    reader.steps[0].line = line_no
                    fights.append(LoggedFight(name, len(fights), rnd, me, sim_input.to_sim_input(update.state),
                                              [], lines=lines, brawl_line=brawl_line,
                                              game=max(game_no, 0), game_info=game_info))
                elif update.job == log_parser.JOB_FIGHTRESULT and fights and fights[-1].result is None:
                    result = update.state
                    fights[-1].result = 'tie' if result.draw else 'win' if result.won else 'loss' if result.lost \
                        else None
                    fights[-1].winner = None if result.draw else result.winner
                    fights[-1].damage = result.damage
        if reader is not None and recv:
            if recv.group(1) == log_parser.EVENT_BRAWLCOMPLETE:
                reader.finish(fights[-1], line_no)
                reader = None
            elif recv.group(1) in (log_parser.EVENT_ENTERSHOPPHASE, log_parser.EVENT_CONNINFO,
                                   log_parser.EVENT_ENTERBRAWLPHASE):
                reader.finish(fights[-1], line_no - 1)  # (cut off: no BrawlComplete)
                reader = None
            else:
                reader.event(recv.group(1), recv.group(2), line_no)
    if reader is not None:
        reader.finish(fights[-1], len(lines))
    return fights


def _result(action) -> Optional[str]:
    return 'tie' if action.draw else 'win' if action.won else 'loss' if action.lost else None


def fight_from_lines(boards: dict, lines: list, board_end: int, me: str, result) -> LoggedFight:
    """A fight as the tracker follows it (log_parser.FightTape): its boards as the parser gave them, its log
    lines from its ActionEnterBrawlPhase (`board_end`: the one that ended the boards) up to its ActionBrawlComplete,
    and that line's FightResult. Read as read_fights_text reads a fight."""
    start = _RECV.match(lines[0])
    reader = _FightReader(boards, start.group(2) if start else '')
    for line_no, line in enumerate(lines[board_end:], board_end + 1):
        recv = _RECV.match(line)
        if recv is None:
            continue
        if recv.group(1) == log_parser.EVENT_BRAWLCOMPLETE:
            break
        reader.event(recv.group(1), recv.group(2), line_no)
    fight = LoggedFight('', 0, 0, me, sim_input.to_sim_input(boards), [], winner=None if result.draw
                        else result.winner, damage=result.damage, result=_result(result), lines=lines)
    reader.finish(fight)
    return fight


def may_show_everywhere(fight: LoggedFight) -> bool:
    """Whether a fight can show or grow a player's "everywhere" bonus: a character of a tribe that has one is in it, by
    itself or because its side makes it one (The World Tree)."""
    from sbbbattlesim.player import Player
    if any(set(Player.EVERYWHERE_STEPS) & char.tribes for player, board in
           with_what_the_fight_showed(fight, fight.data).items()
           for char in Player(id=player, **board).valid_characters()):
        return True
    return any(everywhere_tribes(_card_tribes(key[2])) for step in fight.steps for key in step.summons)


# --- the simulator's side -----------------------------------------------------------------------------------------

def _sim_key(char):
    return (char.player.id, char.position, sim_card_id(char.id))


class _Recorder:
    """The fight observer: cuts what the simulator does into Steps."""

    def __init__(self, players):
        self.players = players
        self.steps = [Step(0, beats=[Beat('start')])]
        self._before = None  # (the stats at the end of the last beat kept)
        self._acting = []  # (actor, card id, word) of the abilities firing now, the outermost first

    def snapshot(self):
        return {_sim_key(char): (char.attack, char.health) for player in self.players
                for char in player.valid_characters()}

    def _close_beat(self):
        beats = self.steps[-1].beats
        beats[-1].stats = self.snapshot()
        if beats[-1].kind == 'effect' and not _changed(beats[-1], self._before):
            beats.pop()  # (most abilities that fire do nothing: they look for something that isn't there)
        else:
            self._before = beats[-1].stats

    def _effect(self, actor, source_id, word):
        last = self.steps[-1].beats[-1]
        if last.kind == 'effect' and last.actor == actor:
            return
        self._close_beat()
        self.steps[-1].beats.append(Beat('effect', source_id, word, actor=actor))

    def _note(self, event, summons=(), deaths=(), damage=()):
        for item in (self.steps[-1], self.steps[-1].beats[-1]):
            item.events.append(event)
        beat = self.steps[-1].beats[-1]
        beat.summons += summons
        beat.deaths += deaths
        beat.damage += damage

    def __call__(self, kind, **d):
        step = self.steps[-1]
        if kind == 'trigger':
            source = d['source']
            card = source.hero if hasattr(source, 'valid_characters') else source  # (a player's own: its hero's, as
            #                                                                         the log credits those)
            self._acting.append((id(source), sim_card_id(str(getattr(card, 'id', '') or '')),
                                 _TRIGGER_WORDS.get(d.get('event'), '')))
            self._effect(*self._acting[-1])
        elif kind == 'trigger_end':
            if self._acting:
                self._acting.pop()
            if self._acting:  # (what the ability that set this one off does next is its own again)
                self._effect(*self._acting[-1])
        elif kind == 'attack':
            self._close_beat()
            step.stats = self.snapshot()
            attack = (_sim_key(d['attacker']), _sim_key(d['defender']))
            self.steps.append(Step(len(self.steps), attack=attack, events=[('attack',) + attack],
                                   ranged=bool(getattr(d['attacker'], 'ranged', False)),
                                   beats=[Beat('attack', events=[('attack',) + attack])]))
        elif kind == 'death':
            step.deaths.append(_sim_key(d['character']))
            self._note(('death', step.deaths[-1]), deaths=[step.deaths[-1]])
        elif kind == 'summon':
            step.summons.append(_sim_key(d['character']))
            step.tribes[step.summons[-1]] = {tribe.value for tribe in d['character'].tribes}
            self._note(('summon', step.summons[-1]), summons=[step.summons[-1]])
        elif kind == 'transform':
            step.summons.append(_sim_key(d['new']))
            step.tribes[step.summons[-1]] = {tribe.value for tribe in d['new'].tribes}
            self._note(('transform', _sim_key(d['old']), step.summons[-1]), summons=[step.summons[-1]])
        elif kind == 'damage':
            source = d['source']
            step.damage.append((_sim_key(d['target']), d['amount'], sim_card_id(getattr(source, 'id', '') or '')))
            self._note(('damage', step.damage[-1][2], step.damage[-1][0], d['amount']),
                       damage=[step.damage[-1][:2]])
        elif kind == 'spell':
            target = d.get('target')
            spell = sim_card_id(str(d['spell']))
            self._effect(('spell', d['player'].id, spell), spell, 'Spell')
            self._note(('spell', d['player'].id, spell, _sim_key(target) if hasattr(target, 'position') else None))

    def finish(self):
        self._close_beat()
        self.steps[-1].stats = self.snapshot()
        return self.steps


_TRIGGER_WORDS = {'OnLastBreath': 'Last Breath', 'OnSlay': 'Slay', 'OnAttackAndKill': 'Slay'}


class ScriptedRandom(random.Random):
    """
    The simulator's rng for a replay. Each random choice is steered to what the log shows when it can be matched,
    otherwise it's a seeded random choice. Which choice the simulator is making is told by its caller (the
    simulator's own function) and by what it chooses among (players, characters or card classes).
    """

    def __new__(cls, *args, **kwargs):
        return super().__new__(cls)  # (random.Random's own __new__ takes only a seed)

    def __init__(self, log_steps, recorder, seed=0):
        super().__init__(seed)
        self.log_steps, self.recorder = log_steps, recorder
        self.used = Counter()  # (step, 'hint' or 'id', index) -> times used; (step, 'cursor') -> the next hint
        self.steered = self.unsteered = 0
        self.unsteered_at = Counter()  # 'module.function' -> choices there that the log couldn't steer
        self._caller = ''

    def _log_step(self, offset=0):
        index = len(self.recorder.steps) - 1 + offset
        return self.log_steps[index] if 0 <= index < len(self.log_steps) else None

    def _pick(self, seq):
        """The element of seq the log points to, or None."""
        caller = sys._getframe(2)
        module, function = caller.f_globals.get('__name__', ''), caller.f_code.co_name
        self._caller = f"{module.rsplit('.', 1)[-1]}.{function}"
        if not seq:
            return None
        first = seq[0]
        if module == 'sbbbattlesim.combat' and function == 'who_goes_first':
            # the first attack in turn (a Lightning Dragon's start-of-brawl attack, say, is a bonus attack)
            step = next((step for step in self.log_steps if step.attack and not step.bonus), None)
            if step and step.attack[0]:
                return next((p for p in seq if p.id == step.attack[0][0]), None)
            return None
        if module == 'sbbbattlesim.events' and function == '_pick_at_random':
            return self._next_to_act(seq)  # which of a band's effects plays next, where the game picks at random
        if module == 'sbbbattlesim.combat' and function == 'attack':
            step = self._log_step(1)
            if step and step.attack and step.attack[1]:
                player, slot, _ = step.attack[1]
                return next((c for c in seq if c.player.id == player and c.position == slot), None)
            return None
        # the simulator may do an effect a step early or late (it orders some triggers differently), so the
        # neighbouring steps' hints count too, after the current step's. An effect's own hints (the log names the
        # card that did it, and the simulator's card code is named after its card id) before any other.
        caller_id = sim_card_id(module.rsplit('.', 1)[-1])
        for own in (True, False):
            for step in (self._log_step(), self._log_step(-1), self._log_step(1)):
                found = step and self._from_hints(step, seq, first, caller_id if own else None)
                if found is not None:
                    return found
        return None

    def _next_to_act(self, events):
        """Of the simulator's events (an OnStart band the game plays in a random order), the one whose card acts first
        in the log's step, among the effects not yet matched: by card id and player."""
        step = self._log_step()
        if step is None:
            return None
        for i, beat in enumerate(step.beats):
            if beat.kind != 'effect' or self.used[(step.index, 'actor', beat.actor)]:
                continue
            for event in events:
                source = event.source
                if sim_card_id(source.id) == sim_card_id(beat.source) and source.player.id == beat.player:
                    self.used[(step.index, 'actor', beat.actor)] += 1  # (all of the card's effects in the step)
                    return event
        return None

    def _from_hints(self, step, seq, first, source_id):
        if isinstance(first, type):  # a card class: a random summon or spell
            for i, wanted in enumerate(step.hint_ids):
                if self.used[(step.index, 'id', i)]:
                    continue
                found = next((cls for cls in seq if sim_card_id(cls.id) == wanted), None)
                if found is not None:
                    self.used[(step.index, 'id', i)] += 1
                    return found
        elif hasattr(first, 'position') and hasattr(first, 'player'):  # a character
            # the step's next unused hint that is among the choices (the log's order first, then any unused one).
            # The same card in the hinted slot first: another character can stand there by the time the simulator
            # picks (a slay effect named the Tweedle Dee a Mummy killed; its Tweedle Dum then took that slot before
            # the Mummy's Last Breath picked), and only then whoever is in the slot (a transform, an alias).
            cursor = self.used[(step.index, 'cursor')]
            for same_card in (True, False):
                for i in list(range(cursor, len(step.hints))) + list(range(cursor)):
                    (player, slot, hinted), source = step.hints[i]
                    if self.used[(step.index, 'hint', i)] or (source_id is not None and source != source_id):
                        continue
                    found = next((c for c in seq if c.player.id == player and c.position == slot
                                  and (not same_card or sim_card_id(c.id) == sim_card_id(hinted))), None)
                    if found is not None:
                        self.used[(step.index, 'hint', i)] += 1
                        self.used[(step.index, 'cursor')] = i + 1
                        return found
        return None

    def _unsteered(self):
        self.unsteered += 1
        self.unsteered_at[self._caller] += 1

    def choice(self, seq):
        found = self._pick(seq)
        if found is None:
            self._unsteered()
            return super().choice(seq)
        self.steered += 1
        return found

    def sample(self, population, k, **kwargs):
        population = list(population)
        if len(population) == 2 and k == 2 and not hasattr(population[0], 'position'):  # who goes first
            found = self._pick(population)
            if found is not None:
                self.steered += 1
                return [found] + [p for p in population if p is not found]
        chosen = []
        for _ in range(k):
            rest = [p for p in population if p not in chosen]
            found = self._pick(rest)
            if found is None:
                self._unsteered()
                found = super().choice(rest)
            else:
                self.steered += 1
            chosen.append(found)
        return chosen


# --- comparing --------------------------------------------------------------------------------------------------

@dataclass
class Divergence:
    step: int  # 0 = before the first attack, N = the Nth attack; len(steps) for the result
    aspect: str  # one of ASPECTS, or 'result'
    logged: object
    simulated: object
    cards: list  # card ids of the characters it's about
    causes: list  # card ids the log shows acting on them in that step (possible culprits)
    also: dict = field(default_factory=dict)  # the other aspects that differ in the same step: {aspect: [logged,
    #                                           simulated]}
    line: int = 0  # the log line where the step starts


@dataclass
class Replay:
    log: str
    index: int
    round: int
    status: str  # 'clean', 'diverged' or 'skipped'
    reason: str = ''  # why it was skipped
    steps: int = 0  # the log's steps
    sim_steps: int = 0
    divergence: Optional[Divergence] = None
    damage_note: Optional[Divergence] = None  # the first step before it where only the damage differs
    steered: int = 0  # random choices steered to the log
    unsteered: int = 0  # random choices the log couldn't steer (left to the seed)
    unsteered_at: dict = field(default_factory=dict)  # where those were: 'module.function' -> count
    seed: int = 0  # the seed of the replay reported (the one that got furthest)
    heroes: dict = field(default_factory=dict)  # player id -> hero id
    # Each player's "everywhere" bonuses ({tribe: [attack, health]}, see everywhere_shown): what the replay reported
    # started with (the input, and what this fight showed), what this fight showed beyond the input, and what they had
    # at its end (the fight's own effects grown in), when the replay came out clean
    everywhere: dict = field(default_factory=dict)
    everywhere_shown: dict = field(default_factory=dict)
    everywhere_after: dict = field(default_factory=dict)
    # The rules since changed that this replay used (OLD_RULES): the fight was played before the game changed
    old_rules: list = field(default_factory=list)
    # What each Captain Croc of the boards held at the fight's end, when the replay came out clean: {player id: {slot:
    # [(attack, health) that lasts, of each card in the order they come out]}}. More than it was given where a character
    # came out and gained something permanently (Vain-Pire's Slay).
    swallowed_after: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


def _counts(items):
    return Counter(items)


def _describe(key):
    if key is None:
        return None
    player, slot, cid = key
    return f'{player.strip()} slot {slot} {card_name(cid)}'


def _diff_multisets(logged, simulated):
    logged, simulated = _counts(logged), _counts(simulated)
    return logged - simulated, simulated - logged


def compare_step(log_step: Step, sim_step: Optional[Step]):
    """The aspects that differ, in ASPECTS order then damage: [(aspect, logged, simulated, keys)]."""
    out = []
    sim_step = sim_step or Step(log_step.index)
    if log_step.attack != sim_step.attack:
        out.append(('attack', [_describe(k) for k in log_step.attack or ()],
                    [_describe(k) for k in sim_step.attack or ()],
                    [k for pair in (log_step.attack or (), sim_step.attack or ()) for k in pair if k]))
    for aspect in ('summons', 'deaths'):
        only_log, only_sim = _diff_multisets(getattr(log_step, aspect), getattr(sim_step, aspect))
        if only_log or only_sim:
            out.append((aspect, sorted(_describe(k) for k in only_log.elements()),
                        sorted(_describe(k) for k in only_sim.elements()), list((only_log + only_sim).elements())))
    stat_diffs = sorted((k, log_step.stats.get(k), sim_step.stats.get(k))
                        for k in set(log_step.stats) | set(sim_step.stats)
                        if log_step.stats.get(k) != sim_step.stats.get(k))
    if stat_diffs:
        out.append(('stats', [f'{_describe(k)} {a[0]}/{a[1]}' for k, a, _ in stat_diffs if a is not None],
                    [f'{_describe(k)} {s[0]}/{s[1]}' for k, _, s in stat_diffs if s is not None],
                    [k for k, _, _ in stat_diffs]))
    only_log, only_sim = _diff_multisets([d[:2] for d in log_step.damage], [d[:2] for d in sim_step.damage])
    if only_log or only_sim:
        out.append(('damage', sorted(f'{_describe(k)} took {n}' for k, n in only_log.elements()),
                    sorted(f'{_describe(k)} took {n}' for k, n in only_sim.elements()),
                    [k for k, _ in (only_log + only_sim).elements()]))
    return out


def _uniq(ids):
    return list(dict.fromkeys(i for i in ids if i))


def _divergence(log_step, diffs):
    aspect, logged, simulated, keys = diffs[0]
    causes = [cause for key in keys for cause in log_step.causes.get(key, ())]
    return Divergence(log_step.index, aspect, logged, simulated, _uniq(k[2] for k in keys), _uniq(causes),
                      {d[0]: [d[1], d[2]] for d in diffs[1:]}, log_step.line)


def compare(fight: LoggedFight, sim_steps: list, win_id, damage):
    """(the first Divergence between the log's steps and the simulator's or None if they agree, the first step where
    only the damage differs or None). Damage differences alone don't count as a divergence: the simulator does some
    things as a stat change that the game does as damage (Rotten Appletree), which comes to the same."""
    damage_note = None
    for log_step in fight.steps:
        sim_step = sim_steps[log_step.index] if log_step.index < len(sim_steps) else None
        diffs = compare_step(log_step, sim_step)
        if diffs and diffs[0][0] != 'damage':
            return _divergence(log_step, diffs), damage_note
        if diffs and damage_note is None:
            damage_note = _divergence(log_step, diffs)
    if len(sim_steps) > len(fight.steps):
        extra = sim_steps[len(fight.steps)]
        return Divergence(extra.index, 'attack', [], [_describe(k) for k in extra.attack or ()],
                          _uniq(k[2] for k in extra.attack or () if k), []), damage_note
    if fight.result is not None and (win_id != fight.winner or (win_id is not None and damage != fight.damage)):
        return Divergence(len(fight.steps), 'result', [fight.winner and fight.winner.strip(), fight.damage],
                          [win_id and win_id.strip(), damage], [], []), damage_note
    return None, damage_note


def with_what_the_fight_showed(fight: LoggedFight, data: dict) -> dict:
    """
    The boards plus what only the fight itself reveals: an opponent's hand is never logged, so it is exactly the cards
    that came out of it, and none of those the tracker assumed there before the fight; and a discount can bring a
    spell under Forking Rod's cost of 2, so a dearer spell that was cast twice is marked as doubled. `data` isn't changed.
    """
    data = copy.deepcopy(data)
    for player, board in data.items():
        if player != fight.me:
            # The cards the fight took out of the hand, as they came out (the stats the hand card had, in the order the
            # game took them: the leftmost first).
            board['hand'] = copy.deepcopy(fight.from_hand.get(player, []))
            for position, card in enumerate(board['hand']):
                card['position'] = position
                card['own_stats'] = True  # (only reveals: an opponent's hand is never logged)
        crocs = [char for char in board['characters'] if char['id'] == CAPTAIN_CROC and 'swallowed' not in char]
        if crocs:
            # What a Croc swallowed is never logged, only what its Last Breath summoned, after its Last Breath line
            # (the reader pairs them by the Croc's slot; one it can't place goes to the first Croc). Its stats as it
            # came out (its CreateCard, before the side's auras are lent to it) are its own, as the simulator takes them. A Croc that the
            # fight never shows releasing anything holds nothing as far as the replay goes: while the replay follows
            # the log, what it held never comes out (the tracker's live odds still refuse an unknown Croc).
            held = {char['position']: [] for char in crocs}
            for step in fight.steps:
                for owner, card_id_, golden, attack, health, slot in step.swallowed:
                    if owner != player:
                        continue
                    position = slot + 1 if slot is not None and slot + 1 in held else crocs[0]['position']
                    held[position].append({'id': card_id_, 'attack': attack, 'health': health, 'golden': golden,
                                           'cost': 0, 'tribes': card_tribes(card_id_), 'quest_counter': 0})
            for char in crocs:
                char['swallowed'] = held[char['position']]
        treasures = board['treasures']
        if 'SBB_TREASURE_COMPACTMIRROR' in treasures:
            # casts without the Rod: the Wand of Weirding's (and the Mimic's) are not the Rod's doing
            plain = 1 + (1 + ('SBB_TREASURE_TREASURECHEST' in treasures)) * ('SBB_TREASURE_ELDERWAND' in treasures)
            casts = Counter(spell for step in fight.steps[:1] for caster, spell, picked in step.casts
                            if caster == player or (caster is None and picked != player))
            board['forked_spells'] = [spell for spell, count in casts.items() if count > plain]
    return data


def _everywhere_steps() -> dict:
    """The simulator's tribes with an "everywhere" effect: {tribe name: what one step gives, (attack, health)}."""
    from sbbbattlesim.player import Player
    return {tribe.value: step for tribe, step in Player.EVERYWHERE_STEPS.items()}


def _card_tribes(content_id: str) -> set:
    from sbbbattlesim.characters import registry
    try:
        return {tribe.value for tribe in registry[content_id]._tribes}
    except Exception:
        return set()


def everywhere_tribes(tribes) -> set:
    """Those of `tribes` that an "everywhere" bonus can be kept for (Monster, Puff Puff)."""
    return set(tribes) & set(_everywhere_steps())


def _everywhere_counts(surplus: tuple, tribes: set) -> Optional[dict]:
    """How many steps of each of `tribes`' "everywhere" bonuses add up to `surplus` (attack, health): {tribe: count},
    or None if none do. A Puff Puff's step has Health and a Monster's doesn't, so there is one answer at most, for a
    card that is both too (beside The World Tree)."""
    steps, (attack, health) = _everywhere_steps(), surplus
    counts = {}
    for tribe in sorted(tribes, key=lambda tribe: -steps[tribe][1]):
        step_attack, step_health = steps[tribe]
        count = counts[tribe] = health // step_health if step_health else attack // step_attack
        attack, health = attack - count * step_attack, health - count * step_health
    return counts if attack == health == 0 and min(counts.values(), default=0) >= 0 else None


def everywhere_shown(fight: LoggedFight, divergence: Optional['Divergence'], sim_steps: list) -> dict:
    """
    What a replay's divergence shows of the players' "everywhere" bonuses ("Give all your Monsters everywhere +1
    Attack permanently": The Chupacabra; Puff Puff's Last Breath for Puff Puffs). The game keeps them on the player and
    gives them to every card of the tribe the player gets later, a Mirror Mirror copy or a token included; the log
    never says how big they are, and a board can't tell them from what else its characters gained. A new card shows
    one: when the first difference is in the stats, only of characters that arrived in that step, each more than the
    simulator made it by a whole number of the effect's steps (Monsters: Attack only; Puff Puffs: both alike), alike for
    a player's tribe, that is the bonus the simulator lacked (a Mirror Mirror copy of a Monster came out 1/1 and then
    +6 Attack, Player.log 2026-12-10 rounds 16 and 17). A character's tribes are those it has on its side (The World
    Tree makes every one of them both). {player: {tribe: (attack, health)}}, or {} when it shows none.
    """
    if divergence is None or divergence.aspect != 'stats' or divergence.step >= len(sim_steps):
        return {}
    log_step, sim_step = fight.steps[divergence.step], sim_steps[divergence.step]
    steps = _everywhere_steps()
    shown = {}
    for key in set(log_step.stats) | set(sim_step.stats):
        logged, simulated = log_step.stats.get(key), sim_step.stats.get(key)
        if logged == simulated:
            continue
        if logged is None or simulated is None or key not in log_step.summons or key not in sim_step.summons:
            return {}
        counts = _everywhere_counts((logged[0] - simulated[0], logged[1] - simulated[1]),
                                    everywhere_tribes(sim_step.tribes.get(key, ())))
        if not counts:
            return {}
        for tribe, count in counts.items():
            if shown.setdefault(key[0], {}).setdefault(tribe, count) != count:
                return {}
    return {player: {tribe: (count * steps[tribe][0], count * steps[tribe][1]) for tribe, count in counts.items()
                     if count} for player, counts in shown.items()}


def _with_everywhere(data: dict, shown: dict) -> dict:
    """`data` (the simulator's input) with the bonuses `shown` (everywhere_shown) added. `data` isn't changed."""
    data = copy.deepcopy(data)
    for player, tribes in shown.items():
        bonus = data.setdefault(player, {}).setdefault('everywhere', {})
        for tribe, (attack, health) in tribes.items():
            old = bonus.get(tribe, (0, 0))
            bonus[tribe] = [old[0] + attack, old[1] + health]
    return data


def skip_reason(fight: LoggedFight) -> str:
    data = fight.data
    if fight.result is None:
        return 'no result'
    if fight.me not in data or len(data) != 2 or any(v['level'] == 0 or not v['hero'] for v in data.values()):
        return 'incomplete board'
    if not fight.steps:
        return 'no fight events'
    return ''


def replay_fight(fight: LoggedFight, data: dict = None, tries: int = 5) -> Replay:
    """Replays one logged fight, steering the simulator's random choices to the log. `data` replaces the logged
    boards (the simulator's input) to check what a change would do. Of `tries` replays with different seeds for the
    choices that can't be steered, the one that got furthest counts."""
    return replay_with_steps(fight, data, tries)[0]


# Rules the game has since changed (the simulator's old_rules): the card whose fights they can touch, and in words
OLD_RULES = {
    'shrivel-is-damage': ('Shrivel', "Shrivel's Health loss counted as damage"),
    'juliet-keeps-lent': ('Juliet', "Romeo's Juliet kept what she had been lent"),
}


def old_rules_words(rules: list) -> str:
    return '; '.join(OLD_RULES[rule][1] for rule in rules if rule in OLD_RULES)


def replay_with_steps(fight: LoggedFight, data: dict = None, tries: int = 5):
    """(replay_fight's Replay, the simulator's Steps of the replay it reports: [] if the fight was skipped).

    A fight that doesn't come out clean is tried again under the rules the game has since changed, for the cards it
    shows: if that matches the log, the fight was played before the change and that replay is the one reported
    (Replay.old_rules says so). A difference the old rules don't fully explain is reported under the current ones."""
    replay, sim_steps = _replay(fight, data, tries)
    if replay.status != 'diverged':
        return replay, sim_steps
    lines = fight.lines[fight.brawl_line:fight.end_line]
    shown = [rule for rule, (card, _) in OLD_RULES.items() if any(f'{card}<' in line for line in lines)]
    for count in range(1, len(shown) + 1):
        for rules in itertools.combinations(shown, count):
            old, old_steps = _replay(fight, data, tries, rules)
            if old.status == 'clean':
                old.old_rules = list(rules)
                return old, old_steps
    return replay, sim_steps


def _replay(fight: LoggedFight, data: dict, tries: int, rules: tuple = ()):
    from sbbbattlesim.combat import fight as sim_fight
    from sbbbattlesim.player import Player
    replay = Replay(fight.log, fight.index, fight.round, 'skipped', reason=skip_reason(fight),
                    steps=len(fight.steps), heroes={p.strip(): v['hero'] for p, v in fight.data.items()})
    if replay.reason:
        return replay, []
    data = with_what_the_fight_showed(fight, data if data is not None else fight.data)
    if rules:
        data = {player: dict(board, old_rules=list(rules)) for player, board in data.items()}
    revealed = {}  # what the fight showed of the players' "everywhere" bonuses, beyond `data`
    for attempt in range(4):  # (again with what the fight showed of the players' "everywhere" bonuses: below)
        best = None
        for seed in range(tries):
            try:
                players = [Player(id=player, **copy.deepcopy(board)) for player, board in data.items()]
                recorder = _Recorder(players)
                rng = ScriptedRandom(fight.steps, recorder, seed)
                result = sim_fight(*players, rng=rng, observer=recorder)
            except Exception as e:  # (a simulator crash is a finding too, but not a divergence)
                replay.reason = f'simulator error: {type(e).__name__}: {str(e)[:80]}'
                return replay, []
            sim_steps = recorder.finish()
            divergence, damage_note = compare(fight, sim_steps, result.win_id, result.damage)
            rank = (divergence is None, divergence.step if divergence else 0,
                    ASPECTS.index(divergence.aspect) if divergence and divergence.aspect in ASPECTS else len(ASPECTS))
            if best is None or rank > best[0]:
                best = (rank, divergence, damage_note, len(sim_steps), rng.steered, rng.unsteered,
                        dict(rng.unsteered_at), seed, sim_steps, players)
            if divergence is None or not rng.unsteered:
                break  # (clean, or nothing left to chance: another seed would do the same)
        # The players' "everywhere" bonuses are hidden until a new card shows one: then the fight is replayed with
        # it, as the after-fight re-run does (the tracker remembers it for later fights: log_parser.EverywhereBonuses)
        shown = everywhere_shown(fight, best[1], best[8])
        if not shown or attempt == 3:
            break
        data, revealed = _with_everywhere(data, shown), _with_everywhere(revealed, shown)
    (replay.divergence, replay.damage_note, replay.sim_steps, replay.steered, replay.unsteered,
     replay.unsteered_at, replay.seed, sim_steps, players) = best[1:]
    replay.status = 'clean' if replay.divergence is None else 'diverged'
    replay.everywhere = {player.strip(): board['everywhere'] for player, board in data.items()
                         if board.get('everywhere')}
    replay.everywhere_shown = {player.strip(): board['everywhere'] for player, board in revealed.items()}
    if replay.status == 'clean':
        replay.everywhere_after = {player.id.strip(): {tribe.value: list(bonus) for tribe, bonus in
                                                       player.everywhere.items()}
                                   for player in players if player.everywhere}
        replay.swallowed_after = {
            player.id.strip(): {slot: [tuple(card.lasting) for card in char.swallowed]
                                for slot, char in player.starting_board.items() if char is not None
                                and getattr(char, 'swallowed', None)} for player in players}
    return replay, sim_steps


def replay_log(log, tries: int = 5) -> list:
    return [replay_fight(fight, tries=tries) for fight in read_fights(log)]


def summarize(replays: list, top: int = 15) -> dict:
    """Totals, and the card ids most often involved in (and acting at) the first divergence, once per fight."""
    status = Counter(r.status for r in replays)
    aspects = Counter(r.divergence.aspect for r in replays if r.divergence)
    cards, causes = Counter(), Counter()
    for r in replays:
        if r.divergence:
            cards.update(set(r.divergence.cards))
            causes.update(set(r.divergence.causes))
    return dict(fights=len(replays), clean=status['clean'], diverged=status['diverged'], skipped=status['skipped'],
                skip_reasons=dict(Counter(r.reason for r in replays if r.status == 'skipped')),
                aspects=dict(aspects), damage_notes=sum(1 for r in replays if r.damage_note),
                cards=cards.most_common(top), causes=causes.most_common(top))


# --- the detailed view: both sides of a fight, step by step, for the fight replay window and its reports -----------

LABEL_ME, LABEL_OPPONENT = 'Me', 'Opponent'

_ASPECT_WORDS = {'attack': 'who attacked whom', 'summons': 'which characters appeared',
                 'deaths': 'which characters died', 'stats': "the characters' attack and health",
                 'result': "the fight's result", 'damage': 'the damage dealt'}


@dataclass
class CharView:
    """A character on a board at the end of a step (alive, or dead earlier in the fight and kept for display)."""
    player: str
    slot: int  # 1-7
    id: str
    name: str
    attack: int
    health: int
    alive: bool = True
    golden: bool = False

    @property
    def key(self):
        return (self.player, self.slot, self.id)


@dataclass
class PlayerView:
    id: str
    label: str  # 'Me' or 'Opponent'
    hero: str  # card ids
    hero_name: str
    level: int
    treasures: list
    spells: list
    start: list  # [CharView]: the board when the fight starts
    health: Optional[int] = None  # the hero's health going into the fight (None if the log's line doesn't say)

    def treasure_names(self):
        return [card_name(t) for t in self.treasures]

    def spell_names(self):
        return [card_name(s) for s in self.spells]


@dataclass
class SideStep:
    """One side's (the log's or the simulator's) view of a step."""
    index: int
    events: list  # readable text lines
    board: dict  # player id -> [CharView] by slot, at the end of the step, the dead included (alive=False)
    attack: Optional[tuple] = None  # (attacker key, defender key)
    summons: list = field(default_factory=list)  # keys
    deaths: list = field(default_factory=list)  # keys
    # (a beat's view) what the beat is, in a few words, and which of the side's own beats in the step it is: None
    # when the side has no beat here (it shows the board as it was) and for a whole step
    caption: str = ''
    beat: Optional[int] = None
    source: str = ''  # (an effect's beat) the card id of what acted
    damage: list = field(default_factory=list)  # (key, amount) of each hit
    ranged: bool = False  # (with an attack) the attacker shoots


@dataclass
class DetailedBeat:
    """One beat of a step on both sides, the two sides' beats matched by what acted (the simulator may do a step's
    effects in another order, or do one the game didn't). A side with no beat of its own here shows the board as it
    was (its SideStep has beat None)."""
    kind: str  # 'start', 'attack' or 'effect'
    log: Optional[SideStep]  # None when that side has no such step at all
    sim: Optional[SideStep]
    differences: dict = field(default_factory=dict)  # character key -> aspects: the two boards differ, right here


@dataclass
class DetailedStep:
    index: int
    log: Optional[SideStep]  # None when the simulator did more steps than the log
    sim: Optional[SideStep]  # None when the simulator stopped short
    differences: dict = field(default_factory=dict)  # character key -> the ASPECTS in which it differs, this step
    beats: list = field(default_factory=list)  # [DetailedBeat]: the step's first beat, then its effects


@dataclass
class DetailedReplay:
    fight: LoggedFight
    replay: Replay
    players: dict  # player id -> PlayerView
    steps: list  # [DetailedStep], one per index up to the longer of the two sides
    log_steps: int
    sim_steps: int

    @property
    def divergence(self):
        return self.replay.divergence

    def label(self, player: str) -> str:
        return self.players[player].label if player in self.players else player.strip()

    def describe_key(self, key) -> str:
        player, slot, cid = key
        return f'{self.label(player)} slot {slot} {card_name(cid)}'

    def beats(self, step: int) -> list:
        """A step's beats (a step worked out before beats existed is one beat: the whole step)."""
        current = self.steps[step]
        if not current.beats:
            def whole(side):
                return dataclasses.replace(side, beat=0) if side is not None else None
            current.beats = [DetailedBeat('start' if step == 0 else 'attack', whole(current.log), whole(current.sim),
                                          dict(current.differences))]
        return current.beats

    def divergence_beat(self) -> Optional[tuple]:
        """(step, beat) where the simulator parts ways: in the step that differs, the first beat where a character
        differs that still differs at the step's end, else the step's last beat. None if it doesn't part ways."""
        d = self.replay.divergence
        if d is None or not self.steps:
            return None
        step = min(d.step, len(self.steps) - 1)
        beats = self.beats(step)
        if d.aspect == 'result':
            return step, len(beats) - 1
        lasting = set(self.steps[step].differences)
        return step, next((i for i, b in enumerate(beats) if lasting & set(b.differences)), len(beats) - 1)

    def for_now(self, step: int, beat: int) -> set:
        """The characters that differ at a beat only for the moment: the two sides do the step's effects in another
        order, and agree again by its end (or, before the simulator parts ways, by any step's end)."""
        differences = set(self.beats(step)[beat].differences)
        d = self.replay.divergence
        if d is None or step < d.step:
            return differences
        return differences - set(self.steps[step].differences)


def _labels(fight: LoggedFight) -> dict:
    return {p: (LABEL_ME if p == fight.me else LABEL_OPPONENT) for p in fight.data}


def _golden_by_key(data: dict) -> dict:
    return {(p, c['position'], sim_card_id(c['id'])): bool(c.get('golden'))
            for p, board in data.items() for c in board['characters']}


def _start_chars(player: str, board: dict) -> list:
    return [CharView(player, c['position'], sim_card_id(c['id']), card_name(sim_card_id(c['id'])), c['attack'],
                     c['health'], True, bool(c.get('golden'))) for c in sorted(board['characters'],
                                                                                   key=lambda c: c['position'])]


def _boards_by_step(steps: list, data: dict, golden: dict) -> list:
    """Each step's boards, from the stats at its end. A character that is gone from the stats is dead, and stays on
    the board greyed out until another takes its slot."""
    prev = {(p, c['position'], sim_card_id(c['id'])): (c['attack'], c['health'])
            for p, board in data.items() for c in board['characters']}
    dead, out = {}, []
    for step in steps:
        alive = step.stats
        for key, stats in prev.items():
            if key not in alive:
                dead[key] = stats
        for key in alive:
            dead.pop(key, None)
        taken = {(k[0], k[1]) for k in alive}
        dead = {k: v for k, v in dead.items() if (k[0], k[1]) not in taken}
        board = {}
        for player in data:
            views = [CharView(k[0], k[1], k[2], card_name(k[2]), a, h, True, golden.get(k, False))
                     for k, (a, h) in alive.items() if k[0] == player]
            views += [CharView(k[0], k[1], k[2], card_name(k[2]), a, h, False, golden.get(k, False))
                      for k, (a, h) in dead.items() if k[0] == player]
            board[player] = sorted(views, key=lambda v: (v.slot, not v.alive))
        out.append(board)
        prev = alive
    return out


_UID = re.compile(r'<[0-9a-fA-F]{8}>')
_FULL_NAME = re.compile(r"=='.*?'==(?:[0-9A-Fa-f]{32}|bot-\d+)")
_RECV_PREFIX = re.compile(r'^\[RECV\] @\d+ \[(\w+)\] ?')


def log_event_text(line: str, labels: dict) -> str:
    """A log line of a fight, readable: the event name and what it says, without the uids, and the players' names
    replaced by Me and Opponent."""
    m = _RECV_PREFIX.match(line)
    text = f'{m.group(1)[len("Action"):]}: {line[m.end():]}' if m else line
    text = _FULL_NAME.sub('', text)
    for player, label in labels.items():
        text = re.sub(re.escape(player) + r'<[Ux?]>', label, text)
    return _UID.sub('', text).strip()


def _log_events(fight: LoggedFight) -> list:
    """[[text]] per log step: the log's lines from where the step starts up to the next step's."""
    labels = _labels(fight)
    starts = [fight.brawl_line or fight.steps[0].line] + [s.line for s in fight.steps[1:]] + [fight.end_line + 1]
    return [[log_event_text(line, labels) for line in fight.lines[starts[i] - 1:starts[i + 1] - 1]
             if line.startswith('[RECV]')] for i in range(len(fight.steps))]


def sim_event_text(event: tuple, describe) -> str:
    """One of the recorder's events as a text line; `describe` turns a character key into words."""
    kind = event[0]
    if kind == 'attack':
        return f'Attack: {describe(event[1])} attacks {describe(event[2])}'
    if kind == 'damage':
        source = card_name(event[1]) if event[1] else 'An effect'
        return f'Damage: {source} deals {event[3]} to {describe(event[2])}'
    if kind == 'death':
        return f'Death: {describe(event[1])}'
    if kind == 'summon':
        return f'Summon: {describe(event[1])}'
    if kind == 'transform':
        return f'Transform: {describe(event[1])} becomes {describe(event[2])}'
    if kind == 'spell':
        target = f' on {describe(event[3])}' if event[3] else ''
        return f'Spell: {card_name(event[2])}{target}'
    return str(event)


def _side_steps(steps, boards, events) -> list:
    return [SideStep(s.index, events[i], boards[i], s.attack, list(s.summons), list(s.deaths),
                     damage=[d[:2] for d in s.damage], ranged=s.ranged) for i, s in enumerate(steps)]


def beat_caption(step: Step, beat: Beat) -> str:
    if beat.kind == 'start':
        return 'Start of fight'
    if beat.kind == 'attack':
        names = [card_name(key[2]) if key else '?' for key in (step.attack or (None, None))]
        return f'{names[0]} attacks {names[1]}'
    name = card_name(beat.source) if beat.source else 'An effect'
    return f'{beat.word}: {name}' if beat.word else name


def beat_line_ranges(fight: LoggedFight, step: int) -> list:
    """[(first line, the line after the last)] of each of a logged step's beats."""
    if not fight.steps or not 0 <= step < len(fight.steps):
        return []
    beats = fight.steps[step].beats or [Beat('attack')]
    start = (fight.brawl_line or fight.steps[0].line) if step == 0 else fight.steps[step].line
    end = fight.steps[step + 1].line if step + 1 < len(fight.steps) else fight.end_line + 1
    starts = [start] + [b.line for b in beats[1:]] + [end]
    return [(starts[i], starts[i + 1]) for i in range(len(beats))]


def _stat_lines(beat: Beat, before: dict, describe) -> list:
    """'Stats: <character> → a/h' for each character whose stats a beat changed other than by its hits (the
    simulator's buffs are no events of their own; the game's log has a line for each)."""
    hits = Counter()
    for key, amount in beat.damage:
        hits[key] += amount
    out = []
    for key, (attack, health) in beat.stats.items():
        old = before.get(key)
        if old is not None and old != (attack, health) and (old[0], old[1] - hits[key]) != (attack, health):
            out.append(f'Stats: {describe(key)} → {attack}/{health}')
    return out


def _beat_sides(steps, data, golden, events_of, describe=None) -> list:
    """Each step's beats as SideSteps ([[SideStep]] by step), the boards at the end of each beat. With `describe`,
    each beat's events end with its stat changes (_stat_lines)."""
    beats = [(step, beat) for step in steps for beat in (step.beats or [Beat('attack', stats=step.stats)])]
    boards = _boards_by_step([beat for _, beat in beats], data, golden)
    out = [[] for _ in steps]
    before = {(p, c['position'], sim_card_id(c['id'])): (c['attack'], c['health'])
              for p, board in data.items() for c in board['characters']}
    for (step, beat), board in zip(beats, boards):
        mine = out[step.index]
        events = events_of(step, len(mine))
        if describe is not None:
            events = events + _stat_lines(beat, before, describe)
        before = beat.stats
        out[step.index].append(SideStep(step.index, events, board,
                                        step.attack if beat.kind == 'attack' else None, list(beat.summons),
                                        list(beat.deaths), beat_caption(step, beat), len(mine), beat.source,
                                        list(beat.damage), step.ranged and beat.kind == 'attack'))
    return out


def _align(log_beats: list, sim_beats: list) -> list:
    """[(the log's beat index or None, the simulator's)]: the first beats together, then the effects matched by the
    card that acted (difflib); unmatched ones in the same place are put together, the rest stand alone."""
    if not log_beats or not sim_beats:
        return [(i, None) for i in range(len(log_beats))] + [(None, j) for j in range(len(sim_beats))]
    pairs = [(0, 0)]
    a, b = [x.source for x in log_beats[1:]], [x.source for x in sim_beats[1:]]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        n = min(i2 - i1, j2 - j1)
        pairs += [(i1 + k + 1, j1 + k + 1) for k in range(n)]
        pairs += [(i + 1, None) for i in range(i1 + n, i2)] + [(None, j + 1) for j in range(j1 + n, j2)]
    return pairs


def _as_was(side: SideStep) -> SideStep:
    """A side's board as it was, where it has no beat of its own."""
    return SideStep(side.index, [], side.board)


def _board_differences(log: SideStep, sim: SideStep) -> dict:
    """{key: aspects} of the characters on which two boards differ: their stats, or one side not having them."""
    def alive(side):
        return {c.key: c for chars in side.board.values() for c in chars if c.alive}

    def present(side):
        return {c.key for chars in side.board.values() for c in chars}
    a, b = alive(log), alive(sim)
    out = {}
    for key in a.keys() | b.keys():
        if key in a and key in b:
            if (a[key].attack, a[key].health) != (b[key].attack, b[key].health):
                out[key] = ['stats']
        else:
            other = sim if key in a else log
            out[key] = ['deaths' if key in present(other) else 'summons']
    return out


def _detailed_beats(log_sides, sim_sides, step_differences, compared) -> list:
    pairs = _align(log_sides or [], sim_sides or [])
    out, log, sim = [], None, None
    for n, (i, j) in enumerate(pairs):
        if log_sides:
            log = log_sides[i] if i is not None else _as_was(log)
        if sim_sides:
            sim = sim_sides[j] if j is not None else _as_was(sim)
        kind = 'effect' if n else ('start' if (log or sim).index == 0 else 'attack')
        differences = {}
        if compared and log is not None and sim is not None:
            differences = _board_differences(log, sim)
            if n == 0 and log.attack != sim.attack:
                for key in (log.attack or ()) + (sim.attack or ()):
                    if key:
                        differences.setdefault(key, []).append('attack')
            if n == len(pairs) - 1:  # (the step's end: where the step itself is compared)
                for key, aspects in step_differences.items():
                    differences[key] = list(dict.fromkeys(differences.get(key, []) + aspects))
        out.append(DetailedBeat(kind, log, sim, differences))
    return out


def detail_replay(fight: LoggedFight, data: dict = None, tries: int = 5) -> DetailedReplay:
    """Replays a fight (replay_fight) and lays the log's steps and the simulator's side by side, aligned by index (the
    simulator's may be shorter or longer). A skipped fight has its log side only. `data` replaces the logged boards,
    as for replay_fight, to try what a change would do."""
    replay, sim_steps = replay_with_steps(fight, data, tries)
    labels = _labels(fight)
    data = data if data is not None else fight.data
    golden = _golden_by_key(fight.data)
    health = start_health(fight)
    players = {p: PlayerView(p, labels[p], sim_card_id(b['hero'] or ''), card_name(sim_card_id(b['hero'] or '')),
                             b['level'], list(b['treasures']), list(b['spells']), _start_chars(p, b), health.get(p))
               for p, b in fight.data.items()}

    def describe(key):
        return f'{labels.get(key[0], key[0].strip())} slot {key[1]} {card_name(key[2])}'

    log_events = _log_events(fight) if fight.steps else []
    log_side = _side_steps(fight.steps, _boards_by_step(fight.steps, fight.data, golden), log_events) \
        if fight.steps else []
    sim_side = _side_steps(sim_steps, _boards_by_step(sim_steps, data, golden),
                           [[sim_event_text(e, describe) for e in s.events] for s in sim_steps])

    def log_beat_events(step, beat):
        ranges = beat_line_ranges(fight, step.index)
        first, end = ranges[beat] if beat < len(ranges) else (0, 0)
        return [log_event_text(line, labels) for line in fight.lines[first - 1:end - 1] if line.startswith('[RECV]')]
    log_beats = _beat_sides(fight.steps, fight.data, golden, log_beat_events) if fight.steps else []
    sim_beats = _beat_sides(sim_steps, data, golden, lambda step, beat: [
        sim_event_text(e, describe) for e in (step.beats[beat].events if beat < len(step.beats) else step.events)],
        describe)
    steps = []
    for i in range(max(len(log_side), len(sim_side))):
        log = log_side[i] if i < len(log_side) else None
        sim = sim_side[i] if i < len(sim_side) and sim_steps else None
        differences = {}
        if sim_steps:  # (a skipped fight has nothing to compare with)
            log_step = fight.steps[i] if i < len(fight.steps) else Step(i)
            for aspect, _, _, keys in compare_step(log_step, sim_steps[i] if i < len(sim_steps) else None):
                if aspect in ASPECTS:
                    for key in keys:
                        differences.setdefault(key, [])
                        if aspect not in differences[key]:
                            differences[key].append(aspect)
        beats = _detailed_beats(log_beats[i] if log is not None else None, sim_beats[i] if sim is not None else None,
                                differences, bool(sim_steps))
        steps.append(DetailedStep(i, log, sim, differences, beats))
    return DetailedReplay(fight, replay, players, steps, len(fight.steps), len(sim_steps))


def divergence_parts(detail: DetailedReplay) -> Optional[dict]:
    """The replay's divergence as plain-words pieces (None if the fight replays cleanly or was skipped): 'words' (what
    differs), 'logged' and 'simulated' (the two values), and 'cards', 'culprits' and 'also' (each possibly empty)."""
    d = detail.replay.divergence
    if d is None:
        return None
    if d.aspect == 'result':
        by_name = {p.strip(): v.label for p, v in detail.players.items()}  # (winner ids are stripped)

        def winner(name):
            return by_name.get(name, name) if name else 'nobody'
        return {'words': "the fight's result", 'cards': '', 'culprits': '', 'also': '',
                'logged': f'{winner(d.logged[0])} won, {d.logged[1]} damage',
                'simulated': f'{winner(d.simulated[0])} won, {d.simulated[1]} damage'}

    def relabel(items):
        text = '; '.join(map(str, items)) or 'nothing'
        for player, view in detail.players.items():
            text = text.replace(f'{player.strip()} slot', f'{view.label} slot')
        return text
    return {'words': _ASPECT_WORDS.get(d.aspect, d.aspect), 'logged': relabel(d.logged),
            'simulated': relabel(d.simulated), 'cards': ', '.join(card_name(c) for c in d.cards),
            'culprits': ', '.join(card_name(c) for c in d.causes),
            'also': ', '.join(_ASPECT_WORDS.get(a, a) for a in d.also)}


def describe_divergence(detail: DetailedReplay) -> str:
    """The replay's divergence in plain words (empty if the fight replays cleanly or was skipped)."""
    parts = divergence_parts(detail)
    if parts is None:
        return ''
    d = detail.replay.divergence
    if d.aspect == 'result':
        return (f"After the last step the simulator ends the fight differently. The log: {parts['logged']}. "
                f"The simulator: {parts['simulated']}.")
    out = [f"At step {d.step} the simulator first differs from the log, on {parts['words']}.",
           f"Log: {parts['logged']}.", f"Simulator: {parts['simulated']}."]
    if parts['cards']:
        out.append(f"Cards involved: {parts['cards']}.")
    if parts['culprits']:
        out.append(f"Possible culprits (cards the log shows acting on them this step): {parts['culprits']}.")
    if parts['also']:
        out.append(f"Also different in this step: {parts['also']}.")
    return ' '.join(out)


_HEALTH = re.compile(r'^(?P<ref>.{10})<[Ux?]>.*?\bHealth:(?P<health>-?\d+)')


def start_health(fight: LoggedFight) -> dict:
    """Each player's health going into the fight, from the log's ActionEnterBrawlPhase line: {player id: health}."""
    if not fight.brawl_line or fight.brawl_line > len(fight.lines):
        return {}
    line = fight.lines[fight.brawl_line - 1]
    m = _RECV_PREFIX.match(line)
    out = {}
    for part in (line[m.end():] if m else line).split(' --> '):
        found = _HEALTH.match(part)
        if found and found['ref'] in fight.data:
            out[found['ref']] = int(found['health'])
    # (the line already has the fight's damage taken off the loser)
    if fight.winner is not None and fight.damage:
        out = {p: h + fight.damage if p != fight.winner else h for p, h in out.items()}
    return out


def raw_log_lines(fight: LoggedFight, step: int) -> list:
    """[(line number, the log's exact line)] of a step, for debugging (these hold real names: local use only)."""
    if not fight.steps or not 0 <= step < len(fight.steps):
        return []
    starts = [fight.brawl_line or fight.steps[0].line] + [s.line for s in fight.steps[1:]] + [fight.end_line + 1]
    return [(n, fight.lines[n - 1]) for n in range(starts[step], starts[step + 1]) if fight.lines[n - 1].startswith('[RECV]')]


_tribes = {}


def card_tribes(content_id: str) -> list:
    """A card's tribes (lower case), by simulator id."""
    if not _tribes:
        for data in asset_utils.content_id_lookup.values():
            _tribes.setdefault(data['Id'], [t.lower() for t in data['Subtypes']])
    return _tribes.get(content_id, [])


# (the game's bookkeeping, which says nothing about the fight)
_NOISE = re.compile(r'^(EnterBrawlPhase|ShopkeeperText|PlayVO|UpdateTurnTimer|UpdateEmotes|Emote)\b|'
                    r'^(CreateCard|UpdateCard|MoveCard|RemoveCard): .*?:(Hero|Spell|Treasure|Hand|Shop|NONE)\[')
_SENTENCES = (
    (re.compile(r'^BrawlComplete\b'), 'The fight ends'),
    (re.compile(r'^Attack: (?P<a>.+?) --> \w+!\d+ --> (?P<d>.+)$'), '{a} attacks {d}'),
    (re.compile(r'^DealDamage: (?P<a>.+?) --> (?P<n>\d+) --> (?P<d>.+)$'), '{a} deals {n} damage to {d}'),
    (re.compile(r'^Death: (?P<a>.+)$'), '{a} dies'),
    (re.compile(r'^CreateCard: (?P<a>\S+) (?P<who>\w+):Char\[(?P<slot>\d+)\] (?P<s>-?\d+/-?\d+)'),
     '{a} appears in slot {slot1} ({s})'),
    (re.compile(r'^UpdateCard: (?P<a>\S+) (?P<who>\w+):Char\[\d+\] (?P<s>-?\d+/-?\d+)'), '{a} → {s}'),
    (re.compile(r'^PlayFX: FX_GENERIC_(?P<fx>\w+) (?P<a>\S+) --> (?P<d>\S+)$'), '{a}: {fx} on {d}'),
    (re.compile(r'^PlayFX: (?P<fx>\w+) (?P<a>\S+) --> (?P<d>\S+)$'), '{a}: {fx} on {d}'),
    (re.compile(r'^CastSpell: (?P<a>\S+) --> (?P<d>.+)$'), '{a} is cast on {d}'),
)


def _nice(name: str) -> str:
    """A card's name as the log writes it (no spaces) as the game shows it."""
    base, mark = name, ''
    if len(name) > 2 and name[-2] == '\x00':  # (a side mark added by the replay window: kept)
        base, mark = name[:-2], name[-2:]
    found = asset_utils.content_id_lookup.get(asset_utils.skin_mapping.get(base, base))
    return (found['Name'] if found else base) + mark


def sentence(event: str) -> str:
    """A cleaned log line (log_event_text) as a plain sentence, e.g. 'Lancelot attacks Tiny'. What isn't recognised is
    kept as it is."""
    if _NOISE.match(event):
        return ''
    for pattern, template in _SENTENCES:
        m = pattern.match(event)
        if m:
            fields = {k: _nice(v) if k in ('a', 'd') else v for k, v in m.groupdict().items()}
            if 'slot' in fields:
                fields['slot1'] = int(fields['slot']) + 1
            if 'fx' in fields:
                fields['fx'] = fields['fx'].replace('_', ' ').lower()
            return template.format(**fields)
    return event


def step_title(detail: 'DetailedReplay', index: int) -> str:
    """What happens in a step, in a few words (for the controls and the timeline's tooltips)."""
    if index == 0:
        return 'Start of fight'
    step = detail.steps[index]
    attack = (step.log or step.sim).attack if (step.log or step.sim) else None
    if attack:
        names = [card_name(key[2]) if key else '?' for key in attack]
        return f'{names[0]} attacks {names[1]}'
    return 'Result' if index == len(detail.steps) else f'Step {index}'
