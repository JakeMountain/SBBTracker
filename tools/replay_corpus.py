"""
Replay every fight of the fight-replay corpus (tests/fixtures/logs/corpus) through the simulator and compare with
the baseline there (baseline.json): what each fight did when the baseline was last written. tests/test_replay_corpus.py
fails on a regression; this shows the whole picture.

    venv/Scripts/python tools/replay_corpus.py                 # the corpus against the baseline
    venv/Scripts/python tools/replay_corpus.py --update        # after a change you've checked: new baseline
    venv/Scripts/python tools/replay_corpus.py Player.log      # extra logs (raw or anonymized), listed, not compared

A fight that diverges is shown in full with: venv/Scripts/python tools/fight_replay.py <log> --fight N
To add a log to the corpus: tools/make_fixture_log.py <log> tests/fixtures/logs/corpus/<name>.log.gz --games 99,
read the result (nothing in it may identify anyone), then --update.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sbbtracker import replay_corpus as rc  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="*", type=Path, help="extra logs to replay (not compared with the baseline, "
                                                       "unless they are corpus files)")
    ap.add_argument("--update", action="store_true", help="write the corpus's results as the new baseline")
    ap.add_argument("--tries", type=int, default=5)
    a = ap.parse_args()
    corpus = rc.corpus_logs()
    current = rc.replay_logs(corpus, a.tries)
    baseline = json.loads(rc.BASELINE.read_text(encoding="utf-8")) if rc.BASELINE.exists() else {}
    print(f"corpus: {rc.summary(current)}")
    if a.update:
        rc.BASELINE.write_text(json.dumps(current, indent=1, sort_keys=False) + "\n", encoding="utf-8")
        print(f"wrote {rc.BASELINE}")
    else:
        regressions, improvements, changes = rc.compare(baseline, current)
        for title, items in (("regressions", regressions), ("improvements", improvements), ("other changes", changes)):
            if items:
                print(f"\n{title} against the baseline:")
                for _, was, now in items:
                    print(f"  now:  {rc.describe(now) if now else '(not in the logs any more)'}")
                    print(f"  was:  {rc.describe(was) if was else '(not in the baseline)'}")
        if not (regressions or improvements or changes):
            print("same as the baseline")
        for fight in (e for e in current.values() if e["status"] != "clean" or e.get("old_rules")):
            print(f"  {rc.describe(fight)}")
    extra = [p for p in a.logs if p.resolve() not in {c.resolve() for c in corpus}]
    if extra:
        wider = rc.replay_logs(extra, a.tries)
        print(f"\nextra logs: {rc.summary(wider)}")
        for e in wider.values():
            if e["status"] != "clean":
                print(f"  {rc.describe(e)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
