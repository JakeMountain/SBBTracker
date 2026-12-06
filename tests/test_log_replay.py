"""Replays the game's saved Player logs (when this machine has them) through the real log parser."""
import tests  # noqa: F401  (isolates APPDATA first)

import logging
import os
import queue
import threading
import time
import unittest
from pathlib import Path

from sbbtracker import paths
from sbbtracker.parsers import log_parser

LOGS = [path for path in (paths.sbb_root.joinpath("Player-prev.log"), paths.sbb_root.joinpath("Player.log"))
        if path.exists()]


class CountingHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@unittest.skipUnless(LOGS, "no saved Storybook Brawl logs on this machine")
class LogReplayTest(unittest.TestCase):
    def replay(self, log: Path):
        if paths.offsetfile.exists():
            os.remove(paths.offsetfile)
        updates = queue.Queue()
        threading.Thread(target=log_parser.run, args=(updates, str(log)), daemon=True).start()
        jobs = []
        while True:
            try:
                jobs.append(updates.get(timeout=3))
            except queue.Empty:
                return jobs

    def test_replay_saved_logs(self):
        handler = CountingHandler()
        handler.setLevel(logging.ERROR)
        logging.getLogger(log_parser.__name__).addHandler(handler)
        for log in LOGS:
            with self.subTest(log=log.name):
                data = log.read_bytes()
                if b"[ActionConnectionInfo]" not in data:
                    continue  # e.g. the game was just started: nothing to replay yet
                start = time.perf_counter()
                jobs = self.replay(log)
                elapsed = time.perf_counter() - start - 3  # minus the idle wait that ends the replay
                kinds = [job.job for job in jobs]
                games = data.count(b"[ActionConnectionInfo]")
                print(f"\n{log.name}: {len(data) / 1e6:.1f} MB, {games} games, {kinds.count(log_parser.JOB_BOARDINFO)}"
                      f" fights, {kinds.count(log_parser.JOB_ENDGAME)} finished, parsed in ~{elapsed:.1f}s")
                self.assertEqual(kinds.count(log_parser.JOB_NEWGAME), games)
                self.assertLessEqual(kinds.count(log_parser.JOB_ENDGAME), games)
                self.assertGreater(kinds.count(log_parser.JOB_BOARDINFO), 0)
                for job in jobs:
                    if job.job == log_parser.JOB_BOARDINFO:
                        self.assertEqual(len(job.state), 2)  # a fight has two boards
                        for board in job.state.values():
                            self.assertTrue(any(card.zone == "Hero" for card in board))
        self.assertEqual([r.getMessage() for r in handler.records], [], "lines the parser had to skip")


if __name__ == "__main__":
    unittest.main()
