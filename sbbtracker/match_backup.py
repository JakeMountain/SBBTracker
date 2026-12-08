"""
A daily backup of the match files (`matches/*.json`, and the games' saved logs `matches/*.log.gz`), next to the daily backups of stats.csv (stats.backup_stats).

One zip per day in the backups folder, `matches_YYYY-MM-DD.zip`, holding every match file. The newest
`KEEP` zips are kept, like the stats backups. A zip is written under a temporary name and moved into place, so a
crash never leaves a half-written file as the day's backup. To restore: unzip into the `matches` folder (the history
index rebuilds itself when it sees the files changed).
"""
import logging
import os
import zipfile
from datetime import date
from pathlib import Path
from typing import Optional

from sbbtracker import game_logs, paths

KEEP = 7
PREFIX = "matches_"


def backup_matches(force=False, matches_dir: Optional[Path] = None, backup_dir: Optional[Path] = None):
    """Write today's zip of the match files unless it exists (or `force`). Returns the zip's path, or None when
    there was nothing to do or it failed (logged)."""
    matches_dir = Path(matches_dir or paths.matches_dir)
    backup_dir = Path(backup_dir or paths.backup_dir)
    target = backup_dir.joinpath(f"{PREFIX}{date.today().strftime('%Y-%m-%d')}.zip")
    if target.exists() and not force:
        return None
    files = sorted(matches_dir.glob("*.json")) + sorted(matches_dir.glob(f"*{game_logs.SUFFIX}"))
    if not files:
        return None
    temp = target.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                try:
                    archive.write(file, file.name)
                except FileNotFoundError:
                    pass  # deleted while we were zipping
        os.replace(temp, target)
    except Exception:
        logging.exception("Couldn't back up the match files")
        try:
            os.remove(temp)
        except OSError:
            pass
        if force:
            raise  # a caller about to delete files must know it has no backup
        return None
    prune(backup_dir)
    return target


def prune(backup_dir: Path, keep: int = KEEP):
    backups = sorted(Path(backup_dir).glob(f"{PREFIX}*.zip"))  # the date in the name sorts oldest first
    for old in backups[:-keep] if len(backups) > keep else []:
        try:
            os.remove(old)
        except OSError:
            logging.exception(f"Couldn't delete the old match backup {old.name}")
