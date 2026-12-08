#!/usr/bin/env bash
# Test, bump the version and build the Windows installer and portable zip. Git Bash, from the repo root:
#   ./scripts/release.sh patch      (or minor / major)
# Stops at the first failure. (It used to carry on and build after failing tests: `exit $?` exited with the status
# of the `[[ ]]` test, which was 0.) Publishing the GitHub release is still done by hand.
set -e
# the tracker's tests and the build both use the installed simulator: install the submodule's first
venv/Scripts/python -m pip install --no-deps ./sbbtracker/SBBBattleSim
./scripts/test.sh
venv/Scripts/bumpversion "$1"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build-windows.ps1
