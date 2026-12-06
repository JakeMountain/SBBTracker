import tests  # noqa: F401  (isolates APPDATA first)

import io
import unittest
from types import SimpleNamespace

from sbbtracker.parsers import log_parser
from sbbtracker.utils import asset_utils
from sbbtracker.utils.sim_summary import summarize_simulation


class UnknownCardTest(unittest.TestCase):
    def test_unknown_names_do_not_raise(self):
        self.assertEqual(asset_utils.get_card_name("SomeBrandNewHero"), "SomeBrandNewHero")
        self.assertEqual(asset_utils.get_card_content_id("SomeBrandNewHero"), "")
        self.assertEqual(asset_utils.get_card_name(None), "")
        asset_utils.get_card_path("SomeBrandNewHero")  # used while painting: must not raise either

    def test_known_names_and_skins(self):
        self.assertEqual(asset_utils.get_card_name("Gwen"), "Gwen")
        self.assertEqual(asset_utils.get_card_content_id("DragonMotherGwen"), asset_utils.get_card_content_id("Gwen"))


class ParserResilienceTest(unittest.TestCase):
    def test_bad_line_is_skipped_not_fatal(self):
        log = io.StringIO(
            "[RECV] @0 [ActionConnectionInfo] SessionId:abc BuildId:1\n"
            "[RECV] @0 [ActionAddPlayer] garbage that cannot be parsed\n"
            "[RECV] @0 [ActionEnterShopPhase] PlayerOne<U>=='Me'==glg1 --> PlayerTwo   =='You'==glg2 Round:3\n")
        tasks = [action.task for action in log_parser.parse(log)]
        self.assertEqual(tasks, [log_parser.TASK_NEWGAME, log_parser.TASK_GETROUND])

    def test_game_ids_number_repeat_sessions(self):
        ids = log_parser.GameIds()
        self.assertEqual([ids.new_game("s"), ids.new_game("s"), ids.new_game("t"), ids.new_game("t")],
                         ["s", "s-1", "t", "t-1"])


def fight(win_id, damage):
    return SimpleNamespace(win_id=win_id, damage=damage)


class SimSummaryTest(unittest.TestCase):
    def test_percentages_and_damage(self):
        results = [fight("me", 6)] * 6 + [fight(None, 0)] * 1 + [fight("them", 10)] * 3
        summary = summarize_simulation(results, "me")
        self.assertEqual((summary["win-percent"], summary["tie-percent"], summary["loss-percent"]), (60, 10, 30))
        self.assertEqual((summary["win-dmg"], summary["loss-dmg"]), (6, 10))
        self.assertNotIn("lethal-win-percent", summary)

    def test_lethal_odds(self):
        results = [fight("me", 4), fight("me", 9), fight("them", 12), fight("them", 3)]
        summary = summarize_simulation(results, "me", {"me": 12, "them": 9})
        self.assertEqual(summary["lethal-win-percent"], 25)   # the 9-damage win kills them
        self.assertEqual(summary["lethal-loss-percent"], 25)  # the 12-damage loss kills me

    def test_all_ties(self):
        summary = summarize_simulation([fight(None, 0)] * 4, "me", {"me": 5, "them": 5})
        self.assertEqual((summary["win-percent"], summary["tie-percent"], summary["loss-percent"]), (0, 100, 0))
        self.assertEqual((summary["lethal-win-percent"], summary["lethal-loss-percent"]), (0, 0))


class PortraitOrderTest(unittest.TestCase):
    def setUp(self):
        from sbbtracker.windows.overlays import order_places
        self.order = order_places

    def test_orders_by_place(self):
        places = list(range(8))
        player_places = {i: 8 - i for i in range(8)}
        self.assertEqual(self.order(places, player_places), [7, 6, 5, 4, 3, 2, 1, 0])

    def test_ties_keep_their_order_whatever_the_update_order(self):
        """Players 2 and 5 are tied for 3rd. The two update paths used to reorder them differently, so the hover
        for a portrait could show the other player's board."""
        base = {0: 1, 1: 2, 3: 4, 4: 5, 6: 6, 7: 7}
        first = self.order([0, 1, 2, 5, 3, 4, 6, 7], {**base, 2: 3, 5: 3})
        again = self.order(first, {**base, 5: 3, 2: 3})
        self.assertEqual(first, [0, 1, 2, 5, 3, 4, 6, 7])
        self.assertEqual(again, first)

    def test_always_a_permutation(self):
        import random
        rng = random.Random(4)
        places = list(range(8))
        for _ in range(500):
            player_places = {i: rng.randint(1, 8) for i in rng.sample(range(8), rng.randint(0, 8))}
            places = self.order(places, player_places)
            self.assertEqual(sorted(places), list(range(8)))
            ranks = [player_places[i] for i in places if i in player_places]
            self.assertEqual(ranks, sorted(ranks))


if __name__ == "__main__":
    unittest.main()
