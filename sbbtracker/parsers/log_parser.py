import copy
import gzip
import json
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from os.path import exists
from pathlib import Path
from queue import Queue
from typing import NamedTuple, Optional

from pygtail import Pygtail
from sbbtracker import sim_input
from sbbtracker.paths import logfile, offsetfile
from sbbtracker.utils import asset_utils

import logging

logger = logging.getLogger(__name__)

VERYLARGE = 2 ** 20
NOTFOUND = -1

EVENT_CHARACTER = 'Character'
EVENT_ADDPLAYER = 'ActionAddPlayer'
EVENT_ATTACK = 'ActionAttack'
EVENT_BRAWLCOMPLETE = 'ActionBrawlComplete'
EVENT_CASTSPELL = 'ActionCastSpell'
EVENT_CONNINFO = 'ActionConnectionInfo'
EVENT_CREATECARD = 'ActionCreateCard'
EVENT_DEALDAMAGE = 'ActionDealDamage'
EVENT_DEATH = 'ActionDeath'
EVENT_DEATHTRIGGER = 'ActionDeathTrigger'
EVENT_ENTERBRAWLPHASE = 'ActionEnterBrawlPhase'
EVENT_ENTERINTROPHASE = 'ActionEnterIntroPhase'
EVENT_ENTERRESULTSPHASE = 'ActionEnterResultsPhase'
EVENT_ENTERSHOPPHASE = 'ActionEnterShopPhase'
EVENT_MODIFYGOLD = 'ActionModifyGold'
EVENT_MODIFYLEVEL = 'ActionModifyLevel'
EVENT_MODIFYNEXTLEVELXP = 'ActionModifyNextLevelXP'
EVENT_MODIFYXP = 'ActionModifyXP'
EVENT_MOVECARD = 'ActionMoveCard'
EVENT_PLAYFX = 'ActionPlayFX'
EVENT_PRESENTDISCOVER = 'ActionPresentDiscover'
EVENT_PRESENTHERODISCOVER = 'ActionPresentHeroDiscover'
EVENT_REMOVECARD = 'ActionRemoveCard'
EVENT_ROLL = 'ActionRoll'
EVENT_SLAYTRIGGER = 'ActionSlayTrigger'
EVENT_SUMMONCHARACTER = 'ActionSummonCharacter'
EVENT_UPDATECARD = 'ActionUpdateCard'
EVENT_UPDATEEMOTES = 'ActionUpdateEmotes'
EVENT_UPDATETURNTIMER = 'ActionUpdateTurnTimer'
EVENT_SPELL = 'Spell'
EVENT_SHOPKEEPERTEXT = 'ActionShopkeeperText'
EVENT_PLAYVO = 'ActionPlayVO'
EVENT_EMOTE = 'ActionEmote'
EVENT_TRANSFORMCARD = 'ActionTransformCard'
EVENT_UPDATELOCKED = 'ActionUpdateLocked'
EVENT_MATCHMAKING = 'RequestMatchmaker'  # (not a [RECV] line: "REQUEST MATCHMAKER FOR <queue>")

# Where a fight's boards end. After ActionEnterBrawlPhase the server sends both boards as ActionCreateCard lines, then
# the fight. In the 87 fights of the 0.74.16 logs checked (Dec 2026) the boards were always: the opponent's hero, one
# ShopkeeperText, the rest of the cards; and the first event after them was PlayFX (37), Attack (48) or
# BrawlComplete (2, two empty boards). Nothing else ever came between the cards.
# The boards end at the first event of the fight, or at any event between fights (a fight cut off by a disconnect).
# Cosmetic events are skipped, and so is an event the parser doesn't know: the server adding a new kind mid-board
# used to cut every board short (only ShopkeeperText, at first). An unknown one is logged once, to be classified.
FIGHT_EVENTS = {EVENT_PLAYFX, EVENT_ATTACK, EVENT_DEALDAMAGE, EVENT_DEATH, EVENT_DEATHTRIGGER, EVENT_SLAYTRIGGER,
                EVENT_SUMMONCHARACTER, EVENT_CASTSPELL, EVENT_TRANSFORMCARD, EVENT_UPDATECARD, EVENT_MOVECARD,
                EVENT_REMOVECARD, EVENT_BRAWLCOMPLETE}
GAME_EVENTS = {EVENT_MATCHMAKING, EVENT_CONNINFO, EVENT_ENTERINTROPHASE, EVENT_PRESENTHERODISCOVER, EVENT_ADDPLAYER,
               EVENT_ENTERSHOPPHASE, EVENT_ENTERBRAWLPHASE, EVENT_ENTERRESULTSPHASE, EVENT_MODIFYGOLD, EVENT_MODIFYXP,
               EVENT_MODIFYLEVEL, EVENT_MODIFYNEXTLEVELXP, EVENT_UPDATETURNTIMER, EVENT_ROLL, EVENT_UPDATELOCKED,
               EVENT_PRESENTDISCOVER}
BOARD_END_EVENTS = FIGHT_EVENTS | GAME_EVENTS
COSMETIC_EVENTS = {EVENT_SHOPKEEPERTEXT, EVENT_PLAYVO, EVENT_EMOTE, EVENT_UPDATEEMOTES}

TASK_ADDPLAYER = "AddPlayer"
TASK_UPDATECARD = "UpdateCard"
TASK_GATHERIDS = "GatherIDs"
TASK_GETROUND = "GetRound"
TASK_GETROUNDGATHER = "GetRoundGather"
TASK_ENDROUNDGATHER = "EndRoundGather"
TASK_NEWGAME = "TaskNewGame"
TASK_ENDGAME = "TaskEndGame"
TASK_ENDCOMBAT = "TaskEndCombat"
TASK_MATCHMAKING = "TaskMatchmaking"
TASK_HERODISCOVER = "TaskHeroDiscover"
TASK_ENDPLAYERUPDATES = "TaskEndPlayerUpdates"
TASK_MOVECARD = "TaskMoveCard"
TASK_REMOVECARD = "TaskRemoveCard"
TASK_CARDEFFECT = "TaskCardEffect"

JOB_PLAYERINFO = "PlayerInfo"
JOB_PLAYERINFODONE = "PlayerInfoDone"
JOB_BOARDINFO = "BoardInfo"
JOB_ROUNDINFO = "RoundInfo"
JOB_NEWGAME = "StateNewgame"
JOB_ENDGAME = "StateEndGame"
JOB_ENDCOMBAT = "EndCombat"
JOB_HEALTHUPDATE = "HealthUpdate"
JOB_MATCHMAKING = "StateMatchmaking"
JOB_CARDUPDATE = "CardUpdate"
JOB_HERODISCOVER = "HeroDiscover"
JOB_HINDSIGHT = "Hindsight"  # (fight boards with what the fight revealed, {'hand'/'hand_unused'/'croc': counts})
JOB_CROCS = "Crocs"  # in the shop: what each of your Captain Crocs holds, by where it is (Crocs.shop_view)
JOB_UNREADABLE = "UnreadableLines"  # how many lines of this game couldn't be read, once there are UNREADABLE_LIMIT
JOB_FIGHTRESULT = "FightResult"  # an ActionBrawlComplete: who won the fight just shown (every fight has one)


def process_line_wrapper(line, ifs):
    return process_line(line, ifs)


# A log format change can make every line of one kind unreadable, thousands of times a game. Log the first few of
# each kind with their traceback, then only count them, so sbbtracker.log stays small and parsing stays fast.
MAX_LOGGED_ERRORS = 5
_error_counts = defaultdict(int)


def log_error_limited(kind, message):
    """logger.exception(message), but only for the first few errors of each kind. Call from an except block."""
    _error_counts[kind] += 1
    count = _error_counts[kind]
    if count <= MAX_LOGGED_ERRORS:
        logger.exception(message)
        if count == MAX_LOGGED_ERRORS:
            logger.error(f'Not logging any more errors like this one ({kind})')


# This many lines of one game that can't be read mean the game has changed its log, and the user is told. (There
# were none in the 59 games of the logs checked in Dec 2026.)
UNREADABLE_LIMIT = 5
# The game's build that the logs in tests/fixtures come from: named in that message when the game's is another.
TESTED_BUILD = "0.74.16|Atlantis"


def log_skipped_line(line):
    log_error_limited(line.split(' ', 1)[0], f'Skipped a log line: {line.strip()}')


def readuntil(string, substr, clean=True):
    """Find substr, chop off all before and including, and return everything afterwards"""
    find = string.find(substr)
    if find == -1:
        return string, ''

    cut = find + len(substr)
    car, cdr = string[:cut], string[cut:]
    if clean:
        car = car[:-1 * len(substr)]
    return car, cdr


def get_shortname(string):
    """ The logfile uses a truncated name system """
    shortname = string[:10]
    currentplayer = string[10:13] == '<U>'
    cdr = string[13:]
    # every card and player line comes through here: don't build the message unless it will be logged
    if logger.isEnabledFor(logging.INFO):
        logger.info(f'From line ||{string[:-1]}|| extracted shortname {shortname} currentplayer {currentplayer}')
    return shortname, currentplayer, cdr


def process_fullname(string):
    """ Process data of the format =='fullname'==0123456789012345 ' """
    # TODO what happens if a user has an apostrophe in their name
    displayname = ''
    _line = string[3:]
    annoyingstr = '\'=='
    while True:
        _displayname, _line = readuntil(_line, annoyingstr)
        displayname += _displayname
        linefind = _line.find(annoyingstr)
        if annoyingstr in _line and linefind < _line.find('Health:') and linefind < _line.find(
                'Gold:') and linefind < _line.find('NextLevelXP'):
            displayname += annoyingstr
        else:
            glg_id, _line = readuntil(_line, ' ')
            break

    if logger.isEnabledFor(logging.INFO):
        logger.info(f'From line ||{string.strip()}|| extracted displayname {displayname} glg_id {glg_id}')
    return displayname, glg_id, _line


_BRAWL_RESULT = re.compile(r'(.{10})<([Ux?])> --> (\S+) --> (.{10})<([Ux?])>')
_LEVEL = re.compile(r'\bLevel:(\d+)')
_CARD_REF = re.compile(r'([^\s<>,]+)<([^>]*)>')  # Name<uid>, as in CrocBait<391452c8>


def _level(text):
    match = _LEVEL.search(text)
    return int(match.group(1)) if match else None


def process_line(line, ifs):
    dt = {}

    event, _line = readuntil(line, ' ')
    event = event.strip('[]')
    dt['event'] = event
    if event == EVENT_CONNINFO:
        line_data = line.split(' ')
        session_id = line_data[1].split(':')[1]
        build_id = line_data[2].split(':')[1]
        return {**dt, **{'build_id': build_id, 'session_id': session_id}}
    elif event in [EVENT_ADDPLAYER, EVENT_ENTERRESULTSPHASE]:
        playerid, current_player, _line = get_shortname(_line)
        displayname, glg_id, _line = process_fullname(_line)
        heroid = None
        health = experience = place = level = gold = None
        mmr = 0
        final_place = None
        while True:
            data, _line = readuntil(_line, ' ')
            if not data:
                break
            if heroid is None and '<' in data and '>' in data:
                heroid = data.split('<')[0]
            if not ':' in data:
                continue

            k, _, v = data.partition(':')
            v = v.strip()
            if k == 'Health':
                health = v
            elif k == 'XP':
                experience = v
            elif k == 'Place':
                place = v
            elif k == 'Gold':
                gold = v
            elif k == 'Level':
                level = v
            elif k == 'Rank':  # This will only happen with ENTERRESULTSPHASE
                mmr = v
            elif k == 'Placement':  # ENTERRESULTSPHASE only; Place can be stale here in bot games
                final_place = v

        if event == EVENT_ENTERRESULTSPHASE and final_place is not None:
            place = final_place

        dt = {**dt,
              **{'displayname': displayname, 'playerid': playerid, 'experience': experience,
                 'health': health,
                 'place': place, 'level': level, 'heroid': heroid, 'current_player': current_player, 'glg_id': glg_id,
                 'gold': gold, 'placement_logged': final_place is not None}}
        if event == EVENT_ENTERRESULTSPHASE:
            dt = {**dt, **{'mmr': mmr}}

        return dt
    elif event == EVENT_ENTERBRAWLPHASE:
        player1id, player1_you, _line = get_shortname(_line)
        _, player1_glg_id, _line = process_fullname(_line)
        player1_stats, _line = readuntil(_line, '--> ')
        player2id, player2_you, _line = get_shortname(_line)
        player2_glg_id = process_fullname(_line)[1] if _line.startswith("=='") else ''
        # Each fighter's level at the start of the fight: the simulator needs it (a hero's level is its damage)
        levels = [_level(player1_stats), _level(_line)]
        dt = {**dt, **{'player1id': player1id, 'player2id': player2id, 'levels': levels,
                       'glg_ids': (player1_glg_id, player2_glg_id), 'you': (player1_you, player2_you)}}
        return dt
    elif event == EVENT_BRAWLCOMPLETE:
        # Winner<x> --> damage --> Loser<U>, or a draw: "          <?> --> Draw:0 -->           <?>"
        match = _BRAWL_RESULT.match(_line)
        if match:
            winner, winner_marker, damage, loser, loser_marker = match.groups()
            draw = damage.startswith('Draw')
            dt = {**dt, 'draw': draw, 'winner': None if draw else winner, 'loser': None if draw else loser,
                  'damage': 0 if draw else int(damage), 'won': winner_marker == 'U', 'lost': loser_marker == 'U'}
        return dt
    elif event == EVENT_ENTERSHOPPHASE:
        _, _, _line = get_shortname(_line)
        _, _, _line = process_fullname(_line)
        _, _line = readuntil(_line, '--> ')
        _, _, _line = get_shortname(_line)
        r = None  # (no Round: field must not be a NameError: the line is skipped below instead)
        while True:
            _line = _line.lstrip(' ')
            data, _line = readuntil(_line, ' ')
            if not data:
                break
            if not ':' in data:
                continue

            k, _, v = data.partition(':')
            v = v.strip()
            if k == 'Round':
                r = v
                break  # this is the only thing we care about

        return {**dt, 'round': r}

    elif event in [EVENT_CREATECARD, EVENT_UPDATECARD]:

        is_golden = False
        counter = -1
        cardattack = None
        cardhealth = None
        subtypes = None
        cost = '0'  # (every card line has a Cost: so far; one without must not be a NameError)

        content_data, _line = readuntil(_line, ' ')
        content_id, _, card_uid = content_data.partition('<')
        card_uid = card_uid.rstrip('>')

        playerid, currentplayer, _line = get_shortname(_line)

        _line = _line[1:]  # remove the leading :
        zoneinfo, _line = readuntil(_line, ' ', clean=False)
        zone, slotinfo = zoneinfo.split('[')
        slot = slotinfo[:-2]

        while True:
            _line = _line.lstrip(' ')
            data, _line = readuntil(_line, ' ')
            if not data:
                break
            if '/' in data and not ':' in data:
                try:
                    _cardattack, _cardhealth = map(str.strip, data.split('/'))
                    _cardattack = int(_cardattack)
                    _cardhealth = int(_cardhealth)
                    cardattack = _cardattack
                    cardhealth = _cardhealth
                except ValueError:
                    pass
            if not ':' in data:
                continue

            k, _, v = data.partition(':')
            v = v.strip()
            if k == 'Subtypes':
                subtypes = list(map(str.lower, v.split(',')))
            elif k == 'Cost':
                cost = v
            elif k == 'Flags':
                is_golden = 'G' in v
            elif k == 'Counter':
                counter = v

        if zone == 'Hero' and cardhealth is None:
            # The log leaves out stats of 0/0 (spells, treasures), so a hero card without them is a player with 0
            # health: knocked out, a ghost (`FallenAngel<..> Name<x>:Hero[0]  Cost:0`; each of the 4 in the logs
            # followed an ActionAddPlayer with Health:0).
            cardattack, cardhealth = 0, 0

        dt = {**dt, **{'is_golden': is_golden, 'counter': counter, 'content_id': content_id, 'playerid': playerid,
                       'zone': zone, 'slot': slot, 'cardattack': cardattack, 'cardhealth': cardhealth,
                       'subtypes': subtypes, 'cost': cost, 'card_uid': card_uid, 'current_player': currentplayer}}
        return dt

    elif event == EVENT_MOVECARD:
        # Name<uid> --> Zone[slot]
        match = re.search(r'<([^>]*)>\s*-->\s*(\w+)\[(\d+)\]', _line)
        if match:
            dt = {**dt, 'card_uid': match.group(1), 'zone': match.group(2), 'slot': match.group(3)}
        return dt

    elif event in (EVENT_REMOVECARD, EVENT_DEATH):
        match = re.search(r'<([^>]*)>', _line)
        if match:
            dt = {**dt, 'card_uid': match.group(1)}
        return dt

    elif event in (EVENT_CASTSPELL, EVENT_PLAYFX, EVENT_TRANSFORMCARD):
        # CastSpell: Spell<uid> --> Target<uid>. PlayFX: FX_NAME Source<uid> --> Target<uid>,Target<uid>,...
        # TransformCard: Card<uid>
        if event == EVENT_PLAYFX:
            fx, _line = readuntil(_line, ' ')
            dt['fx'] = fx.strip()
        source, _, targets = _line.partition('-->')
        dt['source'] = next(iter(_CARD_REF.findall(source)), None)
        dt['targets'] = tuple(_CARD_REF.findall(targets))
        return dt

    elif event == EVENT_PRESENTHERODISCOVER:
        line_data = line.replace(', ', '  ').split(' ')
        choices = []
        for datum in line_data:
            if re.match('^.+<.+>$', datum):
                choices.append(datum.split('<')[0])

        dt = {**dt, **{ 'choices': choices }}

    return dt


def lacks_its_data(info: dict) -> bool:
    """Whether a line was recognized but what the tracker needs from it wasn't found. Such a line raises nothing: the
    event is only passed on without its data."""
    event = info['event']
    if event == EVENT_BRAWLCOMPLETE:
        return 'draw' not in info
    if event in (EVENT_MOVECARD, EVENT_REMOVECARD, EVENT_DEATH):
        return not info.get('card_uid')
    return False


def parse(ifs, on_unreadable=None):
    """
    Parse the log file into workable dictionaries. A nice function to
    separate the business logic from the parsing logic

    Parameters
    ----------
    ifs : Input file stream
        The tail of the logfile being read in
    on_unreadable : callable, optional
        Called for each line of a known kind that couldn't be read

    Yields
    ------
    info : Dictionary
        A log line, dynamically transformed into a dict object for
        further processing

    """
    for line in ifs:
        if 'REQUEST MATCHMAKER FOR' in line:
            yield Matchmaking(game_mode="SBB99" if "100P" in line else "Normal",
                              queue=line.split('REQUEST MATCHMAKER FOR', 1)[1].strip())  # e.g. 8P_RANKED_Atlantis
        elif line.startswith('[RECV]'):
            _, line = readuntil(line, ' ')
            _, line = readuntil(line, ' ')
            try:
                info = process_line_wrapper(line, ifs)
                action = Action(info) if info else None
                unreadable = bool(info) and lacks_its_data(info)
            except Exception:
                # Skip a line we can't read rather than let the exception end the parser thread (and with it,
                # tracking) for the rest of the session.
                log_skipped_line(line)
                action, unreadable = None, True
            if unreadable and on_unreadable is not None:
                on_unreadable()
            if action is not None:
                yield action


# Typed events. One class per kind of line, keeping the attribute names the rest of the tracker has always read
# (painters, sim_input, the overlays). Slotted, so a misspelt attribute fails where it is set, and every field must be
# given, so a line read wrongly fails here rather than as an AttributeError in another thread later.
_event = dataclass(eq=False, slots=True, kw_only=True)


@_event
class Event:
    """A line from the log the tracker has no use for, and the base of the others."""
    action_type: str
    task: Optional[str] = None


@_event
class Matchmaking(Event):
    """REQUEST MATCHMAKER FOR <queue>: the next game's mode."""
    action_type: str = EVENT_MATCHMAKING
    task: str = TASK_MATCHMAKING
    game_mode: str  # "SBB99" or "Normal"
    queue: Optional[str] = None


@_event
class GameStart(Event):
    """ActionConnectionInfo. `session_id` becomes the game's id (GameIds) once LogState has seen it."""
    task: str = TASK_NEWGAME
    session_id: str
    build_id: str


@_event
class PlayerUpdate(Event):
    """ActionAddPlayer: one player's health, XP, place and hero."""
    task: str = TASK_ADDPLAYER
    playerid: str
    displayname: str
    glg_id: str  # the account id: 32 hex, or bot-N
    current_player: bool  # you
    heroid: Optional[str]
    health: int
    place: Optional[str]
    experience: Optional[str]
    level: Optional[str]
    gold: Optional[int] = None  # breaks ties on place in the portrait order


@_event
class GameResults(PlayerUpdate):
    """ActionEnterResultsPhase: your final block."""
    task: str = TASK_ENDGAME
    mmr: object = 0
    # whether the server said the final place (Placement:), rather than it being the standings'
    placement_logged: bool = False


@_event
class HeroDiscover(Event):
    task: str = TASK_HERODISCOVER
    choices: list


@_event
class FightStart(Event):
    """ActionEnterBrawlPhase: the two fighters. Their boards follow."""
    task: str = TASK_GATHERIDS
    player1: str
    player2: str
    fighter_levels: tuple = (None, None)
    glg_ids: tuple = ('', '')
    you: tuple = (False, False)  # which fighter is you (<U>)

    @property
    def levels(self) -> dict:
        """Each fighter's level at the start of the fight."""
        return {self.player1: self.fighter_levels[0], self.player2: self.fighter_levels[1]}


@_event
class Card(Event):
    """ActionCreateCard / ActionUpdateCard. Also a card on a fight board, and an assumed card in a hand."""
    task: str = TASK_GETROUNDGATHER
    playerid: str
    content_id: str
    zone: str
    slot: str
    cardattack: Optional[int]
    cardhealth: Optional[int]
    is_golden: bool
    cost: str
    subtypes: Optional[list]
    counter: object  # the quest counter (a str), -1 when there is none
    card_uid: Optional[str] = None
    current_player: bool = False  # the owner is you (<U>)
    level: Optional[int] = None  # a hero's level, on a fight board (set_hero_levels)
    assumed: bool = False  # in a hand only because a fight revealed it (RevealedHands)
    # A Captain Croc's: the cards it holds (Crocs), placed where it is. None when that isn't known.
    swallowed: Optional[list] = None
    # Your hero's: the spells you have cast this game (ShopSide). A Scion of the Storm's bonus counts them.
    spells_cast: Optional[int] = None
    # A card a Croc holds: the (attack, health) it has by itself, without what a board lends it, which is what it comes
    # out with. `cardattack` and `cardhealth` are what the shop showed when it was swallowed, or what came out.
    own_stats: Optional[tuple] = None
    # Your hero's on a fight board: the spells you have cast this round (ShopSide), in that order, each a Card with what
    # you paid as its `cost`. The board itself shows the last one at most. None when that isn't known.
    spells_this_round: Optional[list] = None
    bought: bool = True  # one of those spells: False if you didn't buy it (Genie's Wish or Loki cast it)
    this_brawl: tuple = ()  # a card a Croc holds: the asset_utils.BrawlBonus in those stats that are for this brawl
    # A hero's on a fight board: what its player's "everywhere" bonuses are known to give each new card of a tribe,
    # {tribe: [attack, health]} (EverywhereBonuses). None when nothing is known.
    everywhere: Optional[dict] = None


@_event
class CardEffect(Event):
    """ActionCastSpell (a spell cast in the shop), ActionPlayFX (an effect shown: `fx`, such as
    FX_GENERIC_LASTBREATH) and ActionTransformCard. `source` and `targets` are (log name, card uid) pairs."""
    task: str = TASK_CARDEFFECT
    fx: Optional[str] = None
    source: Optional[tuple] = None
    targets: tuple = ()


@_event
class CardMove(Event):
    """ActionMoveCard / ActionRemoveCard."""
    task: str = TASK_MOVECARD
    card_uid: str
    zone: Optional[str] = None
    slot: Optional[str] = None


@_event
class Death(Event):
    """ActionDeath: a character died in a fight. (No ActionRemoveCard follows it.)"""
    card_uid: str


@_event
class FightAction(Event):
    """An attack, damage or summon during a fight, or an ActionBrawlComplete that couldn't be read."""
    task: str = TASK_ENDROUNDGATHER


@_event
class FightResult(FightAction):
    """ActionBrawlComplete: who won the fight just shown. Player ids of the winner and loser (None for a draw)."""
    draw: bool
    winner: Optional[str]
    loser: Optional[str]
    damage: int
    won: bool  # from your side
    lost: bool


@_event
class RoundStart(Event):
    """ActionEnterShopPhase."""
    task: str = TASK_GETROUND
    round_num: int


def Action(info) -> Event:
    """The event for a line read by process_line."""
    event = info['event']
    if event in (EVENT_ADDPLAYER, EVENT_ENTERRESULTSPHASE):
        try:
            gold = int(info.get("gold"))
        except (TypeError, ValueError):
            gold = None
        player = dict(action_type=event, playerid=info.get("playerid", ""), displayname=info['displayname'].strip(),
                      glg_id=info.get("glg_id", ""), current_player=info["current_player"], heroid=info['heroid'],
                      health=int(info['health']), place=info['place'], experience=info['experience'],
                      level=info['level'], gold=gold)
        if event == EVENT_ENTERRESULTSPHASE:
            return GameResults(**player, mmr=info['mmr'], placement_logged=info.get('placement_logged', False))
        return PlayerUpdate(**player)
    if event == EVENT_PRESENTHERODISCOVER:
        return HeroDiscover(action_type=event, choices=info['choices'])
    if event == EVENT_ENTERBRAWLPHASE:
        return FightStart(action_type=event, player1=info['player1id'], player2=info['player2id'],
                          fighter_levels=tuple(info.get('levels') or (None, None)),
                          glg_ids=info.get('glg_ids', ('', '')), you=info.get('you', (False, False)))
    if event in (EVENT_CREATECARD, EVENT_UPDATECARD):
        return Card(action_type=event, task=TASK_GETROUNDGATHER if event == EVENT_CREATECARD else TASK_UPDATECARD,
                    playerid=info['playerid'], content_id=info['content_id'], zone=info['zone'], slot=info['slot'],
                    cardattack=info['cardattack'], cardhealth=info['cardhealth'], is_golden=info['is_golden'],
                    cost=info['cost'], subtypes=info['subtypes'], counter=info['counter'],
                    card_uid=info.get('card_uid'), current_player=info.get('current_player', False))
    if event in (EVENT_CASTSPELL, EVENT_PLAYFX, EVENT_TRANSFORMCARD) and 'targets' in info:
        return CardEffect(action_type=event, fx=info.get('fx'), source=info['source'], targets=info['targets'])
    if event in (EVENT_MOVECARD, EVENT_REMOVECARD) and info.get('card_uid'):
        return CardMove(action_type=event, task=TASK_MOVECARD if event == EVENT_MOVECARD else TASK_REMOVECARD,
                        card_uid=info['card_uid'], zone=info.get('zone'), slot=info.get('slot'))
    if event == EVENT_DEATH and info.get('card_uid'):
        return Death(action_type=event, card_uid=info['card_uid'])
    if event == EVENT_BRAWLCOMPLETE and 'draw' in info:
        return FightResult(action_type=event, draw=info['draw'], winner=info['winner'], loser=info['loser'],
                           damage=info['damage'], won=info['won'], lost=info['lost'])
    if event in (EVENT_BRAWLCOMPLETE, EVENT_SUMMONCHARACTER, EVENT_ATTACK, EVENT_DEALDAMAGE):
        return FightAction(action_type=event)
    if event == EVENT_ENTERSHOPPHASE:
        return RoundStart(action_type=event, round_num=int(info['round']))
    if event == EVENT_UPDATETURNTIMER:
        return Event(action_type=event, task=TASK_ENDCOMBAT)
    if event == EVENT_CONNINFO:
        return GameStart(action_type=event, session_id=info['session_id'], build_id=info['build_id'])
    if event == EVENT_MODIFYGOLD:
        return Event(action_type=event, task=TASK_ENDPLAYERUPDATES)
    return Event(action_type=event)


class Update:
    def __init__(self, job, state):
        self.job = job
        self.state = state


class SBBPygtail(Pygtail):
    def __init__(self, *args, **kwargs):
        self._written_offset = None  # (set first: the base class may rewrite the offset file while it initializes)
        self.unsaved_offset = None  # where the log was read up to, when that couldn't be written to the offset file
        # A new or shrunken log is run()'s to handle (log_was_replaced): pygtail's own handling only guesses at a
        # rotated file and writes a warning to sys.stderr, which is None in the installed (windowed) tracker. That
        # raised here on every pass after each game launch, until Reattach.
        kwargs["copytruncate"] = False
        super().__init__(*args, **kwargs)
        self._written_offset = self.offset

    def _determine_rotated_logfile(self):
        return None  # the game doesn't keep the old log under a name pygtail could follow to its end

    def update_offset_file(self):
        # pygtail rewrites the offset file every time it reaches the end of the log, even when nothing was read
        offset = self._filehandle().tell()
        if offset == self._written_offset and os.path.exists(self.offset_file):
            self.since_update = 0
            return
        try:
            super().update_offset_file()
        except OSError:
            # (e.g. another program has the file open for a moment.) Raising here abandoned the pass after its
            # events had gone out, and the same lines were then read again. run() carries the position instead.
            self.unsaved_offset = offset
            self.since_update = 0
            log_error_limited('saving the log position', "Couldn't save the position in the game's log")
            return
        self.unsaved_offset = None
        self._written_offset = offset

    def close(self):
        """Close the log now. Dropping the last reference isn't enough while an exception that passed through
        this object is still being handled: its traceback keeps the object, and the open file, alive, and on
        Windows the game can't replace a Player.log that is open here."""
        fh, self.fh = getattr(self, "fh", None), None
        if fh is not None and not fh.closed:
            fh.close()

    def __del__(self):
        # (pygtail's own reopens the log just to close it, and fails if the log is gone)
        try:
            self.close()
        except Exception:
            pass

    def _filehandle(self):
        """
        Return a filehandle to the file being tailed, with the position set
        to the current offset.
        """
        if not self.fh or self._is_closed():
            filename = self.rotated_logfile or self.filename
            if filename.endswith('.gz'):
                self.fh = gzip.open(filename, 'rb')
            else:
                # Binary: pygtail calls tell() for every line, and a text-mode tell() is slow (it was 70% of the
                # time to read a log). Lines are decoded in _get_next_line. Offsets are byte offsets either way.
                self.fh = open(filename, "rb")
            if self.read_from_end and not exists(self.offset_file):
                self.fh.seek(0, os.SEEK_END)
            else:
                self.fh.seek(self.offset)

        return self.fh

    def _get_next_line(self):
        fh = self._filehandle()
        line = fh.readline()
        if not line:
            raise StopIteration
        if self.full_lines and not line.endswith(b'\n'):
            # A line the game is still writing: read it whole next time. (Working the position out here, rather
            # than asking for it before every line, saves a tell() system call per log line.)
            fh.seek(fh.tell() - len(line))
            raise StopIteration
        self.since_update += 1
        if line.endswith(b'\r\n'):
            line = line[:-2] + b'\n'
        # a stray invalid byte must not stop the tailer (text mode raised UnicodeDecodeError)
        return line.decode('utf-8', errors='replace')


def add_missing_heroes(brawldt, last_hero_card, last_player_info):
    """
    The revived client re-creates every card at the start of a brawl except the local player's
    hero. Fill it in from that player's latest Hero-zone card (or their AddPlayer info) so the
    board view and the simulator (which needs the hero for the player's level) still get one.
    """
    for playerid, board in brawldt.items():
        if any(card.zone == 'Hero' for card in board):
            continue
        hero = last_hero_card.get(playerid)
        if hero is not None:
            hero = copy.copy(hero)
        else:
            info = last_player_info.get(playerid)
            if info is None or not info.heroid:
                continue
            hero = Card(action_type=EVENT_CREATECARD, playerid=playerid, content_id=info.heroid, zone='Hero', slot='0',
                        cardattack=0, cardhealth=info.health, is_golden=False, cost='0', subtypes=None, counter=-1,
                        current_player=info.current_player)
        hero.playerid = playerid
        hero.zone = 'Hero'
        hero.slot = '0'
        board.append(hero)


class HandTracker:
    """
    The cards in each player's hand. The fight boards the game logs never include a hand, but a
    character there can still join the fight (Time Flies is summoned from hand when one of your
    characters dies), so the simulator needs it. Only the local player's hand is ever logged.
    Cards are followed by their id, so slot shifts don't duplicate them. After each fight the game shows the whole hand
    again, and that is the hand: a card can leave it unseen (one that turned into another card, which has an id of its
    own), and stayed here for the rest of the game, as a fifth card in a hand of 4.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.cards = defaultdict(dict)  # playerid -> card uid -> latest Hand-zone card action
        self.elsewhere = {}  # card uid -> its latest card action outside the hand (a card can come back to it)
        self.age = {}  # card uid -> how many cards were seen before it (the order the cards were first seen in)

    def _discard(self, uid):
        for cards in self.cards.values():
            cards.pop(uid, None)

    def observe(self, action):
        if action.task == TASK_GETROUND:
            self.cards.clear()
            return
        uid = getattr(action, 'card_uid', None)
        if not uid or uid == '00000000':
            return
        self.age.setdefault(uid, len(self.age))
        if action.task in (TASK_GETROUNDGATHER, TASK_UPDATECARD):
            if action.zone == 'Hand':
                self._discard(uid)
                self.cards[action.playerid][uid] = action
                self.elsewhere.pop(uid, None)
            else:
                self._discard(uid)
                if action.playerid and action.zone in ('Char', 'Shop'):
                    self.elsewhere[uid] = action
        elif action.task == TASK_MOVECARD:
            if action.zone != 'Hand':
                self._discard(uid)
            else:
                for cards in self.cards.values():
                    if uid in cards:
                        cards[uid] = copy.copy(cards[uid])
                        cards[uid].slot = action.slot
                        return
                # A card moved into the hand from the board or the shop (a Time Flies taken back off the board): the
                # game doesn't show it again, it is the card as it was last shown (Player.log 2026-12-16, round 16)
                card = self.elsewhere.pop(uid, None)
                if card is not None:
                    card = copy.copy(card)
                    card.zone, card.slot = 'Hand', action.slot
                    self.cards[card.playerid][uid] = card
        elif action.task == TASK_REMOVECARD:
            self._discard(uid)
            self.elsewhere.pop(uid, None)

    def add_to(self, brawldt):
        """Add each fighter's hand to their board, unless the game already sent it."""
        for playerid, board in brawldt.items():
            if any(card.zone == 'Hand' for card in board):
                continue
            # (In the order the game takes them: the card that has been in the hand longest comes out first,
            # not the leftmost or a golden one: "Which hand card comes out first" in docs/combat-trigger-order.md.)
            for uid, card in sorted(self.cards.get(playerid, {}).items(), key=lambda item: self.age.get(item[0], 0)):
                card = copy.copy(card)
                card.task = TASK_GETROUNDGATHER
                board.append(card)


class HandCard(NamedTuple):
    """A card in a hand known from a fight that brought it out: as it was created, which is with its own stats, before
    what its side's auras, supports and treasures add on arrival (those come as updates after it)."""
    content_id: str
    golden: bool
    attack: Optional[int]
    health: Optional[int]
    cost: str = '0'
    subtypes: Optional[tuple] = None  # (None: the card's usual ones, as on a card line)
    counter: object = -1

    @property
    def kind(self):
        return self.content_id, self.golden


BOARD_SLOTS = 7
CROC = 'CaptainCroc'  # (the log's names)
MORDRED_SUMMON = 'FX_UNIQUE_MORDRED_SUMMON'


@dataclass(eq=False)
class _Arrival:
    """A character created on a board during a fight."""
    card: Card
    moment: int  # counts the fight's attacks and deaths: arrivals with none between them share a moment
    accounted_for: bool  # an announced ability (FightArrivals.ANNOUNCED) made it
    replaced: bool  # made in place of a character just removed (Medusa's Statue): not a summon
    fx: Optional[str] = None  # the effect shown on it as it arrived

    @property
    def summoned(self):
        return not self.replaced and 'TRANSFORM' not in (self.fx or '')


class FightArrivals:
    """
    Which of a fight's new characters came out of a hand. The log doesn't say where a card came from, so it is worked
    out from what caused the arrival, never from which card it is: a Time Flies can also be a copy, a random summon
    or a transform.

    - Mordred ("summon the leftmost character from your hand") has an effect of his own, FX_UNIQUE_MORDRED_SUMMON,
      on whatever card he brought out.
    - A card that summons itself from the hand (SUMMONS_ITSELF: Time Flies is the only one) shows the plain
      FX_GENERIC_SUMMON, or no effect at all, and nothing announces it. So one came out of the hand when nothing else
      accounts for it. What else can make one:
        - an effect of its own kind on the new card: a Captain Croc's swallowed character, Mirror Mirror, Phoenix
          Feather, The Great Pumpkin (FX_UNIQUE_..._SUMMON), a Trojan Donkey's summon (FX_GENERIC_SUMMON_JUMPING), a
          Polywoggle's transform (FX_GENERIC_TRANSFORMATION);
        - an ability announced just before (ANNOUNCED), whose summons show the plain effect too: Southern Siren's Slay
          copies the slain character, Wombats in Disguise's Last Breath summons a random one;
        - the Reduplicator, which shows nothing: the next of the same card right after its side's first summon.
    """
    SUMMONS_ITSELF = {'TimeFlies'}
    # The cards whose announced ability can summon any character, not a fixed one: {name: the effect that
    # announces it}
    ANNOUNCED = {'SouthernSiren': 'FX_GENERIC_SLAY', 'WombatsinDisguise': 'FX_GENERIC_LASTBREATH'}

    def __init__(self, boards):
        self.cards = {card.card_uid: card for board in boards.values() for card in board if card.card_uid}
        self.copies = {}  # playerid -> how many copies its Reduplicator makes of its first summon
        for playerid, board in boards.items():
            treasures = [card.content_id for card in board if card.zone == 'Treasure']
            if 'Reduplicator' in treasures:
                self.copies[playerid] = 1 + ('Mimic' in treasures)
        self.on_board = {playerid: {card.card_uid for card in board if card.zone == 'Char'}
                         for playerid, board in boards.items()}  # playerid -> the uids of its characters now
        self.lost_one = set()  # the players a character of theirs died since the last attack
        self.had_room = set()  # the players whose death left a free slot (saw_room)
        self.arrivals = []
        self.moment = 0
        self.announced = []  # [playerid, the card's name or None for any, how many are still to come]
        self.removed = False  # the last line removed a card

    def observe(self, action):
        removed, self.removed = self.removed, action.task == TASK_REMOVECARD
        if action.action_type == EVENT_ATTACK:
            self.saw_room()
        if action.action_type in (EVENT_DEATH, EVENT_REMOVECARD):
            for playerid, uids in self.on_board.items():
                if getattr(action, 'card_uid', None) in uids:
                    uids.discard(action.card_uid)
                    if action.action_type == EVENT_DEATH:
                        self.lost_one.add(playerid)
        if action.action_type in (EVENT_ATTACK, EVENT_DEATH):
            self.moment += 1
            self.announced = []
        elif isinstance(action, Card) and action.task == TASK_GETROUNDGATHER:
            self.cards[action.card_uid] = action
            if action.zone == 'Char':
                self.on_board.setdefault(action.playerid, set()).add(action.card_uid)
                self.arrivals.append(_Arrival(action, self.moment, self._was_announced(action), removed))
        elif isinstance(action, CardEffect) and action.fx and action.source:
            self._effect(action)

    def saw_room(self):
        """What an attack's deaths set off is over (the next attack, or the fight's end). A player who lost a character
        and still has a free slot has no card left in the hand that summons itself: it would have come out
        (TO-042)."""
        self.had_room.update(playerid for playerid in self.lost_one if len(self.on_board[playerid]) < BOARD_SLOTS)
        self.lost_one.clear()

    def is_gone(self, playerid, card) -> bool:
        """Whether the fight proved that a card (HandCard) that didn't come out isn't in the player's hand."""
        return card.content_id in self.SUMMONS_ITSELF and playerid in self.had_room

    def _was_announced(self, card) -> bool:
        for expected in self.announced:
            playerid, name, count = expected
            if count and playerid == card.playerid and name in (None, card.content_id):
                expected[2] -= 1
                return True
        return False

    def _effect(self, effect):
        name, uid = effect.source
        if effect.fx == self.ANNOUNCED.get(name) and uid in self.cards:
            source = self.cards[uid]
            if effect.fx == FX_LAST_BREATH:
                self.announced.append([source.playerid, None, 1])
            elif effect.targets:  # (a golden Siren's two copies follow one effect; triggered twice, it shows twice)
                self.announced.append([source.playerid, effect.targets[0][0], 2 if source.is_golden else 1])
        elif 'SUMMON' in effect.fx or 'TRANSFORM' in effect.fx:
            uids = {uid, *(target for _, target in effect.targets)}
            for arrival in reversed(self.arrivals):
                if arrival.card.card_uid in uids:
                    arrival.fx = arrival.fx or effect.fx
                    break

    def _reduplicated(self) -> set:
        """The arrivals that are a Reduplicator's copies of their side's first summon."""
        found = set()
        for playerid, copies in self.copies.items():
            summons = [arrival for arrival in self.arrivals if arrival.card.playerid == playerid and arrival.summoned]
            alike = [arrival for arrival in summons[1:] if arrival.moment == summons[0].moment
                     and arrival.card.content_id == summons[0].card.content_id
                     and arrival.card.is_golden == summons[0].card.is_golden]
            found.update(alike[:copies])
        return found

    def from_hands(self) -> dict:
        """{playerid: [HandCard]}: what came out of each player's hand, in that order. Not a Captain Croc: what it
        holds isn't known, and the simulator can't take one without (a hand not known is better than no odds)."""
        copies = self._reduplicated()
        hands = defaultdict(list)
        for arrival in self.arrivals:
            card = arrival.card
            itself = (card.content_id in self.SUMMONS_ITSELF and arrival.fx in (None, 'FX_GENERIC_SUMMON')
                      and not arrival.accounted_for and not arrival.replaced and arrival not in copies)
            if (arrival.fx == MORDRED_SUMMON or itself) and card.content_id != CROC:
                hands[card.playerid].append(HandCard(card.content_id, bool(card.is_golden), card.cardattack,
                                                     card.cardhealth, card.cost,
                                                     tuple(card.subtypes) if card.subtypes else None, card.counter))
        return dict(hands)


def without_merged(hand, seen):
    """`hand` less the cards that `seen` replaces: a card of the same kind ((id, golden)), and for a golden seen the
    three regular copies it was made of (fight 28 of the 2026-12-10 log: the golden Time Flies came out, and when it
    died no second one followed: the regular one an earlier fight had shown had been merged into it)."""
    rest = list(hand)
    for card in seen:
        content_id, golden = card.kind
        for gone in [(content_id, golden)] + [(content_id, False)] * (3 if golden else 0):
            like = next((k for k in rest if k.kind == gone), None)
            if like is not None:
                rest.remove(like)
    return rest


class RevealedHands:
    """
    What a fight showed of an opponent's hand. The log never shows an opponent's hand, but a card that comes out of it
    during a fight is logged when it is summoned (FightArrivals tells which those are), with the stats it had in the
    hand (it may have been buffed in the shop). The card stays in the hand after the fight, as every character is back
    after a fight (seen for Time Flies; for Mordred's card it is a hypothesis), so it is assumed there in later fights,
    until one more of it appears on that player's board (played, or merged into a golden one) or a fight that would
    have brought it out didn't (sold: FightArrivals.is_gone). These are only what was seen: a card that never came out
    stays unknown.

    That is a guess, and it is only for the odds before and during a fight. Once the fight is over it has shown what
    came out of the hand, so the odds after it, like Fight Replay, use exactly that and nothing assumed.

    Cards are kept (HandCard) in the order the fight summoned them: the game takes the leftmost first, so what a later
    fight (or the re-run of this one) assumes puts it first.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.known = defaultdict(list)  # playerid -> [HandCard], leftmost first
        self.on_board = {}  # playerid -> Counter of the kinds of characters on its board in the last fight seen
        self.arrivals = None  # FightArrivals, while a fight is on
        self.assumed = {}  # playerid -> [HandCard] added to this fight's board
        self.board = None

    @staticmethod
    def _real_hand(board):
        return any(card.zone == 'Hand' and not getattr(card, 'assumed', False) for card in board)

    def start_fight(self, brawldt):
        """Add what is known of each opponent's hand to the fight's boards (marked `assumed`)."""
        self.arrivals = FightArrivals(brawldt)
        self.assumed = {}
        self.board = brawldt
        for playerid, board in brawldt.items():
            if self._real_hand(board):
                continue  # the local player's hand is known exactly
            kinds = Counter((card.content_id, bool(card.is_golden)) for card in board if card.zone == 'Char')
            # one that wasn't on the board last time was probably played from the hand
            new = kinds - self.on_board.get(playerid, Counter())
            played = [HandCard(*kind, None, None) for kind in new.elements()]
            self.on_board[playerid] = kinds
            known = without_merged(self.known[playerid], played)
            self.known[playerid] = known
            self.assumed[playerid] = list(known)
            board.extend(assumed_cards(playerid, known))

    def observe(self, action):
        """During a fight: follow what arrives. Returns end_fight's result when the fight ends, else None."""
        if self.arrivals is None:
            return None
        if action.action_type == EVENT_BRAWLCOMPLETE or action.task in (TASK_GATHERIDS, TASK_GETROUND, TASK_NEWGAME):
            return self.end_fight(complete=action.action_type == EVENT_BRAWLCOMPLETE)
        self.arrivals.observe(action)
        return None

    def end_fight(self, complete=True):
        """
        When the fight's hands weren't as assumed: (the boards with what came out of the hands, {'hand': {playerid:
        Counter of the kinds that came out and weren't assumed}, 'hand_unused': the same of those assumed that didn't
        come out}, each only when there is one). None otherwise. A fight the log doesn't show to its end (not
        `complete`) says nothing about what didn't come out.
        """
        arrivals, board, self.arrivals, self.board = self.arrivals, self.board, None, None
        if complete:
            arrivals.saw_room()
        fight = arrivals.from_hands()
        revealed, unused, hindsight = {}, {}, {}
        for playerid, cards in board.items():
            cards = [card for card in cards if not getattr(card, 'assumed', False)]
            if playerid in self.assumed:  # (not the local player)
                seen, assumed = fight.get(playerid, []), self.assumed[playerid]
                more = Counter(seen) - Counter(assumed)  # (a card with other stats than assumed counts as more)
                if more:
                    revealed[playerid] = Counter(card.kind for card in more.elements())
                # what was seen comes first, in the order it was summoned, replacing what was assumed of the same kind
                rest = without_merged(assumed, seen)
                self.known[playerid] = seen + [card for card in rest if not arrivals.is_gone(playerid, card)]
                if complete and rest:
                    unused[playerid] = Counter(card.kind for card in rest)
                cards += assumed_cards(playerid, seen if complete else seen + rest)
            hindsight[playerid] = cards
        showed = {kind: counts for kind, counts in (('hand', revealed), ('hand_unused', unused)) if counts}
        return (hindsight, showed) if showed else None


def assumed_cards(playerid, hand):
    """Stand-ins for hand cards known only from what a fight revealed ([HandCard])."""
    return [Card(action_type=EVENT_CREATECARD, playerid=playerid, content_id=card.content_id, zone='Hand',
                 slot=str(slot), cardattack=card.attack, cardhealth=card.health, is_golden=card.golden,
                 cost=card.cost, subtypes=list(card.subtypes) if card.subtypes else None, counter=card.counter,
                 assumed=True)
            for slot, card in enumerate(hand)]


class FightTape:
    """The fight being played, as the log tells it: its boards and its lines, to replay it in the simulator once it is
    over. That shows what the log never says outright (EverywhereBonuses, Crocs.gained)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.lines = None  # the fight's [RECV] lines, from its ActionEnterBrawlPhase, while one is on
        self.board_end = None  # the index in `lines` of the line that ended the fight's boards
        self.boards = None
        self.me = None

    def line(self, line: str):
        """A line of the log, as it is read, before its action is handled."""
        if '[ActionEnterBrawlPhase]' in line:
            self.lines, self.board_end, self.boards = [], None, None
        if self.lines is not None and line.startswith('[RECV]'):
            self.lines.append(line.rstrip('\n'))

    def start_fight(self, brawldt, me):
        self.boards, self.me = brawldt, me
        self.board_end = len(self.lines) - 1 if self.lines else None

    def end_fight(self, result: 'FightResult'):
        """The fight that just ended (fight_replay.LoggedFight), or None if it wasn't seen whole."""
        lines, board_end, boards, self.lines, self.board_end, self.boards = (self.lines, self.board_end, self.boards,
                                                                              None, None, None)
        if not lines or board_end is None or boards is None or self.me not in boards:
            return None
        from sbbtracker import fight_replay  # (it reads logs with this module)
        return fight_replay.fight_from_lines(boards, lines, board_end, self.me, result)


class EverywhereBonuses:
    """
    Each player's "everywhere" bonuses: "Give all your Monsters everywhere +1 Attack permanently" (The Chupacabra's
    Slay), "... all your Puff Puffs everywhere +1/+1" (Puff Puff's Last Breath). The game keeps them on the player, and
    every card of the tribe the player gets later comes with them, a Mirror Mirror copy or a token included, long after
    the card that gave them has gone. The log never says how big they are, and a board can't tell them from what else
    its characters gained, so the simulator takes them as an input (none when not known) and they are learned from
    fights: a new card that came out bigger than the simulator made it, by the shape of a tribe's bonus, shows it
    (fight_replay.everywhere_shown; a Mirror Mirror copy of a Monster came out 1/1 and then +6 Attack, Player.log
    2026-12-10 rounds 16 and 17). What a fight's own effects add (a Chupacabra slay in it) is counted too, when its
    replay comes out clean. A bonus only grows, so what is known is kept for the rest of the game and given to every
    later fight's boards (on the hero card: Card.everywhere), as RevealedHands does for a hand.

    This is the same for your own side: every effect that grows your bonuses plays in a fight of yours, which the log
    shows, so a replay of each counts it (and a new card of yours shows it, like an opponent's).

    Learning takes a replay of the fight in the simulator, which is made only when one of the fight's characters is of
    a tribe with a bonus (LogState.replay_of).
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.known = {}  # playerid -> {tribe: [attack, health]}

    def learned(self, playerid, bonus: dict):
        """A player's bonuses are at least `bonus` ({tribe: [attack, health]})."""
        known = self.known.setdefault(playerid, {})
        for tribe, (attack, health) in bonus.items():
            old = known.get(tribe, (0, 0))
            known[tribe] = [max(old[0], attack), max(old[1], health)]

    def start_fight(self, brawldt):
        """Give each fight board's hero what its player's bonuses are known to be."""
        for playerid, board in brawldt.items():
            if self.known.get(playerid):
                for card in board:
                    if card.zone == 'Hero':
                        card.everywhere = {tribe: list(bonus) for tribe, bonus in self.known[playerid].items()}

    def end_fight(self, boards, replay):
        """When a fight ends: learn what its replay (fight_replay.Replay) showed. Returns (boards, {playerid: {tribe:
        [attack, health]}}) when it showed more than `boards`, the fight's, had, for the odds to be worked out again;
        else None."""
        ids = {playerid.strip(): playerid for playerid in boards}
        for playerid, bonus in {**replay.everywhere, **replay.everywhere_after}.items():
            self.learned(ids.get(playerid, playerid), bonus)
        if not replay.everywhere_shown:
            return None
        hindsight = {}
        for playerid, cards in boards.items():
            cards = [copy.copy(card) for card in cards]
            bonus = replay.everywhere.get(playerid.strip())
            for card in cards:
                if card.zone == 'Hero' and bonus:
                    card.everywhere = {tribe: list(stats) for tribe, stats in bonus.items()}
            hindsight[playerid] = cards
        return hindsight, {ids.get(p, p): bonus for p, bonus in replay.everywhere_shown.items()}


CROC_BAIT = 'CrocBait'
EVIL_TWIN = 'EvilTwin'
FX_LAST_BREATH = 'FX_GENERIC_LASTBREATH'
FX_CROC_SUMMON = 'FX_UNIQUE_CAPTAINCROC_SUMMON'
FX_TRIPLE = 'FX_TRIPLECARDS_START'
_UNKNOWN = object()


def _held_view(card) -> dict:
    """A card a Croc holds, for Crocs.shop_view."""
    return {'id': card.content_id, 'golden': str(card.is_golden).lower() == 'true',
            'attack': int(card.cardattack or 0), 'health': int(card.cardhealth or 0),
            'own_stats': card.own_stats == (int(card.cardattack or 0), int(card.cardhealth or 0)),
            'held': [_held_view(inside) for inside in card.swallowed or ()] if card.content_id == CROC else []}


BLACK_PRISM = 'BlackPrism'
WAND_OF_WEIRDING = 'WandofWeirding'
FORKING_ROD = 'ForkingRod'
MIMIC = 'Mimic'


class ShopSide:
    """
    Your side as the shop shows it: your cards where they are now, how many spells you have cast this game, and what
    your characters were given for this brawl only. Fed the log's actions outside fights.

    - **Spells you don't buy.** What Genie's Wish and Loki cast has no ActionCastSpell: the spell is just created in the
      Spell zone. It is a spell cast like any other (a Wizard's Familiar got +1/+1 each time Loki cast one and +2/+2 for
      each Genie's Wish, and a Scion of the Storm grew by two spells for a Genie's Wish: 2026-12-23), but nothing that
      wants a bought spell sees it (Black Prism, Wand of Weirding, Forking Rod).
    - **The next brawl.** Every spell you cast this round that acts in the brawl does, though the Spell zone, and so the
      fight board, shows only the last, or none after one that lets you cast another (`spells_this_round`).
    - **What a cast reaches.** The log has one ActionCastSpell per spell you buy. Black Prism ("When you buy and cast a spell
      directly on one of your characters, cast it on all of them") casts it on every character you have, on the board
      and in the hand, and each of those casts is a spell cast: with 11 characters a Scion of the Storm grew by 11
      spells, with 9 by 9, on all 26 such casts logged with a Scion there (2026-12-16 and 2026-12-23). The repeats of
      Wand of Weirding and Forking Rod are not counted by the game (2026-12-10: four Scions out of Crocs counted 56,
      59, 75 and 94, each exactly the log's lines).
    - **This brawl.** A spell's "this brawl" bonus (Blaze of Glory) is in the stats the shop shows like any other, and
      ends with the brawl. Not followed: one that a spell you didn't buy gave a single character, Dark Contract's bonus on an Evil character you buy, and what Dubly and Triply
      make of a bonus (no log has had a Croc swallow one).
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.cards = {}  # uid -> the latest line of each card of yours, with the place it has moved to since
        self.spells_cast = 0
        self.this_brawl = defaultdict(tuple)  # uid of a character -> the BrawlBonus it was given this round
        self.spells_this_round = []  # see Card.spells_this_round

    def new_round(self):
        """A shop phase starts: the log shows your whole side again right after (all but the hero). What it doesn't
        show again is gone, though nothing may have said so (a Heartwood Guardian of 2026-12-23 stayed for 17 casts)."""
        self.cards = {uid: card for uid, card in self.cards.items() if card.zone == 'Hero'}
        self.this_brawl.clear()
        self.spells_this_round = []

    def observe(self, action):
        if isinstance(action, Card):
            if action.current_player and action.card_uid:
                if action.zone == 'Spell' and action.task == TASK_GETROUNDGATHER:
                    self._cast_unbought(action)
                self.cards[action.card_uid] = action
        elif isinstance(action, CardMove):
            if action.task == TASK_REMOVECARD:
                self.cards.pop(action.card_uid, None)
            elif action.card_uid in self.cards:
                card = copy.copy(self.cards[action.card_uid])
                card.zone, card.slot = action.zone, action.slot
                self.cards[action.card_uid] = card
        elif isinstance(action, CardEffect) and action.action_type == EVENT_CASTSPELL:
            self._cast(action)

    def board(self) -> list:
        """Your cards now, as on a fight board: characters, hand, treasures and hero."""
        return [card for card in self.cards.values() if card.zone in ('Char', 'Hand', 'Treasure', 'Hero')]

    def as_it_is(self) -> 'ShopSide':
        """Your side as it is now, to look back at once it has changed."""
        now = copy.copy(self)
        now.cards = dict(self.cards)
        now.spells_this_round = list(self.spells_this_round)
        return now

    def characters(self) -> list:
        """The uids of your characters, on the board and in the hand."""
        return self._in('Char', 'Hand')

    def _in(self, *zones) -> list:
        return [uid for uid, card in self.cards.items() if card.zone in zones]

    def _cast(self, spell):
        target = spell.targets[0][1] if spell.targets else None
        characters = self.characters()
        treasures = [self.cards[uid].content_id for uid in self._in('Treasure')]
        on = [target] if target in characters else []
        if on and BLACK_PRISM in treasures:
            on = characters
        self.spells_cast += max(len(on), 1)

        name, spell_uid = spell.source if spell.source else (None, None)
        self._cast_this_round(self.cards.get(spell_uid), bought=True)
        bonus = asset_utils.this_brawl_spells().get(name)
        if bonus is None:
            return
        for uid in self._in('Char') if bonus.to_all else on:
            # (Black Prism's casts on the others aren't repeated: Hatball Fork's ruling)
            repeats = self._repeats(self.cards.get(spell_uid), treasures) if uid == target or bonus.to_all else 0
            self.this_brawl[uid] += (bonus,) * (1 + repeats)

    def _cast_unbought(self, spell: Card):
        self.spells_cast += 1
        self._cast_this_round(spell, bought=False)
        bonus = asset_utils.this_brawl_spells().get(spell.content_id)
        if bonus is not None and bonus.to_all:
            for uid in self._in('Char'):
                self.this_brawl[uid] += (bonus,)

    def _cast_this_round(self, spell: Optional[Card], bought: bool):
        if spell is not None:
            spell = copy.copy(spell)
            spell.zone, spell.bought = 'Spell', bought
            self.spells_this_round.append(spell)

    @staticmethod
    def _repeats(spell, treasures) -> int:
        """How many extra times a spell you cast is cast: Wand of Weirding, and Forking Rod when it costs 2 or less."""
        repeating = (WAND_OF_WEIRDING in treasures) + (FORKING_ROD in treasures and spell is not None
                                                       and int(spell.cost or 0) <= 2)
        return repeating * (1 + (MIMIC in treasures))


@dataclass(eq=False)
class _FightCroc:
    """A Captain Croc on a fight's board."""
    playerid: str
    card: Card
    mine: Optional[str]  # its uid in your shop, for one of yours
    known: bool  # whether the board was given what it holds
    came_out: list  # what each of its Last Breaths summoned (a list of Cards per Last Breath)


class Crocs:
    """
    What each Captain Croc holds. Croc Bait swallows a character on its caster's board and puts a 10/10 Croc in its
    place; the Croc's Last Breath summons that character (a golden Croc: all it holds). A fight board shows only the
    Croc, so the simulator is told what is inside (`Card.swallowed`), when it is known:

    - Your own Crocs are followed through the shop by card uid. While Croc Bait is being cast, each of your cards
      removed is swallowed by the Croc made on the very next line, in its place (one cast can swallow several: the
      cast's target is only one of them, and not always the first). It keeps the stats it had by itself (the
      played Croc gave back a golden 208/52 Witch swallowed at 208/52); what your board lent it then (auras,
      Supports, its own aura) stays behind, and what the fight's board lends is added when it comes out (TO-035). So
      its own stats are worked out here, off the board it was swallowed from (`_swallowing`): by the fight that board
      has changed (three Crocs combined give a treasure). What it was given for this brawl ends with the brawl,
      inside a Croc too. Three Crocs combined (FX_TRIPLECARDS_START names them) or one upgraded (Knighthood, Hand of
      Midas: an ActionTransformCard and a new card) hold all that theirs held, in that order. A spell cast twice (Wand
      of Weirding, Forking Rod) logs only the first cast: Croc Bait's second one shows as the new Croc removed and
      another made in its place, which holds that Croc (and so what it holds).
      A copy of a Croc (Evil Twin's "plain copy") holds nothing. A fight board's cards are copies with new uids, so
      your Croc there is matched by its place: its slot, or its place in your hand (a card can summon from there).
    - When a Croc dies its summons are logged: FX_GENERIC_LASTBREATH on the Croc, then each character with its own
      stats (as for any summon: the board's auras come as updates after it) and FX_UNIQUE_CAPTAINCROC_SUMMON. That
      shows what an opponent's Croc held, and one of yours the tracker didn't see made (it was started mid-game).
      Once every Croc of a fight whose contents weren't known has come out, end_fight gives the boards with them
      filled in, so the odds can be worked out again (hindsight), as RevealedHands does for a hand.

    Only your casts and merges are logged: an opponent's Croc is known only from a fight where it came out. A golden
    Croc that had no room for all it holds shows only what came out.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.shop = ShopSide()
        self.won = False  # whether you won the last fight
        self.held = {}  # uid of one of your Crocs -> the Cards it holds, in the order swallowed
        self.place = {}  # uid of one of your Crocs -> (zone, slot) on the board or in the hand, or None
        self.pending = None  # what the next Croc of yours is made with (a cast, a triple, an upgrade)
        self.casting = None  # the last spell you cast, until the next one or a triple: what its repeats do
        self.cast_from = self.shop.as_it_is()  # your side as that spell was cast (the shop shows no new stats until
        # the cast is done)
        self.swallowing = None  # what the Croc made by the very next line holds: a card Croc Bait just removed
        self.fight = None  # fight uid -> _FightCroc, while a fight is on
        self.fought = {}  # slot (1-7) -> uid of the Croc of yours that stood there in the last fight
        self.created = {}  # fight uid -> the card's CreateCard line, during the fight
        self.last_breath = None  # the uid of the character whose Last Breath played last, during the fight

    # -- the shop ------------------------------------------------------------------------------------------------

    def observe(self, action):
        """Follow one action. Returns end_fight()'s result when a fight ends, else None."""
        if self.fight is not None:
            shown = self._observe_fight(action)
            if isinstance(action, RoundStart):  # (a fight cut off: its result never came)
                self._after_the_brawl()
            return shown
        self._observe_shop(action)
        self.shop.observe(action)  # (last: what a cast or a removal does is judged by your side before it)
        return None

    def _observe_shop(self, action):
        swallowing, self.swallowing = self.swallowing, None  # (only the line right after the removal makes its Croc)
        if isinstance(action, RoundStart):
            self._after_the_brawl()
        elif isinstance(action, Card):
            if not action.current_player or action.zone not in ('Char', 'Hand'):
                return
            uid = action.card_uid
            if action.task == TASK_GETROUNDGATHER and action.content_id == CROC and swallowing is not None:
                if swallowing is not _UNKNOWN:
                    self.held[uid] = swallowing
            elif action.task == TASK_GETROUNDGATHER and self.pending is not None:
                pending, self.pending = self.pending, None  # (whatever the next card is: a Shard of the Ice
                if action.content_id == CROC and pending is not _UNKNOWN:  # Queen turns a Croc into another card)
                    self.held[uid] = pending
            elif action.task == TASK_GETROUNDGATHER and action.content_id == CROC and self.casting == EVIL_TWIN:
                self.held[uid] = []  # (a plain copy: nothing in it)
            if action.content_id == CROC:
                self.place[uid] = self._place(action)
        elif isinstance(action, CardMove):
            if action.card_uid in self.place:
                self.place[action.card_uid] = self._place(action)
            if (action.task == TASK_REMOVECARD and self.casting == CROC_BAIT
                    and action.card_uid in self.shop.characters()):
                # Croc Bait swallowing one of your cards: the Croc made next, in its place, holds it. A cast can
                # swallow several, each removed and then its Croc made (Black Prism casts it on all your characters:
                # 2026-12-16, eleven, the target last), and a cast repeated swallows the Croc the first one made (Wand
                # of Weirding)
                self.swallowing = self._swallowing(action.card_uid)
        elif isinstance(action, CardEffect):
            self._effect(action)

    def _after_the_brawl(self):
        """What your Crocs' characters had for the brawl alone is over (some of it is kept if you won)."""
        def after(card):
            card = copy.copy(card)
            lost = [bonus for bonus in card.this_brawl if not (bonus.kept_if_won and self.won)]
            card.own_stats = (card.own_stats[0] - sum(bonus.attack for bonus in lost),
                              card.own_stats[1] - sum(bonus.health for bonus in lost))
            card.this_brawl = ()
            card.swallowed = card.swallowed and [after(inside) for inside in card.swallowed]
            return card

        self.held = {uid: [after(card) for card in cards] for uid, cards in self.held.items()}
        self.shop.new_round()

    def _effect(self, effect):
        if effect.action_type == EVENT_CASTSPELL:
            self.cast_from = self.shop.as_it_is()
            self.casting = effect.source[0] if effect.source else None
        if effect.action_type == EVENT_TRANSFORMCARD and effect.source and effect.source[0] == CROC:
            self.pending = self.held.get(effect.source[1], _UNKNOWN)
        elif effect.fx == FX_TRIPLE:
            self.casting = None
            if any(name == CROC for name, _ in effect.targets):
                held = [self.held.get(uid) for _, uid in effect.targets]
                self.pending = _UNKNOWN if None in held else [card for cards in held for card in cards]

    @staticmethod
    def _place(card):
        return (card.zone, card.slot) if card.zone in ('Char', 'Hand') else None

    def _swallowing(self, uid):
        """What a Croc made by swallowing your character `uid` holds: [that card] with its own stats, or _UNKNOWN. A
        Croc swallowed keeps what it holds."""
        # The side that lent it what it shows: the one the spell was cast on, or, for a Croc the same cast has just
        # made, the one now.
        side = self.cast_from if uid in self.cast_from.cards else self.shop
        target = copy.copy(self.shop.cards[uid])
        if target.content_id == CROC:
            held = self.held.get(uid)
            if held is None:
                return _UNKNOWN
            target.swallowed = self._placed(held, target)
        try:
            own = sim_input.own_stats(side.board(), uid, side.spells_cast)
        except Exception:
            # (a card the simulator can't build a board with: a rough answer beats none)
            log_error_limited('own stats of a swallowed card', 'Took the stats a swallowed card showed as its own')
            target.own_stats = (int(target.cardattack or 0), int(target.cardhealth or 0))
        else:
            target.own_stats, target.subtypes = (own['attack'], own['health']), own['tribes']
        target.this_brawl = self.shop.this_brawl[uid]
        return [target]

    def shop_view(self) -> dict:
        """
        What your Crocs on the board and in the hand hold, by where they are: {('Char' or 'Hand', slot): [held, in the
        order they come out] or None when it isn't known}, each held card {'id': its log name, 'golden', 'attack',
        'health', 'own_stats', 'held': what a Croc inside holds}. For the overlay's hover over your Croc.
        """
        view = {}
        for uid, place in self.place.items():
            card = self.shop.cards.get(uid)
            if place is None or card is None or card.content_id != CROC:  # (Shard of the Ice Queen: not a Croc now)
                continue
            held = self.held.get(uid)
            view[(place[0], int(place[1]))] = None if held is None else [_held_view(inside) for inside in held]
        return view

    # -- a fight -------------------------------------------------------------------------------------------------

    @staticmethod
    def _own(cards) -> list:
        """Copies of cards that came out of a Croc, marked: their stats are their own."""
        own = []
        for card in cards:
            card = copy.copy(card)
            card.own_stats = (int(card.cardattack or 0), int(card.cardhealth or 0))
            own.append(card)
        return own

    def _confirmed(self, held, came_out) -> list:
        """What your Croc holds after a fight showed it: the stats are the ones that came out. What only the shop
        showed (what a Croc inside holds, what was for this brawl) stays known."""
        shown = self._own(came_out)
        if held is None or [card.content_id for card in held] != [card.content_id for card in shown]:
            return shown
        for card, before in zip(shown, held):
            card.swallowed, card.this_brawl = before.swallowed, before.this_brawl
        return shown

    @staticmethod
    def _placed(cards, croc: Card) -> list:
        """Copies of `cards` placed where `croc` is: its player, board and slot."""
        placed = []
        for card in cards:
            card = copy.copy(card)
            card.playerid, card.zone, card.slot, card.task = croc.playerid, 'Char', croc.slot, TASK_GETROUNDGATHER
            placed.append(card)
        return placed

    def start_fight(self, brawldt):
        """Give each Croc on the fight's boards what it holds, when that is known, and watch the fight for the rest."""
        self.fight, self.created, self.last_breath, self.fought = {}, {}, None, {}
        self.casting = self.swallowing = None
        for playerid, board in brawldt.items():
            for card in board:  # (a Croc in the hand counts too: a card can summon from there)
                if card.zone not in ('Char', 'Hand') or card.content_id != CROC:
                    continue
                mine = None
                if card.current_player:
                    mine = next((uid for uid, place in self.place.items() if place == self._place(card)), None)
                    if mine is not None and card.zone == 'Char':
                        self.fought[int(card.slot) + 1] = mine
                held = self.held.get(mine)
                if held is not None:
                    card.swallowed = self._placed(held, card)
                self.fight[card.card_uid] = _FightCroc(playerid, card, mine, held is not None, [])
            # Your spells cast by now: what a Scion arriving mid-fight counts (out of a Croc, a summon), and what a
            # Croc's contents count since the swallow. Always given: without it the simulator reads the board's
            # Scions, an upper bound only (their stats include what they gained themselves).
            for card in board:
                if card.zone == 'Hero' and card.current_player:
                    card.spells_cast = self.shop.spells_cast
                    card.spells_this_round = self._spells_this_round(board)

    def _spells_this_round(self, board):
        """The spells you have cast this round, or None if your fight board shows another one than the last of them."""
        cast = self.shop.spells_this_round
        on_board = [card.content_id for card in board if card.zone == 'Spell']
        return list(cast) if on_board in ([], [spell.content_id for spell in cast[-1:]]) else None

    def _observe_fight(self, action):
        if isinstance(action, FightResult):
            self.won = action.won
        if isinstance(action, Card) and action.task == TASK_GETROUNDGATHER:
            self.created[action.card_uid] = action
        elif isinstance(action, CardEffect) and action.fx == FX_LAST_BREATH and action.source:
            self.last_breath = action.source[1]
            croc = self.fight.get(self.last_breath)
            if croc is not None:
                croc.came_out.append([])  # (a Last Breath that plays twice summons twice: the first one counts)
        elif isinstance(action, CardEffect) and action.fx == FX_CROC_SUMMON and action.source:
            croc = self.fight.get(self.last_breath)
            card = self.created.get(action.source[1])
            if croc is not None and croc.came_out and card is not None:
                croc.came_out[-1].append(card)
        elif action.action_type == EVENT_BRAWLCOMPLETE or action.task in (TASK_GATHERIDS, TASK_GETROUND,
                                                                          TASK_NEWGAME):
            return self.end_fight()
        return None

    def may_have_gained(self) -> bool:
        """Whether a character came out of one of your Crocs in this fight: it may have gained something for good."""
        return any(croc.mine is not None and any(croc.came_out) for croc in (self.fight or {}).values())

    def gained(self, lasting: dict):
        """
        What your Crocs' characters gained permanently in the fight that just ended is theirs from now on, though they
        are back in the Croc (a golden Vain-Pire came out 17/17, slew once, and next came out 19/19: 2026-12-16
        rounds 13 and 15). The log shows a gain, but not whether it lasts, so it is taken from the fight's
        clean replay: `lasting`, {the Croc's slot: [(attack, health) that lasts, of each card it holds]}.
        """
        for slot, stats in lasting.items():
            held = self.held.get(self.fought.get(slot))
            if held is None or len(held) != len(stats):
                continue
            for card, (attack, health) in zip(held, stats):
                card.own_stats = (attack + sum(bonus.attack for bonus in card.this_brawl),
                                  health + sum(bonus.health for bonus in card.this_brawl))

    def end_fight(self):
        """
        What the fight showed. Your Crocs that came out are known from now on. Returns ({fight uid of a Croc whose
        contents weren't known: that Croc's card, now holding them}, {playerid: Counter of (content_id, golden)
        revealed}) when every such Croc came out, else None.
        """
        crocs, self.fight, self.created, self.last_breath = self.fight or {}, None, {}, None
        filled, revealed = {}, defaultdict(Counter)
        for uid, croc in crocs.items():
            came_out = next((cards for cards in croc.came_out if cards), None)
            if came_out is None:
                continue
            if croc.mine is not None and len(came_out) >= len(self.held.get(croc.mine) or ()):
                # (what came out is what the game holds, with its own stats; a golden Croc short of room showed
                # only part of it)
                self.held[croc.mine] = self._confirmed(self.held.get(croc.mine), came_out)
            if not croc.known:
                card = copy.copy(croc.card)
                card.swallowed = self._placed(self._own(came_out), croc.card)
                filled[uid] = card
                revealed[croc.playerid].update((c.content_id, bool(c.is_golden)) for c in came_out)
        if not filled or len(filled) < sum(not croc.known for croc in crocs.values()):
            return None
        return filled, dict(revealed)


class GameIds:
    """
    Gives every game its own id. The revived client keeps one SessionId for a whole client launch,
    so all games in that launch share it. Every game start (ConnectionInfo is logged once per game,
    including a game started after a disconnect) gets the next number: the first keeps the bare
    SessionId, so existing match history still matches, and later ones get "-1", "-2", ...
    """
    _event = re.compile(rb'\[ActionConnectionInfo\] SessionId:(\w+)')

    def __init__(self):
        self.session = None
        self.index = 0

    def new_game(self, session_id: str) -> str:
        if session_id != self.session:
            self.session, self.index = session_id, 0
        else:
            self.index += 1
        return session_id if self.index == 0 else f"{session_id}-{self.index}"

    def replay(self, data: bytes, end: int = None):
        """Advance the state over log text that won't be parsed (everything before the start offset `end`)."""
        for match in self._event.finditer(data, 0, len(data) if end is None else end):
            self.new_game(match.group(1).decode('ascii'))


def current_game_start(log, data: bytes = None) -> int:
    """
    Byte offset of the start of the game in progress, or -1 if the latest game in the log has
    finished (or there is none). Used so a tracker started mid-game re-reads the whole game.
    """
    if data is None:
        try:
            with open(log, 'rb') as f:
                data = f.read()
        except OSError:
            return -1
    start = data.rfind(b'[RECV] @0 [ActionConnectionInfo]')
    if start == -1 or data.find(b'[ActionEnterResultsPhase]', start) != -1 \
            or data.find(b'Client disconnect', start) != -1:
        return -1  # the latest game finished, or the connection dropped
    matchmaking = data.rfind(b'REQUEST MATCHMAKER FOR', 0, start)
    previous_game_end = data.rfind(b'[ActionEnterResultsPhase]', 0, start)
    if matchmaking > previous_game_end:
        start = data.rfind(b'\n', 0, matchmaking) + 1
    return start


def log_was_replaced(ifs, log, size) -> bool:
    """
    True when the saved offset belongs to a different file than the one now at `log`: the game starts a new
    Player.log every time it launches. pygtail only copes with that when it can find the old file under a rotated
    name; otherwise it keeps the old offset, which is past the end of the new log, and reads nothing until the new
    log outgrows the old one. That left the tracker deaf after a game restart until "Reattach" was pressed.
    """
    if ifs.offset > size:
        return True
    try:
        return bool(ifs.offset_file_inode) and ifs.offset_file_inode != os.stat(log).st_ino
    except OSError:
        return False


class PlayerIds:
    """
    One player id per player in a game. The log names players by a reference, the first 10 characters of their name,
    and that is the player id everywhere (saved matches included). Two players whose names start alike would share it
    and merge. Lines with an account id (AddPlayer, EnterBrawlPhase, EnterResultsPhase) say which player they mean.
    Cards and fight results carry only the reference and the <U> mark, but that is enough: every fight the log shows
    is between you and one opponent. The first account keeps the bare reference, so ids change only on a collision;
    the next one is `reference#2`. What the tracker doesn't read (ModifyXP, the opponent named by EnterShopPhase) can't
    be told apart.
    """

    def __init__(self):
        self.ids = {}  # account id -> player id
        self.accounts = defaultdict(list)  # reference -> the accounts using it, in the order seen
        self.refs = {}  # player id -> reference
        self.you = None
        self.opponent = None  # in the latest fight

    def player_id(self, ref: str, account: str) -> str:
        if not account:
            return ref
        if account not in self.ids:
            accounts = self.accounts[ref]
            accounts.append(account)
            player_id = ref if len(accounts) == 1 else f'{ref}#{len(accounts)}'
            if len(accounts) == 2:
                logger.warning('Two players in this game have names that start with the same 10 characters: '
                               'telling them apart by account')
            self.ids[account] = player_id
            self.refs[player_id] = ref
        return self.ids[account]

    def _shared(self, ref) -> bool:
        return len(self.accounts.get(ref, ())) > 1

    def _by_mark(self, ref: str, you: bool) -> str:
        """The player a reference shared by several players means, from the <U> mark: you, or your opponent."""
        player_id = self.you if you else self.opponent
        if player_id is not None and self.refs.get(player_id) == ref:
            return player_id
        return ref

    def resolve(self, action):
        """Give the action's player ids their game-wide meaning (unchanged unless names collide)."""
        if isinstance(action, PlayerUpdate):
            action.playerid = self.player_id(action.playerid, action.glg_id)
            if action.current_player:
                self.you = action.playerid
        elif isinstance(action, FightStart):
            fighters = [self.player_id(ref, account)
                        for ref, account in zip((action.player1, action.player2), action.glg_ids)]
            action.player1, action.player2 = fighters
            for player_id, you in zip(fighters, action.you):
                if you:
                    self.you = player_id
                else:
                    self.opponent = player_id
        elif isinstance(action, Card):
            if self._shared(action.playerid):
                action.playerid = self._by_mark(action.playerid, action.current_player)
        elif isinstance(action, FightResult):
            if action.winner is not None and self._shared(action.winner):
                action.winner = self._by_mark(action.winner, action.won)
            if action.loser is not None and self._shared(action.loser):
                action.loser = self._by_mark(action.loser, action.lost)


_unknown_in_board = set()


def board_ends_at(action) -> bool:
    """Whether this event, arriving while a fight's boards are read, ends them (see BOARD_END_EVENTS)."""
    if action.action_type in BOARD_END_EVENTS:
        return True
    if action.action_type not in COSMETIC_EVENTS and action.action_type not in _unknown_in_board:
        _unknown_in_board.add(action.action_type)
        logger.warning(f'{action.action_type} arrived while a fight board was being read; skipped it. Add it to '
                       f'log_parser.COSMETIC_EVENTS, or to FIGHT_EVENTS if it starts the fight.')
    return False


class LogState:
    """
    What the log has said so far about the game being read, and the Updates each action produces. No files, threads
    or Qt: run() feeds it the actions it tails from the log, and replay() a whole saved log, so the same rules apply
    to both and can be tested without either.
    """

    def __init__(self):
        self.game_ids = GameIds()
        self.hands = HandTracker()
        self.reveals = RevealedHands()
        self.crocs = Crocs()
        self.everywhere = EverywhereBonuses()
        self.tape = FightTape()
        self.new_game()

    def new_game(self):
        self.inbrawl = False
        # A game that was left during the shop phase ends with player updates switched off, and the next game's
        # players were then taken for health updates: no heroes, names or graph points until its first fight.
        self.updating_players = True
        self.players = PlayerIds()
        self.hands.reset()
        self.reveals.reset()
        self.crocs.reset()
        self.everywhere.reset()
        self.tape.reset()
        self.me = None  # your player id, from the last fight's start
        self.fight_boards = None
        self.last_hero_card = {}
        self.last_player_info = {}
        self.brawldt = None
        self.brawl_levels = {}
        self.character_slots = None
        self.in_shop = False  # the shop is on screen: from a round's start to the next fight
        self.croc_view = {}  # the last JOB_CROCS sent (the overlay forgets its Crocs with a new game)
        self.unreadable = 0  # lines of this game that couldn't be read or handled
        self.unreadable_told = 0  # as of the last JOB_UNREADABLE

    def count_unreadable(self):
        self.unreadable += 1

    def problems(self) -> list:
        """JOB_UNREADABLE when it is time to say so. Asked for after each read of the log, not per action: when no
        line can be read there are no actions."""
        if self.unreadable < UNREADABLE_LIMIT or self.unreadable == self.unreadable_told:
            return []
        self.unreadable_told = self.unreadable
        return [Update(JOB_UNREADABLE, self.unreadable)]

    def read(self, lines):
        """The log's lines, passed on as they are read: the fight's are kept, to learn from (FightTape)."""
        for line in lines:
            self.tape.line(line)
            yield line

    def handle(self, action) -> list:
        """The Updates for one action from parse()."""
        out = []
        try:
            self._handle(action, out)
            self._crocs_shown(out)
        except Exception:
            # skip the one event; the lines after it are still read
            log_error_limited(f'handling {getattr(action, "task", None)}', 'Skipped a game event')
            self.count_unreadable()
        return out

    def _crocs_shown(self, out):
        """JOB_CROCS when what your Crocs in the shop hold, or where they are, changed. Empty outside the shop: in a
        fight the board is elsewhere on the screen, and the Crocs are copies that may die."""
        view = self.crocs.shop_view() if self.in_shop and self.crocs.fight is None else {}
        if view != self.croc_view:
            self.croc_view = view
            out.append(Update(JOB_CROCS, view))

    def _handle(self, action, out):
        if action.task == TASK_NEWGAME:
            action.session_id = self.game_ids.new_game(action.session_id)
            self.new_game()
            out.append(Update(JOB_NEWGAME, action))
            return
        self.players.resolve(action)
        if action.task == TASK_ENDGAME:
            self.in_shop = False
            out.append(Update(JOB_ENDGAME, action))
            return

        if self.inbrawl:
            if action.task == TASK_GETROUNDGATHER:
                self.add_to_board(action)
                return
            if not board_ends_at(action):
                return
            out.append(Update(JOB_BOARDINFO, self.finish_boards()))
            self.inbrawl = False
            # (and the event that ended the boards is handled as usual)

        self.hands.observe(action)
        replay = self.replay_of(action) if isinstance(action, FightResult) else None
        everywhere = self.everywhere.end_fight(self.fight_boards, replay) if replay is not None else None
        hindsight = self.hindsight(self.reveals.observe(action), self.crocs.observe(action), everywhere)
        if replay is not None:
            self.crocs.gained(replay.swallowed_after.get(self.me.strip(), {}))
        if hindsight is not None:
            out.append(Update(JOB_HINDSIGHT, hindsight))
        if isinstance(action, Card) and action.zone == 'Hero':
            self.last_hero_card[action.playerid] = action
        elif action.task == TASK_ADDPLAYER:
            self.last_player_info[action.playerid] = action

        if action.task == TASK_HERODISCOVER:
            out.append(Update(JOB_HERODISCOVER, action))
        elif action.task == TASK_ENDPLAYERUPDATES:
            self.updating_players = False
        elif action.task == TASK_ADDPLAYER:
            out.append(Update(JOB_PLAYERINFO if self.updating_players else JOB_HEALTHUPDATE, action))
        elif action.task == TASK_GATHERIDS:
            self.in_shop = False
            self.me = action.player1 if action.you[0] else action.player2 if action.you[1] else self.me
            self.inbrawl = True
            self.brawldt = {action.player1: [], action.player2: []}
            self.brawl_levels = action.levels
            self.character_slots = defaultdict(set)
        elif action.task == TASK_GETROUND:
            self.in_shop = True
            out.append(Update(JOB_ROUNDINFO, action))
            # The post-combat player snapshot follows the shop phase start. In ranked the turn timer (ENDCOMBAT)
            # fires before it, but against bots it fires after, so re-arm player updates here too.
            self.updating_players = True
        elif action.task == TASK_ENDCOMBAT:
            out.append(Update(JOB_ENDCOMBAT, action))
            self.updating_players = True
        elif action.task == TASK_MATCHMAKING:
            out.append(Update(JOB_MATCHMAKING, action))
        elif action.task == TASK_UPDATECARD:
            out.append(Update(JOB_CARDUPDATE, action))

        if isinstance(action, FightResult):
            out.append(Update(JOB_FIGHTRESULT, action))

    def replay_of(self, result: 'FightResult'):
        """The fight that just ended replayed in the simulator (fight_replay.Replay), when that can teach something the
        log doesn't say (it takes a moment). Else None."""
        from sbbtracker import fight_replay  # (it reads logs with this module)
        try:
            fight = self.tape.end_fight(result)
            if fight is None or not (self.crocs.may_have_gained() or fight_replay.may_show_everywhere(fight)):
                return None
            return fight_replay.replay_fight(fight)
        except Exception:
            log_error_limited('learning from a fight', 'Could not replay a fight to learn from it')
            return None

    def hindsight(self, hand, crocs, everywhere=None):
        """
        The fight's boards again with what the fight showed that they lacked, when it showed something: (boards,
        {'hand' and 'hand_unused': RevealedHands' counts, 'croc': Crocs' counts, 'everywhere': EverywhereBonuses'
        bonuses}, each only when there is one). None otherwise.
        """
        if hand is None and crocs is None and everywhere is None:
            return None
        boards, revealed = (hand[0], dict(hand[1])) if hand is not None else (self.fight_boards, {})
        if crocs is not None:
            filled, revealed['croc'] = crocs
            boards = {playerid: [filled.get(card.card_uid, card) for card in cards]
                      for playerid, cards in boards.items()}
        if everywhere is not None:
            heroes, revealed['everywhere'] = everywhere
            heroes = {playerid: next((card for card in cards if card.zone == 'Hero'), None)
                      for playerid, cards in heroes.items()}
            boards = {playerid: [heroes.get(playerid) or card if card.zone == 'Hero' else card for card in cards]
                      for playerid, cards in boards.items()}
        return boards, revealed

    def add_to_board(self, card):
        board = self.brawldt.get(card.playerid)
        if board is None:
            # a card of a player who isn't in this fight (this used to end the thread)
            logger.debug(f'Card for {card.playerid}, who is not in this brawl')
        elif card.zone == 'Char':
            if card.slot not in self.character_slots[card.playerid]:
                self.character_slots[card.playerid].add(card.slot)
                board.append(card)
        else:
            board.append(card)

    def finish_boards(self):
        """The fight's two boards, complete. They are not changed after this: three threads read them."""
        brawldt = self.brawldt
        add_missing_heroes(brawldt, self.last_hero_card, self.last_player_info)
        set_hero_levels(brawldt, self.brawl_levels, self.last_player_info)
        self.hands.add_to(brawldt)
        self.reveals.start_fight(brawldt)
        self.crocs.start_fight(brawldt)
        self.everywhere.start_fight(brawldt)
        self.tape.start_fight(brawldt, self.me)
        self.fight_boards = brawldt
        for playerid, board in brawldt.items():
            if not any(card.zone == 'Hero' for card in board):
                # (every board has a hero: one without was cut short, e.g. by an event the parser doesn't know)
                log_error_limited('a board without a hero', f'The board of {playerid!r} has no hero')
        self.brawldt = None
        return brawldt


def set_hero_levels(brawldt, levels: dict, last_player_info: dict):
    """Each hero card's level: the simulator adds it to the damage a win deals. From the fight's own start line, or
    the player's latest update. (The main window used to write it onto the board while other threads read it.)"""
    for playerid, board in brawldt.items():
        level = levels.get(playerid)
        if level is None:
            info = last_player_info.get(playerid)
            try:
                level = int(info.level) if info is not None else 0
            except (TypeError, ValueError):
                level = 0
        for card in board:
            if card.zone == 'Hero':
                card.level = level


def replay(log, start: int = 0) -> list:
    """Every Update a saved log gives, read from byte `start` (a whole log by default). For tests and tools: the
    tracker itself follows the log with run()."""
    data = Path(log).read_bytes()
    state = LogState()
    state.game_ids.replay(data, start)
    lines = data[start:].replace(b'\r\n', b'\n').decode('utf-8', errors='replace').splitlines(keepends=True)
    updates = []
    for action in parse(state.read(iter(lines)), state.count_unreadable):
        updates.extend(state.handle(action))
    return updates + state.problems()


def run(queue: Queue, log=logfile, offset_file=offsetfile, stop=None):
    """Follow the game's log for as long as the tracker runs, putting an Update on `queue` for each thing that
    happens. `offset_file` and `stop` (a threading.Event that ends the loop) are there for the tests."""
    state = LogState()
    first_pass = True
    seen_size = None
    log_gone = False
    ifs = None
    unsaved_offset = None  # the position after the last pass, if it couldn't be written to the offset file
    while stop is None or not stop.is_set():
        # Nothing in here may end this thread: it is the only thing reading the game's log, and when it dies the
        # tracker silently stops following the game until it is restarted.
        try:
            if not os.path.exists(log):
                log_gone = True  # whatever appears next is a new log, even at the same size
                seen_size = None
                time.sleep(2)
                continue
            # A cheap size check first: build a tailer (which opens and seeks the log) only when the log has
            # changed, or the offset file was deleted to re-read it. A new tailer per poll (rather than one held
            # open) keeps the game free to rotate Player.log when it restarts.
            try:
                size = os.path.getsize(log)
            except OSError:
                time.sleep(1)
                continue
            # (while the position can't be saved there may be no offset file: that isn't a request to reattach)
            if size == seen_size and (os.path.exists(offset_file) or unsaved_offset is not None):
                time.sleep(0.2)
                continue
            seen_size = size
            ifs = None
            try:
                ifs = SBBPygtail(filename=str(log), offset_file=str(offset_file), every_n=1000, full_lines=True)
            except ValueError:
                # An offset file that was cut short (a crash, a full disk) can't be read, now or on any later try.
                logger.warning("The saved log position is unreadable; reading the log from the start")
            if ifs is None:
                # Empty it, so the log is read from the start; finished games are deduplicated by game id. (Done
                # out here, once pygtail's own handle to the file is gone.)
                open(offset_file, "w").close()
                seen_size = None
                continue
            if log_gone or log_was_replaced(ifs, log, size):
                log_gone = False
                ifs.offset = 0
                ifs.rotated_logfile = None
                ifs._written_offset = None  # the offset file names the old log: rewrite it whatever we read
                state.inbrawl = False
                unsaved_offset = None
            elif unsaved_offset is not None and ifs.offset < unsaved_offset <= size:
                # The last pass couldn't save its position: carry on from where it stopped, not from the older
                # position in the file (or from the start, if there is no file).
                ifs.offset = unsaved_offset
                ifs._written_offset = None
            if ifs.offset == 0:
                # Reading a log from its start (a new log, or the offset file was deleted to reattach): number
                # its games from the start too, or a re-read gives every game a new id and a duplicate history row.
                state.game_ids = GameIds()
            if first_pass:
                first_pass = False
                try:
                    with open(log, 'rb') as f:
                        data = f.read()
                except OSError:
                    data = b''
                if ifs.offset > len(data):
                    ifs.offset = 0  # the game started a fresh log
                game_start = current_game_start(log, data)
                if 0 <= game_start < ifs.offset:
                    # Started (or restarted) mid-game: replay this game from its beginning so player,
                    # hero and board state are complete. Finished games are deduplicated by game id.
                    ifs.offset = game_start
                state.game_ids.replay(data, ifs.offset)
                del data
            for action in parse(state.read(ifs), state.count_unreadable):
                for update in state.handle(action):
                    queue.put(update)
            for update in state.problems():
                queue.put(update)
            unsaved_offset = ifs.unsaved_offset
            ifs.close()
            ifs = None
        except Exception:
            # e.g. the game replaced the log between two calls here. Look again from scratch in a moment.
            log_error_limited('reading the log', "Couldn't read the game's log; trying again")
            if ifs is not None:
                ifs.close()  # don't keep the log open: the game couldn't rotate it
            ifs = None
            seen_size = None
            unsaved_offset = None
            # The retry starts again from the saved position, behind what was just read. Number the games from
            # the log again (as at start-up), or the game being read gets a second id and a second history row.
            state.game_ids = GameIds()
            first_pass = True
            time.sleep(1)
            continue
        time.sleep(0.05)


queue = Queue()
