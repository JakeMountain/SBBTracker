#!/usr/bin/env bash
# All the tests: the tracker's (unittest), then the simulator's (pytest). Run from the repo root, in Git Bash on
# Windows or bash elsewhere. Exits non-zero if any test fails.
set -e
py=venv/Scripts/python
[ -x "$py" ] || py=venv/bin/python
"$py" -m unittest discover -s tests -t .
"$py" -m pytest sbbtracker/SBBBattleSim/tests -q -p no:cacheprovider --rootdir sbbtracker/SBBBattleSim
"$py" -m pytest sbbtracker/SBBBattleSim/rust/python/tests -q -p no:cacheprovider --rootdir sbbtracker/SBBBattleSim/rust/python
