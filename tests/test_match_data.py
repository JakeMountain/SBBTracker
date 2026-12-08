"""The simulator's odds are saved with the fight they were for."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from types import SimpleNamespace  # noqa: E402

from sbbtracker.game import fill_last_result, record_fight_result  # noqa: E402
from sbbtracker.windows.main_windows import attach_sim_results, final_place  # noqa: E402


def brawl_complete(winner=None, loser=None, damage=0, won=False, lost=False):
    return SimpleNamespace(draw=winner is None, winner=winner, loser=loser, damage=damage, won=won, lost=lost)


class FightResultTest(unittest.TestCase):
    def test_results_are_from_your_side(self):
        combats = [{"Me        ": {}, "Them      ": {}, "round": 3}]
        record_fight_result(combats, brawl_complete("Them      ", "Me        ", 7, lost=True), 3)
        self.assertEqual((combats[0]["result"], combats[0]["damage"]), ("loss", 7))
        combats = [{"Me        ": {}, "Them      ": {}, "round": 3}]
        record_fight_result(combats, brawl_complete("Me        ", "Them      ", 4, won=True), 3)
        self.assertEqual((combats[0]["result"], combats[0]["damage"]), ("win", 4))
        combats = [{"Me        ": {}, "Them      ": {}, "round": 3}]
        record_fight_result(combats, brawl_complete(), 3)
        self.assertEqual((combats[0]["result"], combats[0]["damage"]), ("draw", 0))

    def test_a_result_never_lands_on_another_fight(self):
        combats = [{"Me        ": {}, "Them      ": {}, "round": 2}]
        record_fight_result(combats, brawl_complete("Me        ", "Them      ", 4, won=True), 3)  # round 3's
        record_fight_result(combats, brawl_complete("Me        ", "Other     ", 4, won=True), 2)  # other players
        self.assertNotIn("result", combats[0])
        record_fight_result([], brawl_complete(), 1)  # no fights seen: nothing to do

    def test_the_first_result_stands(self):
        combats = [{"Me        ": {}, "Them      ": {}, "round": 2}]
        record_fight_result(combats, brawl_complete("Me        ", "Them      ", 4, won=True), 2)
        record_fight_result(combats, brawl_complete(), 2)
        self.assertEqual(combats[0]["result"], "win")

    def test_a_missing_last_result_comes_from_the_placement(self):
        combats = [{"round": 1, "result": "win"}, {"round": 2}]
        fill_last_result(combats, "1", 12)
        self.assertEqual(combats[1]["result"], "win")
        combats = [{"round": 2}]
        fill_last_result(combats, "6", -3)
        self.assertEqual((combats[0]["result"], combats[0]["result-source"]), ("loss", "placement"))
        combats = [{"round": 2}]
        fill_last_result(combats, "3", 5)  # neither: unknown
        self.assertNotIn("result", combats[0])


class FinalPlaceTest(unittest.TestCase):
    def test_the_servers_placement_is_used_when_logged(self):
        self.assertEqual(final_place(SimpleNamespace(place="3", health=4, placement_logged=True)), "3")

    def test_older_logs_fall_back_to_health(self):
        self.assertEqual(final_place(SimpleNamespace(place="3", health=4, placement_logged=False)), "1")
        self.assertEqual(final_place(SimpleNamespace(place="3", health=-2)), "3")


class AttachSimResultsTest(unittest.TestCase):
    def test_odds_follow_the_round_not_the_position(self):
        # round 2's fight wasn't seen (e.g. the tracker was started late): round 3's odds must not land on round 4
        match = {"combat-info": [{"round": 1}, {"round": 3}, {"round": 4}]}
        attach_sim_results(match, {1: {"win-percent": 10}, 3: {"win-percent": 30}, 4: {"win-percent": 40}})
        self.assertEqual([c["sim-results"]["win-percent"] for c in match["combat-info"]], [10, 30, 40])

    def test_odds_for_a_fight_not_saved_are_dropped(self):
        match = {"combat-info": [{"round": 1}]}
        attach_sim_results(match, {0: {"win-percent": 5}, 2: {"error": "x"}})
        self.assertNotIn("sim-results", match["combat-info"][0])

    def test_a_match_without_fights(self):
        match = {}
        attach_sim_results(match, {1: {}})
        self.assertEqual(match, {})


if __name__ == "__main__":
    unittest.main()
