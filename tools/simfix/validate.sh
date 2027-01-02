#!/usr/bin/env bash
# Everything a simulator fix must pass, in one command and a few lines of output. The checks don't
# depend on each other, so they run at the same time and print in the order below.
#
#   bash tools/simfix/validate.sh <simulator dir> [log to replay]
#   TRACKER=<tracker worktree> bash tools/simfix/validate.sh <simulator dir> [log]
#
# <simulator dir> is a checkout of SBBBattleSim (a worktree of the submodule, usually). TRACKER is the tracker
# checkout whose tools, tests and replay corpus are used (default: the one this script is in); give it when the fix
# changes the tracker too. The simulator's engine is built first (needs Rust), and imported from <simulator dir>, never the
# venv's installed copy.
#
# Prints:
#   - the simulator's tests (the game's rules, then the Python module's) and the Rust lints;
#   - the replay corpus against its baseline (tests/fixtures/logs/corpus; no clean fight may regress);
#   - simcheck: which of its fixed-seed boards give a different result than the simulator the fix started from
#     (the merge-base with the fork's main, with the tracker it started from, which makes the boards; made once and cached);
#   - the tracker's simulator-facing tests;
#   - with a log: its fights that diverge (tools/fight_replay.py).
# Output files go to $SIMFIX_OUT (default: a simfix folder in the system temp dir).
set -u
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
winpath() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }
sim=$(winpath "$(cd "$1" && pwd)")
tracker=$(winpath "${TRACKER:-$repo}")
main=$(winpath "$repo")
# The venv lives in the main checkout (worktrees have none); PY overrides.
home=$(cd "$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)/.." && pwd)
py=${PY:-$(winpath "$home")/venv/Scripts/python}; [ -x "$py" ] || py=$(winpath "$home")/venv/bin/python
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) sep=';' ;; *) sep=':' ;; esac
out=$(winpath "${SIMFIX_OUT:-${TMPDIR:-/tmp}/simfix}")
mkdir -p "$out"
export PYTHONWARNINGS=ignore PYTHONHASHSEED=0
built=$(winpath "$(PYTHONPATH= "$py" "$main/tools/build_engine.py" "$sim" 2>"$out/build.txt")") && [ -n "$built" ] ||
  { echo "== the engine doesn't build"; grep -A12 -E "^error" "$out/build.txt" | head -60; exit 1; }
export PYTHONPATH="$built$sep$sim$sep$tracker"

echo "== simulator from: $("$py" -c "import sbbfight,os;print(os.path.dirname(sbbfight.__file__))")   tracker from: $tracker"
sim_tests() {
echo "== simulator tests"
"$py" -m pytest "$sim/tests" -q -p no:cacheprovider --no-header --rootdir "$sim" 2>&1 | grep -E "passed|failed|error|FAILED|Error" | tail -6
"$py" -m pytest "$sim/rust/python/tests" -q -p no:cacheprovider --no-header --rootdir "$sim/rust/python" 2>&1 | grep -E "passed|failed|error|FAILED|Error" | tail -6
cargo fmt --manifest-path "$sim/rust/Cargo.toml" --all --check >/dev/null 2>&1 || echo "not formatted: cargo fmt --all"
cargo clippy --manifest-path "$sim/rust/Cargo.toml" --release --locked --all-targets -- -D warnings 2>&1 | grep -E "^(error|warning)" -A4 | head -12
}
corpus() {
echo "== replay corpus (against its baseline)"
"$py" "$tracker/tools/replay_corpus.py" 2>&1 | grep -v -E "^\s*$" | head -15
}
simcheck() {
base=$(git -C "$sim" merge-base HEAD origin/main 2>/dev/null || git -C "$sim" rev-parse HEAD)
echo "== simcheck (boards whose result changed since ${base:0:7})"
if ! git -C "$sim" cat-file -e "$base:rust" 2>/dev/null; then echo "${base:0:7} has no Rust engine to compare with"; return; fi
tbase=$(git -C "$tracker" merge-base HEAD origin/main 2>/dev/null || git -C "$tracker" rev-parse HEAD)
before="$out/simcheck-${base:0:12}-${tbase:0:12}.json"
if [ ! -f "$before" ]; then
  # (the old tracker too: the new one may tell the simulator things that the old simulator can't be told)
  git -C "$sim" worktree add -q --detach "$out/base-$base" "$base"
  git -C "$tracker" worktree add -q --detach "$out/tracker-$tbase" "$tbase"
  "$py" "$main/tools/build_engine.py" "$out/base-$base" >/dev/null 2>&1
  PYTHONPATH="$out/tracker-$tbase" "$py" "$out/tracker-$tbase/tools/simcheck/check.py" "$out/base-$base" "$before" 2>&1 >/dev/null | tail -3
  git -C "$sim" worktree remove --force "$out/base-$base"
  git -C "$tracker" worktree remove --force "$out/tracker-$tbase"
fi
name=$(basename "$sim")
"$py" "$main/tools/simcheck/check.py" "$sim" "$out/simcheck-$name.json" 2>&1 >/dev/null | tail -3
"$py" "$main/tools/simcheck/cmp.py" "$before" "$out/simcheck-$name.json" 2>&1 | tail -15
}
tracker_tests() {
echo "== tracker simulator-facing tests"
# (three groups of test files at once: every third file)
for i in 0 1 2; do
  "$py" -m pytest $(ls "$tracker"/tests/test_*.py | awk "NR % 3 == $i") -q -p no:cacheprovider --no-header \
    -k "sim or fight or trigger or replay or croc" 2>&1 | grep -E "passed|failed|error|FAILED" | tail -6 &
done
wait
}
replay_log() {
if [ $# -ge 2 ]; then
  echo "== fight_replay $2"
  "$py" "$tracker/tools/fight_replay.py" "$2" 2>&1 | grep -E "diverged|fights:" | head -20
fi
}

parts=$(mktemp -d)
checks="sim_tests corpus simcheck tracker_tests replay_log"
for check in $checks; do "$check" "$@" >"$parts/$check" 2>&1 & done
wait
for check in $checks; do cat "$parts/$check"; done
rm -rf "$parts"
