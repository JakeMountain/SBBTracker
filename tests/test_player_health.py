"""
The tracker sends the simulator each player's health as the fight starts (the hero's, `health` in sim_input.py), for
the cards that depend on it: Gingerbread Knight, "+7/+7 if you have 20 or less health". In a shared game a Knight
that Wombats in Disguise summoned mid-fight came out 26/19 and was 40/33 after Geppetto's +7/+7, his and its own
(round 12; the opponent was on 20 or less).
"""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr

CORPUS_GAME = Path(__file__).parent.joinpath('fixtures', 'logs', 'corpus', 'shared-beauty.log.gz')
KNIGHT_FIGHT = 11


class PlayerHealthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = {fight.index: fight for fight in fr.read_fights(CORPUS_GAME)}

    def test_every_player_is_sent_with_its_heros_health(self):
        for fight in self.fights.values():
            for player, data in fight.data.items():
                self.assertIsInstance(data.get('health'), int, (fight.index, player))
                self.assertEqual(data.get('knocked_out', False), data['health'] <= 0, (fight.index, player))

    def test_a_knight_summoned_mid_fight_gets_its_bonus_from_the_players_health(self):
        fight = self.fights[KNIGHT_FIGHT]
        self.assertTrue(any(data['health'] <= 20 for player, data in fight.data.items() if player != fight.me))
        self.assertEqual(fr.replay_fight(fight, tries=1).status, 'clean')
