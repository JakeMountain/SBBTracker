"""
Shop luck (sbbtracker/shop_luck.py): which units count, in which shops, against what odds; and the Shop tab showing a
game's shop luck (offscreen). Logs are written here with the shop-draw tests' builder, plus one real game.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker import shop_log, shop_luck, shop_odds  # noqa: E402
from sbbtracker.windows.shop_tab import CURRENT_GAME, ShopTab  # noqa: E402
from tests.test_shop_draws import Log  # noqa: E402

CARDS = shop_log.load_cards()
C = shop_odds.CHARACTER


def luck(log: Log) -> shop_luck.ShopLuck:
    [game] = shop_log.read_games(log.lines, CARDS, 'own')
    return shop_luck.game_luck(game, CARDS)


def per_slot(card, level, lowest=2):
    return shop_odds.card_per_slot(C, CARDS[card].tier, level, lowest_tier=lowest)


def game_start(hero='Geppetto', level=3):
    log = Log()
    log.connect()
    log.shop_phase(level, 3, hero=hero)
    return log


class WhatCounts(unittest.TestCase):
    def test_each_slot_is_a_chance_for_each_unit_held_and_two_copies_in_one_shop_count_two(self):
        log = game_start()
        log.create('BlackCat', 'Char', 0)
        log.create('Polywoggle', 'Hand', 0)
        for slot, card in enumerate(['BlackCat', 'BlackCat', 'Juliet', 'Polywoggle']):
            log.draw(card, slot)
        result = luck(log)
        units = {u.card: u for u in result.units}
        self.assertEqual((units['BlackCat'].offered, units['Polywoggle'].offered), (2, 1))
        self.assertAlmostEqual(units['BlackCat'].expected, 4 * per_slot('BlackCat', 3))
        self.assertEqual((result.offered, result.shops), (3, 1))

    def test_a_unit_counts_from_the_shop_after_you_get_it(self):
        log = game_start()
        cat = log.draw('BlackCat', 0)
        log.buy('BlackCat', cat)
        log.roll()
        log.draw('BlackCat', 0)
        log.draw('Juliet', 1)
        [unit] = luck(log).units
        self.assertEqual((unit.card, unit.shops, unit.offered), ('BlackCat', 1, 1))

    def test_a_golden_unit_stops_counting_until_you_buy_another_copy(self):
        log = game_start()
        log.create('BlackCat', 'Char', 0, flags='+GM')  # golden
        log.draw('BlackCat', 0)
        log.draw('Juliet', 1)
        self.assertEqual(luck(log).units, [])
        log = game_start()
        log.create('BlackCat', 'Char', 0, flags='+GM')
        cat = log.draw('BlackCat', 0)
        log.buy('BlackCat', cat)  # a new, non-golden copy
        log.roll()
        log.draw('BlackCat', 0)
        log.draw('Juliet', 1)
        [unit] = luck(log).units
        self.assertEqual((unit.shops, unit.offered), (1, 1))

    def test_a_unit_sold_stops_counting(self):
        log = game_start()
        cat = log.create('BlackCat', 'Hand', 0)
        log.draw('Juliet', 0)
        log.recv('ActionRemoveCard', f'BlackCat<{cat}>')
        log.roll()
        log.draw('BlackCat', 0)
        [unit] = luck(log).units
        self.assertEqual((unit.shops, unit.offered), (1, 0))

    def test_shops_the_odds_dont_cover_are_left_out_and_tier_removers_count_without_those_tiers(self):
        log = game_start(hero='Goldilocks')
        log.recv('ActionModifyLevel', 'Me<U> LEVEL1')  # Goldilocks' next whole shop: all your level
        log.create('BlackCat', 'Char', 0)
        log.draw('Juliet', 0)
        log.recv('ActionCastSpell', 'CrystalBall<12345678>')
        log.draw('BlackCat', 0)
        result = luck(log)
        self.assertEqual((result.shops, result.units), (0, []))
        self.assertEqual(sum(result.skipped.values()), 2)

        log = game_start(hero="Pan'sShadow", level=4)  # tiers 2-3 gone from level 4
        log.create('BlackCat', 'Char', 0)
        log.create('LadyoftheLake', 'Char', 1)
        log.draw('LadyoftheLake', 0)
        [unit] = luck(log).units
        self.assertEqual(unit.card, 'LadyoftheLake')
        self.assertAlmostEqual(unit.expected, per_slot('LadyoftheLake', 4, lowest=4))
        self.assertGreater(per_slot('LadyoftheLake', 4, lowest=4), per_slot('LadyoftheLake', 4))

    def test_quest_characters_dont_count(self):
        log = game_start()
        log.create('Cinder-Ella', 'Char', 0)
        log.draw('Juliet', 0)
        self.assertEqual(luck(log).units, [])


class Percentile(unittest.TestCase):
    def test_it_is_the_mid_point_of_the_binomial(self):
        # 4 slots at 1/2: P(<2) = 5/16, P(=2) = 6/16
        self.assertAlmostEqual(shop_luck.percentile([(4, .5)], 2), 5 / 16 + 3 / 16)
        self.assertAlmostEqual(shop_luck.percentile([(2, .5), (2, .5)], 0), 1 / 32)
        self.assertAlmostEqual(shop_luck.percentile([(4, .5)], 4), 15 / 16 + 1 / 32)

    def test_verdicts(self):
        self.assertEqual([shop_luck.verdict(p) for p in (.05, .2, .5, .8, .95)],
                         ['unlucky', 'a bit unlucky', 'about average', 'a bit lucky', 'lucky'])


class RealGame(unittest.TestCase):
    def test_a_ranked_game_counts_its_shops_and_lands_in_range(self):
        text = gzip.decompress((Path(__file__).parent / 'fixtures' / 'logs' / 'ranked-2games.log.gz').read_bytes())
        result = shop_luck.from_log_text(text.decode('utf-8', errors='replace'))
        self.assertIsNotNone(result)
        self.assertGreater(result.shops, 10)
        self.assertTrue(result.units)
        self.assertAlmostEqual(result.expected, sum(u.expected for u in result.units))
        self.assertTrue(0 <= result.percentile <= 1)


class ShopTabLuck(unittest.TestCase):
    def test_picking_a_game_shows_its_shop_luck_and_a_game_without_a_log_says_so(self):
        log = game_start()
        log.create('BlackCat', 'Char', 0)
        log.draw('BlackCat', 0)
        log.draw('Juliet', 1)
        texts = {'g1': ''.join(log.lines)}
        tab = ShopTab(games=lambda: [('g1', 'Ranked · game one'), ('g2', 'Ranked · game two')],
                      load_text=texts.get)
        tab.refresh_games()
        self.assertEqual(tab.picker.currentData(), 'g1')  # the newest game, not Player.log's
        self.assertIn("offered 1 copy of your units", tab.summary.text())
        self.assertEqual(tab.units.item(0, 0).text(), 'Black Cat')
        tab.picker.setCurrentIndex(tab.picker.findData('g2'))
        self.assertIn("No shop data", tab.summary.text())
        self.assertEqual(tab.units.rowCount(), 0)
        tab.picker.setCurrentIndex(tab.picker.findData(CURRENT_GAME))
        tab.refresh_games()  # (listing again keeps the pick)
        self.assertEqual(tab.picker.currentData(), CURRENT_GAME)


if __name__ == '__main__':
    unittest.main()
