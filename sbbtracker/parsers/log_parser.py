import copy
import sys
import gzip
import json
import os
import re
import time
from collections import Counter, defaultdict
from enum import Enum
from os.path import exists
from queue import Queue

from pygtail import Pygtail
from sbbtracker.paths import logfile, offsetfile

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

# Cosmetic events that can arrive while the brawl boards are still being sent.
# They must not end board gathering (the revived client sends ShopkeeperText
# right after the opponent's hero card, which used to truncate every board).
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
JOB_HINDSIGHT = "Hindsight"  # (fight boards with what the fight revealed of a hand, revealed counts)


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
              **{'displayname': displayname, 'displayname': displayname, 'playerid': playerid, 'experience': experience,
                 'health': health,
                 'place': place, 'level': level, 'heroid': heroid, 'current_player': current_player, 'glg_id': glg_id,
                 'gold': gold}}
        if event == EVENT_ENTERRESULTSPHASE:
            dt = {**dt, **{'mmr': mmr}}

        return dt
    elif event == EVENT_ENTERBRAWLPHASE:
        player1id, _, _line = get_shortname(_line)
        _, _, _line = process_fullname(_line)
        junk, _line = readuntil(_line, '--> ')
        player2id, _, _line = get_shortname(_line)
        dt = {**dt, **{'player1id': player1id, 'player2id': player2id}}
        return dt
    elif event == EVENT_ENTERSHOPPHASE:
        _, _, _line = get_shortname(_line)
        _, _, _line = process_fullname(_line)
        _, _line = readuntil(_line, '--> ')
        _, _, _line = get_shortname(_line)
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

        dt = {**dt, **{'is_golden': is_golden, 'counter': counter, 'content_id': content_id, 'playerid': playerid,
                       'zone': zone, 'slot': slot, 'cardattack': cardattack, 'cardhealth': cardhealth,
                       'subtypes': subtypes, 'cost': cost, 'card_uid': card_uid}}
        return dt

    elif event == EVENT_MOVECARD:
        # Name<uid> --> Zone[slot]
        match = re.search(r'<([^>]*)>\s*-->\s*(\w+)\[(\d+)\]', _line)
        if match:
            dt = {**dt, 'card_uid': match.group(1), 'zone': match.group(2), 'slot': match.group(3)}
        return dt

    elif event == EVENT_REMOVECARD:
        match = re.search(r'<([^>]*)>', _line)
        if match:
            dt = {**dt, 'card_uid': match.group(1)}
        return dt

    elif event == EVENT_PRESENTHERODISCOVER:
        line_data = line.replace(', ', '  ').split(' ')
        choices = []
        for datum in line_data:
            if re.match('^.+<.+>$', datum):
                choices.append(datum.split('<')[0])

        dt = {**dt, **{ 'choices': choices }}

    return dt


def parse(ifs):
    """
    Parse the log file into workable dictionaries. A nice function to
    separate the business logic from the parsing logic

    Parameters
    ----------
    ifs : Input file stream
        The tail of the logfile being read in

    Yields
    ------
    info : Dictionary
        A log line, dynamically transformed into a dict object for
        further processing

    """
    for line in ifs:
        if 'REQUEST MATCHMAKER FOR' in line:
            game_mode = "SBB99" if "100P" in line else "Normal"
            yield Action(info=game_mode, game_state=GameState.MATCHMAKING)
        elif line.startswith('[RECV]'):
            _, line = readuntil(line, ' ')
            _, line = readuntil(line, ' ')
            try:
                info = process_line_wrapper(line, ifs)
                action = Action(info) if info else None
            except Exception:
                # Skip a line we can't read rather than let the exception end the parser thread (and with it,
                # tracking) for the rest of the session.
                log_skipped_line(line)
                continue
            if action is not None:
                yield action


class GameState(Enum):
    START = 1
    END = 2
    REAL_SHOP_PHASE = 3
    MATCHMAKING = 4
    UNKNOWN = 5


class Action:
    def __init__(self, info, game_state=GameState.UNKNOWN):
        if game_state == GameState.MATCHMAKING:
            self.task = TASK_MATCHMAKING
            self.game_mode = info
            self.attrs = ['task', 'game_mode']
            return

        if info is not None:

            self.action_type = info['event']
            if self.action_type == EVENT_ADDPLAYER or self.action_type == EVENT_ENTERRESULTSPHASE:
                self.task = TASK_ADDPLAYER
                self.displayname = info['displayname'].strip()
                self.heroid = info['heroid']
                self.health = int(info['health'])
                self.playerid = info.get("playerid", "")
                self.place = info['place']
                self.experience = info['experience']
                self.level = info['level']
                self.current_player = info["current_player"]
                self.glg_id = info.get("glg_id", "")
                try:
                    self.gold = int(info.get("gold"))  # breaks ties on place in the portrait order
                except (TypeError, ValueError):
                    self.gold = None
                self.attrs = ['displayname', 'playerid', 'health', 'heroid', 'place', 'level', 'experience', 'glg_id']

                if self.action_type == EVENT_ENTERRESULTSPHASE:
                    self.task = TASK_ENDGAME
                    self.mmr = info['mmr']
                    self.attrs.append('mmr')

            elif self.action_type == EVENT_PRESENTHERODISCOVER:
                # TODO broken on glg side
                self.attrs = []
                self.task = TASK_HERODISCOVER
                self.choices = info['choices']
                self.attrs = ['choices']

            elif self.action_type == EVENT_ENTERBRAWLPHASE:
                self.task = TASK_GATHERIDS
                self.player1 = info['player1id']
                self.player2 = info['player2id']
                self.attrs = ['player1', 'player2']

            elif self.action_type in [EVENT_CREATECARD, EVENT_UPDATECARD]:
                self.task = TASK_GETROUNDGATHER if self.action_type == EVENT_CREATECARD else TASK_UPDATECARD
                cardinfo = info

                self.playerid = cardinfo['playerid']
                self.cardattack = cardinfo['cardattack']
                self.cardhealth = cardinfo['cardhealth']
                self.is_golden = cardinfo['is_golden']
                self.slot = cardinfo['slot']
                self.zone = cardinfo['zone']
                self.cost = cardinfo['cost']
                self.subtypes = cardinfo['subtypes']
                self.counter = cardinfo['counter']

                self.content_id = info['content_id']
                self.card_uid = info.get('card_uid')
                self.attrs = ['cardattack', 'cardhealth', 'is_golden', 'slot', 'zone', 'cost', 'subtypes', 'counter',
                              'content_id']

            elif self.action_type in (EVENT_MOVECARD, EVENT_REMOVECARD) and info.get('card_uid'):
                self.task = TASK_MOVECARD if self.action_type == EVENT_MOVECARD else TASK_REMOVECARD
                self.card_uid = info['card_uid']
                self.zone = info.get('zone')
                self.slot = info.get('slot')
                self.attrs = ['card_uid', 'zone', 'slot']

            elif self.action_type in [EVENT_BRAWLCOMPLETE, EVENT_SUMMONCHARACTER, EVENT_ATTACK, EVENT_DEALDAMAGE]:
                self.task = TASK_ENDROUNDGATHER
                self.attrs = []

            elif self.action_type == EVENT_ENTERSHOPPHASE:
                self.task = TASK_GETROUND
                self.round_num = int(info['round'])
                self.attrs = ['round_num']

            elif self.action_type == EVENT_UPDATETURNTIMER:
                self.task = TASK_ENDCOMBAT
                self.attrs = []

            elif self.action_type == EVENT_CONNINFO:
                self.task = TASK_NEWGAME
                self.session_id = info['session_id']
                self.build_id = info['build_id']
                self.attrs = ['session_id', 'build_id']

            elif self.action_type == EVENT_MODIFYGOLD:
                self.task = TASK_ENDPLAYERUPDATES
                self.attrs = []

            else:
                self.task = None
                self.attrs = []

            self.attrs.append("action_type")

    def __repr__(self):
        return json.dumps({k: getattr(self, k) for k in ['task', *self.attrs]}, sort_keys=True, indent=4)


class Update:
    def __init__(self, job, state):
        self.job = job
        self.state = state


class SBBPygtail(Pygtail):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._written_offset = self._offset
        self.unsaved_offset = None  # where the log was read up to, when that couldn't be written to the offset file

    def _check_rotated_filename_candidates(self):
        return self.filename

    def _update_offset_file(self):
        # pygtail rewrites the offset file every time it reaches the end of the log, even when nothing was read
        offset = self._filehandle().tell()
        if offset == self._written_offset and os.path.exists(self._offset_file):
            self._since_update = 0
            return
        try:
            super()._update_offset_file()
        except OSError:
            # (e.g. another program has the file open for a moment.) Raising here abandoned the pass after its
            # events had gone out, and the same lines were then read again. run() carries the position instead.
            self.unsaved_offset = offset
            self._since_update = 0
            log_error_limited('saving the log position', "Couldn't save the position in the game's log")
            return
        self.unsaved_offset = None
        self._written_offset = offset

    def close(self):
        """Close the log now. Dropping the last reference isn't enough while an exception that passed through
        this object is still being handled: its traceback keeps the object, and the open file, alive, and on
        Windows the game can't replace a Player.log that is open here."""
        fh, self._fh = getattr(self, "_fh", None), None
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
        if not self._fh or self._is_closed():
            filename = self._rotated_logfile or self.filename
            if filename.endswith('.gz'):
                self._fh = gzip.open(filename, 'rb')
            else:
                # Binary: pygtail calls tell() for every line, and a text-mode tell() is slow (it was 70% of the
                # time to read a log). Lines are decoded in _get_next_line. Offsets are byte offsets either way.
                self._fh = open(filename, "rb")
            if self.read_from_end and not exists(self._offset_file):
                self._fh.seek(0, os.SEEK_END)
            else:
                self._fh.seek(self._offset)

        return self._fh

    def _get_next_line(self):
        fh = self._filehandle()
        line = fh.readline()
        if not line:
            raise StopIteration
        if self._full_lines and not line.endswith(b'\n'):
            # A line the game is still writing: read it whole next time. (Working the position out here, rather
            # than asking for it before every line, saves a tell() system call per log line.)
            fh.seek(fh.tell() - len(line))
            raise StopIteration
        self._since_update += 1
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
            hero = Action(None)
            hero.task = TASK_GETROUNDGATHER
            hero.action_type = EVENT_CREATECARD
            hero.content_id = info.heroid
            hero.cardattack = 0
            hero.cardhealth = info.health
            hero.is_golden = False
            hero.cost = '0'
            hero.subtypes = None
            hero.counter = -1
            hero.attrs = ['cardattack', 'cardhealth', 'is_golden', 'slot', 'zone', 'cost', 'subtypes', 'counter',
                          'content_id', 'action_type']
        hero.playerid = playerid
        hero.zone = 'Hero'
        hero.slot = '0'
        board.append(hero)


class HandTracker:
    """
    The cards in each player's hand. The fight boards the game logs never include a hand, but a
    character there can still join the fight (Time Flies is summoned from hand when one of your
    characters dies), so the simulator needs it. Only the local player's hand is ever logged.
    Cards are followed by their id, so slot shifts and the post-fight re-creation don't duplicate them.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.cards = defaultdict(dict)  # playerid -> card uid -> latest Hand-zone card action

    def _discard(self, uid):
        for cards in self.cards.values():
            cards.pop(uid, None)

    def observe(self, action):
        uid = getattr(action, 'card_uid', None)
        if not uid or uid == '00000000':
            return
        if action.task in (TASK_GETROUNDGATHER, TASK_UPDATECARD):
            if action.zone == 'Hand':
                self._discard(uid)
                self.cards[action.playerid][uid] = action
            else:
                self._discard(uid)
        elif action.task == TASK_MOVECARD:
            if action.zone != 'Hand':
                self._discard(uid)
            else:
                for cards in self.cards.values():
                    if uid in cards:
                        cards[uid] = copy.copy(cards[uid])
                        cards[uid].slot = action.slot
        elif action.task == TASK_REMOVECARD:
            self._discard(uid)

    def add_to(self, brawldt):
        """Add each fighter's hand to their board, unless the game already sent it."""
        for playerid, board in brawldt.items():
            if any(card.zone == 'Hand' for card in board):
                continue
            for card in sorted(self.cards.get(playerid, {}).values(), key=lambda card: int(card.slot or 0)):
                card = copy.copy(card)
                card.task = TASK_GETROUNDGATHER
                board.append(card)


class RevealedHands:
    """
    What a fight showed of an opponent's hand. The log never shows an opponent's hand, but a Time Flies that comes
    out of it during a fight is logged when it is summoned. The card stays in the hand afterwards (the summoned one
    is a copy), so it is assumed there for the rest of the game, until one appears on that player's board (played).
    These are only what was seen: a copy that never came out stays unknown.
    """
    FROM_HAND = {'TimeFlies'}

    def __init__(self):
        self.reset()

    def reset(self):
        self.known = defaultdict(Counter)  # playerid -> Counter of (content_id, golden)
        self.fight = None  # playerid -> Counter, while a fight is on
        self.assumed = {}  # playerid -> Counter added to this fight's board
        self.board = None

    @staticmethod
    def _real_hand(board):
        return any(card.zone == 'Hand' and not getattr(card, 'assumed', False) for card in board)

    def start_fight(self, brawldt):
        """Add what is known of each opponent's hand to the fight's boards (marked `assumed`)."""
        self.fight = {playerid: Counter() for playerid in brawldt}
        self.assumed = {}
        self.board = brawldt
        for playerid, board in brawldt.items():
            if self._real_hand(board):
                continue  # the local player's hand is known exactly
            known = self.known[playerid]
            for card in board:  # one on the board was probably played from the hand
                key = (card.content_id, bool(card.is_golden))
                if card.zone == 'Char' and key in known and known[key] > 0:
                    known[key] -= 1
            self.assumed[playerid] = Counter(+known)
            board.extend(assumed_cards(playerid, self.assumed[playerid]))

    def observe(self, action):
        """During a fight: count the hand cards summoned. Returns (boards, revealed) when a fight that revealed more
        than was assumed ends, else None."""
        if self.fight is None:
            return None
        if action.task == TASK_GETROUNDGATHER:
            if action.zone == 'Char' and action.content_id in self.FROM_HAND and action.playerid in self.fight:
                self.fight[action.playerid][(action.content_id, bool(action.is_golden))] += 1
            return None
        if action.action_type == EVENT_BRAWLCOMPLETE or action.task in (TASK_GATHERIDS, TASK_GETROUND, TASK_NEWGAME):
            return self.end_fight()
        return None

    def end_fight(self):
        fight, board, self.fight, self.board = self.fight, self.board, None, None
        revealed = {}
        for playerid, seen in fight.items():
            if playerid not in self.assumed:
                continue  # (the local player)
            more = seen - self.assumed[playerid]
            if more:
                revealed[playerid] = more
            known = self.known[playerid]
            for key, count in seen.items():
                known[key] = max(known[key], count)
        if not revealed:
            return None
        hindsight = {}
        for playerid, cards in board.items():
            cards = [card for card in cards if not getattr(card, 'assumed', False)]
            if playerid in self.assumed:
                cards += assumed_cards(playerid, self.assumed[playerid] | fight[playerid])
            hindsight[playerid] = cards
        return hindsight, revealed


def assumed_cards(playerid, counts: Counter):
    """Stand-ins for hand cards known only from what a fight revealed."""
    cards = []
    for (content_id, golden), count in sorted(counts.items()):
        for _ in range(count):
            card = Action(None)
            card.task = TASK_GETROUNDGATHER
            card.action_type = EVENT_CREATECARD
            card.content_id = content_id
            card.playerid = playerid
            card.zone = 'Hand'
            card.slot = str(len(cards))
            card.is_golden = golden
            card.cardattack, card.cardhealth = (4, 4) if golden else (2, 2)
            card.cost = '4'
            card.subtypes = None
            card.counter = -1
            card.card_uid = None
            card.assumed = True
            card.attrs = ['cardattack', 'cardhealth', 'is_golden', 'slot', 'zone', 'cost', 'subtypes', 'counter',
                          'content_id', 'action_type']
            cards.append(card)
    return cards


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
    if ifs._offset > size:
        return True
    try:
        return bool(ifs._offset_file_inode) and ifs._offset_file_inode != os.stat(log).st_ino
    except OSError:
        return False


def run(queue: Queue, log=logfile, offset_file=offsetfile, stop=None):
    """Follow the game's log for as long as the tracker runs, putting an Update on `queue` for each thing that
    happens. `offset_file` and `stop` (a threading.Event that ends the loop) are there for the tests."""
    inbrawl = False
    current_round = None
    lastupdated = dict()
    prev_action = None
    updating_players = True
    last_hero_card = dict()
    last_player_info = dict()
    hands = HandTracker()
    reveals = RevealedHands()
    first_pass = True
    game_ids = GameIds()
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
                ifs._offset = 0
                ifs._rotated_logfile = None
                ifs._written_offset = None  # the offset file names the old log: rewrite it whatever we read
                inbrawl = False
                unsaved_offset = None
            elif unsaved_offset is not None and ifs._offset < unsaved_offset <= size:
                # The last pass couldn't save its position: carry on from where it stopped, not from the older
                # position in the file (or from the start, if there is no file).
                ifs._offset = unsaved_offset
                ifs._written_offset = None
            if ifs._offset == 0:
                # Reading a log from its start (a new log, or the offset file was deleted to reattach): number
                # its games from the start too, or a re-read gives every game a new id and a duplicate history row.
                game_ids = GameIds()
            if first_pass:
                first_pass = False
                try:
                    with open(log, 'rb') as f:
                        data = f.read()
                except OSError:
                    data = b''
                if ifs._offset > len(data):
                    ifs._offset = 0  # the game started a fresh log
                game_start = current_game_start(log, data)
                if 0 <= game_start < ifs._offset:
                    # Started (or restarted) mid-game: replay this game from its beginning so player,
                    # hero and board state are complete. Finished games are deduplicated by game id.
                    ifs._offset = game_start
                game_ids.replay(data, ifs._offset)
                del data
            for action in parse(ifs):
                try:
                    if action.task == TASK_NEWGAME:
                        action.session_id = game_ids.new_game(action.session_id)

                    if action.task == TASK_NEWGAME:
                        inbrawl = False
                        # A game that was left during the shop phase ends with player updates switched off, and
                        # the next game's players were then taken for health updates: no heroes, names or graph
                        # points until its first fight.
                        updating_players = True
                        current_round = None
                        hands.reset()
                        reveals.reset()
                        lastupdated = dict()
                        last_hero_card = dict()
                        last_player_info = dict()
                        queue.put(Update(JOB_NEWGAME, action))
                    elif action.task == TASK_ENDGAME:
                        queue.put(Update(JOB_ENDGAME, action))
                    else:
                        if not inbrawl:
                            hands.observe(action)
                            ended = reveals.observe(action)
                            if ended is not None:
                                queue.put(Update(JOB_HINDSIGHT, ended))
                        if not inbrawl and getattr(action, 'zone', None) == 'Hero':
                            last_hero_card[action.playerid] = action
                        elif action.task == TASK_ADDPLAYER:
                            last_player_info[action.playerid] = action

                        if action.task == TASK_HERODISCOVER:
                            queue.put(Update(JOB_HERODISCOVER, action))
                        elif action.task == TASK_ENDPLAYERUPDATES:
                            updating_players = False
                        elif inbrawl and action.action_type in COSMETIC_EVENTS:
                            pass
                        elif action.task == TASK_ADDPLAYER and not updating_players:
                            queue.put(Update(JOB_HEALTHUPDATE, action))
                        elif not inbrawl and action.task == TASK_ADDPLAYER and updating_players:
                            queue.put(Update(JOB_PLAYERINFO, action))
                        elif not inbrawl and action.task == TASK_GATHERIDS:
                            inbrawl = True
                            brawldt = dict()
                            character_slots = defaultdict(set)
                            brawldt[action.player1] = list()
                            brawldt[action.player2] = list()
                            lastupdated[action.player1] = current_round
                            lastupdated[action.player2] = current_round
                        elif inbrawl and action.task == TASK_GETROUNDGATHER:
                            board = brawldt.get(action.playerid)
                            if board is None:
                                # a card of a player who isn't in this fight (this used to end the thread)
                                logger.debug(f'Card for {action.playerid}, who is not in this brawl')
                            elif action.zone == 'Char':
                                if action.slot not in character_slots[action.playerid]:
                                    character_slots[action.playerid].add(action.slot)
                                    board.append(action)
                            else:
                                board.append(action)
                        elif inbrawl and action.task != TASK_GETROUNDGATHER:
                            add_missing_heroes(brawldt, last_hero_card, last_player_info)
                            hands.add_to(brawldt)
                            reveals.start_fight(brawldt)
                            queue.put(Update(JOB_BOARDINFO, brawldt))
                            inbrawl = False
                        elif action.task == TASK_GETROUND:
                            queue.put(Update(JOB_ROUNDINFO, action))
                            # The post-combat player snapshot follows the shop phase start. In ranked the
                            # turn timer (ENDCOMBAT) fires before it, but against bots it fires after, so
                            # re-arm player updates here too.
                            updating_players = True
                        elif action.task == TASK_ENDCOMBAT:
                            queue.put(Update(JOB_ENDCOMBAT, action))
                            updating_players = True
                        elif action.task == TASK_MATCHMAKING:
                            queue.put(Update(JOB_MATCHMAKING, action))
                        elif not inbrawl and action.task == TASK_UPDATECARD:
                            queue.put(Update(JOB_CARDUPDATE, action))
                        else:
                            pass

                    prev_action = action
                except Exception:
                    # skip the one event; the lines after it are still read
                    log_error_limited(f'handling {getattr(action, "task", None)}', 'Skipped a game event')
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
            game_ids = GameIds()
            first_pass = True
            time.sleep(1)
            continue
        time.sleep(0.05)


queue = Queue()