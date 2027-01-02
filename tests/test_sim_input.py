"""The tracker's own board -> simulator input conversion (sim_input.py)."""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser

FIXTURE = Path(__file__).parent.joinpath("fixtures", "logs", "ranked-2games.log.gz")
EXPECTED = Path(__file__).parent.joinpath("fixtures", "sim-input-ranked-2games.json")


def fixture_boards():
    log = Path(tempfile.mkdtemp()).joinpath("Player.log")
    log.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
    return [job.state for job in log_parser.replay(log) if job.job == log_parser.JOB_BOARDINFO]


class SimInputTest(unittest.TestCase):
    def test_a_recorded_games_boards(self):
        """Every board of the fixture log, as written down when it was compared with the conversion that the first
        simulator had of its own."""
        boards = json.loads(json.dumps([sim_input.to_sim_input(board) for board in fixture_boards()]))
        expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
        self.assertEqual(len(boards), len(expected))
        for index, (board, wanted) in enumerate(zip(boards, expected)):
            self.assertEqual(board, wanted, f"fight {index}")

    def test_the_boards_are_not_changed(self):
        boards = fixture_boards()[0]
        names = {player: [card.content_id for card in cards] for player, cards in boards.items()}
        sim_input.to_sim_input(boards)
        self.assertEqual({player: [card.content_id for card in cards] for player, cards in boards.items()}, names)


if __name__ == "__main__":
    unittest.main()
