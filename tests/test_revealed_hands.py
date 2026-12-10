"""An opponent's hand is never logged, but a Time Flies that comes out of it during a fight is. The tracker
remembers it for later fights against that player and re-runs the odds of the fight that revealed it."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from collections import Counter

from sbbtracker.parsers import log_parser

ME, OPP = 'Mountain23', 'KaliPandar'


def action(line):
    line = line.split(' ', 2)[2]  # drop "[RECV] @0 "
    return log_parser.Action(log_parser.process_line(line, None))


def card(player, name, zone, slot, stats='2/2', flags=''):
    return action(f'[RECV] @0 [ActionCreateCard] {name}<{abs(hash((player, name, zone, slot))) % 10**8:08d}> '
                  f'{player}<x>:{zone}[{slot}] {stats} Cost:4{" Flags:" + flags if flags else ""}')


BRAWL_DONE = action('[RECV] @0 [ActionBrawlComplete] Mountain23<U> --> 3 --> KaliPandar<x>')


def fight_boards(my_hand=()):
    boards = {ME: [card(ME, 'BlackCat', 'Char', 0, '2/2')], OPP: [card(OPP, 'Zebracorn', 'Char', 0, '1/5')]}
    boards[ME] += list(my_hand)
    return boards


class RevealedHandsTest(unittest.TestCase):
    def setUp(self):
        self.reveals = log_parser.RevealedHands()

    def fight(self, summoned=(), my_hand=()):
        boards = fight_boards(my_hand)
        self.reveals.start_fight(boards)
        for player, golden, *stats in summoned:
            stats = f'{stats[0]}/{stats[0]}' if stats else ('4/4' if golden else '2/2')
            self.reveals.observe(card(player, 'TimeFlies', 'Char', 1, stats, 'G' if golden else ''))
        return boards, self.reveals.observe(BRAWL_DONE)

    def hand(self, boards, player=OPP):
        return [(c.content_id, c.is_golden, c.cardattack) for c in boards[player] if c.zone == 'Hand']

    def test_it_is_assumed_with_the_stats_it_came_out_with(self):
        # (bought and buffed in the shop: 3/3 in the hand)
        boards, ended = self.fight(summoned=[(OPP, False, 3)])
        self.assertEqual(self.hand(ended[0]), [('TimeFlies', False, 3)])
        boards, _ = self.fight()
        self.assertEqual(self.hand(boards), [('TimeFlies', False, 3)])

    def test_what_the_fight_took_comes_first_and_a_golden_replaces_the_regular_ones(self):
        # round 7: a regular one came out. Round 13: a golden one, and when it died nothing followed it: the
        # regular one had been merged into it.
        self.fight(summoned=[(OPP, False)])
        boards, ended = self.fight(summoned=[(OPP, True)])
        self.assertEqual(self.hand(boards), [('TimeFlies', False, 2)])  # (assumed going in)
        hindsight, revealed = ended
        self.assertEqual(revealed, {OPP: Counter({('TimeFlies', True): 1})})
        self.assertEqual(self.hand(hindsight), [('TimeFlies', True, 4)])
        boards, _ = self.fight()
        self.assertEqual(self.hand(boards), [('TimeFlies', True, 4)])

    def test_a_card_that_came_out_with_other_stats_than_assumed_reruns(self):
        self.fight(summoned=[(OPP, False)])
        _, ended = self.fight(summoned=[(OPP, False, 5)])
        self.assertEqual(self.hand(ended[0]), [('TimeFlies', False, 5)])

    def test_first_fight_reveals_and_reruns(self):
        boards, ended = self.fight(summoned=[(OPP, False)])
        self.assertEqual(self.hand(boards), [])  # nothing known before
        hindsight, revealed = ended
        self.assertEqual(revealed, {OPP: Counter({('TimeFlies', False): 1})})
        self.assertEqual(self.hand(hindsight), [('TimeFlies', False, 2)])

    def test_next_fight_assumes_it(self):
        self.fight(summoned=[(OPP, False), (OPP, False)])
        boards, ended = self.fight()  # nothing came out this time
        self.assertEqual(self.hand(boards), [('TimeFlies', False, 2)] * 2)
        self.assertTrue(all(c.assumed for c in boards[OPP] if c.zone == 'Hand'))
        self.assertIsNone(ended)  # no more than assumed: no re-run

    def test_golden_is_kept_apart(self):
        self.fight(summoned=[(OPP, True)])
        boards, _ = self.fight()
        self.assertEqual(self.hand(boards), [('TimeFlies', True, 4)])

    def test_played_copy_leaves_the_hand(self):
        self.fight(summoned=[(OPP, False)])
        boards = fight_boards()
        boards[OPP].append(card(OPP, 'TimeFlies', 'Char', 3))
        self.reveals.start_fight(boards)
        self.assertEqual(self.hand(boards), [])

    def test_the_local_players_hand_is_left_alone(self):
        my_card = card(ME, 'TimeFlies', 'Hand', 0)
        boards, ended = self.fight(summoned=[(ME, False)], my_hand=[my_card])
        self.assertIsNone(ended)
        self.assertEqual(self.hand(boards, ME), [('TimeFlies', False, 2)])
        self.assertFalse(getattr(my_card, 'assumed', False))

    def test_new_game_forgets(self):
        self.fight(summoned=[(OPP, False)])
        self.reveals.reset()
        boards, _ = self.fight()
        self.assertEqual(self.hand(boards), [])


class NotesTest(unittest.TestCase):
    def test_notes(self):
        from sbbtracker.windows import main_windows as mw
        boards = fight_boards()
        boards[OPP] += log_parser.assumed_cards(OPP, [('TimeFlies', False, 2, 2)] * 2)
        from_stated = {ME: {'hero': 'SBB_HERO_FATE', 'hand': []}, OPP: {'hero': 'SBB_HERO_MORDRED', 'hand': []}}
        notes = mw.hand_notes(boards, from_stated, ME)
        self.assertEqual(notes, {'Assumed in their hand': 'Time Flies x2', "Mordred's hand": 'unknown'})


if __name__ == '__main__':
    unittest.main()
