import hashlib
import logging
import os
import subprocess
import platform
import time
from pathlib import Path
from urllib.request import urlopen

import requests
from PySide6.QtCore import QThread, Signal
from packaging import version as vs

from sbbtracker.version import __version__

os_name = platform.system()

GITHUB_REPO = "JakeMountain/SBBTracker"
latest_release_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
releases_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
INSTALLER = "SBBTracker_installer.exe"


def beta_updates() -> bool:
    try:
        from sbbtracker import settings
        return bool(settings.get(settings.beta_updates))
    except Exception:
        return False


def newest(releases: list) -> dict:
    """The newest published release (pre-releases included), by version. Releases without the installer (like the
    card art one the build downloads) are not app releases and are skipped."""
    published = [release for release in releases if not release.get("draft") and release.get("tag_name")
                 and any(a.get("name") == INSTALLER for a in release.get("assets") or [])]
    if not published:
        raise ValueError("no release with an installer")

    def version_of(release):
        try:
            return vs.parse(release["tag_name"])
        except vs.InvalidVersion:
            return vs.parse("0")
    return max(published, key=version_of)


def latest_release(beta: bool = None) -> dict:
    """The release to update to: the latest full release, or with beta updates on, the newest release of any kind.
    (GitHub's releases/latest never returns a pre-release.)"""
    if beta is None:
        beta = beta_updates()
    if beta:
        return newest(requests.get(releases_url, params={"per_page": 30}, timeout=15).json())
    return requests.get(latest_release_url, timeout=15).json()


def check_for_update():
    """(whether a newer release exists, its release notes, whether GitHub could be asked at all)"""
    try:
        # (inside the try: with no network this raised, which ended the update thread for the session and made
        # the "Check for Updates" button do nothing)
        response = latest_release()
        tag = response["tag_name"]
        current_version = __version__.replace("v", "")
        update_available = vs.parse(tag) > vs.parse(current_version)
        return update_available, response.get("body") or "", True
    except Exception as e:
        logging.error(f"Couldn't check github for an update: {e!r}")
        return False, "Couldn't get patch notes", False


def check_updates():
    update_available, release_notes, _ = check_for_update()
    return update_available, release_notes


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


DOWNLOAD_TIMEOUT = 30  # seconds without any data before giving up
BLOCK_SIZE = 1 << 16


def download(url: str, destination: Path, progress_handler):
    """urlretrieve with a timeout, so a connection that stalls ends the download instead of leaving it waiting for
    good. `progress_handler` is called like urlretrieve's reporthook: (blocks so far, block size, total size)."""
    with urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response, open(destination, "wb") as file:
        total = int(response.headers.get("Content-Length") or -1)
        blocks = 0
        while True:
            block = response.read(BLOCK_SIZE)
            if not block:
                break
            file.write(block)
            blocks += 1
            progress_handler(blocks, BLOCK_SIZE, total)


def self_update(progress_handler) -> bool:
    """
    Download the latest release's installer, check it against the SHA-256 that GitHub publishes for the asset, and
    start it. Returns False, and runs nothing, if the download fails or its checksum doesn't match. (This catches
    corrupted or swapped downloads; it can't help if the release itself was published by someone else.)
    """
    try:
        response = latest_release()
        asset = next((a for a in response.get("assets", []) if a.get("name") == INSTALLER), None)
        if asset is None:
            logging.warning("Couldn't find the installer on the release page")
            return False
        expected = (asset.get("digest") or "").lower()
        if not expected.startswith("sha256:"):
            logging.error("The release doesn't publish a checksum for the installer; not installing it")
            return False
        download_folder = Path('/tmp') if os_name == "Linux" else Path(os.environ["LOCALAPPDATA"]).joinpath("Temp")
        destination = download_folder.joinpath(INSTALLER)
        download(asset["browser_download_url"], destination, progress_handler)
        actual = sha256_of(destination)
        if actual != expected[len("sha256:"):]:
            logging.error(f"Installer checksum mismatch: expected {expected}, got sha256:{actual}; not installing it")
            destination.unlink(missing_ok=True)
            return False
        subprocess.Popen([str(destination), "/SILENT", "/RESTARTAPPLICATIONS"])
        return True
    except Exception:
        logging.exception("Update failed")
        return False


class UpdateCheckThread(QThread):
    github_update = Signal(bool, str)

    def __init__(self, *args, **kwargs):
        super(UpdateCheckThread, self).__init__()
        self.args = args
        self.kwargs = kwargs

    def run(self):
        while True:
            try:
                update_available, release_notes = check_updates()
                if update_available:
                    self.github_update.emit(update_available, release_notes)
            except Exception:
                logging.exception("Update check failed")
            time.sleep(7200)  # Check for updates every 2 hours


class ManualCheckThread(QThread):
    """One update check, for the "Check for Updates" button: the request can take 15 seconds to give up, which is
    too long to hold the window."""
    checked = Signal(bool, str, bool)  # update available, release notes, whether GitHub could be asked

    def run(self):
        self.checked.emit(*check_for_update())


class InstallUpdateThread(QThread):
    """Downloads, checks and starts the installer. Off the UI thread: the download is the size of the whole
    tracker, and the window (and the overlay) was frozen between progress updates while it ran."""
    progress = Signal(int)  # percent downloaded
    done = Signal(bool)  # whether the installer was started

    def __init__(self):
        super().__init__()
        self.percent = -1

    def run(self):
        self.done.emit(self_update(self.report))

    def report(self, blocks, block_size, total_size):
        if total_size > 0:
            percent = min(100, blocks * block_size * 100 // total_size)
            if percent != self.percent:  # a few thousand blocks: only tell the window when the bar would move
                self.percent = percent
                self.progress.emit(percent)
