"""The tracker's own board -> simulator input conversion gives what the simulator's old from_state gave, with ids."""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import tempfile
import unittest
from pathlib import Path

from sbbbattlesim import from_state

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser
from sbbtracker.utils import asset_utils

FIXTURE = Path(__file__).parent.joinpath("fixtures", "logs", "ranked-2games.log.gz")


def fixture_boards():
    log = Path(tempfile.mkdtemp()).joinpath("Player.log")
    log.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
    return [job.state for job in log_parser.replay(log) if job.job == log_parser.JOB_BOARDINFO]


class SimInputTest(unittest.TestCase):
    def test_same_as_the_simulators_from_state(self):
        boards = fixture_boards()
        self.assertGreater(len(boards), 10)
        for boards_of_fight in boards:
            ours = sim_input.to_sim_input(boards_of_fight)
            for data in ours.values():  # (what a fight showed of a player's "everywhere" bonuses: from_state is older)
                data.pop("everywhere", None)
            theirs = from_state(asset_utils.replace_template_ids(boards_of_fight))
            for data in theirs.values():  # (theirs passed an unset quest counter on, as -1)
                if "mihri_buff" in data:
                    data["mihri_buff"] = max(0, data["mihri_buff"])
            for data in ours.values():  # (from_state had no spell count; yours is now always given)
                data.pop("spells_cast", None)
            self.assertEqual(ours, theirs)

    def test_the_boards_are_not_changed(self):
        boards = fixture_boards()[0]
        names = {player: [card.content_id for card in cards] for player, cards in boards.items()}
        sim_input.to_sim_input(boards)
        self.assertEqual({player: [card.content_id for card in cards] for player, cards in boards.items()}, names)


if __name__ == "__main__":
    unittest.main()
