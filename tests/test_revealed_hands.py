"""An opponent's hand is never logged, but a card that comes out of it during a fight is. The tracker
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

    def test_a_card_that_was_on_the_board_all_along_does_not_take_the_one_in_the_hand(self):
        def boards(*golden):
            cards = fight_boards()
            cards[OPP] += [card(OPP, 'TimeFlies', 'Char', 3 + i, flags='G' if g else '') for i, g in enumerate(golden)]
            return cards
        self.reveals.start_fight(boards(False))
        self.reveals.observe(card(OPP, 'TimeFlies', 'Char', 1))
        self.reveals.observe(BRAWL_DONE)
        for golden, in_hand in (([False], 1), ([False, False], 0)):  # (the same one still there; then one more)
            fight = boards(*golden)
            self.reveals.start_fight(fight)
            self.assertEqual(len(self.hand(fight)), in_hand)
            self.reveals.observe(BRAWL_DONE)

    def test_a_card_merged_into_a_golden_one_on_the_board_leaves_the_hand(self):
        self.fight(summoned=[(OPP, False)])
        boards = fight_boards()
        boards[OPP].append(card(OPP, 'TimeFlies', 'Char', 3, '4/4', 'G'))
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


def created(name, uid, slot=1, stats='2/2', flags='', player=OPP):
    return (f'[ActionCreateCard] {name}<{uid}> {player.ljust(10)}<x>:Char[{slot}] {stats} Cost:4'
            + (f' Flags:{flags}' if flags else ''))


def fx(effect, source, target=None):
    return f'[ActionPlayFX] {effect} {source} --> {target or source}'


DIES = '[ActionDeath] Zebracorn<000000aa>'
FLIES = [created('TimeFlies', '00000001'), fx('FX_GENERIC_SUMMON', 'TimeFlies<00000001>')]
MORE_FLIES = [created('TimeFlies', '00000002', 2), fx('FX_GENERIC_SUMMON', 'TimeFlies<00000002>')]


def slay():
    """The opponent's Southern Siren slays a Time Flies."""
    return fx('FX_GENERIC_SLAY', 'SouthernSiren<000000bb>', 'TimeFlies<000000cc>')


class CameFromTheHandTest(unittest.TestCase):
    """A card came out of a hand when what caused its arrival takes cards from the hand, whichever card it is."""

    def shown(self, *lines, treasures=(), golden_siren=False):
        """What the opponent's hand is known to hold after a fight with these lines: the tracker's live reading,
        which must be the replay's too."""
        from sbbtracker import fight_replay
        siren = action(f'[RECV] @0 {created("SouthernSiren", "000000bb", 0, "10/10", "G" if golden_siren else "")}')
        boards = fight_boards()
        boards[OPP].append(siren)
        boards[OPP] += [card(OPP, name, 'Treasure', slot, '') for slot, name in enumerate(treasures)]
        reader = fight_replay._FightReader(boards, '')
        reveals = log_parser.RevealedHands()
        reveals.start_fight(boards)
        for line_no, line in enumerate(lines):
            reveals.observe(action(f'[RECV] @0 {line}'))
            kind, _, text = line.partition(' ')
            reader.event(kind.strip('[]'), text, line_no)
        reveals.observe(BRAWL_DONE)
        live = [(c.content_id, c.golden, c.attack, c.health) for c in reveals.known[OPP]]
        fight = fight_replay.LoggedFight('x', 0, 1, ME, {}, [])
        reader.finish(fight)
        self.assertEqual([(c['golden'], c['attack'], c['health']) for c in fight.from_hand.get(OPP, [])],
                         [c[1:] for c in live])
        return live

    def test_a_time_flies_nothing_else_accounts_for_came_from_the_hand(self):
        others = fx('FX_GENERIC_SLAY', 'LightningDragon<000000dd>', 'Zebracorn<000000aa>')
        cat = [fx('FX_GENERIC_LASTBREATH', 'BlackCat<000000ee>'), created('Cat', '00000009', 0, '1/1')]
        for lines in ([DIES, *FLIES], [DIES, FLIES[0]], [DIES, others, *FLIES], [DIES, *cat, *FLIES]):
            with self.subTest(lines=lines):
                self.assertEqual(self.shown(*lines), [('TimeFlies', False, 2, 2)])

    def test_mordred_shows_any_card_with_the_stats_it_had_in_the_hand(self):
        lines = [DIES, created('SouthernSiren', '00000005', 0, '20/20', 'G'),
                 fx('FX_UNIQUE_MORDRED_SUMMON', 'Mordred<000000ff>', 'SouthernSiren<00000005>'),
                 f'[ActionUpdateCard] SouthernSiren<00000005> {OPP}<x>:Char[0] 30/20 Cost:5 Flags:+G']
        self.assertEqual(self.shown(*lines), [('SouthernSiren', True, 20, 20)])
        flies = [DIES, FLIES[0], fx('FX_UNIQUE_MORDRED_SUMMON', 'Mordred<000000ff>', 'TimeFlies<00000001>')]
        self.assertEqual(self.shown(*flies), [('TimeFlies', False, 2, 2)])

    def test_a_captain_croc_from_the_hand_is_left_out(self):
        # what it holds isn't known, and there are no odds with such a Croc
        self.assertEqual(self.shown(DIES, created('CaptainCroc', '00000005'), fx(
            'FX_UNIQUE_MORDRED_SUMMON', 'Mordred<000000ff>', 'CaptainCroc<00000005>')), [])

    def test_a_card_with_a_summon_effect_of_its_own_did_not_come_from_the_hand(self):
        for effect in ('FX_UNIQUE_CAPTAINCROC_SUMMON', 'FX_UNIQUE_MIRRORMIRROR_SUMMON',
                       'FX_UNIQUE_PHOENIXFEATHER_SUMMON', 'FX_GENERIC_SUMMON_JUMPING'):
            with self.subTest(effect=effect):
                self.assertEqual(self.shown(DIES, FLIES[0], fx(effect, 'TimeFlies<00000001>')), [])
        self.assertEqual(self.shown(DIES, FLIES[0], fx('FX_GENERIC_TRANSFORMATION', 'Polywoggle<000000dd>',
                                                       'TimeFlies<00000001>')), [])

    def test_a_copy_or_random_summon_an_ability_announced_did_not_come_from_the_hand(self):
        from_hand = [('TimeFlies', False, 2, 2)]
        wombats = [created('WombatsinDisguise', '000000dd', 5, '6/6'), DIES,
                   fx('FX_GENERIC_LASTBREATH', 'WombatsinDisguise<000000dd>')]
        for lines, golden, shown in (
                ([DIES, slay(), *FLIES], False, []),
                ([DIES, slay(), *FLIES, *MORE_FLIES], False, from_hand),  # one copy, then the hand's
                ([DIES, slay(), *FLIES, *MORE_FLIES], True, []),  # a golden Siren makes two
                ([DIES, slay(), *FLIES, slay(), *MORE_FLIES], False, []),  # its Slay triggered twice
                ([DIES, slay(), *FLIES, DIES, *MORE_FLIES], True, from_hand),  # (no room for the second copy)
                ([*wombats, *FLIES], False, []),
                ([*wombats, *FLIES, *MORE_FLIES], False, from_hand)):
            with self.subTest(lines=lines, golden=golden):
                self.assertEqual(self.shown(*lines, golden_siren=golden), shown)

    def test_a_reduplicators_copy_of_the_first_summon_did_not_come_from_the_hand(self):
        one, two = [('TimeFlies', False, 2, 2)], [('TimeFlies', False, 2, 2)] * 2
        both = [DIES, *FLIES, *MORE_FLIES]
        self.assertEqual(self.shown(*both), two)
        self.assertEqual(self.shown(*both, treasures=['Reduplicator']), one)
        # with no room there is no copy, and the next death brings out the next one of the hand
        self.assertEqual(self.shown(DIES, *FLIES, DIES, *MORE_FLIES, treasures=['Reduplicator']), two)
        # only the first summon is copied, and a Statue put in a character's place is not a summon
        self.assertEqual(self.shown(DIES, created('Cat', '00000009', 0, '1/1'), *FLIES, *MORE_FLIES,
                                    treasures=['Reduplicator']), two)
        statue = ['[ActionRemoveCard] Zebracorn<000000aa>', created('Statue', '00000009', 0, '0/6')]
        self.assertEqual(self.shown(*statue, *both, treasures=['Reduplicator']), one)


class NotesTest(unittest.TestCase):
    def test_notes(self):
        from sbbtracker.windows import main_windows as mw
        boards = fight_boards()
        boards[OPP] += log_parser.assumed_cards(OPP, [log_parser.HandCard('TimeFlies', False, 2, 2)] * 2)
        from_stated = {ME: {'hero': 'SBB_HERO_FATE', 'hand': []}, OPP: {'hero': 'SBB_HERO_MORDRED', 'hand': []}}
        notes = mw.hand_notes(boards, from_stated, ME)
        self.assertEqual(notes, {'Assumed in their hand': 'Time Flies x2', "Mordred's hand": 'unknown'})


if __name__ == '__main__':
    unittest.main()
