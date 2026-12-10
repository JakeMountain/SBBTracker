"""
Takes the people out of a game log, keeping everything the tracker and simulator need.

- Player names become "Me" (the local player) and "Player1", "Player2", ... in order of appearance. The same name
  gets the same pseudonym everywhere: in the 10-character references (`Mountain23<U>`), in the full names
  (`=='Mountain2360'==`), and in a match summary's player ids (anonymize_match).
- 32-hex account ids become a one-way hash, so the same player stays recognisable across games without being
  identifiable. Bot ids (`bot-3`) are kept: they are how practice games are recognised.
- The game server's IP becomes 0.0.0.0.
- The session ticket, SessionId and PlayFab id are hashed (log_sharing.redact).

Used for the committed test logs (tests/fixtures/logs) and for shared game logs. No Qt.
"""
import hashlib
import re

from sbbtracker.log_sharing import redact

REF_LENGTH = 10  # the log names players by the first 10 characters of their name, padded with spaces

# A player reference, ref<U or x>, and in a full player block also =='full name'==account id. The full name can
# hold apostrophes and spaces. (One pattern, one pass: a second pass would take the pseudonyms for new names.)
_PLAYER = re.compile(r"(?P<ref>.{10})<(?P<marker>[Ux])>"
                     r"(?:=='(?P<full>.*?)'==(?P<account>[0-9A-Fa-f]{32}|bot-\d+))?")
_SERVER_IP = re.compile(r"ServerIP:\S+")
_BLANK_REF = " " * REF_LENGTH


def hash_account(account: str) -> str:
    return hashlib.sha256(account.encode()).hexdigest()[:32].upper()


class Anonymizer:
    """Pseudonyms for one log (or one game). Reuse the same object for a game's log and its match summary."""

    def __init__(self):
        self.refs = {}  # 10-character reference -> pseudonym, padded to 10
        self.full_names = {}  # full name -> pseudonym
        self.others = 0

    def pseudonym(self, ref: str, local: bool) -> str:
        if ref == _BLANK_REF:  # a draw's "<?>" side, or a nameless reference: nothing to hide
            return ref
        if ref not in self.refs:
            if local:
                name = "Me"
            else:
                self.others += 1
                name = f"Player{self.others}"
            self.refs[ref] = name.ljust(REF_LENGTH)
        return self.refs[ref]

    def _player(self, match) -> str:
        new_ref = self.pseudonym(match["ref"], match["marker"] == "U")
        out = f"{new_ref}<{match['marker']}>"
        if match["full"] is not None:
            name = new_ref.strip()
            self.full_names[match["full"].strip()] = name
            account = match["account"]
            if not account.startswith("bot-"):
                account = hash_account(account)
            out += f"=='{name}'=={account}"
        return out

    def line(self, line: str) -> str:
        line = _PLAYER.sub(self._player, line)
        return _SERVER_IP.sub("ServerIP:0.0.0.0", line)

    def text(self, text: str) -> str:
        """A whole log, or part of one. Event lines are rewritten by pattern. Anywhere else, a full name already seen is
        replaced too (names of 4 characters or more, so a short name can't eat ordinary words, and never inside a
        longer word or a card reference, so a player named after a card or hero doesn't rename it)."""
        lines = [self.line(line) for line in redact(text).splitlines(keepends=True)]
        out = "".join(lines)
        for full, name in sorted(self.full_names.items(), key=lambda item: -len(item[0])):
            if len(full) >= 4:
                # (not a card or hero: a player called "Geppetto" must not rename Geppetto<38052887>. Card references
                # are a name and an 8-digit uid in angle brackets)
                out = re.sub(r"(?<!\w)" + re.escape(full) + r"(?!\w|<[0-9A-Fa-f]{8}>)", lambda _: name, out)
        return out

    def player_id(self, player_id: str) -> str:
        """A tracker player id (the 10-character reference) -> its pseudonym. Unknown ids are hashed."""
        if player_id in self.refs:
            return self.refs[player_id]
        return "anon-" + hashlib.sha256(player_id.encode()).hexdigest()[:8]

    def match(self, match_data: dict) -> dict:
        """A match summary (matches/*.json) with the same pseudonyms as the log. Call after text()."""
        out = dict(match_data)
        out.pop("display-name", None)
        if "player-id" in out:
            out["player-id"] = self.player_id(out["player-id"])
        out["combat-info"] = [
            {(self.player_id(key) if isinstance(value, dict) and key != "sim-results" else key): value
             for key, value in combat.items()}
            for combat in match_data.get("combat-info", [])
        ]
        out["players"] = [dict(player, **{"player-id": self.player_id(player.get("player-id", ""))})
                          for player in match_data.get("players", [])]
        return out


# Lines of a log worth keeping for a test fixture: the game's events, and the few others the parser reads.
FIXTURE_LINES = ("[RECV]", "REQUEST MATCHMAKER FOR", "Client disconnect")


def fixture(text: str) -> str:
    """A log cut down to what the parser reads, and anonymized: for tests/fixtures/logs."""
    kept = "".join(line for line in text.splitlines(keepends=True) if line.startswith(FIXTURE_LINES))
    return Anonymizer().text(kept)
