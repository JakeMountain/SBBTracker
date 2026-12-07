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

    def test_ties_go_to_more_gold_then_seat(self):
        """The game's order for players on the same health, as seen in screenshots (issue #1). Indices are seats:
        the order players first appear in the log. Keeping the tracker's previous order instead showed one tied
        player's board on the other's portrait."""
        # 2026-12-07, round 8: Merlin (seat 5) and Jack's Giant (seat 6) both on 35 health and 9 gold
        places = {5: 1, 6: 1, 0: 3, 4: 4, 7: 5, 1: 6, 3: 7, 2: 8}
        gold = {5: 9, 6: 9, 0: 9, 4: 1, 7: 1, 1: 1, 3: 2, 2: 0}
        self.assertEqual(self.order(list(range(8)), places, gold), [5, 6, 0, 4, 7, 1, 3, 2])
        # whatever order the tracker had them in before
        self.assertEqual(self.order([6, 5, 0, 4, 7, 1, 3, 2], places, gold), [5, 6, 0, 4, 7, 1, 3, 2])
        # the same tie with more gold on the later seat: that player goes first
        self.assertEqual(self.order(list(range(8)), places, {**gold, 6: 10})[:2], [6, 5])

    def test_ties_dont_depend_on_the_update_order(self):
        base = {0: 1, 1: 2, 3: 4, 4: 5, 6: 6, 7: 7}
        first = self.order(list(range(8)), {**base, 2: 3, 5: 3})
        again = self.order(first, {**base, 5: 3, 2: 3})
        self.assertEqual(again, first)

    def test_the_log_parser_reads_gold(self):
        from sbbtracker.parsers.log_parser import Action, process_line
        line = ("[ActionAddPlayer] Jack's Gia<x>==' Jack's Giant'==bot-6 Health:35 Gold:9 XP:1 "
                "NextLevelXP:3 Level:4 Place:1 Wins:3 Treasures:0 TeamAlign:None JacksGiant<123>")
        self.assertEqual(Action(process_line(line, None)).gold, 9)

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
