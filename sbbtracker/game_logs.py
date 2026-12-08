"""
A copy of each finished game's log, kept so its fights stay replayable (sbbtracker/fight_replay.py) after the game
rotates Player.log away (it keeps only Player.log and Player-prev.log).

`matches/<game id>.log.gz` sits next to the match file `<game id>.json` and goes with it: deleted with the match, in
the daily match backup. It holds the game's lines the parser reads (the same filter as tests' fixture logs, see
anonymize.FIXTURE_LINES), with the session ticket hashed (log_sharing.redact) but player names left in, since it never
leaves the machine: log sharing cuts its own copy out of Player.log, and anything shown or sent from it (the fight
replay's report, "save fight for a test") is anonymized first. No Qt.
"""
import gzip
import logging
import os
from pathlib import Path
from typing import Optional

from sbbtracker import log_sharing, paths
from sbbtracker.anonymize import FIXTURE_LINES

SUFFIX = ".log.gz"


def log_path(game_id: str, matches_dir: Optional[Path] = None) -> Path:
    return Path(matches_dir or paths.matches_dir).joinpath(f"{str(game_id).strip()}{SUFFIX}")


def filtered(text: str) -> str:
    """The lines of a game's log worth keeping, line endings normalised."""
    return "".join(line + "\n" for line in text.splitlines() if line.startswith(FIXTURE_LINES))


def save_game_log(game_id: str, log: Optional[Path] = None, matches_dir: Optional[Path] = None) -> Optional[Path]:
    """Write the game's filtered log next to its match file. Returns the path, or None when the game isn't in the log
    (or it couldn't be written: logged, never raised: this runs after the game ended)."""
    try:
        text = filtered(log_sharing.game_log(game_id, log))
        if not text:
            return None
        target = log_path(game_id, matches_dir)
        temp = target.with_suffix(".tmp")  # (swapped in, so a crash leaves no half-written file)
        temp.write_bytes(gzip.compress(text.encode("utf-8"), mtime=0))
        os.replace(temp, target)
        return target
    except Exception:
        logging.exception("Couldn't save the game's log")
        return None


def delete_game_log(game_id: str, matches_dir: Optional[Path] = None):
    try:
        log_path(game_id, matches_dir).unlink()
    except FileNotFoundError:
        pass


def find_game_log(game_id: str, matches_dir: Optional[Path] = None, logs: Optional[list] = None) -> Optional[str]:
    """The text of a game's log: the saved copy, else the game's part of Player.log or Player-prev.log (`logs`
    replaces those two). None if it is in neither."""
    saved = log_path(game_id, matches_dir)
    if saved.exists():
        return gzip.decompress(saved.read_bytes()).decode("utf-8", errors="replace")
    for log in logs if logs is not None else [paths.logfile, paths.logfile.with_name("Player-prev.log")]:
        try:
            text = filtered(log_sharing.game_log(game_id, Path(log)))
        except (OSError, ValueError):  # (no such file, or not a game id)
            continue
        if text:
            return text
    return None


def latest_game_text(logs: Optional[list] = None) -> Optional[str]:
    """The filtered text of the newest game in Player.log (or Player-prev.log): the game in progress, for the fight
    replay of a game that hasn't ended (and so has no saved log yet). None if neither has a game."""
    for log in logs if logs is not None else [paths.logfile, paths.logfile.with_name("Player-prev.log")]:
        try:
            data = Path(log).read_bytes()
        except OSError:
            continue
        start = data.rfind(b"[RECV] @0 [ActionConnectionInfo]")
        if start != -1:
            text = filtered(log_sharing.redact(data[start:].decode("utf-8", errors="replace")))
            if text:
                return text
    return None
