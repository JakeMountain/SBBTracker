"""
The shop-draw data set (tools/shop_draws.py) and its odds (tools/shop_odds.py), on logs written here: what counts as
a draw, which refreshes are plain ones, quest characters, and the odds' arithmetic.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

import shop_draws  # noqa: E402
import shop_odds  # noqa: E402

CARDS = shop_draws.load_cards()
_uid = iter(range(0x10000000, 0x20000000, 7))


def uid():
    return '%08x' % next(_uid)


class Log:
    """Builds a log the way the game writes it (only the lines the data set reads)."""

    def __init__(self):
        self.lines = []

    def recv(self, action, rest=''):
        self.lines.append(f'[RECV] @0 [{action}] {rest}\n')

    def connect(self):
        self.recv('ActionConnectionInfo', 'SessionId:x BuildId:0.74.16|Atlantis ServerIP:0 CardDatabaseVersion:c')

    def shop_phase(self, level, round_number, hero='Geppetto', health=40):
        self.recv('ActionEnterShopPhase', f"Me<U>=='Me'==AAAA Health:{health} Gold:10 XP:0 NextLevelXP:3 "
                                          f"Level:{level} Place:1 Wins:0 Treasures:0 TeamAlign:None {hero}<{uid()}> "
                                          f"--> Them<x> Round:{round_number} Gold:10")

    def create(self, name, zone, slot, stats='1/1', flags='+M', card_uid=None):
        card_uid = card_uid or uid()
        self.recv('ActionCreateCard', f'{name}<{card_uid}> Me<U>:{zone}[{slot}] {stats} Cost:2 Flags:{flags}')
        return card_uid

    def draw(self, name, slot, **kwargs):
        card_uid = self.create(name, 'Shop', slot, **kwargs)
        self.recv('ActionPlayFX', f'FX_SHOPROLL_ENTER_01 {name}<{card_uid}> --> {name}<{card_uid}>')
        return card_uid

    def roll(self):
        self.recv('ActionModifyGold', 'Me<U> $-1')
        self.recv('ActionRoll')

    def buy(self, name, card_uid):
        self.recv('ActionModifyGold', 'Me<U> $-3')
        self.recv('ActionMoveCard', f'{name}<{card_uid}> --> Hand[0]')

    def brawl(self):
        self.recv('ActionEnterBrawlPhase', 'Me<U> --> Them<x>')

    def games(self):
        return shop_draws.read_games(self.lines, CARDS, 'own')


class TestDraws(unittest.TestCase):
    def test_draws_are_shop_cards_with_the_enter_effect(self):
        log = Log()
        log.connect()
        log.shop_phase(3, 1)
        log.create('BlackCat', 'Char', 0)  # (your board, sent again: not the shop)
        frozen = log.create('Juliet', 'Shop', 0)  # kept by a freeze: no effect
        log.draw('BlackCat', 1)
        log.draw('Cinder-Ella', 2)
        prince = log.draw('LonelyPrince', 3)
        log.recv('ActionTransformCard', f'LonelyPrince<{prince}>')
        frog = log.create('FrogPrince', 'Shop', 3)  # put there by Lonely Prince
        log.recv('ActionPlayFX', f'FX_UNIQUE_LONELYPRINCE_SUMMON LonelyPrince<{prince}> --> FrogPrince<{frog}>')
        log.roll()
        log.draw('Polywoggle', 0)
        log.brawl()
        log.create('Hercules', 'Shop', 0)  # (never in a fight)
        [game] = log.games()
        turn, roll = game.refreshes
        self.assertEqual((turn.trigger, turn.level, turn.round, turn.kept), ('turn', 3, 1, 1))
        self.assertEqual([d['card'] for d in turn.draws], ['BlackCat', 'Cinder-Ella', 'LonelyPrince'])
        self.assertEqual([d['card'] for d in roll.draws], ['Polywoggle'])
        self.assertEqual(roll.trigger, 'roll')
        self.assertEqual(turn.draws[0]['tier'], CARDS['BlackCat'].tier)
        self.assertNotIn(frozen, game.first_uids)

    def test_golden_names_are_their_regular_card(self):
        log = Log()
        log.connect()
        log.shop_phase(3, 1)
        log.draw('Triply', 0, stats='8/8', flags='+G')
        log.draw('Dubly', 1)
        [game] = log.games()
        self.assertEqual([(d['card'], d['golden']) for d in game.refreshes[0].draws], [('Dubly', 1), ('Dubly', 0)])

    def test_quest_characters_bought_are_listed_from_the_next_refresh(self):
        log = Log()
        log.connect()
        log.shop_phase(2, 1)
        ella = log.draw('Cinder-Ella', 0)
        log.buy('Cinder-Ella', ella)
        polywoggle = log.draw('Polywoggle', 1)  # (not a quest character)
        log.buy('Polywoggle', polywoggle)
        log.roll()
        log.draw('BlackCat', 0)
        [game] = log.games()
        self.assertEqual([r.quests_bought for r in game.refreshes], [[], ['Cinder-Ella']])
        self.assertTrue(CARDS['Cinder-Ella'].quest)
        self.assertEqual({c.card for c in CARDS.values() if c.quest},
                         {'Cinder-Ella', 'BravePrincess', 'PrincessWight', 'TheNutcracker', 'Lancelot', 'Hercules'})

    def test_games_split_at_connection_info(self):
        log = Log()
        for _ in range(2):
            log.connect()
            log.shop_phase(2, 1)
            log.draw('BlackCat', 0)
        self.assertEqual(len(log.games()), 2)


class TestModifiers(unittest.TestCase):
    def refreshes(self, build):
        log = Log()
        log.connect()
        build(log)
        [game] = log.games()
        return game.refreshes

    def test_treasure_and_hero_modifiers(self):
        def build(log):
            log.shop_phase(3, 1, hero="Pan'sShadow")
            log.draw('BlackCat', 0)
            log.brawl()
            log.shop_phase(4, 2, hero="Pan'sShadow")  # from level 4: no level 2 and 3 characters
            log.create('StaffoftheOldToad', 'Treasure', 0, stats='', flags='+M')
            log.draw('Juliet', 0)
            log.draw('Shrivel', 5)
        first, second = self.refreshes(build)
        self.assertEqual(first.modifiers, [])
        self.assertTrue(first.normal('Character'))
        self.assertEqual(second.modifiers, ["Pan'sShadow", 'StaffoftheOldToad'])
        self.assertFalse(second.normal('Character'))
        self.assertTrue(second.normal('Spell'))  # (they don't change spells)

    def test_spell_refills_are_not_plain(self):
        def build(log):
            log.shop_phase(3, 1)
            spell = log.create('Shrivel', 'Spell', 0)
            log.recv('ActionCastSpell', f'Shrivel<{spell}> --> NONE<00000000>')
            log.draw('MagicResearch', 5)
        [refill] = self.refreshes(build)
        self.assertEqual(refill.trigger, 'spell:Shrivel')
        self.assertFalse(refill.normal('Spell'))

    def test_a_spells_own_roll_is_the_spells(self):
        def build(log):
            log.shop_phase(6, 12)
            potion = log.create('DrinkMePotion', 'Spell', 0)
            log.recv('ActionCastSpell', f'DrinkMePotion<{potion}> --> NONE<00000000>')
            log.recv('ActionRoll')
            for slot in range(6):
                log.draw('Shrivel', slot)
            log.roll()
            log.draw('Juliet', 0)
            spell = log.create('Shrivel', 'Spell', 1)
            log.recv('ActionCastSpell', f'Shrivel<{spell}> --> NONE<00000000>')
            log.roll()  # an ordinary roll after another cast
            log.draw('Amy', 0)
        potion, roll, after_cast = self.refreshes(build)
        self.assertEqual(after_cast.trigger, 'roll')
        self.assertEqual((potion.trigger, len(potion.draws)), ('spell:DrinkMePotion', 6))
        self.assertFalse(potion.normal('Spell'))
        self.assertEqual(roll.trigger, 'roll')

    def test_goldilocks_marks_the_next_whole_shop_after_a_level_up(self):
        def build(log):
            log.shop_phase(3, 1, hero='Goldilocks')
            log.draw('BlackCat', 0)
            log.brawl()
            log.shop_phase(4, 2, hero='Goldilocks')  # leveled up at the start of the turn, but froze a card
            log.create('Juliet', 'Shop', 0)
            log.draw('Amy', 1)
            log.roll()  # the whole shop after the level up
            log.draw('Amy', 0)
            log.roll()
            log.draw('Amy', 0)
            log.recv('ActionModifyLevel', 'Me<U> LEVEL+1')  # bought XP: the next roll
            log.roll()
            log.draw('Lancelot', 0)
        first, frozen, whole, after, mid_turn = self.refreshes(build)
        self.assertEqual([r.modifiers for r in (first, frozen, whole, after, mid_turn)],
                         [[], [], ['Goldilocks'], [], ['Goldilocks']])
        self.assertEqual(mid_turn.level, 5)
        self.assertEqual(frozen.kept, 1)


class TestDataSet(unittest.TestCase):
    def test_build_and_odds(self):
        log = Log()
        log.connect()
        for round_number in range(1, 4):
            log.shop_phase(2, round_number)
            for _ in range(3):
                for slot, name in enumerate(['BlackCat', 'Cinder-Ella', 'Polywoggle']):
                    log.draw(name, slot + 1)
                log.draw('Shrivel', 5)
                log.roll()
            log.brawl()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'log.txt'
            path.write_text(''.join(log.lines), encoding='utf-8')
            out = Path(folder) / 'shop.sqlite'
            summary = shop_draws.build([(path, 'own', None)], out, CARDS, write_csv=True)
            self.assertEqual(summary['draws'], 36)
            self.assertEqual(summary['unknown cards'], 0)
            for table in ('cards', 'games', 'refreshes', 'draws'):
                self.assertTrue((Path(folder) / f'shop-{table}.csv').exists())
            db = sqlite3.connect(out)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM draws WHERE normal = 1').fetchone()[0], 36)
            db.close()
            odds = shop_odds.Odds(out)
            cat = odds.find('black cat')
            # Tier 2 holds every character slot at level 2, so one card is 1/20 of a slot (20 in the tier).
            tier_cards = odds.pool[('Character', 2)]
            self.assertAlmostEqual(odds.per_slot(cat, 2), 1 / tier_cards)
            self.assertAlmostEqual(odds.slots_per_refresh('Character', 2), 3)
            self.assertAlmostEqual(odds.per_refresh(cat, 2), 1 - (1 - 1 / tier_cards) ** 3)
            self.assertEqual(odds.per_slot(cat, 2, lowest_tier=4), 0)
            odds.db.close()


class TestArithmetic(unittest.TestCase):
    def test_rolls_for(self):
        self.assertEqual(shop_odds.rolls_for(.5, .5), 1)
        self.assertEqual(shop_odds.rolls_for(.5, .1), 7)  # 1 - .9**7 = .52
        self.assertIsNone(shop_odds.rolls_for(.5, 0))

    def test_poisson_binomial(self):
        dist = shop_odds.poisson_binomial([.5, .5])
        self.assertEqual(dist, [.25, .5, .25])
        self.assertAlmostEqual(sum(shop_odds.poisson_binomial([.1, .7, .3, .9])), 1)


if __name__ == '__main__':
    unittest.main()
