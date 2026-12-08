"""Simulator card fixes found by the 2026-12-07 review (JakeMountain/SBBBattleSim card-fixes)."""
import tests  # noqa: F401  (isolates APPDATA first)

import random
import unittest

from sbbbattlesim import utils
from sbbbattlesim.action import ActionReason
from sbbbattlesim.characters import registry
from sbbbattlesim.combat import fight
from sbbbattlesim.player import Player
from sbbbattlesim.stats import calculate_adv_stats

DEATH = dict(reason=ActionReason.DAMAGE_WHILE_DEFENDING)


def char(id, position=1, attack=1, health=1, tribes=(), golden=False):
    return {'id': id, 'attack': attack, 'health': health, 'golden': golden, 'cost': 3, 'position': position,
            'keywords': [], 'tribes': list(tribes), 'quest_counter': 0}


def player(characters=(), hand=(), treasures=(), id='me'):
    return Player(id=id, hero='MISSING HERO', characters=list(characters), treasures=list(treasures), spells=[],
                  level=6, hand=list(hand))


def cat(p, position):
    return registry['SBB_CHARACTER_CAT'].new(player=p, position=position, golden=False)


class OffBoardAbilitiesTest(unittest.TestCase):
    def test_dead_bearstine_stops_doubling_summons(self):
        p = player([char('SBB_CHARACTER_PROSPERO', 1, 7, 10, ['animal', 'good', 'mage'])])
        p.despawn(p.characters[1], **DEATH)
        summoned = p.summon(2, [cat(p, 2)])[0]
        self.assertEqual((summoned.attack, summoned.health), (1, 1))

    def test_living_bearstine_still_doubles(self):
        p = player([char('SBB_CHARACTER_PROSPERO', 1, 7, 10, ['animal', 'good', 'mage'])])
        summoned = p.summon(2, [cat(p, 2)])[0]
        self.assertEqual((summoned.attack, summoned.health), (6, 6))  # (1 + 2 aura) * 2

    def test_hippocampus_in_hand_doesnt_grow(self):
        p = player([char('SBB_CHARACTER_CAT', 1, tribes=['animal'])],
                   hand=[char('SBB_CHARACTER_HUNGRYHUNGRYHIPPOCAMPUS', 1, 10, 1, ['animal'])])
        hippo = p.hand[0]
        p.summon(2, [cat(p, 2)])
        self.assertEqual(hippo.health, 1)

    def test_romeo_still_buffs_juliet_after_dying(self):
        p = player([char('SBB_CHARACTER_ROMEO', 1, 7, 7, ['good', 'royal']),
                    char('SBB_CHARACTER_JULIET', 2, 7, 7, ['good', 'royal'])])
        p.despawn(p.characters[2], **DEATH)
        p.despawn(p.characters[1], **DEATH)
        juliet = p.characters[1]
        self.assertEqual(juliet.id, 'SBB_CHARACTER_JULIET')
        self.assertEqual(juliet.attack, 14)


class DeathTest(unittest.TestCase):
    def test_humpty_dumpty_dies_once(self):
        random.seed(5)
        for _ in range(20):
            # a support behind him: when it dies, it re-checks the characters it buffed, and Humpty (no longer in
            # the graveyard) used to die again
            me = player([char('SBB_CHARACTER_HUMPTYDUMPTY', 1, 7, 7, ['good', 'egg']),
                         char('SBB_CHARACTER_RIVERWISHMERMAID', 5, 1, 1, ['good'])])
            enemy = player([char('SBB_CHARACTER_CAT', 1, 30, 30)], id='enemy')
            fight(me, enemy)
            deaths = [r for r in me.combat_records if type(r.event).__name__ == 'HumptyDumptyOnDeath']
            self.assertLessEqual(len(deaths), 1)


class MedusaTest(unittest.TestCase):
    def test_killing_a_statue_leaves_medusas_side_alone(self):
        random.seed(1)
        for _ in range(10):
            me = player([char('SBB_CHARACTER_MEDUSA', 1, 50, 50, ['evil', 'monster'])])
            # (0 attack and enough health to survive hitting Medusa, so Medusa's own attack makes the Statue)
            enemy = player([char('SBB_CHARACTER_CAT', 1, 0, 100)], id='enemy')
            result = fight(me, enemy)
            self.assertEqual(result.win_id, 'me')
            self.assertIn('SBB_CHARACTER_STATUE', [c.id for c in enemy.graveyard])
            self.assertEqual(me.graveyard, [])

    def test_statue_is_known(self):
        self.assertEqual(registry['SBB_CHARACTER_STATUE'].id, 'SBB_CHARACTER_STATUE')
        self.assertEqual(registry['SBB_CHARACTER_GOLDENSTATUE'].id, 'SBB_CHARACTER_GOLDENSTATUE')


class SmallCardFixesTest(unittest.TestCase):
    def test_water_wraith_in_slot_7_watches_slot_6(self):
        self.assertEqual(utils.get_adjacent_targets(7), (6,))

    def test_heartwood_guardian_with_horn_supports_the_front_row(self):
        me = player([char('SBB_CHARACTER_ELDERTREANT', 5, 5, 7, ['good', 'treant']),
                     char('SBB_CHARACTER_CAT', 4, 1, 1, ['treant'])], treasures=['SBB_TREASURE_BANNEROFCOMMAND'])
        enemy = player([char('SBB_CHARACTER_CAT', 1, 1, 1)], id='enemy')
        fight(me, enemy, limit=0)
        self.assertEqual(me.characters[4].attack, 3)

    def test_empty_board_treasures_dont_crash(self):
        for treasure in ('SBB_TREASURE_HELMOFTHEUGLYGOSLING', "SBB_TREASURE_JACK'SJUMPINGBEANS"):
            with self.subTest(treasure=treasure):
                fight(player([], treasures=[treasure]), player([char('SBB_CHARACTER_CAT')], id='enemy'))


class StatsTest(unittest.TestCase):
    def test_two_eggs_are_still_a_chance(self):
        random.seed(2)
        me = player([char('SBB_CHARACTER_HUMPTYDUMPTY', 1, 7, 7, ['good', 'egg']),
                     char('SBB_CHARACTER_HUMPTYDUMPTY', 2, 7, 7, ['good', 'egg'])])
        fight(me, player([char('SBB_CHARACTER_CAT', 1, 50, 50)], id='enemy'))
        self.assertLessEqual(calculate_adv_stats(me)['egg_break_chance'], 1)


if __name__ == '__main__':
    unittest.main()
