"""
Replays real fights from the game's log through the battle simulator, step by step, and finds where the simulator
first does something different. Odds against results (tools/sim_accuracy.py) say *that* the simulator is off; this
says *where*: at which attack, and which cards were involved. The command line is tools/fight_replay.py.

A fight is cut into **steps**: step 0 is everything before the first attack (start-of-fight triggers, spells), step N
is the Nth attack and everything up to the next one. The log's steps come from its fight events (docs/data-sources.md),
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


def card_id(name: str) -> str:
    """The simulator's id for a card name as the log writes it, or 'name:<Name>' if the card file doesn't know it."""
    found = asset_utils.content_id_lookup.get(asset_utils.skin_mapping.get(name, name))
    return _ALIASES.get(found['Id'], found['Id']) if found else f'name:{name}'


def sim_card_id(content_id: str) -> str:
    content_id = content_id.replace('GOLDEN_', '')
    if content_id.endswith('_GOLDEN'):
        content_id = content_id[:-len('_GOLDEN')]
    return _ALIASES.get(content_id, content_id)


def card_name(content_id: str) -> str:
    """A readable name for an id from card_id()/sim_card_id()."""
    if content_id.startswith('name:'):
        return content_id[5:]
    for name, data in asset_utils.content_id_lookup.items():
        if data['Id'] == content_id:
            return data['Name']
    return content_id


# --- what the log says ------------------------------------------------------------------------------------------

@dataclass
class Step:
    """One step of a fight, from the log or the simulator. Characters are keys: (player id, slot 1-7, card id)."""
    index: int
    line: int = 0  # (the log's line number where the step starts; 0 for the simulator)
    attack: Optional[tuple] = None  # (attacker key, defender key)
    bonus: bool = False  # (log only) a bonus attack, out of turn: the log shows FX_GENERIC_ATTACK_EXTRA before it
    summons: list = field(default_factory=list)  # keys
    deaths: list = field(default_factory=list)  # keys
    damage: list = field(default_factory=list)  # (target key, amount, source card id)
    stats: dict = field(default_factory=dict)  # key -> (attack, health), at the end of the step
    # for steering random choices: characters the step's effects picked (in order), and card ids that appeared
    hints: list = field(default_factory=list)  # (key, source card id) of single-target effects (PlayFX, CastSpell)
    hint_ids: list = field(default_factory=list)  # (the cards created: summons, and spells cast at random)
    causes: dict = field(default_factory=dict)  # key -> card ids that targeted it with an effect (PlayFX)


@dataclass
class LoggedFight:
    log: str
    index: int  # the fight's number in the log, from 0
    round: int
    me: Optional[str]
    data: dict  # the simulator's input (sim_input.to_sim_input)
    steps: list  # [Step]
    winner: Optional[str] = None  # player id, None for a draw
    damage: int = 0
    result: Optional[str] = None  # 'win', 'tie', 'loss' from your side, None if the log has none


class _LogCard:
    __slots__ = ('player', 'zone', 'slot', 'id', 'attack', 'health', 'alive')

    def __init__(self, player, zone, slot, id, attack=0, health=0):
        self.player, self.zone, self.slot, self.id = player, zone, int(slot), id
        self.attack, self.health, self.alive = attack, health, True

    def key(self):
        return (self.player, self.slot + 1, self.id) if self.zone == 'Char' else None


class _FightReader:
    """Follows one fight's events in the log, keeping every card's player, slot and stats, and cuts it into steps."""

    def __init__(self, boards: dict, start_line: str):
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
        self.steps = [Step(0)]
        self.extra_attacks = set()  # uids shown making a bonus attack (FX_GENERIC_ATTACK_EXTRA) since the last attack

    def _card(self, uid):
        return self.cards.get(uid)

    def _key(self, uid):
        card = self.cards.get(uid)
        return card.key() if card else None

    def _id(self, name, uid):
        card = self.cards.get(uid)
        return card.id if card else card_id(name)

    def _hint(self, key, source_id):
        if key is not None:
            self.steps[-1].hints.append((key, source_id))

    def event(self, kind: str, text: str, line_no: int):
        step = self.steps[-1]
        if kind == 'ActionAttack':
            m = _ARROW.match(text)
            if not m:
                return
            dst = _CARD.match(m['dst'])
            self.steps[-1].stats = self.snapshot()
            step = Step(len(self.steps), line=line_no,
                        attack=(self._key(m['suid']), self._key(dst['uid']) if dst else None),
                        bonus=m['suid'] in self.extra_attacks)
            self.extra_attacks = set()
            self.steps.append(step)
        elif kind in ('ActionCreateCard', 'ActionUpdateCard'):
            m = _CARD_LINE.match(text)
            if not m:
                return
            uid, zone, slot = m['uid'], m['zone'], int(m['slot'])
            card = self.cards.get(uid)
            if kind == 'ActionCreateCard' or card is None:
                card = self.cards[uid] = _LogCard(m['player'], zone, slot, card_id(m['name']))
                step.hint_ids.append(card.id)
                if zone == 'Char':
                    step.summons.append(card.key())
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
        elif kind == 'ActionDeath':
            m = _CARD.match(text)
            card = self._card(m['uid']) if m else None
            if card is not None and card.zone == 'Char' and card.alive:
                card.alive = False
                step.deaths.append(card.key())
        elif kind == 'ActionRemoveCard':
            m = _CARD.match(text)
            card = self._card(m['uid']) if m else None
            if card is not None:
                card.alive = False
        elif kind in ('ActionPlayFX', 'ActionCastSpell'):
            if kind == 'ActionPlayFX':
                fx, _, text = text.partition(' ')
            src, _, dst = text.partition(' --> ')
            src = _CARD.match(src)
            if not src:
                return
            if kind == 'ActionPlayFX' and fx == 'FX_GENERIC_ATTACK_EXTRA':
                self.extra_attacks.add(src['uid'])
            source_id = self._id(src['name'], src['uid'])
            targets = _CARD.findall(dst)
            for name, uid in targets:
                key = self._key(uid)
                if key is not None and uid != src['uid']:
                    if len(targets) == 1:  # (a random pick shows as an effect on one character)
                        self._hint(key, source_id)
                    step.causes.setdefault(key, [])
                    if source_id not in step.causes[key]:
                        step.causes[key].append(source_id)

    def snapshot(self):
        return {card.key(): (card.attack, card.health) for card in self.cards.values()
                if card.zone == 'Char' and card.alive}

    def finish(self):
        self.steps[-1].stats = self.snapshot()
        return self.steps


_RECV = re.compile(r'^\[RECV\] @\d+ \[(Action\w+)\] ?(.*)$')


def read_fights(log) -> list:
    """Every fight in a game log (.log or .log.gz), as LoggedFight. The boards are read the tracker's own way
    (log_parser.LogState, sim_input), the fight's events by _FightReader."""
    import gzip
    log = Path(log)
    data = log.read_bytes()
    if log.suffix == '.gz':
        data = gzip.decompress(data)
    lines = data.replace(b'\r\n', b'\n').decode('utf-8', errors='replace').splitlines()
    state = log_parser.LogState()
    fights, me, rnd, reader, start_line = [], None, 0, None, ''
    for line_no, line in enumerate(lines, 1):
        recv = _RECV.match(line) if line.startswith('[RECV]') else None
        if recv and recv.group(1) == log_parser.EVENT_ENTERBRAWLPHASE:
            start_line = recv.group(2)
        for action in log_parser.parse([line + '\n']):
            for update in state.handle(action):
                if update.job == log_parser.JOB_PLAYERINFO and update.state.current_player:
                    me = update.state.playerid
                elif update.job == log_parser.JOB_ROUNDINFO:
                    rnd = update.state.round_num
                elif update.job == log_parser.JOB_BOARDINFO:
                    reader = _FightReader(update.state, start_line)
                    reader.steps[0].line = line_no
                    fights.append(LoggedFight(log.name, len(fights), rnd, me, sim_input.to_sim_input(update.state),
                                              []))
                elif update.job == log_parser.JOB_FIGHTRESULT and fights and fights[-1].result is None:
                    result = update.state
                    fights[-1].result = 'tie' if result.draw else 'win' if result.won else 'loss' if result.lost \
                        else None
                    fights[-1].winner = None if result.draw else result.winner
                    fights[-1].damage = result.damage
        if reader is not None and recv:
            if recv.group(1) == log_parser.EVENT_BRAWLCOMPLETE:
                fights[-1].steps = reader.finish()
                reader = None
            elif recv.group(1) in (log_parser.EVENT_ENTERSHOPPHASE, log_parser.EVENT_CONNINFO,
                                   log_parser.EVENT_ENTERBRAWLPHASE):
                fights[-1].steps = reader.finish()  # (cut off: no BrawlComplete)
                reader = None
            else:
                reader.event(recv.group(1), recv.group(2), line_no)
    if reader is not None:
        fights[-1].steps = reader.finish()
    return fights


# --- the simulator's side -----------------------------------------------------------------------------------------

def _sim_key(char):
    return (char.player.id, char.position, sim_card_id(char.id))


class _Recorder:
    """The fight observer: cuts what the simulator does into Steps."""

    def __init__(self, players):
        self.players = players
        self.steps = [Step(0)]

    def snapshot(self):
        return {_sim_key(char): (char.attack, char.health) for player in self.players
                for char in player.valid_characters()}

    def __call__(self, kind, **d):
        step = self.steps[-1]
        if kind == 'attack':
            step.stats = self.snapshot()
            self.steps.append(Step(len(self.steps), attack=(_sim_key(d['attacker']), _sim_key(d['defender']))))
        elif kind == 'death':
            step.deaths.append(_sim_key(d['character']))
        elif kind == 'summon':
            step.summons.append(_sim_key(d['character']))
        elif kind == 'transform':
            step.summons.append(_sim_key(d['new']))
        elif kind == 'damage':
            source = d['source']
            step.damage.append((_sim_key(d['target']), d['amount'], sim_card_id(getattr(source, 'id', '') or '')))

    def finish(self):
        self.steps[-1].stats = self.snapshot()
        return self.steps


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
            # the step's next unused hint that is among the choices (the log's order first, then any unused one)
            cursor = self.used[(step.index, 'cursor')]
            for i in list(range(cursor, len(step.hints))) + list(range(cursor)):
                (player, slot, _), source = step.hints[i]
                if self.used[(step.index, 'hint', i)] or (source_id is not None and source != source_id):
                    continue
                found = next((c for c in seq if c.player.id == player and c.position == slot), None)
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
    from sbbbattlesim.combat import fight as sim_fight
    from sbbbattlesim.player import Player
    replay = Replay(fight.log, fight.index, fight.round, 'skipped', reason=skip_reason(fight),
                    steps=len(fight.steps), heroes={p.strip(): v['hero'] for p, v in fight.data.items()})
    if replay.reason:
        return replay
    data = data if data is not None else fight.data
    best = None
    for seed in range(tries):
        try:
            players = [Player(id=player, **copy.deepcopy(board)) for player, board in data.items()]
            recorder = _Recorder(players)
            rng = ScriptedRandom(fight.steps, recorder, seed)
            result = sim_fight(*players, rng=rng, observer=recorder)
        except Exception as e:  # (a simulator crash is a finding too, but not a divergence)
            replay.reason = f'simulator error: {type(e).__name__}: {str(e)[:80]}'
            return replay
        sim_steps = recorder.finish()
        divergence, damage_note = compare(fight, sim_steps, result.win_id, result.damage)
        rank = (divergence is None, divergence.step if divergence else 0,
                ASPECTS.index(divergence.aspect) if divergence and divergence.aspect in ASPECTS else len(ASPECTS))
        if best is None or rank > best[0]:
            best = (rank, divergence, damage_note, len(sim_steps), rng.steered, rng.unsteered,
                    dict(rng.unsteered_at), seed)
        if divergence is None or not rng.unsteered:
            break  # (clean, or nothing left to chance: another seed would do the same)
    (_, replay.divergence, replay.damage_note, replay.sim_steps, replay.steered, replay.unsteered,
     replay.unsteered_at, replay.seed) = best
    replay.status = 'clean' if replay.divergence is None else 'diverged'
    return replay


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
