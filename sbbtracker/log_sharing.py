"""
Sharing game logs with the maintainer, for bug fixing and simulator calibration.

Two ways in, both off unless the user acts:
* "Share my game logs" (a setting): after each finished game, upload that game's part of Player.log and the
  tracker's match summary.
* "Send logs to the developer" / "Save logs for a bug report": the user sends or saves their log files once.

The game logs its session ticket and uses the same value as each game's SessionId. Before anything leaves the
machine, every ticket is replaced with a one-way hash, so games stay distinguishable but the ticket is never sent.
The same goes for the account's PlayFab id, which the game logs once at login (it is in a bug-report bundle, which
sends the whole log, but not in a single game's log, which starts after it). See docs/data-sources.md for what else
the log holds. The server is in server/log-upload.
"""
import copy
import gzip
import hashlib
import json
import logging
import re
import uuid
import zipfile
from pathlib import Path

import requests

from sbbtracker import paths, settings, version

UPLOAD_URL = "https://sbbtracker-logs.pages.dev/api/v1/upload"
PRIVACY_URL = "https://sbbtracker-logs.pages.dev/"
PART_SIZE = 1_400_000  # the server takes parts up to 1.5 MB

_TICKET = re.compile(r'(?:Session Ticket: |SessionId:|SessionID\[|PlayFabID: )(\w{16,})')
_CONNECTION = re.compile(rb'\[ActionConnectionInfo\] SessionId:(\w+)')


def client_id() -> str:
    """A random id for this install, so a user's uploads can be found and deleted on request."""
    cid = settings.get(settings.share_logs_client_id)
    if not cid:
        cid = str(uuid.uuid4())
        settings.set_(settings.share_logs_client_id, cid)
        settings.save()
    return cid


def anonymize(session_id: str) -> str:
    return "s" + hashlib.sha256(session_id.encode()).hexdigest()[:24]


def anonymize_game_id(game_id: str) -> str:
    """Game ids are a SessionId, plus "-N" for later games in the same launch."""
    base, sep, index = game_id.partition("-")
    return anonymize(base) + sep + index


def redact(text: str) -> str:
    for ticket in set(_TICKET.findall(text)):
        text = text.replace(ticket, anonymize(ticket))
    return text


def game_log(game_id: str, log: Path = None, redacted=True) -> str:
    """The part of Player.log for one game: from its ConnectionInfo line up to the next game's, redacted (unless
    `redacted` is False: for anonymize.Anonymizer, which redacts it itself)."""
    log = log or paths.logfile
    base, _, index = game_id.partition("-")
    wanted = int(index or 0)
    data = log.read_bytes()
    starts = [m.start() for m in _CONNECTION.finditer(data) if m.group(1).decode('ascii', 'replace') == base]
    if wanted >= len(starts):
        return ""
    # back up to the start of the line, and include the connection lines just before it (they hold the ticket)
    begin = data.rfind(b"\n", 0, starts[wanted]) + 1
    later = _CONNECTION.search(data, starts[wanted] + 1)
    end = data.rfind(b"\n", 0, later.start()) + 1 if later else len(data)
    text = data[begin:end].decode('utf-8', errors='replace')
    return redact(text) if redacted else text


def match_summary(match_data: dict) -> dict:
    summary = copy.deepcopy(match_data)
    summary.pop("display-name", None)
    summary["tracker-id"] = client_id()
    if "match-id" in summary:
        summary["match-id"] = anonymize_game_id(str(summary["match-id"]))
    return summary


def _post(kind: str, ref: str, name: str, payload: bytes):
    packed = gzip.compress(payload)
    parts = [packed[i:i + PART_SIZE] for i in range(0, len(packed), PART_SIZE)] or [packed]
    for number, part in enumerate(parts):
        headers = {
            "x-kind": kind, "x-client-id": client_id(), "x-ref": ref, "x-name": name,
            "x-tracker-version": version.__version__, "x-part": str(number), "x-parts": str(len(parts)),
            "content-type": "application/gzip",
        }
        for attempt in range(3):
            try:
                response = requests.post(UPLOAD_URL, data=part, headers=headers, timeout=60)
            except requests.RequestException:
                if attempt == 2:
                    raise
                continue
            if response.status_code == 429:
                # rate-limited: the server is fine, this upload just waits for another game (it used to raise here)
                logging.info("Log sharing is rate-limited; skipped this upload")
                return
            if response.status_code == 200:
                break
        response.raise_for_status()


def anonymized_game(match_data: dict, game_id: str, log: Path = None):
    """(match summary, game log) as they are sent: player names, account ids and the server IP replaced, the same
    way in both (sbbtracker/anonymize.py)."""
    from sbbtracker.anonymize import Anonymizer
    anonymizer = Anonymizer()
    text = anonymizer.text(game_log(game_id, log, redacted=False))  # first: it learns the names
    return anonymizer.match(match_summary(match_data)), text


def upload_game(match_data: dict, game_id: str):
    """Upload one finished game. Runs on a background thread; never raises."""
    try:
        ref = anonymize_game_id(game_id)
        summary, text = anonymized_game(match_data, game_id)
        _post("game", ref, "match.json", json.dumps(summary).encode())
        if text:
            _post("game", ref, "Player.log", text.encode())
        logging.info(f"Shared game {ref}")
    except Exception:
        logging.exception("Couldn't share the game log")


def bundle_files():
    """(name, path) of every log worth sending with a bug report."""
    candidates = [("Player.log", paths.logfile),
                  ("Player-prev.log", paths.logfile.with_name("Player-prev.log")),
                  ("sbbtracker.log", paths.sbbtracker_folder.joinpath("sbbtracker.log")),
                  ("sbbtracker-prev.log", paths.sbbtracker_folder.joinpath("sbbtracker-prev.log"))]
    return [(name, path) for name, path in candidates if path.exists()]


def bundle_text(path: Path) -> str:
    """A log file as it leaves the machine: redacted and anonymized (each file on its own)."""
    from sbbtracker.anonymize import Anonymizer
    return Anonymizer().text(path.read_text(encoding='utf-8', errors='replace'))


def send_bundle() -> str:
    """Upload the current logs. Returns the reference to quote when reporting the problem."""
    ref = "b-" + uuid.uuid4().hex[:8]
    for name, path in bundle_files():
        _post("bundle", ref, name, bundle_text(path).encode())
    return ref


def save_bundle(folder: Path) -> Path:
    """Write the current logs, redacted and anonymized, to a zip for attaching to a GitHub issue."""
    target = Path(folder).joinpath("SBBTracker-logs.zip")
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in bundle_files():
            archive.writestr(name, bundle_text(path))
    return target
