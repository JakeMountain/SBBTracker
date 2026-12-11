"""
Decodes the card actions in a game's record file, `record_<guid>.txt` (docs/data-sources.md, section 2): the same
actions, in the same order, as the text log's `[RECV]` lines for that game. The tracker doesn't use it yet; it is
for reading games (fights included) that only a record file still has.

The body is a stream of actions with no length prefix. Each is a 2-byte LE action id, an 8-byte timestamp (always 0
in the revived game's files) and its fields. These are decoded:

- 0x02 ActionAddPlayer: a player block (record_parser), for its hero card's GUID. Your own hero is only ever named
  here: it gets no ActionCreateCard.
- 0x0b ActionCreateCard: GUID, int32 template id, 8 bytes whose last is the zone (1 Char, 2 Spell, 3 Treasure,
  4 Hero, 5 Hand, 6 Shop), int32s slot, cost, attack, health, then more (not read).
- 0x0c ActionRemoveCard: GUID.
- 0x0d ActionMoveCard: GUID, then the new place (not read).
- 0x0e ActionCastSpell: spell GUID, target GUID (all zeros for none).
- 0x17 ActionPlayFX: source GUID, fx name (string), a byte, an int32 count, that many target GUIDs.
- 0x1b ActionDeath: GUID.

Most other layouts aren't known, so the decoder scans: at each offset it tries a known id with a zero timestamp,
checks every field against what the card data allows, and only then accepts the action and moves past the fields it
read. Anything else is skipped a byte at a time. A GUID is accepted only once a card with it has been created (by
ActionCreateCard or a player block), which keeps the GUID-only actions from matching random bytes.

Checked in December 2026 against the text logs of 4 games (11,625 card actions): every action in the log was
decoded, in order, and nothing else. Files from the original servers (2023) give nothing: their timestamps are a
counter, not 0.

A text log's `Name<uid>` is the first 4 bytes of the card's GUID read as a little-endian number (`card_uid`).

Usage (from the repo root):
    python -m sbbtracker.parsers.record_actions <record file> [--validate-log <Player.log>]

prints one line per decoded action: byte offset, action and its fields, with card names from assets/CardFile.txt.
With --validate-log, it instead compares the actions with the log's game that matches best and prints any
difference; the exit code is 1 if there is one.
"""
import re
import struct
import sys
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from sbbtracker.parsers import record_parser
from sbbtracker.parsers.record_parser import RecordFileError, UnsupportedVersion  # noqa: F401  (raised by decode)

ACTION_ADD_PLAYER = record_parser.ACTION_ADD_PLAYER
ACTION_CREATE_CARD = 0x0B
ACTION_REMOVE_CARD = 0x0C
ACTION_MOVE_CARD = 0x0D
ACTION_CAST_SPELL = 0x0E
ACTION_PLAY_FX = 0x17
ACTION_DEATH = 0x1B
ACTION_NAMES = {
    ACTION_ADD_PLAYER: 'ActionAddPlayer',
    ACTION_CREATE_CARD: 'ActionCreateCard',
    ACTION_REMOVE_CARD: 'ActionRemoveCard',
    ACTION_MOVE_CARD: 'ActionMoveCard',
    ACTION_CAST_SPELL: 'ActionCastSpell',
    ACTION_PLAY_FX: 'ActionPlayFX',
    ACTION_DEATH: 'ActionDeath',
}
CARD_ACTIONS = frozenset(name for action_id, name in ACTION_NAMES.items() if action_id != ACTION_ADD_PLAYER)
ZONES = {1: 'Char', 2: 'Spell', 3: 'Treasure', 4: 'Hero', 5: 'Hand', 6: 'Shop'}

HEADER = record_parser.ACTION_HEADER
GUID = 16
ZERO_GUID = bytes(GUID)
CREATE_READ = GUID + 4 + 8 + 4 * 4  # the part of an ActionCreateCard that is read
MAX_FX_TARGETS = 64
_FX_NAME = re.compile(r"[A-Za-z0-9_'!\-]{3,64}")


def _card_file() -> Path:
    if getattr(sys, 'frozen', False):  # (as asset_utils.get_asset)
        return Path(sys._MEIPASS) / '..' / 'assets' / 'CardFile.txt'
    return Path(__file__).resolve().parents[2] / 'assets' / 'CardFile.txt'


def load_card_names(path=None) -> Dict[int, str]:
    """Template id (the UUID column of CardFile.txt) -> card name. Without pandas: asset_utils is heavy to import."""
    names = {}
    with open(path or _card_file(), encoding='utf-8', errors='replace') as f:
        for line in f:
            parts = line.rstrip('\n').split('|')
            if len(parts) > 3 and parts[0].isdigit():
                names.setdefault(int(parts[0]), parts[3])
    return names


def card_uid(guid: bytes) -> str:
    """The 8 hex digits a text log shows in `Name<uid>`: the first 4 bytes of the GUID as a little-endian number."""
    return guid[0:4][::-1].hex()


@dataclass
class Event:
    offset: int  # in the file
    end: int  # just past the fields that were read
    action: str
    fields: dict

    @property
    def card(self) -> bytes:
        """The GUID of the card the action is about (the one a text log names first)."""
        f = self.fields
        return f.get('guid') or f.get('spell') or f.get('source') or f['hero_guid']


class _Fields:
    def __init__(self, data: bytes, pos: int):
        self.data = data
        self.pos = pos

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise ValueError('past the end')
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def int32(self) -> int:
        return struct.unpack('<i', self.take(4))[0]

    def string(self) -> str:
        count = self.int32()
        if not 0 <= count <= 512:
            raise ValueError('bad string length')
        return self.take(2 * count).decode('utf-16-le')


def _decode_at(data: bytes, offset: int, players: record_parser._Reader, known: Dict[bytes, int],
               card_names: Dict[int, str]) -> Optional[Event]:
    """The action starting at `offset`, or None if there isn't one there."""
    if offset + HEADER > len(data):
        return None
    action_id = struct.unpack_from('<H', data, offset)[0]
    action = ACTION_NAMES.get(action_id)
    if action is None or data[offset + 2:offset + HEADER] != bytes(8):
        return None
    r = _Fields(data, offset + HEADER)

    def event(fields):
        return Event(offset, r.pos, action, fields)

    def known_guid(allow_zero=False):
        guid = r.take(GUID)
        if not (guid in known or (allow_zero and guid == ZERO_GUID)):
            raise ValueError('not a card created earlier')
        return guid

    try:
        if action_id == ACTION_ADD_PLAYER:
            block = players.add_player(offset)
            if block is None or block.hero_guid == ZERO_GUID:
                return None
            r.pos = block.end
            return event({'player': block.name, 'hero_guid': block.hero_guid, 'template': block.hero})
        if action_id == ACTION_CREATE_CARD:
            guid = r.take(GUID)
            template = r.int32()
            zone = r.take(8)[7]
            slot, cost, attack, health = (r.int32() for _ in range(4))
            if guid == ZERO_GUID or template not in card_names or zone not in ZONES:
                return None
            if not (0 <= slot < 256 and -1 <= cost < 256 and 0 <= attack < 100_000 and 0 <= health < 100_000):
                return None
            return event({'guid': guid, 'template': template, 'zone': ZONES[zone], 'slot': slot, 'cost': cost,
                          'attack': attack, 'health': health})
        if action_id in (ACTION_REMOVE_CARD, ACTION_MOVE_CARD, ACTION_DEATH):
            return event({'guid': known_guid()})
        if action_id == ACTION_CAST_SPELL:
            return event({'spell': known_guid(), 'target': known_guid(allow_zero=True)})
        if action_id == ACTION_PLAY_FX:
            source = known_guid()
            name = r.string()
            if not _FX_NAME.fullmatch(name):
                return None
            r.take(1)
            count = r.int32()
            if not 0 <= count <= MAX_FX_TARGETS:
                return None
            return event({'source': source, 'fx': name, 'targets': [r.take(GUID) for _ in range(count)]})
    except (ValueError, UnicodeDecodeError):
        return None
    return None


def decode(data: bytes, card_names: Optional[Dict[int, str]] = None) -> List[Event]:
    """Every decoded action in a record file's contents, in the order the game sent them. Raises RecordFileError
    (UnsupportedVersion for a transport version that hasn't been checked)."""
    pos = record_parser.body_start(data)
    card_names = load_card_names() if card_names is None else card_names
    players = record_parser._Reader(data)
    known: Dict[bytes, int] = {}  # GUID -> template id of every card created so far
    events: List[Event] = []
    while pos < len(data):
        event = _decode_at(data, pos, players, known, card_names)
        if event is None:
            pos += 1
            continue
        events.append(event)
        if event.action == 'ActionCreateCard':
            known[event.fields['guid']] = event.fields['template']
        elif event.action == 'ActionAddPlayer':
            known[event.fields['hero_guid']] = event.fields['template']
        pos = event.end
    return events


def read(path, card_names: Optional[Dict[int, str]] = None) -> List[Event]:
    with open(path, 'rb') as f:
        return decode(f.read(), card_names)


def describe(event: Event, card_names: Dict[int, str], templates: Dict[bytes, int]) -> str:
    def who(guid: bytes) -> str:
        if guid == ZERO_GUID:
            return 'none'
        return '%s<%s>' % (card_names.get(templates.get(guid), '?'), card_uid(guid))

    f = event.fields
    if event.action == 'ActionAddPlayer':
        return '%s %s hero %s' % (event.action, f['player'], who(f['hero_guid']))
    if event.action == 'ActionCreateCard':
        return '%s %s %s[%d] cost %d %d/%d' % (event.action, who(f['guid']), f['zone'], f['slot'], f['cost'],
                                              f['attack'], f['health'])
    if event.action == 'ActionCastSpell':
        return '%s %s --> %s' % (event.action, who(f['spell']), who(f['target']))
    if event.action == 'ActionPlayFX':
        return '%s %s %s --> %s' % (event.action, f['fx'], who(f['source']), ','.join(who(t) for t in f['targets']))
    return '%s %s' % (event.action, who(f['guid']))


# --- Checking against a text log ---

_LOG_ACTION = re.compile(r"\[RECV\] @\d+ \[(\w+)\] (?:\S+ )?[^<\s]*<([0-9a-f]{8})>")


def log_games(lines: Iterable[str]) -> List[List[Tuple[str, str, str]]]:
    """The card actions of each game in a text log, as (action, card uid, line): a game starts at each
    ActionConnectionInfo. The card is the one the line names first (an fx's source; its name comes before it)."""
    games: List[List[Tuple[str, str, str]]] = []
    for line in lines:
        if '[ActionConnectionInfo]' in line:
            games.append([])
            continue
        match = _LOG_ACTION.search(line)
        if match and match.group(1) in CARD_ACTIONS and games:
            games[-1].append((match.group(1), match.group(2), line.strip()))
    return games


def compare(events: List[Event], log_actions: List[Tuple[str, str, str]]) -> List[str]:
    """The differences between a record file's card actions and a log game's, one line each (none if they agree)."""
    mine = [(e.action, card_uid(e.card), 'record @%d' % e.offset) for e in events if e.action in CARD_ACTIONS]
    matcher = SequenceMatcher(None, [a[:2] for a in log_actions], [a[:2] for a in mine], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op != 'equal':
            out += ['log only:    ' + a[2] for a in log_actions[i1:i2]]
            out += ['record only: %s %s<%s>' % (a[2], a[0], a[1]) for a in mine[j1:j2]]
    return out


def validate(events: List[Event], log_path) -> Tuple[int, List[str]]:
    """(how many log actions matched, differences) against the game in the log that shares the most actions."""
    with open(log_path, encoding='utf-8', errors='replace') as f:
        games = log_games(f)
    uids = {card_uid(e.card) for e in events}
    best = max(games, key=lambda game: sum(uid in uids for _, uid, _ in game), default=[])
    differences = compare(events, best)
    return len(best) - sum(line.startswith('log only') for line in differences), differences


def main(argv: List[str]) -> int:
    validating = len(argv) == 3 and argv[1] == '--validate-log'
    if not (len(argv) == 1 or validating) or argv[0].startswith('-'):
        print(__doc__)
        return 2
    card_names = load_card_names()
    events = read(argv[0], card_names)
    if validating:
        matched, differences = validate(events, argv[2])
        for line in differences:
            print(line)
        print('%d log actions matched, %d differences' % (matched, len(differences)))
        return 1 if differences else 0
    templates: Dict[bytes, int] = {}
    for event in events:
        if event.action == 'ActionCreateCard':
            templates[event.fields['guid']] = event.fields['template']
        elif event.action == 'ActionAddPlayer':
            templates[event.fields['hero_guid']] = event.fields['template']
        print('%8d  %s' % (event.offset, describe(event, card_names, templates)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
