"""
A player's "everywhere" bonuses ("Give all your Monsters everywhere +1 Attack permanently": The Chupacabra; Puff
Puff's Last Breath for Puff Puffs) are kept on the player and given to every card of the tribe they get later, a
Mirror Mirror copy or a token included. The log never says how big they are, and a board can't tell them from what
else its characters gained, so the tracker learns them from a fight where a new card came out bigger than the
simulator made it (fight_replay.everywhere_shown), re-runs that fight with them, and gives them to every later fight
of that player (log_parser.EverywhereBonuses). What a fight's own effects add (a slay of the Chupacabra in it) is
counted from its replay.

Real game: tests/fixtures/logs/2026-12-10-sphinx.log.gz. The opponent of rounds 11, 14, 16 and 17 (Player4 there)
had a Chupacabra in round 11, which slew once; by round 16 it was gone, and their Mirror Mirror copies of Monsters
came out 1/1 and then +6 Attack (+10 more under Boom Hilda's support).
"""
import tests  # noqa: F401  (isolates APPDATA first)

import copy
import unittest
from pathlib import Path

from sbbbattlesim.characters import registry
from sbbbattlesim.utils import Tribe

from sbbtracker import fight_replay as fr
from sbbtracker.parsers import log_parser

FIXTURE = Path(__file__).parent.joinpath('fixtures', 'logs', '2026-12-10-sphinx.log.gz')

MEDUSA = 'SBB_CHARACTER_MEDUSA'  # Evil, Monster
PUFF_PUFF = 'SBB_CHARACTER_PUFFPUFF'  # Good, Puff
SHEEP = 'SBB_CHARACTER_SHEEP'  # Good, Animal


def shown(*characters, all_types=()):
    """everywhere_shown for one step in which each of `characters` (player, card id, arrived, logged stats,
    simulated stats) differs. `all_types`: the players whose characters are all types (The World Tree)."""
    log_step, sim_step = fr.Step(1), fr.Step(1)
    for slot, (player, card, arrived, logged, simulated) in enumerate(characters, 1):
        key = (player, slot, card)
        log_step.stats[key], sim_step.stats[key] = logged, simulated
        if arrived:
            log_step.summons.append(key)
            sim_step.summons.append(key)
            sim_step.tribes[key] = ({tribe.value for tribe in Tribe} if player in all_types
                                    else {tribe.value for tribe in registry[card]._tribes})
    fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [fr.Step(0), log_step])
    divergence = fr.Divergence(1, 'stats', [], [], [], [])
    return fr.everywhere_shown(fight, divergence, [fr.Step(0), sim_step])


class WhatANewCardShowsTest(unittest.TestCase):
    def test_a_new_card_bigger_by_its_tribes_bonus_shows_the_bonus(self):
        self.assertEqual(shown(('Them', MEDUSA, True, (17, 1), (11, 1))), {'Them': {'monster': (6, 0)}})
        self.assertEqual(shown(('Them', PUFF_PUFF, True, (5, 5), (2, 2))), {'Them': {'puff': (3, 3)}})

    def test_several_new_cards_of_a_player_show_it_alike(self):
        self.assertEqual(shown(('Them', MEDUSA, True, (17, 1), (11, 1)), ('Them', MEDUSA, True, (7, 1), (1, 1))),
                         {'Them': {'monster': (6, 0)}})

    def test_a_character_of_every_type_shows_each_tribes_part(self):
        # 2026-12-22 rounds 17 and 18: beside The World Tree a Baby Bear's and a Doombreath's copies had the Puff Puffs'
        # bonus. Only Puff Puffs' has Health, so what is left of the Attack is the Monsters'.
        for surplus, bonus in (((2, 2), {'puff': (2, 2)}), ((3, 0), {'monster': (3, 0)}),
                               ((5, 2), {'puff': (2, 2), 'monster': (3, 0)})):
            with self.subTest(surplus=surplus):
                case = ('Them', SHEEP, True, (1 + surplus[0], 1 + surplus[1]), (1, 1))
                self.assertEqual(shown(case, all_types=('Them',)), {'Them': bonus})
                self.assertEqual(shown(case), {})  # (without the Tree a Sheep is neither)

    def test_anything_else_shows_nothing(self):
        for case in (
            [('Them', MEDUSA, False, (17, 1), (11, 1))],  # (already there: its stats were the board's)
            [('Them', MEDUSA, True, (17, 2), (11, 1))],  # (Health too: not a Monster bonus)
            [('Them', PUFF_PUFF, True, (5, 4), (2, 2))],  # (not alike: not a Puff Puff bonus)
            [('Them', MEDUSA, True, (5, 1), (11, 1))],  # (smaller)
            [('Them', SHEEP, True, (7, 1), (1, 1))],  # (no tribe with a bonus)
            [('Them', MEDUSA, True, (17, 1), (11, 1)), ('Them', MEDUSA, True, (8, 1), (1, 1))],  # (not alike)
            [('Them', MEDUSA, True, (17, 1), (11, 1)), ('Me', SHEEP, False, (3, 3), (2, 2))],  # (something else)
        ):
            with self.subTest(case=case):
                self.assertEqual(shown(*case), {})

    def test_only_a_difference_in_the_stats_can_show_it(self):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [fr.Step(0)])
        self.assertEqual(fr.everywhere_shown(fight, fr.Divergence(0, 'deaths', [], [], [], []), [fr.Step(0)]), {})
        self.assertEqual(fr.everywhere_shown(fight, None, [fr.Step(0)]), {})


class RealGameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights(FIXTURE)
        cls.opponent = next(player for player in cls.fights[16].data if player != cls.fights[16].me)

    def bonus_going_in(self, index):
        return self.fights[index].data[self.opponent].get('everywhere')

    def without_bonus(self, index):
        data = copy.deepcopy(self.fights[index].data)
        data[self.opponent].pop('everywhere', None)
        return data

    def test_a_slay_of_the_chupacabra_in_a_fight_is_counted_for_the_fights_after_it(self):
        # round 11: their Chupacabra slew once; nothing else of theirs had shown a bonus by then
        self.assertIsNone(self.bonus_going_in(10))
        self.assertEqual(fr.replay_fight(self.fights[10]).everywhere_after, {self.opponent.strip(): {'monster': [1, 0]}})
        self.assertEqual(self.bonus_going_in(13), {'monster': [1, 0]})

    def test_round_16_its_mirror_mirror_copy_shows_the_rest_and_the_re_run_uses_it(self):
        # Going in, only the one slay seen was known: the replay with that diverges where Medusa's copy arrives.
        fight = self.fights[15]
        self.assertEqual(self.bonus_going_in(15), {'monster': [1, 0]})
        replay = fr.replay_fight(fight)
        self.assertEqual(replay.everywhere_shown, {self.opponent.strip(): {'monster': [5, 0]}})
        self.assertEqual(replay.everywhere, {self.opponent.strip(): {'monster': [6, 0]}})
        # The re-run with it replays the whole fight cleanly
        self.assertEqual(replay.status, 'clean')

    def test_round_17_starts_with_what_round_16_showed_and_replays_cleanly(self):
        self.assertEqual(self.bonus_going_in(16), {'monster': [6, 0]})
        replay = fr.replay_fight(self.fights[16])
        self.assertEqual((replay.status, replay.everywhere_shown), ('clean', {}))

    def test_a_fight_that_starts_without_it_shows_it_itself(self):
        # without what round 16 showed, the simulator makes the Mirror Mirror copy of Nian 1/1 (the game: 7/1)
        fight = self.fights[16]
        replay, sim_steps = fr.replay_with_steps(fight, self.without_bonus(16), tries=1)
        # (the replay learns it again from the same copy: what it showed is the whole bonus)
        self.assertEqual(replay.everywhere_shown, {self.opponent.strip(): {'monster': [6, 0]}})
        self.assertEqual(replay.status, 'clean')


class LiveTrackerTest(unittest.TestCase):
    """log_parser.replay follows a log as the tracker does: the fight that showed the bonus gets its odds worked out
    again with it, and later fights' boards have it."""

    @classmethod
    def setUpClass(cls):
        cls.updates = cls.replay_gz()

    @staticmethod
    def replay_gz():
        import gzip
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder, 'Player.log')
            log.write_bytes(gzip.decompress(FIXTURE.read_bytes()))
            return log_parser.replay(log)

    def boards(self, job):
        return [update.state for update in self.updates if update.job == job]

    def test_the_fight_that_showed_it_is_worked_out_again_with_it(self):
        everywhere = [(boards, revealed['everywhere']) for boards, revealed in self.boards(log_parser.JOB_HINDSIGHT)
                      if 'everywhere' in revealed]
        self.assertEqual(len(everywhere), 1)
        boards, revealed = everywhere[0]
        (opponent, bonus), = revealed.items()
        self.assertEqual(bonus, {'monster': [5, 0]})
        hero = next(card for card in boards[opponent] if card.zone == 'Hero')
        self.assertEqual(hero.everywhere, {'monster': [6, 0]})

    def test_later_fights_boards_have_it(self):
        fights = self.boards(log_parser.JOB_BOARDINFO)
        heroes = [{player: card.everywhere for player, cards in boards.items() for card in cards
                   if card.zone == 'Hero' and card.everywhere} for boards in fights]
        self.assertEqual(list(heroes[16].values()), [{'monster': [6, 0]}])
        self.assertEqual(list(heroes[13].values()), [{'monster': [1, 0]}])
        self.assertEqual(heroes[10], {})


if __name__ == '__main__':
    unittest.main()
