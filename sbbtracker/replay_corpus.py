"""
The fight-replay corpus: anonymized game logs in tests/fixtures/logs/corpus, replayed through the simulator
(fight_replay.py) and compared with baseline.json, the status each fight had when the baseline was last written.
tests/test_replay_corpus.py fails on a regression; tools/replay_corpus.py shows the state and rewrites the baseline.
"""
from pathlib import Path

from sbbtracker import fight_replay as fr

CORPUS = Path(__file__).resolve().parents[1].joinpath("tests", "fixtures", "logs", "corpus")
BASELINE = CORPUS.joinpath("baseline.json")


def corpus_logs() -> list:
    return sorted(CORPUS.glob("*.log.gz"))


def key(file: str, index: int) -> str:
    return f"{file}#{index}"


def entry(replay) -> dict:
    """What the baseline keeps of one fight's replay."""
    out = {"file": replay.log, "index": replay.index, "round": replay.round, "status": replay.status}
    if replay.status == "skipped":
        out["reason"] = replay.reason
    if replay.old_rules:
        out["old_rules"] = replay.old_rules
    d = replay.divergence
    if d:
        out.update(step=d.step, aspect=d.aspect, cards=[fr.card_name(c) for c in d.cards[:4]])
    return out


def replay_logs(logs, tries: int = 5) -> dict:
    """key -> entry, for every fight in `logs`. A fight that raises is recorded as status 'error'."""
    out = {}
    for log in logs:
        for fight in fr.read_fights(log):
            try:
                e = entry(fr.replay_fight(fight, tries=tries))
            except Exception as ex:  # (a crash in the replay itself: a regression like any other)
                e = {"file": Path(log).name, "index": fight.index, "round": fight.round, "status": "error",
                     "reason": f"{type(ex).__name__}: {str(ex)[:80]}"}
            out[key(e["file"], e["index"])] = e
    return out


def describe(e: dict) -> str:
    where = f"step {e['step']} {e['aspect']}: {', '.join(e.get('cards', []))}" if "step" in e else e.get("reason", "")
    if e.get("old_rules"):
        where = f"with old rules: {', '.join(e['old_rules'])}"
    return f"{e['file']} fight {e['index']} (round {e['round']}): {e['status']} {where}".rstrip()


def rank(e: dict) -> tuple:
    """How far a fight replays: higher is better. Clean beats any divergence, which beats skipped or error."""
    if e["status"] == "clean":
        return (2, 0)
    if e["status"] == "diverged":
        return (1, e["step"])
    return (0, 0)


def compare(baseline: dict, current: dict) -> tuple:
    """(regressions, improvements, changes): lists of (key, was, now). Changes are fights that aren't in both or
    that moved without getting better or worse (a different aspect in the same step)."""
    regressions, improvements, changes = [], [], []
    for k in sorted(set(baseline) | set(current), key=lambda k: (k.split("#")[0], int(k.split("#")[1]))):
        was, now = baseline.get(k), current.get(k)
        if was is None or now is None:
            changes.append((k, was, now))
        elif rank(now) < rank(was):
            regressions.append((k, was, now))
        elif rank(now) > rank(was):
            improvements.append((k, was, now))
        elif any(was.get(f) != now.get(f) for f in ("status", "step", "aspect", "reason", "old_rules")):
            changes.append((k, was, now))
    return regressions, improvements, changes


def summary(current: dict) -> str:
    counts = {}
    for e in current.values():
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    old = sum(1 for e in current.values() if e.get("old_rules"))
    return f"{len(current)} fights: " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) \
        + (f" ({old} of the clean ones under rules the game has since changed)" if old else "")
