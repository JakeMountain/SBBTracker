"""
A player knocked out of the game fights on as a ghost, without its hero's ability (docs/combat-trigger-order.md
TO-037). The tracker reads it from the hero's health at the start of the fight and tells the simulator
(`knocked_out` in sim_input.py).

The real fights: the corpus game of 2026-12-10, where one opponent had Celestial Tiger ("Double the abilities of your
level 2 and 3 treasures") and Monster Manual ("When one of your Monsters dies, give it +2 Attack permanently"). Alive
(fight 7), a Wretched Mummy that attacked for 9 dealt 13 with its Last Breath (+4: doubled). As a ghost (fight 14),
one that attacked for 17 dealt 19 (+2), and Eye of Ares gave both sides +5, not +10.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr

CORPUS_GAME = Path(__file__).parent.joinpath('fixtures', 'logs', 'corpus', '2026-12-10.log.gz')
ALIVE, GHOST = 7, 14  # the two fights against the Celestial Tiger


class GhostFightsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = {fight.index: fight for fight in fr.read_fights(CORPUS_GAME)}

    def test_only_an_opponent_with_no_health_left_is_sent_as_knocked_out(self):
        knocked_out = {(index, player) for index, fight in self.fights.items()
                       for player, data in fight.data.items() if data.get('knocked_out')}
        self.assertEqual({index for index, _ in knocked_out}, {GHOST})
        for index, player in knocked_out:
            self.assertNotEqual(player, self.fights[index].me)
            self.assertEqual(self.fights[index].data[player]['hero'], 'SBB_HERO_THECOLLECTOR')  # (kept, for display)

    def test_celestial_tiger_doubles_its_treasures_alive_and_not_as_a_ghost(self):
        alive = fr.replay_fight(self.fights[ALIVE], tries=1)
        self.assertEqual(alive.status, 'clean')
        self.assertIsNone(alive.damage_note)  # every damage as logged: the Mummy's Last Breath 13

        ghost = fr.replay_fight(self.fights[GHOST], tries=1)
        self.assertEqual(ghost.status, 'clean')  # the Statue's 5/6, the Scion after the Mummy's 19
        note = ghost.damage_note  # damage that differs alone: only Rotten Appletree's "reduce to 1", which the
        if note is not None:      # simulator does as a stat change and the game as damage
            differing = set(note.logged) ^ set(note.simulated)
            self.assertTrue(all('Wicked Witch' in entry for entry in differing), differing)


if __name__ == '__main__':
    unittest.main()


class GhostHeroCardTest(unittest.TestCase):
    """The log leaves out stats of 0/0, so a ghost whose health is exactly 0 has a hero card with no stats at all
    (2026-12-14 fight 14: a Fallen Angel at 0 health whose +2/+2 was on none of its characters, Princess Peep 2/8
    included). It is knocked out as much as one at 0/-6."""

    @staticmethod
    def _hero(stats):
        from sbbtracker.parsers import log_parser
        line = f'[ActionCreateCard] FallenAngel<8b7837c0> billy-G228<x>:Hero[0] {stats} Cost:0'
        return log_parser.Action(log_parser.process_line(line, None))

    def test_a_hero_card_without_stats_is_a_player_with_no_health_left(self):
        from sbbtracker import sim_input
        for stats, knocked_out in (('', True), ('0/-6', True), ('0/36', False)):
            with self.subTest(stats=stats):
                data = sim_input.from_boards({'billy': [self._hero(stats)]})
                self.assertEqual(bool(data['billy'].get('knocked_out')), knocked_out)
