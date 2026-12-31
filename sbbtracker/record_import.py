"""
Adds games the tracker didn't see to the match history, from the game's own record files (docs/data-sources.md,
section 2). It runs in the background at every start, and from Settings > Data > Reimport Stats.

Reading the files (find_games) is done off the UI thread; adding the games (add_games) is done on it, against the
history as it is then, so a game the log reader records meanwhile can't be added twice.

Which files were dealt with is remembered in record-import.json, so later starts only read new files, and a match
deleted from the history isn't brought back. (Nothing about the players is kept there: file names and outcomes.)

Game ids: the tracker gives a game the SessionId of its client launch, plus "-N" for the launch's later games
(log_parser.GameIds). A record file has the bare SessionId, so N is worked out by ordering the files of each SessionId
by time. If that disagrees with what the tracker recorded (it numbers ConnectionInfo lines in the log, and one
without a record file shifts it), the results are compared instead (is_duplicate).
"""
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Dict, List, Optional

import pandas as pd

from sbbtracker import paths
from sbbtracker.parsers import record_parser

# Raised when the reader learns to read more: files it gave up on (RETRIED outcomes) are read again.
READER_VERSION = 1
memory_file = paths.sbbtracker_folder.joinpath("record-import.json")

# What happened to a file. Each is remembered except a recent unfinished game (it may still be being played).
ADDED = "added"
DUPLICATE = "already in the history"
NOT_SAVED = "not saved (settings)"
TUTORIAL = "tutorial"
UNFINISHED = "unfinished"
UNREADABLE = "unreadable"
UNKNOWN_HERO = "unknown hero"
RETRIED = (UNREADABLE, UNKNOWN_HERO)
# A file not written to for this long won't be: the game it holds is over, finished or not.
SETTLED_AFTER = timedelta(days=1)

TUTORIAL_HERO = "SBB_HERO_TUTORIALHERO"

# the same values as stats (not imported from there: stats imports this module)
UNKNOWN_MODE = '-'
PRACTICE_MODE = 'Practice'
RANKED_MODE = 'Ranked'
SBB99_MODE = 'SBB99'


@dataclass
class FoundGame:
    """A record file and, when it holds a finished game, its result. `outcome` is set when it has none."""
    file: str  # the file's name
    time: datetime  # when it was last written: the end of the game (the file's own timestamps are all 0)
    match_id: Optional[str] = None
    session_id: Optional[str] = None  # the bare SessionId
    starting_hero: Optional[str] = None
    ending_hero: Optional[str] = None
    placement: Optional[int] = None
    mmr: int = 0
    mode: str = UNKNOWN_MODE
    outcome: Optional[str] = None
    account_id: Optional[str] = None  # whose game it is (the permanent account id), and their name then
    name: Optional[str] = None


@lru_cache(maxsize=1)
def _heroes() -> Dict[int, tuple]:
    """Card template id (the UUID column of CardFile.txt) -> (name, id) of every hero."""
    from sbbtracker.utils import asset_utils
    cards = asset_utils.cardfile_df
    heroes = cards[cards["Type"] == "Hero"]
    return {int(uuid): (name, card_id) for uuid, name, card_id in zip(heroes["UUID"], heroes["Name"], heroes["Id"])}


def hero_name(template_id) -> Optional[str]:
    hero = _heroes().get(template_id)
    if hero is None:
        return None
    return "Grandmother" if hero[0] == "Big Bad Wolf" else hero[0]  # (as PlayerStats.update_stats does)


def game_mode(game: record_parser.RecordGame) -> str:
    """The record file doesn't name the queue. Every other player a bot (bot-N) is practice; more than 8 players is
    SBB99; a change in MMR is ranked (ranked lobbies can have a bot or two filling in). Anything else could be a
    ranked game with no MMR change or a group lobby, which can't be told apart."""
    others = [player_id for player_id in game.players if player_id != game.my_id]
    if others and all(player_id.startswith("bot-") for player_id in others):
        return PRACTICE_MODE
    if len(game.players) > 8 or (game.placement or 0) > 8:
        return SBB99_MODE
    if game.mmr:
        return RANKED_MODE
    return UNKNOWN_MODE


def match_ids(sessions: Dict[str, tuple]) -> Dict[str, str]:
    """File name -> game id, from file name -> (SessionId, time): the files of a SessionId in time order get the
    SessionId, then SessionId-1, -2, ... (log_parser.GameIds: one ConnectionInfo per file, in every file seen)."""
    by_session = {}
    for name, (session_id, time) in sessions.items():
        by_session.setdefault(session_id, []).append((time, name))
    ids = {}
    for session_id, files in by_session.items():
        for index, (_, name) in enumerate(sorted(files)):
            ids[name] = session_id if index == 0 else f"{session_id}-{index}"
    return ids


def load_memory(path: Path = None) -> dict:
    path = path or memory_file
    try:
        with open(path, encoding="utf-8") as f:
            memory = json.load(f)
        if isinstance(memory.get("files"), dict):
            return memory
    except FileNotFoundError:
        pass
    except Exception:
        logging.exception("Couldn't read the record import memory; every record file will be checked again")
    return {"reader-version": READER_VERSION, "files": {}}


def save_memory(memory: dict, path: Path = None):
    path = Path(path or memory_file)
    with NamedTemporaryFile(delete=False, mode="w", encoding="utf-8", dir=str(path.parent), prefix="record-import-",
                            suffix=".tmp") as temp_file:
        json.dump(memory, temp_file, indent=1)
        temp_name = temp_file.name
    try:
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.remove(temp_name)


def needs_reading(name: str, memory: dict) -> bool:
    outcome = memory["files"].get(name)
    if outcome is None:
        return True
    return outcome in RETRIED and memory.get("reader-version", 0) < READER_VERSION


def read_game(path: Path, time: datetime, match_id: Optional[str], session_id: Optional[str],
              now: datetime) -> FoundGame:
    found = FoundGame(path.name, time, match_id, session_id)
    try:
        game = record_parser.read(path)
    except record_parser.UnsupportedVersion as e:
        logging.info(f"Skipped the record file {path.name}: a version this tracker can't read ({e})")
        found.outcome = UNREADABLE
        return found
    except (record_parser.RecordFileError, OSError) as e:
        logging.warning(f"Couldn't read the record file {path.name}: {e}")
        found.outcome = UNREADABLE
        return found
    found.account_id, found.name = game.my_id, game.players.get(game.my_id)
    if not game.finished or match_id is None:
        # (a game still being played is left to the log reader, and looked at again next time)
        found.outcome = UNFINISHED if now - time > SETTLED_AFTER else None
        return found
    my_hero = _heroes().get(game.ending_hero)
    if my_hero is not None and my_hero[1] == TUTORIAL_HERO:
        found.outcome = TUTORIAL
        return found
    found.starting_hero, found.ending_hero = hero_name(game.starting_hero), hero_name(game.ending_hero)
    if not found.starting_hero or not found.ending_hero:
        logging.warning(f"The record file {path.name} has a hero the card file doesn't know "
                        f"({game.starting_hero}, {game.ending_hero})")
        found.outcome = UNKNOWN_HERO
        return found
    found.placement, found.mmr, found.mode = game.placement, game.mmr, game_mode(game)
    return found


def find_games(folder: Path = None, memory: dict = None, everything=False, now: datetime = None,
               progress=None, current_session: Optional[str] = None) -> List[FoundGame]:
    """The record files in `folder` that haven't been dealt with (all of them when `everything`), read. Slow-ish
    (about 0.5 s for 60 files): run it off the UI thread. Files of `current_session` (the game's launch that
    Player.log holds: current_launch_session) are left alone, not even remembered: the log reader records those
    games, with their boards, and may not have got to them yet. They are imported at a start after the game's
    next launch, if the log reader didn't record them."""
    folder = Path(folder or paths.sbb_root)
    memory = load_memory() if memory is None else memory
    now = now or datetime.now()
    try:
        files = sorted(folder.glob("record_*.txt"))
    except OSError:
        return []
    # Every file's SessionId and time (just its first bytes), the ones already dealt with included: a game's
    # number counts the earlier games of its launch.
    sessions, times = {}, {}
    for path in files:
        try:
            times[path.name] = datetime.fromtimestamp(path.stat().st_mtime)
            with open(path, "rb") as f:
                sessions[path.name] = (record_parser.read_session_id(f.read(record_parser.HEAD_SIZE)),
                                       times[path.name])
        except (record_parser.RecordFileError, OSError):
            pass  # (no id: reported as unreadable below, if it's new)
    ids = match_ids(sessions)
    todo = [path for path in files if (everything or needs_reading(path.name, memory))
            and (current_session is None or sessions.get(path.name, (None,))[0] != current_session)]
    found = []
    for done, path in enumerate(todo, 1):
        time = times.get(path.name, now)
        found.append(read_game(path, time, ids.get(path.name), sessions.get(path.name, (None,))[0], now))
        if progress:
            progress(done, len(todo))
    return found


def read_all(folder: Path = None) -> List[FoundGame]:
    """Every record file, whatever was done with it before: for working out whose the matches already in the history
    are (accounts.work_out). Not for add_games, which would bring deleted matches back."""
    return find_games(folder, memory={"files": {}}, everything=True)


_SESSION_LINE = re.compile(rb"\[ActionConnectionInfo\] SessionId:([0-9A-Za-z\-]+)")


def current_launch_session(log: Path = None) -> Optional[str]:
    """The SessionId of the game launch Player.log holds (one per launch: log_parser.GameIds), or None."""
    try:
        with open(log or paths.logfile, "rb") as f:
            match = _SESSION_LINE.search(f.read())
    except OSError:
        return None
    return match.group(1).decode("ascii") if match else None


def is_duplicate(df: pd.DataFrame, game: FoundGame) -> Optional[int]:
    """The position of the history row that is this game, or None. The same id with the same result, or, as a
    safety net for numbering that differs from the tracker's: the same result (heroes and placement) a day or less
    apart in the same launch (an id that is the bare SessionId or starts with it and "-"), or on the same day for a
    row without an id."""
    if df.empty:
        return None
    ids = df["SessionId"].astype(str).str.strip()
    same_result = ((df["StartingHero"].astype(str) == game.starting_hero)
                   & (df["EndingHero"].astype(str) == game.ending_hero)
                   & (pd.to_numeric(df["Placement"], errors="coerce") == game.placement)).to_numpy()
    dates = pd.to_datetime(df["Timestamp"].astype(str).str[:10], errors="coerce")
    day = pd.Timestamp(game.time.date())
    same_day = (dates == day).to_numpy()
    near = ((dates - day).abs() <= pd.Timedelta(days=1)).to_numpy()
    same_launch = ((ids == game.session_id) | ids.str.startswith(game.session_id + "-")).to_numpy()
    no_id = (ids.str.len() < 8).to_numpy()
    for candidates in ((ids == game.match_id).to_numpy() & same_result, same_result & same_launch & near,
                       same_result & no_id & same_day):
        if candidates.any():
            return int(candidates.nonzero()[0][0])
    return None


def keeps(mode: str, options: dict) -> bool:
    """Whether a game of this mode is saved: the rules the log reader follows (SBBTracker.update_stats)."""
    if mode == SBB99_MODE:
        return options.get("track_sbb99", False)
    if mode == PRACTICE_MODE:
        return options.get("track_practice", False)
    if mode == UNKNOWN_MODE:
        # maybe a group lobby: ranked games almost always change MMR
        return not options.get("matchmaking_only", False)
    return True


def merge(df: pd.DataFrame, found: List[FoundGame], options: dict):
    """(the history with the new games in it, file name -> outcome, the games added). The history's rows keep
    their order; each new game goes in after the last row from no later than it, so the history stays in date
    order. Pure: no files or settings."""
    outcomes = {}
    new = []
    taken = set(df["SessionId"].astype(str))
    # when each row was played: a row matched to a record file has the file's time, others the start of their day
    keys = [d.to_pydatetime() if not pd.isna(d) else datetime.min
            for d in pd.to_datetime(df["Timestamp"].astype(str).str[:10], errors="coerce")]
    for game in sorted(found, key=lambda g: (g.time, g.file)):
        if game.outcome is not None:
            outcomes[game.file] = game.outcome
            continue
        if game.placement is None or game.match_id is None:
            continue  # a recent unfinished game: not remembered, so it is looked at again next time
        row = is_duplicate(df, game)
        if row is not None:
            outcomes[game.file] = DUPLICATE
            keys[row] = game.time
            continue
        if not keeps(game.mode, options):
            outcomes[game.file] = NOT_SAVED
            continue
        match_id = game.match_id
        if match_id in taken:
            # the tracker numbered this launch's games differently and gave the id to another game
            match_id = f"{match_id}-record"
        taken.add(match_id)
        new.append((game, match_id))
        outcomes[game.file] = ADDED
    if not new:
        return df, outcomes, []

    rows = []
    for game, match_id in new:
        position = max((i + 1 for i, key in enumerate(keys) if key <= game.time), default=0)
        rows.append((position, game.time, {
            "StartingHero": game.starting_hero, "EndingHero": game.ending_hero, "Placement": game.placement,
            "Timestamp": game.time.strftime("%Y-%m-%d"), "+/-MMR": game.mmr, "SessionId": match_id,
            "Mode": game.mode, "AccountId": game.account_id or ""}))
    rows.sort(key=lambda r: (r[0], r[1]))
    pieces, start = [], 0
    for position, _, row in rows:
        if position > start:
            pieces.append(df.iloc[start:position])
            start = position
        pieces.append(pd.DataFrame([row], columns=df.columns))
    pieces.append(df.iloc[start:])
    merged = pd.concat([piece for piece in pieces if not piece.empty], ignore_index=True)
    return merged, outcomes, [match_id for _, match_id in new]


def current_options() -> dict:
    from sbbtracker import settings
    return {"track_sbb99": settings.get(settings.track_sbb99), "track_practice": settings.get(settings.track_practice),
            "matchmaking_only": settings.get(settings.matchmaking_only)}


def add_games(player_stats, found: List[FoundGame], options: dict = None, memory_path: Path = None) -> List[str]:
    """Add the new games of `found` to the history (UI thread), save it once, and remember the files. Returns the
    ids of the games added."""
    outcomes, added = player_stats.import_matches(found, options or current_options())
    memory = load_memory(memory_path)
    memory["reader-version"] = READER_VERSION
    memory["files"].update(outcomes)
    try:
        save_memory(memory, memory_path)
    except Exception:
        logging.exception("Couldn't save the record import memory")
    if added:
        logging.info(f"Added {len(added)} games from the game's record files")
    return added
