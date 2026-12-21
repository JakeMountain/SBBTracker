"""Time Flies: summoned from hand when one of your characters dies. Fight boards in the log have no hand,
so the parser keeps the local player's hand and adds it, and the simulator plays the hand card."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from sbbbattlesim import fight, from_state
from sbbbattlesim.action import ActionReason
from sbbbattlesim.player import Player

from sbbtracker.parsers import log_parser
from sbbtracker.utils import asset_utils

TIME_FLIES = 'SBB_CHARACTER_LEAPFROG'


def action(line):
    """One [RECV] log line, as the parser turns it into an Action."""
    line = line.split(' ', 2)[2]  # drop "[RECV] @0 "
    return log_parser.Action(log_parser.process_line(line, None))


def char(id='SBB_CHARACTER_CAT', position=1, attack=1, health=1, golden=False):
    return {'id': id, 'attack': attack, 'health': health, 'golden': golden, 'cost': 1, 'position': position,
            'keywords': [], 'tribes': ['animal'], 'quest_counter': 0}


def player(characters, hand=()):
    return Player(id='p', hero='MISSING HERO', characters=characters, treasures=[], spells=[], level=4,
                  hand=list(hand))


def time_flies_summons(p):
    return [r for r in p.combat_records if r.reason == ActionReason.SUMMON and r.target.id == TIME_FLIES]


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
        state = from_state(asset_utils.replace_template_ids(brawl))
        self.assertEqual([(c['id'], c['attack'], c['health']) for c in state['Mountain23']['hand']],
                         [(TIME_FLIES, 2, 2)])


class SimulatorTest(unittest.TestCase):
    def test_stats(self):
        from sbbbattlesim.characters import registry
        cls = registry[TIME_FLIES]
        self.assertEqual((cls._attack, cls._health, cls._level), (2, 2, 4))

    def test_on_a_full_board_each_death_makes_room_for_one_time_flies_at_the_dead_slot(self):
        # (With more free slots one death brings out more: TO-042, the simulator's tests/test_hand_summons.py.)
        p = player([char(position=slot) for slot in range(1, 8)],
                   hand=[char(TIME_FLIES, position=1, attack=2, health=2),
                         char(TIME_FLIES, position=2, attack=2, health=2)])
        p.despawn(p.characters[1], reason=ActionReason.DAMAGE_WHILE_DEFENDING)
        self.assertEqual(p.characters[1].id, TIME_FLIES)
        self.assertEqual(len(p.hand), 1)
        p.despawn(p.characters[2], reason=ActionReason.DAMAGE_WHILE_DEFENDING)
        self.assertEqual(p.characters[2].id, TIME_FLIES)
        self.assertEqual(p.hand, [])
        p.despawn(p.characters[1], reason=ActionReason.DAMAGE_WHILE_DEFENDING)  # nothing left in hand
        self.assertIsNone(p.characters[1])

    def test_after_the_dead_characters_last_breath(self):
        # Log: Black Cat dies, its Cat takes the slot, then Time Flies goes to the next free spawn slot
        p = player([char('SBB_CHARACTER_BLACKCAT', position=2), char(position=3), char(position=4)],
                   hand=[char(TIME_FLIES, attack=2, health=2)])
        p.despawn(p.characters[2], reason=ActionReason.DAMAGE_WHILE_DEFENDING)
        self.assertEqual(p.characters[2].id, 'SBB_CHARACTER_CAT')
        self.assertEqual(p.characters[1].id, TIME_FLIES)

    def test_fight_counts_the_summons(self):
        enemy = player([char(position=1, attack=50, health=50)])
        enemy.id = 'e'
        me = player([char(position=1)], hand=[char(TIME_FLIES, attack=2, health=2)] * 2)
        fight(me, enemy)
        self.assertEqual(len(time_flies_summons(me)), 2)

    def test_summons_stat_shows_for_time_flies_in_hand(self):
        # Issue #13: full board, two Black Cats and a Time Flies in hand showed "summons expected 2"
        from sbbbattlesim.stats import calculate_adv_stats
        enemy = player([char(position=1, attack=50, health=50)])
        enemy.id = 'e'
        me = player([char(position=1)], hand=[char(TIME_FLIES, attack=2, health=2)])
        fight(me, enemy)
        self.assertEqual(calculate_adv_stats(me).get('average_number_of_summons'), 1)

    def test_summons_average_is_not_floored(self):
        from sbbbattlesim.stats import registry
        self.assertEqual(registry.stats['average_number_of_summons'].merge([2, 3, 3]), 2.7)

    def test_transform_is_not_a_summon(self):
        from sbbbattlesim.characters import registry
        p = player([char(position=1)])
        p.transform(p.characters[1], registry['SBB_CHARACTER_CAT'].new(player=p, position=1, golden=False))
        self.assertEqual([r for r in p.combat_records if r.reason == ActionReason.SUMMON], [])

    def test_no_hand_no_summon(self):
        enemy = player([char(position=1, attack=50, health=50)])
        enemy.id = 'e'
        me = player([char(position=1)])
        fight(me, enemy)
        self.assertEqual(time_flies_summons(me), [])


if __name__ == '__main__':
    unittest.main()
