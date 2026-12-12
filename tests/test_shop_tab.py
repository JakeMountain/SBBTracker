"""The shop's odds model (sbbtracker/shop_odds.py) and the Shop tab that shows it (offscreen)."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker import shop_odds  # noqa: E402
from sbbtracker.windows.shop_tab import ShopTab  # noqa: E402

C, S = shop_odds.CHARACTER, shop_odds.SPELL


class ShopOddsModelTest(unittest.TestCase):
    def test_every_tier_has_cards_in_the_pool(self):
        sizes = shop_odds.pool_sizes()
        for kind in (C, S):
            for tier in shop_odds.TIERS:
                self.assertGreater(sizes[kind][tier], 0, (kind, tier))

    def test_each_level_offers_its_tier_and_below_and_the_shares_add_up(self):
        for kind in (C, S):
            for level in shop_odds.LEVELS:
                shares = shop_odds.tier_shares(kind, level)
                self.assertAlmostEqual(sum(shares.values()), 1.0)
                for tier, share in shares.items():
                    (self.assertGreater if tier <= level else self.assertEqual)(share, 0)

    def test_a_level_6_character_is_two_thirds_as_likely_as_any_other_and_spells_are_all_equal(self):
        for tier in (2, 3, 4, 5):
            self.assertAlmostEqual(shop_odds.card_per_slot(C, 6, 6) / shop_odds.card_per_slot(C, tier, 6), 2 / 3)
            self.assertAlmostEqual(shop_odds.card_per_slot(S, 6, 6) / shop_odds.card_per_slot(S, tier, 6), 1)

    def test_shares_follow_the_tier_sizes(self):
        sizes = {C: {2: 20, 3: 20, 4: 25, 5: 14, 6: 15}, S: {2: 10, 3: 16, 4: 15, 5: 3, 6: 10}}
        level6 = shop_odds.tier_shares(C, 6, sizes)
        # the published chart: 22.5 / 22.5 / 28.1 / 15.7 / 11.2%, which 15,304 logged draws match within ~2 points
        for tier, expected in {2: .225, 3: .225, 4: .281, 5: .157, 6: .112}.items():
            self.assertAlmostEqual(level6[tier], expected, places=3)
        self.assertAlmostEqual(shop_odds.tier_shares(C, 4, sizes)[4], 25 / 65)

    def test_shop_size_follows_the_round(self):
        self.assertEqual([shop_odds.characters_in_shop(r) for r in range(1, 10)], [3, 3, 4, 4, 4, 4, 5, 5, 5])


class ShopTabTest(unittest.TestCase):
    def test_the_chart_shows_each_levels_odds_and_dashes_above_it(self):
        tab = ShopTab(sizes={C: {2: 20, 3: 20, 4: 25, 5: 14, 6: 15}, S: {2: 10, 3: 16, 4: 15, 5: 3, 6: 10}})
        row = [tab.characters.text(5, column) for column in range(7)]  # level 6
        self.assertEqual(row, ["+3", "Level 6", "22.5%", "22.5%", "28.1%", "15.7%", "11.2%"])
        self.assertEqual([tab.characters.text(1, column) for column in range(2, 7)],  # level 2
                         ["100%", "—", "—", "—", "—"])
        self.assertIn("2/3 as likely", tab.characters.text(0, 6))
        self.assertNotIn("2/3", tab.spells.text(0, 6))
        self.assertEqual(tab.spells.text(5, 6), "18.5%")
        self.assertIn("0.75%", tab.characters.cells[(5, 6)].toolTip())


if __name__ == "__main__":
    unittest.main()
