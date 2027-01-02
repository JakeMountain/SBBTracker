#!/usr/bin/env bash
# Release in two steps (main only takes changes through pull requests, and only admins can create v* tags).
# Git Bash, from the repo root:
#   ./scripts/release.sh patch      (or minor / major / a part bump-my-version knows)
#       tests, bumps sbbtracker/version.py on a release-bump branch, pushes it and opens a PR. Merge that PR.
#   ./scripts/release.sh tag
#       after the merge: tags origin/main's tip v<version> and pushes the tag.
# Pushing the tag makes GitHub Actions (.github/workflows/release.yml) test, build the installer and portable zip
# and create a DRAFT release; review it there, write the notes and publish. Nothing is built or published here.
# To build locally for a smoke test instead, run scripts/build-windows.ps1.
set -e
if [[ "$1" == "tag" ]]; then
    git fetch origin main
    version=$(git show origin/main:sbbtracker/version.py | sed -n 's/.*"\([^"]*\)".*/\1/p' | head -n1)
    git tag "v$version" origin/main
    git push origin "v$version"
    echo "Pushed v$version. Watch the build: gh run list --workflow release.yml"
    exit 0
fi
# the tracker's tests use the installed simulator: install the submodule's first
venv/Scripts/python -m pip install --no-deps ./sbbtracker/SBBBattleSim/rust/python
./scripts/test.sh
git fetch origin main
git switch -C release-bump origin/main  # (-C: last release's local branch may still be here)
venv/Scripts/bump-my-version bump "$1"
git push -u origin release-bump
gh pr create --base main --head release-bump --title "Release $(git log -1 --format=%s)" --body "Version bump. After merging, run ./scripts/release.sh tag."
