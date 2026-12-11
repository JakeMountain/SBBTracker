"""
Reads the results of a game from the game's own record file, `record_<guid>.txt` (docs/data-sources.md, section 2).

The game writes one per game and never deletes them, so they hold games the tracker wasn't running for. A file is a
one-line text preamble and then a binary stream of the actions the text log shows as `[RECV]` lines. Each action is
a 2-byte little-endian action id, an 8-byte timestamp (always 0 in client 0.74.16) and its fields: little-endian
int32s, strings as an int32 count of UTF-16 code units followed by the UTF-16LE text, card ids as 16-byte GUIDs.

Only three actions are read, and they are found by scanning for them rather than by parsing every action in turn:
most action layouts are undocumented and one wrong guess would lose the rest of the file. Each candidate is checked
strictly (field ranges, string lengths and characters, and that another action or the end of the file follows it),
so a match inside some other action's bytes is rejected.

- ActionConnectionInfo (0x01): SessionId, BuildId, ServerIP, CardDatabaseVersion, all strings.
- ActionAddPlayer (0x02): a player block (below).
- ActionEnterResultsPhase (0x13): your player block, then int32s unknown (0 so far), Placement, Dust, Rank (the MMR
  change, signed), Crowns, WinOfDay, unknown; then your final board, which isn't read.

A player block is int32s Health, Gold, XP, NextLevelXP, Level, Place, Wins, Treasures; an int16 alignment (0x7FFF for
none); the account id and the display name (strings); then a byte 1, the hero card's GUID and its int32 template id,
which is the UUID column of assets/CardFile.txt. The block has no "you" marker: the results phase is only sent for
your own player, which is how you are told apart.

No Qt or tracker state here: it is used by a background thread and the tests.
"""
import re
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional

PREAMBLE = re.compile(rb"ClientVersion:\[([^\]]*)\]\|TransportVersion:\[([^\]]*)\]\|CardDatabaseVersion:\[([^\]]*)\]")
# The transport version is the network protocol's: the binary layout follows it, whatever the client's own version.
# Only 0.16.9 (client 0.74.16) has been checked. Files from anything else are skipped rather than guessed at.
SUPPORTED_TRANSPORT_VERSIONS = {"0.16.9"}

ACTION_CONNECTION_INFO = 0x01
ACTION_ADD_PLAYER = 0x02
ACTION_ENTER_RESULTS_PHASE = 0x13
HIGHEST_ACTION_ID = 0x7F  # (0x25 is the highest seen in 0.74.16 files; a little room for ones not seen yet)

ACTION_HEADER = 2 + 8  # action id, timestamp
PLAYER_FIXED = 8 * 4 + 2  # the eight int32s and the alignment before the id string
MAX_STRING = 128
MAX_PLACEMENT = 128  # 8 in a normal lobby, more in SBB99

_PLAYER_ID = re.compile(r"[0-9A-Za-z_\-]{1,64}")  # 32 hex digits, or bot-N
_SESSION_ID = re.compile(r"[0-9A-Za-z-]{8,128}")  # (the original server's were GUIDs)

# A player block's id-string length sits at a fixed offset from its action id; this finds the places worth checking.
_PLAYER_ACTION = re.compile(rb"(?=[\x02\x13]\x00.{%d}[\x01-\x40]\x00\x00\x00)" % (8 + PLAYER_FIXED), re.DOTALL)
_CONNECTION_INFO = re.compile(rb"(?=\x01\x00.{8}[\x08-\x80]\x00\x00\x00)", re.DOTALL)


class RecordFileError(Exception):
    """The file can't be read: not a record file, or a format this reader doesn't know."""


class UnsupportedVersion(RecordFileError):
    pass


@dataclass
class PlayerBlock:
    player_id: str
    name: str
    health: int
    place: int
    level: int
    hero: int  # card template id
    hero_guid: bytes  # the hero card's GUID, which the card actions name it by
    end: int  # offset just past the block


@dataclass
class Results:
    player: PlayerBlock
    placement: int
    dust: int
    mmr: int
    crowns: int


@dataclass
class RecordGame:
    """What a record file says about its game. `placement` is None for a game that didn't finish (left, crashed,
    still being played)."""
    client_version: str
    transport_version: str
    session_ids: List[str] = field(default_factory=list)  # one per ActionConnectionInfo, in order
    build_id: Optional[str] = None
    players: Dict[str, str] = field(default_factory=dict)  # account id -> display name, in order of appearance
    first_heroes: Dict[str, int] = field(default_factory=dict)  # account id -> template id of their first hero
    my_id: Optional[str] = None
    starting_hero: Optional[int] = None
    ending_hero: Optional[int] = None
    placement: Optional[int] = None
    mmr: int = 0
    dust: int = 0
    crowns: int = 0

    @property
    def session_id(self) -> Optional[str]:
        return self.session_ids[0] if self.session_ids else None

    @property
    def finished(self) -> bool:
        return self.placement is not None and self.my_id is not None

    @property
    def bot_game(self) -> bool:
        """Practice games are against bots, whose ids are bot-N (the same test as live tracking)."""
        return any(player_id.startswith("bot-") for player_id in self.players)


class _Reader:
    def __init__(self, data: bytes):
        self.data = data

    def int32(self, offset):
        return struct.unpack_from("<i", self.data, offset)[0]

    def string(self, offset, pattern=None):
        """(text, offset past it), or None when this isn't a plausible string."""
        if offset + 4 > len(self.data):
            return None
        length = self.int32(offset)
        if not 0 <= length <= MAX_STRING or offset + 4 + 2 * length > len(self.data):
            return None
        try:
            text = self.data[offset + 4:offset + 4 + 2 * length].decode("utf-16-le")
        except UnicodeDecodeError:
            return None
        if any(ord(ch) < 32 for ch in text):
            return None
        if pattern is not None and not pattern.fullmatch(text):
            return None
        return text, offset + 4 + 2 * length

    def action_follows(self, offset):
        """True at the end of the data or where another action starts."""
        if offset == len(self.data):
            return True
        if offset + ACTION_HEADER > len(self.data):
            return False
        action_id = struct.unpack_from("<H", self.data, offset)[0]
        return 1 <= action_id <= HIGHEST_ACTION_ID

    def player_block(self, offset) -> Optional[PlayerBlock]:
        """The player block starting at `offset` (just past an action header), or None."""
        if offset + PLAYER_FIXED + 4 > len(self.data):
            return None
        health, gold, xp, next_xp, level, place, wins, treasures = struct.unpack_from("<8i", self.data, offset)
        if not (-1000 <= health <= 1000 and 0 <= gold <= 1000 and 0 <= xp <= 100 and 0 <= next_xp <= 100
                and 0 <= level <= 20 and 0 <= place <= MAX_PLACEMENT and 0 <= wins <= 1000 and 0 <= treasures <= 20):
            return None
        player_id = self.string(offset + PLAYER_FIXED, _PLAYER_ID)
        if player_id is None:
            return None
        player_id, offset = player_id
        name = self.string(offset)
        if name is None:
            return None
        name, offset = name
        if offset + 1 + 16 + 4 > len(self.data) or self.data[offset] != 1:
            return None
        hero = self.int32(offset + 1 + 16)
        if not 0 < hero < 1_000_000:
            return None
        return PlayerBlock(player_id, name, health, place, level, hero, self.data[offset + 1:offset + 1 + 16],
                           offset + 1 + 16 + 4)

    def add_player(self, offset) -> Optional[PlayerBlock]:
        block = self.player_block(offset + ACTION_HEADER)
        if block is None or not self.action_follows(block.end):
            return None
        return block

    def results(self, offset) -> Optional[Results]:
        block = self.player_block(offset + ACTION_HEADER)
        if block is None or block.end + 8 * 4 > len(self.data):
            return None
        _, placement, dust, mmr, crowns, _, _, board_size = struct.unpack_from("<8i", self.data, block.end)
        if not (1 <= placement <= MAX_PLACEMENT and 0 <= dust <= 100_000 and -10_000 <= mmr <= 10_000
                and 0 <= crowns <= 100_000 and 0 <= board_size <= 20):
            return None
        return Results(block, placement, dust, mmr, crowns)

    def connection_info(self, offset):
        """(session id, build id), or None."""
        offset += ACTION_HEADER
        session = self.string(offset, _SESSION_ID)
        if session is None:
            return None
        session, offset = session
        build = self.string(offset)
        if build is None:
            return None
        build, offset = build
        server = self.string(offset)
        if server is None:
            return None
        _, offset = server
        card_database = self.string(offset)
        if card_database is None or not self.action_follows(card_database[1]):
            return None
        return session, build


def read_preamble(data: bytes):
    """(client version, transport version, card database version, offset of the binary part)."""
    end = data.find(b"\n", 0, 1024)
    match = PREAMBLE.match(data, 0, end if end != -1 else 0)
    if end == -1 or not match:
        raise RecordFileError("no record file preamble")
    return match.group(1).decode("ascii", "replace"), match.group(2).decode("ascii", "replace"), \
        match.group(3).decode("ascii", "replace"), end + 1


def body_start(data: bytes) -> int:
    """Where the binary part starts, after checking the preamble's version. Raises RecordFileError."""
    client_version, transport_version, _, start = read_preamble(data)
    if transport_version not in SUPPORTED_TRANSPORT_VERSIONS:
        raise UnsupportedVersion(f"client {client_version}, transport {transport_version}")
    return start


def _body(data: bytes) -> bytes:
    return data[body_start(data):]


HEAD_SIZE = 4096  # enough for the preamble and the connection info


def read_session_id(head: bytes) -> str:
    """The SessionId of a record file, from its first HEAD_SIZE bytes. Raises RecordFileError."""
    info = _Reader(_body(head)).connection_info(0)
    if info is None:
        raise RecordFileError("doesn't start with a connection info")
    return info[0]


def parse(data: bytes) -> RecordGame:
    """The game in a record file's contents. Raises RecordFileError for a file that can't be read."""
    client_version, transport_version, _, _ = read_preamble(data)
    body = _body(data)
    reader = _Reader(body)
    game = RecordGame(client_version, transport_version)

    for match in _CONNECTION_INFO.finditer(body):
        info = reader.connection_info(match.start())
        if info is not None:
            game.session_ids.append(info[0])
            if game.build_id is None:
                game.build_id = info[1]
    if not game.session_ids or reader.connection_info(0) is None:
        raise RecordFileError("doesn't start with a connection info")

    results = None
    for match in _PLAYER_ACTION.finditer(body):
        offset = match.start()
        if body[offset] == ACTION_ADD_PLAYER:
            block = reader.add_player(offset)
            if block is not None:
                game.players.setdefault(block.player_id, block.name)
                game.first_heroes.setdefault(block.player_id, block.hero)
        else:
            found = reader.results(offset)
            if found is not None:
                results = found  # (the last one, should there be more than one)

    if results is not None:
        game.my_id = results.player.player_id
        game.players.setdefault(game.my_id, results.player.name)
        game.starting_hero = game.first_heroes.get(game.my_id, results.player.hero)
        game.ending_hero = results.player.hero
        game.placement = results.placement
        game.mmr = results.mmr
        game.dust = results.dust
        game.crowns = results.crowns
    return game


def read(path) -> RecordGame:
    with open(path, "rb") as f:
        return parse(f.read())
