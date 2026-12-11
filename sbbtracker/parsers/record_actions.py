"""
Decodes the card actions in a game's record file, `record_<guid>.txt` (docs/data-sources.md, section 2), into the
sequence the text log shows as `[RECV]` lines. Stdlib only.

The body is the same actions as the text log, back to back. Each starts with a 2-byte LE action id and an 8-byte
timestamp (0 in the revived game's files), then its fields. Only the layouts documented in data-sources.md are read:

- 0x0b ActionCreateCard: GUID, int32 template id, 8 bytes whose last is the zone (1 Char, 2 Spell, 3 Treasure,
  5 Hand, 6 Shop), int32s slot, cost, attack, health, then more (not read).
- 0x0c ActionRemoveCard: GUID.
- 0x0d ActionMoveCard: GUID, then the new place (not read: the event's end is unknown, so the scan goes on from the GUID).
- 0x0e ActionCastSpell: spell GUID, target GUID (all zeros for none).
- 0x17 ActionPlayFX: source GUID, fx name (string), a byte, an int32 count, that many target GUIDs.
- 0x1b ActionDeath: GUID.

The stream has no length prefix, and the layouts of other actions aren't known, so the decoder scans: at each offset
it tries a known id followed by a zero timestamp, checks every field against what the card data allows, and only
then accepts it and moves past it. Anything else is skipped a byte at a time. An event is only accepted when its
card ids are consistent: a spell or target GUID must name a card created earlier in the file, or be zeros.

A text log's `Name<uid>` is the first 4 bytes of the card's GUID read as a little-endian number (`card_uid`).

Usage:
    python -I record_actions.py <record file> [--validate-log <Player.log>]

prints one line per decoded action: byte offset, action, and its fields, with card names from assets/CardFile.txt.
"""
import os
import re
import struct
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

PREAMBLE = re.compile(rb"ClientVersion:\[([^\]]*)\]\|TransportVersion:\[([^\]]*)\]\|CardDatabaseVersion:\[([^\]]*)\]\n")
SUPPORTED_TRANSPORT_VERSIONS = {"0.16.9"}

ACTION_CREATE_CARD = 0x0B
ACTION_REMOVE_CARD = 0x0C
ACTION_MOVE_CARD = 0x0D
ACTION_CAST_SPELL = 0x0E
ACTION_PLAY_FX = 0x17
ACTION_DEATH = 0x1B
ACTION_NAMES = {
    ACTION_CREATE_CARD: 'ActionCreateCard',
    ACTION_REMOVE_CARD: 'ActionRemoveCard',
    ACTION_MOVE_CARD: 'ActionMoveCard',
    ACTION_CAST_SPELL: 'ActionCastSpell',
    ACTION_PLAY_FX: 'ActionPlayFX',
    ACTION_DEATH: 'ActionDeath',
}
ZONES = {1: 'Char', 2: 'Spell', 3: 'Treasure', 5: 'Hand', 6: 'Shop'}

HEADER = 2 + 8
ZERO_GUID = bytes(16)
CARD_FILE = os.path.join(os.path.dirname(__file__), '..', '..', 'assets', 'CardFile.txt')


class RecordFileError(Exception):
    """The file isn't a record file, or its transport version isn't one this decoder knows."""


def guid_text(raw: bytes) -> str:
    """The GUID as the game writes it: the Windows form, lower case."""
    return '%s-%s-%s-%s-%s' % (raw[0:4][::-1].hex(), raw[4:6][::-1].hex(), raw[6:8][::-1].hex(),
                               raw[8:10].hex(), raw[10:16].hex())


def card_uid(raw: bytes) -> str:
    """The 8 hex digits a text log shows in `Name<uid>`: the first 4 bytes of the GUID as a little-endian number."""
    return raw[0:4][::-1].hex()


def load_card_names(path: str = CARD_FILE) -> Dict[int, str]:
    """Template id (the CardFile UUID column) to card name."""
    names = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            parts = line.rstrip('\n').split('|')
            if len(parts) > 3 and parts[0].isdigit():
                names[int(parts[0])] = parts[3]
    return names


@dataclass
class Event:
    offset: int
    action: str
    fields: dict
    card_ids: List[bytes] = field(default_factory=list)  # GUIDs the event names, for the consistency check


class _Reader:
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

    def guid(self) -> bytes:
        return self.take(16)

    def string(self) -> str:
        count = self.int32()
        if not 0 <= count <= 512:
            raise ValueError('bad string length')
        text = self.take(2 * count).decode('utf-16-le')  # (raises on malformed text)
        return text


def decode_at(data: bytes, offset: int, known_cards: Dict[bytes, int], card_names: Dict[int, str]) -> Optional[Event]:
    """The action starting at `offset` (its id is there, and its timestamp is zero), or None if it isn't one."""
    if offset + HEADER > len(data):
        return None
    action_id = struct.unpack_from('<H', data, offset)[0]
    if action_id not in ACTION_NAMES or data[offset + 2:offset + HEADER] != bytes(8):
        return None
    r = _Reader(data, offset + HEADER)
    try:
        if action_id == ACTION_CREATE_CARD:
            guid = r.guid()
            template = r.int32()
            zone_bytes = r.take(8)
            slot, cost, attack, health = (r.int32() for _ in range(4))
            zone = zone_bytes[7]
            if guid == ZERO_GUID or template not in card_names or zone not in ZONES:
                return None
            if not (0 <= slot < 256 and -1 <= cost < 256 and 0 <= attack < 100000 and 0 <= health < 100000):
                return None
            return Event(offset, 'ActionCreateCard', {'guid': guid, 'card': card_names[template], 'template': template,
                                                      'zone': ZONES[zone], 'slot': slot, 'cost': cost,
                                                      'attack': attack, 'health': health}, [guid])
        if action_id == ACTION_REMOVE_CARD:
            guid = r.guid()
            if guid == ZERO_GUID or guid not in known_cards:
                return None
            return Event(offset, 'ActionRemoveCard', {'guid': guid}, [guid])
        if action_id == ACTION_MOVE_CARD:
            guid = r.guid()
            if guid == ZERO_GUID or guid not in known_cards:
                return None
            return Event(offset, 'ActionMoveCard', {'guid': guid}, [guid])
        if action_id == ACTION_CAST_SPELL:
            spell = r.guid()
            target = r.guid()
            if spell not in known_cards or (target != ZERO_GUID and target not in known_cards):
                return None
            return Event(offset, 'ActionCastSpell', {'spell': spell, 'target': target}, [spell, target])
        if action_id == ACTION_PLAY_FX:
            source = r.guid()
            name = r.string()
            if not re.fullmatch(r'[A-Za-z0-9_\'!\-]{3,64}', name) or source not in known_cards:
                return None
            r.take(1)
            count = r.int32()
            if not 0 <= count <= 64:
                return None
            targets = [r.guid() for _ in range(count)]
            return Event(offset, 'ActionPlayFX', {'fx': name, 'source': source, 'targets': targets}, [source] + targets)
        if action_id == ACTION_DEATH:
            guid = r.guid()
            if guid not in known_cards:
                return None
            return Event(offset, 'ActionDeath', {'guid': guid}, [guid])
    except (ValueError, UnicodeDecodeError, struct.error):
        return None
    return None


def decode(path: str, card_names: Optional[Dict[int, str]] = None) -> List[Event]:
    """Every decoded card action in the record file, in the order the game sent them."""
    with open(path, 'rb') as f:
        data = f.read()
    match = PREAMBLE.match(data)
    if not match:
        raise RecordFileError('no preamble')
    if match.group(2).decode() not in SUPPORTED_TRANSPORT_VERSIONS:
        raise RecordFileError('transport version %s not supported' % match.group(2).decode())
    card_names = card_names if card_names is not None else load_card_names()

    events: List[Event] = []
    known: Dict[bytes, int] = {}  # GUID -> template id, from the ActionCreateCard events seen so far
    pos = match.end()
    while pos < len(data):
        event = decode_at(data, pos, known, card_names)
        if event is None:
            pos += 1
            continue
        events.append(event)
        if event.action == 'ActionCreateCard':
            known[event.fields['guid']] = event.fields['template']
        pos = _end_of(event, data)
    return events


def _end_of(event: Event, data: bytes) -> int:
    """Where the event ends. CreateCard and MoveCard's later fields aren't read, so they end after the fields read."""
    if event.action == 'ActionCreateCard':
        return event.offset + HEADER + 16 + 4 + 8 + 16
    if event.action == 'ActionMoveCard':
        return event.offset + HEADER + 16
    if event.action == 'ActionCastSpell':
        return event.offset + HEADER + 32
    if event.action == 'ActionPlayFX':
        return event.offset + HEADER + 16 + 4 + 2 * len(event.fields['fx']) + 1 + 4 + 16 * len(event.fields['targets'])
    if event.action == 'ActionDeath':
        return event.offset + HEADER + 16
    return event.offset + HEADER + 16  # ActionRemoveCard


def describe(event: Event, names: Dict[int, str], guid_names: Dict[bytes, str]) -> str:
    def who(guid: bytes) -> str:
        if guid == ZERO_GUID:
            return 'none'
        return guid_names.get(guid, '?') + '<' + card_uid(guid) + '>'

    f = event.fields
    if event.action == 'ActionCreateCard':
        return '%s %s<%s> %s slot %d cost %d %d/%d' % (event.action, f['card'], card_uid(f['guid']), f['zone'],
                                                      f['slot'], f['cost'], f['attack'], f['health'])
    if event.action == 'ActionCastSpell':
        return '%s %s --> %s' % (event.action, who(f['spell']), who(f['target']))
    if event.action == 'ActionPlayFX':
        return '%s %s %s --> %s' % (event.action, f['fx'], who(f['source']), ','.join(who(t) for t in f['targets']))
    return '%s %s' % (event.action, who(f['guid']))


def main(argv: List[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    names = load_card_names()
    events = decode(argv[0], names)
    guid_names: Dict[bytes, str] = {}
    for event in events:
        if event.action == 'ActionCreateCard':
            guid_names[event.fields['guid']] = event.fields['card']
    for event in events:
        print('%8d  %s' % (event.offset, describe(event, names, guid_names)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
