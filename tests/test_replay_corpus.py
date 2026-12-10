"""
Replays every fight of the corpus (tests/fixtures/logs/corpus: anonymized real game logs) through the simulator and
compares with baseline.json. A fight that replayed cleanly must still do so, and one that diverged must not diverge
earlier. Anything better than the baseline passes, with a note to update it. About 3 seconds.

After a simulator change that is right (or a log added): venv\\Scripts\\python tools\\replay_corpus.py --update
"""
import tests  # noqa: F401  (isolates APPDATA first)

import json
import unittest
import warnings

from sbbtracker import replay_corpus as rc

HINT = "see one in full: venv\\Scripts\\python tools\\fight_replay.py tests\\fixtures\\logs\\corpus\\<file> --fight <index>"


def clean(file="a.log.gz", index=0):
    return {"file": file, "index": index, "round": 1, "status": "clean"}


def diverged(step, file="a.log.gz", index=0, aspect="deaths"):
    return {"file": file, "index": index, "round": 1, "status": "diverged", "step": step, "aspect": aspect,
            "cards": ["Mimic"]}


def skipped(file="a.log.gz", index=0):
    return {"file": file, "index": index, "round": 1, "status": "skipped", "reason": "incomplete board"}


class CompareTest(unittest.TestCase):
    def compare(self, was, now):
        return [len(part) for part in rc.compare({"a.log.gz#0": was}, {"a.log.gz#0": now})]  # regressions, better, other

    def test_what_counts_as_a_regression(self):
        self.assertEqual(self.compare(clean(), diverged(3)), [1, 0, 0])
        self.assertEqual(self.compare(clean(), skipped()), [1, 0, 0])
        self.assertEqual(self.compare(clean(), {**skipped(), "status": "error"}), [1, 0, 0])
        self.assertEqual(self.compare(diverged(5), diverged(2)), [1, 0, 0])
        self.assertEqual(self.compare(diverged(5), skipped()), [1, 0, 0])

    def test_what_counts_as_better(self):
        self.assertEqual(self.compare(diverged(2), clean()), [0, 1, 0])
        self.assertEqual(self.compare(diverged(2), diverged(5)), [0, 1, 0])
        self.assertEqual(self.compare(skipped(), diverged(0)), [0, 1, 0])

    def test_no_change_and_neutral_changes(self):
        self.assertEqual(self.compare(clean(), clean()), [0, 0, 0])
        self.assertEqual(self.compare(diverged(2), diverged(2)), [0, 0, 0])
        self.assertEqual(self.compare(diverged(2), diverged(2, aspect="summons")), [0, 0, 1])
        self.assertEqual([len(p) for p in rc.compare({}, {"a.log.gz#0": clean()})], [0, 0, 1])  # a fight not in the baseline


class CorpusTest(unittest.TestCase):
    def test_the_corpus_has_not_regressed(self):
        self.assertTrue(rc.corpus_logs(), "no logs in tests/fixtures/logs/corpus")
        baseline = json.loads(rc.BASELINE.read_text(encoding="utf-8"))
        current = rc.replay_logs(rc.corpus_logs())
        regressions, improvements, changes = rc.compare(baseline, current)
        if regressions:
            lines = [f"{len(regressions)} of {len(current)} corpus fights regressed ({rc.summary(current)}):"]
            for _, was, now in regressions:
                lines.append(f"  {rc.describe(now)}")
                lines.append(f"      was: {rc.describe(was)}")
                lines.append(f"      fight_replay.py tests/fixtures/logs/corpus/{now['file']} --fight {now['index']}")
            lines.append(HINT)
            self.fail("\n".join(lines))
        if improvements or changes:
            message = (f"{len(improvements)} corpus fights got better, {len(changes)} others changed: run "
                       f"venv\\Scripts\\python tools\\replay_corpus.py --update to record it\n" +
                       "\n".join(f"  {rc.describe(now) if now else '(gone)'}  (was: {rc.describe(was) if was else 'new'})"
                                 for _, was, now in improvements + changes))
            print(message)
            warnings.warn(message)


if __name__ == "__main__":
    unittest.main()
