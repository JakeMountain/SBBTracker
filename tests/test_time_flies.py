"""Time Flies: summoned from hand when one of your characters dies. Fight boards in the log have no hand,
so the parser keeps the local player's hand and adds it, and the simulator plays the hand card."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser

TIME_FLIES = 'SBB_CHARACTER_LEAPFROG'


def action(line):
    """One [RECV] log line, as the parser turns it into an Action."""
    line = line.split(' ', 2)[2]  # drop "[RECV] @0 "
    return log_parser.Action(log_parser.process_line(line, None))


class HandTrackerTest(unittest.TestCase):
    def setUp(self):
        self.hands = log_parser.HandTracker()

    def feed(self, *lines):
        for line in lines:
            self.hands.observe(action(line))

    def board(self, playerid='Mountain23'):
        brawl = {playerid: [], 'Krampus': []}
        self.hands.add_to(brawl)
        return brawl[playerid]

    def test_bought_card_is_added_to_the_fight_board(self):
        self.feed('[RECV] @0 [ActionCreateCard] TimeFlies<75c8c5aa> Mountain23<U>:Shop[4] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<75c8c5aa> --> Hand[0]',
                  '[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M')
        board = self.board()
        self.assertEqual([(c.content_id, c.zone, c.task) for c in board],
                         [('TimeFlies', 'Hand', log_parser.TASK_GETROUNDGATHER)])

    def test_post_fight_recreation_does_not_duplicate(self):
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionCreateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionUpdateCard] TimeFlies<f894a4b2> Mountain23<U>:Hand[2] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<f894a4b2> --> Hand[1]')
        self.assertEqual([c.card_uid for c in self.board()], ['75c8c5aa', 'f894a4b2'])
        self.assertEqual(self.board()[1].slot, '1')

    def test_after_a_fight_the_hand_is_what_the_game_shows_again(self):
        """A card can leave the hand unseen: a Green Knight turned into a Cupid as a fight began, with no line for it, and
        stayed for the rest of the game, a fifth card in a hand of 4 (croc-bait-eleven.log.gz, rounds 13 to 15)."""
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<26ba5397> Mountain23<U>:Hand[0] 14/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionUpdateCard] TheGreenKnight<81197009> Mountain23<U>:Hand[1] 34/30 Cost:6 Flags:+M')
        self.hands.observe(log_parser.RoundStart(action_type=log_parser.EVENT_ENTERSHOPPHASE, round_num=15))
        self.feed('[RECV] @0 [ActionCreateCard] Cupid<37eae93f> Mountain23<U>:Hand[1] 25/10 Cost:5 Flags:+M',
                  '[RECV] @0 [ActionCreateCard] TimeFlies<26ba5397> Mountain23<U>:Hand[0] 14/2 Cost:4 Flags:+M')
        # (in the order they came to it, as before)
        self.assertEqual([c.content_id for c in self.board()], ['TimeFlies', 'Cupid'])

    def test_played_or_removed_cards_leave_the_hand(self):
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionUpdateCard] BlackCat<0d188160> Mountain23<U>:Hand[1] 2/2 Cost:2 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<75c8c5aa> --> Char[3]',
                  '[RECV] @0 [ActionRemoveCard] BlackCat<0d188160>')
        self.assertEqual(self.board(), [])

    def test_a_card_taken_off_the_board_into_the_hand_is_in_the_hand(self):
        """The game doesn't show it again, only moves it (Player.log 2026-12-16, round 16: a Time Flies taken back off
        the board was lost from the hand, and then never came out in the simulated fight)."""
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Char[2] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<75c8c5aa> --> Hand[0]')
        board = self.board()
        self.assertEqual([(c.content_id, c.zone, c.slot) for c in board], [('TimeFlies', 'Hand', '0')])

    def test_a_card_taken_off_the_board_and_put_back_is_not_in_the_hand(self):
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Char[2] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<75c8c5aa> --> Hand[0]',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<75c8c5aa> --> Char[3]')
        self.assertEqual(self.board(), [])

    def test_the_hand_comes_out_oldest_card_first(self):
        """The game takes the Time Flies that has been in the hand longest first (hypothesis: one sighting, a card
        taken off the board into slot 2 came out before the one bought into slot 1)."""
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<aaaaaaaa> Mountain23<U>:Char[2] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionUpdateCard] TimeFlies<bbbbbbbb> Mountain23<U>:Hand[1] 2/2 Cost:4 Flags:+M',
                  '[RECV] @0 [ActionMoveCard] TimeFlies<aaaaaaaa> --> Hand[2]')
        self.assertEqual([c.card_uid for c in self.board()], ['aaaaaaaa', 'bbbbbbbb'])

    def test_board_that_already_has_a_hand_is_left_alone(self):
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M')
        sent = action('[RECV] @0 [ActionCreateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4')
        brawl = {'Mountain23': [sent]}
        self.hands.add_to(brawl)
        self.assertEqual(brawl['Mountain23'], [sent])

    def test_hand_reaches_the_simulator(self):
        self.feed('[RECV] @0 [ActionUpdateCard] TimeFlies<75c8c5aa> Mountain23<U>:Hand[0] 2/2 Cost:4 Flags:+M')
        board = [action('[RECV] @0 [ActionCreateCard] BlackCat<1811cc92> Mountain23<U>:Char[1] 12/6 Cost:2')]
        brawl = {'Mountain23': board}
        self.hands.add_to(brawl)
        state = sim_input.to_sim_input(brawl)
        self.assertEqual([(c['id'], c['attack'], c['health']) for c in state['Mountain23']['hand']],
                         [(TIME_FLIES, 2, 2)])


if __name__ == '__main__':
    unittest.main()
