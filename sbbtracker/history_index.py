"""
A SQLite index of the match history: a *derived* copy, never the source of truth.

`stats.csv` (one row per game) and `matches/<game id>.json` (the fights and boards of each game) stay
authoritative. `history.db`, in the same folder, is rebuilt from them whenever it is missing, its schema version
changed, or the sources no longer match what it was built from (a cheap signature of `stats.csv` and of every match
file's name, size and mtime). Deleting `history.db` is always safe. No Qt and no pandas at import time.

Why: the unit statistics (docs/specs/unit-stats.md) ask questions like "how often do I win with Mim on my board?" and
"where do I place with Mim on my final board?". Over 1,000 games that means parsing 35 MB of JSON per question. Here
they are one SQL query over `board_units`.

Tables (schema version `SCHEMA_VERSION`; a change rebuilds the whole file):

    meta        key, value                    (signatures of the sources the index was built from)
    matches     session_id (PK), starting_hero, ending_hero, placement, timestamp ("YYYY-MM-DD"), mmr, mode, queue,
                board_format (2 = SBB_ ids, hero level, tribes; 1 = the log's card names, no hero level; NULL = the
                game has no JSON), player_id, in_history (a stats.csv row exists), has_details (a readable JSON
                exists), tracker_version
    fights      session_id, fight_no (0-based order in the game), round, opponent_id, opponent_hero, opponent_hero_name,
                result ('win' / 'loss' / 'draw' from your side, NULL when unknown), result_source (NULL: recorded by
                the log; 'placement': the last fight, filled in from the placement; 'inferred': worked out here from the
                health history of a match saved without results, see fight_results.py), damage,
                win_pct, tie_pct, loss_pct (the simulator's odds, the ones luck is measured against:
                luck.known_odds; NULL without `sim-results`), opponent_kind ('player' or
                'ghost': already knocked out; recorded, or worked out from the health history),
                is_last (your last fight of the game: its board is the final board), hp_luck (the luck shown: the damage
                the simulator expected you to take minus what you took, see luck.py; NULL when unknown),
                expected_taken, hp_var (that expected damage, and the variance of hp_luck), luck (raw luck, -1...+1;
                NULL when the fight has no result or no simulator results), luck_basis ('margin': ranked by the
                damage dealt or taken; 'outcome': by win / draw / loss only, as for a fight saved without `margins`),
                health_luck (the real margin minus the simulator's average, in health; may be NULL on the outcome basis)
    boards      session_id, fight_no, side ('me' / 'opponent'), player_id, hero, hero_name, hero_level, json
                (the board exactly as saved)
    board_units session_id, fight_no, side, kind ('character' / 'treasure'), unit_id, unit_name (the display name;
                the same for both board formats), golden, position, attack, health, tier
    finals      session_id, player_id, side, fight_no, place (REAL: tied eliminations share the average place): the
                final board of every player whose board was seen late enough, yours included, for unit-stats Part 4
                ("what goes with this unit"). Its units are the `board_units` rows of (session_id, fight_no, side)

Matches whose JSON is missing or unreadable still get a `matches` row from stats.csv. A JSON file without a
stats.csv row (a match deleted from the history before its file was deleted too) is stored with `in_history = 0`:
every query leaves those out.

Threads: SQLite connections aren't shared between threads, so each thread gets its own (`HistoryIndex._conn`).
Writers take SQLite's write lock for the whole of a rebuild or a match, so the start-up rebuild and a game that ends
meanwhile can't interleave.

Nothing here may block or crash the tracker: the hooks called from stats.py (`on_match_saved`, `on_matches_imported`,
`on_match_deleted`, `on_history_cleared`, `on_stats_saved`) and `start_background_sync` log and swallow every error.
"""
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from sbbtracker import fight_results, game_logs, luck, paths

# 2: inferred results and opponent kinds, `finals`; 3: the luck of each fight; 4: odds and luck with what the fight showed;
# 5: HP luck
SCHEMA_VERSION = 5
DB_NAME = "history.db"
BOARD_FORMAT_LEGACY = 1  # a match saved without "board-format"
# The same as stats.UNCOUNTED_MODES (tests keep them equal). Not imported: stats pulls in pandas.
UNCOUNTED_MODES = ('Group', 'Other', 'Practice')
GROUP_MODES = ('Group', 'Other')
RESULTS = ('win', 'loss', 'draw')

_TABLES = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE matches (
    session_id TEXT PRIMARY KEY, starting_hero TEXT, ending_hero TEXT, placement INTEGER, timestamp TEXT, mmr REAL,
    mode TEXT, queue TEXT, board_format INTEGER, player_id TEXT, in_history INTEGER NOT NULL,
    has_details INTEGER NOT NULL, tracker_version TEXT);
CREATE TABLE fights (
    session_id TEXT NOT NULL, fight_no INTEGER NOT NULL, round INTEGER, opponent_id TEXT, opponent_hero TEXT,
    opponent_hero_name TEXT, result TEXT, result_source TEXT, damage INTEGER, win_pct REAL, tie_pct REAL,
    loss_pct REAL, opponent_kind TEXT, is_last INTEGER NOT NULL DEFAULT 0, luck REAL, luck_basis TEXT,
    health_luck REAL, hp_luck REAL, expected_taken REAL, hp_var REAL, PRIMARY KEY (session_id, fight_no));
CREATE TABLE boards (
    session_id TEXT NOT NULL, fight_no INTEGER NOT NULL, side TEXT NOT NULL, player_id TEXT, hero TEXT,
    hero_name TEXT, hero_level INTEGER, json TEXT NOT NULL, PRIMARY KEY (session_id, fight_no, side));
CREATE TABLE board_units (
    session_id TEXT NOT NULL, fight_no INTEGER NOT NULL, side TEXT NOT NULL, kind TEXT NOT NULL, unit_id TEXT,
    unit_name TEXT, golden INTEGER NOT NULL DEFAULT 0, position INTEGER, attack INTEGER, health INTEGER,
    tier INTEGER);
CREATE TABLE finals (
    session_id TEXT NOT NULL, player_id TEXT NOT NULL, side TEXT NOT NULL, fight_no INTEGER NOT NULL,
    place REAL NOT NULL, PRIMARY KEY (session_id, player_id));
CREATE INDEX board_units_unit ON board_units (unit_name, side, kind);
CREATE INDEX board_units_fight ON board_units (session_id, fight_no, side);
CREATE INDEX matches_mode ON matches (mode, timestamp);
"""
_DATA_TABLES = ("board_units", "boards", "finals", "fights", "matches", "meta")

_names = {}


def _load_names():
    """Display names by card id (SBB_...) and by the log's name (the display name without spaces)."""
    from sbbtracker.utils import asset_utils
    names = {}
    for log_name, data in asset_utils.content_id_lookup.items():
        names[log_name] = data["Name"]
        names[data["Id"]] = data["Name"]
    return names


def display_name(card_id) -> str:
    """The card's display name: the SBB_ id of a match saved since 4.21 ("SBB_CHARACTER_MEDUSA") and the log name
    of an older one ("Medusa") both give "Medusa". An unknown card keeps its id."""
    if not card_id:
        return ""
    card_id = str(card_id)
    if not _names:
        try:
            _names.update(_load_names())
        except Exception:
            logging.exception("history index: no card names")
            _names["?"] = "?"  # don't try again for every card
    return _names.get(card_id, card_id)


@dataclass
class BuildReport:
    matches: int = 0
    fights: int = 0
    boards: int = 0
    units: int = 0
    seconds: float = 0.0
    rebuilt: bool = False  # False: the index was already current
    skipped: dict = field(default_factory=dict)  # file name -> why it was left out of the index


def _int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _file_signature(path: Path):
    try:
        info = path.stat()
        return [info.st_size, info.st_mtime_ns]
    except OSError:
        return None


def _hash(value) -> str:
    return hashlib.sha1(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _parse_details(session_id: str, data) -> dict:
    """The rows for one match's JSON. Raises ValueError for a file that isn't a match."""
    if not isinstance(data, dict) or not isinstance(data.get("combat-info"), list):
        raise ValueError("no combat-info")
    player_id = str(data.get("player-id") or "").strip()
    placement = _int(data.get("placement"))
    healths = fight_results.player_healths(data)
    entries = []  # (combat, your board, opponent id, opponent board)
    for combat in data["combat-info"]:
        if not isinstance(combat, dict):
            continue
        mine, opponent_id, theirs = fight_results.fight_sides(combat, player_id)
        if mine is not None:  # a fight we can't place on a side isn't indexed
            entries.append((combat, mine, opponent_id, theirs))
    # a match saved with results has them (and its last fight's filled in from the placement); one saved without any
    # (before 4.21) gets them worked out from the health history
    inferred = []
    if not any(combat.get("result") in RESULTS for combat, *_ in entries):
        inferred = fight_results.infer_results(healths, player_id, [(opponent_id, _int(combat.get("round")))
                                                                    for combat, _, opponent_id, _ in entries],
                                               placement)
    fights, boards, units = [], [], []
    for fight_no, (combat, mine, opponent_id, theirs) in enumerate(entries):
        round_number = _int(combat.get("round"))
        sim = luck.known_odds(combat["sim-results"]) if isinstance(combat.get("sim-results"), dict) else {}
        hero = theirs.get("hero") if theirs else None
        result, source, damage = combat.get("result"), combat.get("result-source"), _int(combat.get("damage"))
        if result not in RESULTS:
            result = None
        guess = inferred[fight_no] if inferred else None
        if guess:
            result, source, damage = guess["result"], "inferred", guess["damage"]
        kind = combat.get("opponent-kind")
        if kind not in ("player", "ghost"):
            kind = "ghost" if fight_results.is_ghost(healths, opponent_id, round_number) else "player"
        fight_luck = luck.fight_luck(sim, result, damage)
        fights.append((session_id, fight_no, round_number, opponent_id, hero, display_name(hero) if hero else None,
                       result, source, damage, _float(sim.get("win-percent")), _float(sim.get("tie-percent")),
                       _float(sim.get("loss-percent")), kind,
                       fight_luck.luck if fight_luck else None, fight_luck.basis if fight_luck else None,
                       fight_luck.health_luck if fight_luck else None, fight_luck.hp if fight_luck else None,
                       fight_luck.expected_taken if fight_luck else None, fight_luck.hp_var if fight_luck else None))
        for side, name, board in (("me", player_id, mine), ("opponent", opponent_id, theirs)):
            if board is None:
                continue
            board_hero = board.get("hero")
            boards.append((session_id, fight_no, side, name, board_hero, display_name(board_hero),
                           _int(board.get("level"), 0), json.dumps(board, separators=(",", ":"))))
            for character in board.get("characters", []):
                if not isinstance(character, dict) or not character.get("id"):
                    continue
                units.append((session_id, fight_no, side, "character", character["id"],
                              display_name(character["id"]), 1 if character.get("golden") else 0,
                              _int(character.get("position")), _int(character.get("attack")),
                              _int(character.get("health")), _int(character.get("cost"))))
            for treasure in board.get("treasures", []):
                if isinstance(treasure, str) and treasure:
                    units.append((session_id, fight_no, side, "treasure", treasure, display_name(treasure), 0,
                                  None, None, None, None))
    last_fight = len(entries) - 1 if entries else None
    return {"fights": fights, "boards": boards, "units": units, "last_fight": last_fight,
            "finals": _finals(player_id, placement, healths, fights),
            "match": {"player_id": player_id, "board_format": _int(data.get("board-format"), BOARD_FORMAT_LEGACY),
                      "placement": placement, "mode": data.get("game-mode"),
                      "queue": data.get("queue"), "tracker_version": data.get("tracker-version")}}


# A player's last board counts as their final one if it was seen at most this many rounds before they were knocked
# out (or before the game ended, for those who outlasted you).
FINAL_BOARD_MAX_AGE = 2


def _finals(player_id, placement, healths, fights) -> list:
    """The `finals` rows: yours (the last fight's board, your placement) and each opponent's last board seen late
    enough, with their place from the order everyone was knocked out (fight_results.final_places)."""
    if not fights:
        return []
    rows = []
    if placement is not None:
        rows.append((fights[0][0], player_id, "me", len(fights) - 1, float(placement)))
    places = fight_results.final_places(healths, player_id, placement)
    game_end = max((fight[2] for fight in fights if fight[2] is not None), default=None)
    seen = {}  # opponent id -> (fight_no, round) of the fights, in order
    for fight in fights:
        if fight[3]:
            seen.setdefault(fight[3], []).append((fight[1], fight[2]))
    for opponent, place in places.items():
        if opponent == player_id or opponent not in seen:
            continue
        end = fight_results.elimination_round(healths, opponent)
        end = game_end if end is None else end
        if end is None:
            continue
        # the board of their last fight up to the round that knocked them out (a ghost's board is the same)
        candidates = [(fight_no, round_number) for fight_no, round_number in seen[opponent]
                      if round_number is not None and round_number <= end]
        if candidates and end - candidates[-1][1] <= FINAL_BOARD_MAX_AGE:
            rows.append((fights[0][0], opponent, "opponent", candidates[-1][0], place))
    return rows


class HistoryIndex:
    def __init__(self, db_path=None, stats_path=None, matches_dir=None):
        """Defaults are the tracker's own folder (read when the index is made, so tests can point `paths` elsewhere
        first)."""
        self.db_path = Path(db_path) if db_path else paths.sbbtracker_folder.joinpath(DB_NAME)
        self.stats_path = Path(stats_path) if stats_path else Path(paths.statsfile)
        self.matches_dir = Path(matches_dir) if matches_dir else Path(paths.matches_dir)
        self._local = threading.local()
        self._synced = False  # ensure_current has finished once: only then may signatures be refreshed
        self._ready = threading.Event()  # set with _synced, for readers that would rather wait than see half a build
        self.syncing = False  # start_background_sync is running (or ran): there is something to wait for

    # ----- connections and schema -----

    def _conn(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            try:
                con = self._open()
            except sqlite3.DatabaseError:
                # not a database (cut off or overwritten): it's only an index, so start again
                logging.exception("history.db is unreadable, recreating it")
                self._remove_db_files()
                con = self._open()
            self._local.con = con
        return con

    def _open(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            try:
                con.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
            except sqlite3.OperationalError:
                pass
            self._ensure_schema(con)
        except BaseException:
            con.close()
            raise
        return con

    def _ensure_schema(self, con):
        if con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
            return
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                           "AND name NOT LIKE 'sqlite_%'").fetchall():
                    con.execute(f'DROP TABLE "{name}"')
                for statement in _TABLES.split(";"):
                    if statement.strip():
                        con.execute(statement)
                con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise

    def _remove_db_files(self):
        self.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(self.db_path) + suffix)
            except OSError:
                pass

    def close(self):
        """Close this thread's connection."""
        con = getattr(self._local, "con", None)
        if con is not None:
            self._local.con = None
            con.close()

    def wait_until_current(self, timeout: float) -> bool:
        """Wait for the start-up sync (start_background_sync) to finish, for a reader that needs the whole history.
        False if it hadn't by `timeout` seconds (it failed). Returns at once when no sync was started."""
        if not self.syncing:
            return self._ready.is_set()
        return self._ready.wait(timeout)

    # ----- signatures -----

    def stats_signature(self) -> str:
        return _hash(_file_signature(self.stats_path))

    def matches_signature(self) -> str:
        files = []
        try:
            for path in self.matches_dir.glob("*.json"):
                signature = _file_signature(path)
                if signature:
                    files.append([path.name] + signature)
        except OSError:
            pass
        return _hash(sorted(files))

    def _store_signatures(self, con, stats_signature, matches_signature):
        con.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        [("stats_signature", stats_signature), ("matches_signature", matches_signature)])

    def _meta(self, key):
        row = self._conn().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def is_current(self) -> bool:
        return (self._meta("stats_signature") == self.stats_signature()
                and self._meta("matches_signature") == self.matches_signature())

    def refresh_signatures(self):
        """The sources changed by our own doing (a game saved, a match deleted) and the index changed with them."""
        if not self._synced:
            return  # the start-up check hasn't run: it must still see the difference
        self._store_signatures(self._conn(), self.stats_signature(), self.matches_signature())

    # ----- building -----

    def ensure_current(self) -> BuildReport:
        """Rebuild unless the index matches its sources. Meant for a background thread at start-up."""
        if self.is_current():
            self._synced = True
            self._ready.set()
            return BuildReport()
        return self.rebuild()

    def _read_stats_rows(self) -> list:
        """The match history, as PlayerStats reads it (with its fall-back to the newest readable backup)."""
        from sbbtracker import stats
        try:
            df = stats.read_stats_file(self.stats_path) if self.stats_path.exists() else None
        except Exception:
            logging.exception("history index: stats file unreadable, trying a backup")
            try:
                df = stats.load_newest_readable_backup()
            except Exception:
                df = None
        if df is None:
            return []
        df = stats.normalize_types(stats.fill_blanks(df))
        return df.to_dict("records")

    def rebuild(self) -> BuildReport:
        """Drop everything and rebuild it from stats.csv and matches/*.json, in one transaction."""
        start = time.perf_counter()
        report = BuildReport(rebuilt=True)
        # signatures first: a change while building then shows at the next start rather than going unnoticed
        stats_signature, matches_signature = self.stats_signature(), self.matches_signature()
        con = self._conn()
        con.execute("BEGIN IMMEDIATE")
        try:
            for table in _DATA_TABLES:
                con.execute(f"DELETE FROM {table}")
            rows = {}
            for row in self._read_stats_rows():
                session_id = str(row.get("SessionId") or "").strip()
                if session_id:
                    rows[session_id] = row
                else:
                    report.skipped["stats.csv row without a game id"] = "the row can't be linked to a match file"
            files = {}
            try:
                for path in self.matches_dir.glob("*.json"):
                    files[path.stem] = path
            except OSError:
                logging.exception("history index: can't list the matches folder")
            # (in the history's order, then files without a row: a match's rowid is the order its games were played in)
            for session_id in list(rows) + sorted(set(files) - set(rows)):
                details = None
                path = files.get(session_id)
                if path is not None:
                    try:
                        with open(path, encoding="utf-8") as file:
                            details = _parse_details(session_id, json.load(file))
                    except (ValueError, OSError) as error:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
                        report.skipped[path.name] = f"{type(error).__name__}: {error}"
                self._write_match(con, session_id, rows.get(session_id), details, path, report)
            self._store_signatures(con, stats_signature, matches_signature)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        report.seconds = time.perf_counter() - start
        self._synced = True
        self._ready.set()
        if report.skipped:
            shown = "; ".join(f"{name} ({why})" for name, why in list(report.skipped.items())[:5])
            logging.warning(f"history index: left out {len(report.skipped)} match file(s): {shown}")
        logging.info(f"history index rebuilt in {report.seconds:.2f}s: {report.matches} matches, "
                     f"{report.fights} fights, {report.boards} boards")
        return report

    def _write_match(self, con, session_id, row, details, path, report=None):
        """Replace everything stored for one match. Called inside a transaction."""
        info = details["match"] if details else {}
        if row is not None:
            timestamp = str(row.get("Timestamp") or "")[:10]
            values = (session_id, row.get("StartingHero"), row.get("EndingHero"), _int(row.get("Placement")),
                      timestamp, _float(row.get("+/-MMR")), row.get("Mode") or info.get("mode"))
        else:
            timestamp = ""
            if path is not None:
                try:
                    timestamp = time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))
                except OSError:
                    pass
            values = (session_id, None, None, info.get("placement"), timestamp, None, info.get("mode"))
        con.execute("DELETE FROM board_units WHERE session_id = ?", (session_id,))
        con.execute("DELETE FROM boards WHERE session_id = ?", (session_id,))
        con.execute("DELETE FROM fights WHERE session_id = ?", (session_id,))
        con.execute("DELETE FROM finals WHERE session_id = ?", (session_id,))
        con.execute("INSERT OR REPLACE INTO matches (session_id, starting_hero, ending_hero, placement, timestamp, mmr,"
                    " mode, queue, board_format, player_id, in_history, has_details, tracker_version)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values + (info.get("queue"), info.get("board_format"), info.get("player_id"),
                              1 if row is not None else 0, 1 if details else 0, info.get("tracker_version")))
        if report is not None:
            report.matches += 1
        if not details:
            return
        con.executemany("INSERT INTO fights (session_id, fight_no, round, opponent_id, opponent_hero,"
                        " opponent_hero_name, result, result_source, damage, win_pct, tie_pct, loss_pct,"
                        " opponent_kind, luck, luck_basis, health_luck, hp_luck, expected_taken, hp_var)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", details["fights"])
        if details["last_fight"] is not None:
            con.execute("UPDATE fights SET is_last = 1 WHERE session_id = ? AND fight_no = ?",
                        (session_id, details["last_fight"]))
        con.executemany("INSERT INTO boards (session_id, fight_no, side, player_id, hero, hero_name, hero_level, json)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", details["boards"])
        con.executemany("INSERT INTO finals (session_id, player_id, side, fight_no, place) VALUES (?, ?, ?, ?, ?)",
                        details["finals"])
        con.executemany("INSERT INTO board_units (session_id, fight_no, side, kind, unit_id, unit_name, golden,"
                        " position, attack, health, tier) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", details["units"])
        if report is not None:
            report.fights += len(details["fights"])
            report.boards += len(details["boards"])
            report.units += len(details["units"])

    # ----- incremental changes (one transaction each) -----

    def add_match(self, session_id: str, match_info: dict, stats_row: Optional[dict] = None):
        """A game was just saved: its stats.csv row (as a dict of the stats columns, or None) and its match JSON."""
        details = _parse_details(session_id, match_info)
        con = self._conn()
        con.execute("BEGIN IMMEDIATE")
        try:
            self._write_match(con, session_id, stats_row, details, self.matches_dir.joinpath(f"{session_id}.json"))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        self.refresh_signatures()

    def add_history_rows(self, rows: Iterable[dict]):
        """stats.csv rows that came without a match JSON: games imported from the game's record files
        (record_import). Stored with has_details = 0."""
        con = self._conn()
        con.execute("BEGIN IMMEDIATE")
        try:
            for row in rows:
                session_id = str(row.get("SessionId") or "").strip()
                if session_id:
                    self._write_match(con, session_id, row, None, None)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        self.refresh_signatures()

    def remove_match(self, session_id: str):
        con = self._conn()
        con.execute("BEGIN IMMEDIATE")
        try:
            for table in ("board_units", "boards", "finals", "fights", "matches"):
                con.execute(f"DELETE FROM {table} WHERE session_id = ?", (session_id,))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        self.refresh_signatures()

    def clear(self):
        con = self._conn()
        con.execute("BEGIN IMMEDIATE")
        try:
            for table in ("board_units", "boards", "finals", "fights", "matches"):
                con.execute(f"DELETE FROM {table}")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        self.refresh_signatures()

    # ----- queries -----
    # Shared parameters: `mode` None means every mode except practice and group games (like stats.ALL_MODES);
    # "Group" also matches the older "Other". `start` / `end` are "YYYY-MM-DD", inclusive. `session_ids`, when given,
    # limits the games to those (the tracker's "this session" filter). `golden` None counts a unit golden or not,
    # True only golden copies, False only plain ones; `split_golden` gives golden and plain copies a row each.
    # `min_board_format=2` leaves out games saved before 4.21, whose boards have no hero level and mostly no tribes.
    # A unit counts once per board, however many copies it has. Only your own board ("me") is queried (except in
    # `final_boards`); games deleted from the history never count.

    @staticmethod
    def _match_filter(mode, start, end, min_board_format, session_ids=None):
        clauses, args = ["m.in_history = 1"], []
        if mode is None:
            clauses.append(f"m.mode NOT IN ({','.join('?' * len(UNCOUNTED_MODES))})")
            args += UNCOUNTED_MODES
        elif mode in GROUP_MODES:
            clauses.append(f"m.mode IN ({','.join('?' * len(GROUP_MODES))})")
            args += GROUP_MODES
        else:
            clauses.append("m.mode = ?")
            args.append(mode)
        if start:
            clauses.append("m.timestamp >= ?")
            args.append(str(start)[:10])
        if end:
            clauses.append("m.timestamp <= ?")
            args.append(str(end)[:10])
        if min_board_format:
            clauses.append("m.board_format >= ?")
            args.append(min_board_format)
        if session_ids is not None:
            session_ids = list(session_ids)
            clauses.append(f"m.session_id IN ({','.join('?' * len(session_ids))})")
            args += session_ids
        return clauses, args

    @staticmethod
    def _unit_filter(unit, golden):
        clauses, args = ["bu.side = 'me'", "bu.kind = 'character'"], []
        if unit:
            clauses.append("bu.unit_name = ?")
            args.append(unit)
        if golden is not None:
            clauses.append("bu.golden = ?")
            args.append(1 if golden else 0)
        return clauses, args

    def fight_results_by_unit(self, unit: Optional[str] = None, *, mode=None, start=None, end=None, golden=None,
                              min_board_format=None, session_ids=None) -> list:
        """Unit-stats "fight win rate": for each unit (or just `unit`) on your board at the start of fights, the
        number of `fights`, `wins`, `losses`, `draws` and `win_rate` (wins / (wins + losses), None if neither).
        Fights with no result are left out. Most fights first."""
        result = []
        for row in self.fight_results_by_unit_round(unit, mode=mode, start=start, end=end, golden=golden,
                                                    min_board_format=min_board_format, session_ids=session_ids,
                                                    by_round=False):
            decided = row["wins"] + row["losses"]
            result.append(dict(row, win_rate=row["wins"] / decided if decided else None))
        return result

    def fight_results_by_unit_round(self, unit: Optional[str] = None, *, mode=None, start=None, end=None,
                                    golden=None, split_golden=False, min_board_format=None, session_ids=None,
                                    by_round=True) -> list:
        """The fight results of each unit (or just `unit`) as dicts of `unit`, `golden` (0 / 1 when split_golden),
        `round` (when by_round), `fights`, `wins`, `losses`, `draws`: the building block of the stage rates and of the
        "vs. your average" column. Most fights first."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        unit_clauses, unit_args = self._unit_filter(unit, golden)
        golden_column = ", bu.golden AS golden" if split_golden else ""
        group = ["u.unit_name"] + (["u.golden"] if split_golden else []) + (["f.round"] if by_round else [])
        rows = self._conn().execute(
            "SELECT u.unit_name AS unit" + (", u.golden AS golden" if split_golden else "")
            + (", f.round AS round" if by_round else "") + ", COUNT(*) AS fights, SUM(f.result = 'win') AS wins,"
            " SUM(f.result = 'loss') AS losses, SUM(f.result = 'draw') AS draws FROM"
            f" (SELECT DISTINCT bu.session_id, bu.fight_no, bu.unit_name{golden_column} FROM board_units bu"
            f"  WHERE {' AND '.join(unit_clauses)}) u"
            " JOIN fights f ON f.session_id = u.session_id AND f.fight_no = u.fight_no"
            " JOIN matches m ON m.session_id = u.session_id"
            f" WHERE f.result IS NOT NULL AND {' AND '.join(match_clauses)}"
            f" GROUP BY {', '.join(group)} ORDER BY fights DESC, unit", unit_args + match_args).fetchall()
        return [dict(row) for row in rows]

    def fight_results_by_round(self, *, mode=None, start=None, end=None, min_board_format=None,
                               session_ids=None) -> list:
        """Your results in every fight with one, by round: dicts of `round`, `wins`, `losses`, `draws`."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        rows = self._conn().execute(
            "SELECT f.round AS round, SUM(f.result = 'win') AS wins, SUM(f.result = 'loss') AS losses,"
            " SUM(f.result = 'draw') AS draws FROM fights f JOIN matches m ON m.session_id = f.session_id"
            f" WHERE f.result IS NOT NULL AND {' AND '.join(match_clauses)} GROUP BY f.round ORDER BY f.round",
            match_args).fetchall()
        return [dict(row) for row in rows]

    def fight_result_counts(self, *, mode=None, start=None, end=None, min_board_format=None,
                            session_ids=None) -> dict:
        """How many fights have a result: `recorded` (by the log, or filled in from the placement), `inferred` (from
        the health history), `games` that have any, and `fights` in all."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        row = self._conn().execute(
            "SELECT COUNT(*) AS fights, SUM(f.result IS NOT NULL AND f.result_source IS NOT 'inferred') AS recorded,"
            " SUM(f.result_source = 'inferred' AND f.result IS NOT NULL) AS inferred,"
            " COUNT(DISTINCT CASE WHEN f.result IS NOT NULL THEN f.session_id END) AS games FROM fights f"
            f" JOIN matches m ON m.session_id = f.session_id WHERE {' AND '.join(match_clauses)}",
            match_args).fetchone()
        return {key: row[key] or 0 for key in ("fights", "recorded", "inferred", "games")}

    def endgame_by_unit(self, unit: Optional[str] = None, *, mode=None, start=None, end=None, golden=None,
                        split_golden=False, min_board_format=None, session_ids=None) -> list:
        """Unit-stats "endgame AVP": for each unit (or just `unit`) on your final board, the number of `games`, the
        average placement `avp`, `top4` games and `wins` (first places). Most games first."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        unit_clauses, unit_args = self._unit_filter(unit, golden)
        golden_column = ", bu.golden AS golden" if split_golden else ""
        rows = self._conn().execute(
            "SELECT u.unit_name AS unit" + (", u.golden AS golden" if split_golden else "")
            + ", COUNT(*) AS games, AVG(m.placement) AS avp,"
            " SUM(m.placement <= 4) AS top4, SUM(m.placement = 1) AS wins FROM"
            f" (SELECT DISTINCT bu.session_id, bu.unit_name{golden_column} FROM board_units bu"
            "  JOIN fights f ON f.session_id = bu.session_id AND f.fight_no = bu.fight_no AND f.is_last = 1"
            f"  WHERE {' AND '.join(unit_clauses)}) u"
            " JOIN matches m ON m.session_id = u.session_id"
            f" WHERE m.placement IS NOT NULL AND {' AND '.join(match_clauses)}"
            f" GROUP BY u.unit_name{', u.golden' if split_golden else ''} ORDER BY games DESC, unit",
            unit_args + match_args).fetchall()
        return [dict(row) for row in rows]

    def games_with_unit_on_final_board(self, unit: str, *, mode=None, start=None, end=None, golden=None,
                                       min_board_format=None, session_ids=None) -> list:
        """The games (`session_id`, `placement`, `timestamp`, `ending_hero`), oldest first, whose final board has
        `unit`."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        unit_clauses, unit_args = self._unit_filter(unit, golden)
        rows = self._conn().execute(
            "SELECT m.session_id, m.placement, m.timestamp, m.ending_hero FROM matches m WHERE m.placement IS NOT NULL"
            f" AND {' AND '.join(match_clauses)} AND m.session_id IN"
            " (SELECT bu.session_id FROM board_units bu"
            "  JOIN fights f ON f.session_id = bu.session_id AND f.fight_no = bu.fight_no AND f.is_last = 1"
            f"  WHERE {' AND '.join(unit_clauses)}) ORDER BY m.timestamp, m.session_id", match_args + unit_args)
        return [dict(row) for row in rows.fetchall()]

    def final_boards(self, anchor: str, *, include_opponents=True, mode=None, start=None, end=None,
                     min_board_format=None, session_ids=None) -> list:
        """The final boards that have the character `anchor` (golden or not), yours and, with include_opponents, the
        opponents' you saw late enough (see `finals`), as dicts of `session_id`, `player_id`, `side`, `place` and
        `units` (the set of display names on the board). The building block of unit-stats Part 4."""
        match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        side = "" if include_opponents else " AND fi.side = 'me'"
        rows = self._conn().execute(
            "SELECT fi.session_id, fi.player_id, fi.side, fi.place, bu.unit_name FROM finals fi"
            " JOIN matches m ON m.session_id = fi.session_id"
            " JOIN board_units bu ON bu.session_id = fi.session_id AND bu.fight_no = fi.fight_no AND bu.side = fi.side"
            " AND bu.kind = 'character'"
            f" WHERE {' AND '.join(match_clauses)}{side} AND EXISTS (SELECT 1 FROM board_units a"
            "  WHERE a.session_id = fi.session_id AND a.fight_no = fi.fight_no AND a.side = fi.side"
            "  AND a.kind = 'character' AND a.unit_name = ?)", match_args + [anchor]).fetchall()
        boards = {}
        for row in rows:
            board = boards.setdefault((row["session_id"], row["player_id"]),
                                      {"session_id": row["session_id"], "player_id": row["player_id"],
                                       "side": row["side"], "place": row["place"], "units": set()})
            board["units"].add(row["unit_name"])
        return list(boards.values())

    def luck_fights(self, *, mode=None, start=None, end=None, min_board_format=None, session_ids=None,
                    any_mode=False) -> list:
        """Every fight with a luck (it has a result and the simulator's results), oldest game first, as dicts of
        `session_id`, `fight_no`, `round`, `timestamp`, `hero` (yours), `opponent_hero`, `win_pct`, `tie_pct`, `loss_pct`,
        `result`, `result_source`, `damage`, `luck`, `luck_basis`, `health_luck`, `hp_luck`, `expected_taken` and `hp_var`.
        `any_mode`: practice and group games count too (for asking about one game)."""
        if any_mode:
            match_clauses, match_args = ["m.in_history = 1"], []
            if session_ids is not None:
                session_ids = list(session_ids)
                match_clauses.append(f"m.session_id IN ({','.join('?' * len(session_ids))})")
                match_args += session_ids
        else:
            match_clauses, match_args = self._match_filter(mode, start, end, min_board_format, session_ids)
        rows = self._conn().execute(
            "SELECT f.session_id AS session_id, f.fight_no AS fight_no, f.round AS round, m.timestamp AS timestamp,"
            " COALESCE(m.ending_hero, m.starting_hero) AS hero, f.opponent_hero_name AS opponent_hero,"
            " f.win_pct AS win_pct, f.tie_pct AS tie_pct, f.loss_pct AS loss_pct, f.result AS result,"
            " f.result_source AS result_source, f.damage AS damage, f.luck AS luck, f.luck_basis AS luck_basis,"
            " f.health_luck AS health_luck, f.hp_luck AS hp_luck, f.expected_taken AS expected_taken,"
            " f.hp_var AS hp_var FROM fights f JOIN matches m ON m.session_id = f.session_id"
            f" WHERE f.luck IS NOT NULL AND {' AND '.join(match_clauses)}"
            " ORDER BY m.timestamp, m.rowid, f.fight_no", match_args).fetchall()
        return [dict(row) for row in rows]

    def game_luck(self, session_ids=None) -> dict:
        """The HP luck and the number of fights of each game (`session_id` -> (HP, fights)); games without any fight
        with an HP luck aren't listed. For Match History."""
        clause, args = "", []
        if session_ids is not None:
            session_ids = list(session_ids)
            clause = f" AND f.session_id IN ({','.join('?' * len(session_ids))})"
            args = session_ids
        rows = self._conn().execute(
            "SELECT f.session_id AS session_id, SUM(f.hp_luck) AS hp, COUNT(*) AS fights FROM fights f"
            f" WHERE f.hp_luck IS NOT NULL{clause} GROUP BY f.session_id", args).fetchall()
        return {row["session_id"]: (row["hp"], row["fights"]) for row in rows}

    def counts(self) -> dict:
        con = self._conn()
        return {table: con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("matches", "fights", "boards", "board_units", "finals")}


# ----- the tracker's index, and the hooks stats.py calls -----

_default = None
_default_lock = threading.Lock()


def default_index() -> HistoryIndex:
    """The index of the tracker's own folder (a new one if `paths` was pointed somewhere else, as tests do)."""
    global _default
    with _default_lock:
        wanted = (paths.sbbtracker_folder.joinpath(DB_NAME), Path(paths.statsfile), Path(paths.matches_dir))
        if _default is None or (_default.db_path, _default.stats_path, _default.matches_dir) != wanted:
            _default = HistoryIndex(*wanted)
        return _default


def start_background_sync():
    """At start-up: back up the match files, then make the index current, both off the UI thread. Never raises."""
    def run():
        try:
            from sbbtracker import match_backup
            match_backup.backup_matches()
        except Exception:
            logging.exception("Couldn't back up the match files")
        try:
            default_index().ensure_current()
        except Exception:
            logging.exception("Couldn't build the history index")

    try:
        default_index().syncing = True
        threading.Thread(target=run, name="history-index", daemon=True).start()
    except Exception:
        logging.exception("Couldn't start the history index")


def on_match_saved(session_id, match_info, stats_row=None):
    try:
        default_index().add_match(session_id, match_info, stats_row)
    except Exception:
        logging.exception("Couldn't add the match to the history index")


def on_matches_imported(stats_rows):
    """Games were added to stats.csv without match files (record_import): index their rows."""
    try:
        default_index().add_history_rows(stats_rows)
    except Exception:
        logging.exception("Couldn't add the imported matches to the history index")


def on_match_deleted(session_id):
    """A match was deleted from the history: its file and saved log go (a copy is in the daily backup) and so does
    its index entry."""
    try:
        if session_id and str(session_id).strip():
            try:
                paths.matches_dir.joinpath(f"{str(session_id).strip()}.json").unlink()
            except FileNotFoundError:
                pass
            game_logs.delete_game_log(session_id)
        default_index().remove_match(str(session_id).strip())
    except Exception:
        logging.exception("Couldn't remove the match from the history index")


def on_history_cleared(session_ids: Iterable = ()):
    """All the stats were deleted. The match files of those games are deleted too, after a fresh backup of them
    (nothing is deleted if the backup fails)."""
    try:
        from sbbtracker import match_backup
        match_backup.backup_matches(force=True)
        for session_id in session_ids:
            session_id = str(session_id).strip()
            if session_id:
                try:
                    paths.matches_dir.joinpath(f"{session_id}.json").unlink()
                except FileNotFoundError:
                    pass
                game_logs.delete_game_log(session_id)
        default_index().clear()
    except Exception:
        logging.exception("Couldn't clear the history index")


def on_stats_saved():
    """stats.csv was just written by us."""
    try:
        default_index().refresh_signatures()
    except Exception:
        logging.exception("Couldn't update the history index's signature")
