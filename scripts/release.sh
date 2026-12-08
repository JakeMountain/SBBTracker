#!/usr/bin/env bash
# Start a release: test, bump sbbtracker/version.py (bumpversion commits and tags it), then push the tag.
# Git Bash, from the repo root, on main with everything merged:
#   ./scripts/release.sh patch      (or minor / major)
# Pushing the tag makes GitHub Actions (.github/workflows/release.yml) test, build the installer and portable zip
# and create a DRAFT release; review it there, write the notes and publish. Nothing is built or published here.
# To build locally for a smoke test instead, run scripts/build-windows.ps1.
set -e
# the tracker's tests use the installed simulator: install the submodule's first
venv/Scripts/python -m pip install --no-deps ./sbbtracker/SBBBattleSim
./scripts/test.sh
venv/Scripts/bumpversion "$1"
git push origin HEAD --follow-tags
echo "Pushed. Watch the build: gh run list --workflow release.yml"
