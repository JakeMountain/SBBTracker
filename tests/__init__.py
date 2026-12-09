"""
Tests. Run from the repo root with the venv's python:  python -m unittest discover -s tests -t .
(pytest finds them too.) Importing this package first points APPDATA at a throwaway folder, so nothing here
touches the real tracker's stats, settings or log offset.
"""
import faulthandler
import os
import tempfile

faulthandler.enable(all_threads=True)  # (a crash in Qt or a thread prints where it happened, not just an exit code)

_appdata = tempfile.mkdtemp(prefix="sbbtracker-tests-")
os.environ["APPDATA"] = _appdata
# pre-create it, or paths.py would copy a legacy ~/Documents/SBBTracker folder in
os.makedirs(os.path.join(_appdata, "SBBTracker"), exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
