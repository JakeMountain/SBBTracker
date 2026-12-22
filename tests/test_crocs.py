"""
Captain Croc: Croc Bait swallows a character and puts a Croc in its place, whose Last Breath summons it. The fight
boards show only the Croc, so the tracker follows what each of your Crocs holds through the shop, and learns what any
Croc held from a fight where it came out (log_parser.Crocs). The line shapes are the revived client's (Dec 2026).
"""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import unittest
from collections import Counter
from pathlib import Path

from sbbtracker import sim_input
from sbbtracker.parsers import log_parser

ME = 'Me        '
OPP = 'Player8   '
PLAYER = ("=='{name}'=={account} Health:20 Gold:0 XP:0 NextLevelXP:3 Level:6 Place:1 Wins:0 Treasures:0 "
          "TeamAlign:None {hero}")
BRAWL = (f"[RECV] @0 [ActionEnterBrawlPhase] {ME}<U>" + PLAYER.format(name='Me', account='A' * 32, hero='Hero<00000001>')
         + f" --> {OPP}<x>" + PLAYER.format(name='Player8', account='B' * 32, hero='Hero<00000002>'))
SHOP = f"[RECV] @0 [ActionEnterShopPhase] {ME}<U>" + PLAYER.format(name='Me', account='A' * 32,
                                                                   hero='Hero<00000001>') + f" --> {OPP}<x> Round:5"
DONE = f"[RECV] @0 [ActionBrawlComplete] {ME}<U> --> 3 --> {OPP}<x>"


def create(name, uid, zone, slot, stats='', player=ME, flags=''):
    you = '<U>' if player == ME else '<x>'
    return (f"[RECV] @0 [ActionCreateCard] {name}<{uid}> {player}{you}:{zone}[{slot}] {stats} Cost:3"
            + (f" Flags:+{flags}" if flags else ''))


def update(name, uid, zone, slot, stats, flags=''):
    return create(name, uid, zone, slot, stats, flags=flags).replace('ActionCreateCard', 'ActionUpdateCard')


def fx(effect, source, *targets):
    return f"[RECV] @0 [ActionPlayFX] {effect} {source} --> {','.join(targets) or source}"


def cast_croc_bait(target, croc_uid, slot):
    """A Croc Bait cast on `target` (name<uid>) in slot `slot`, as the log shows it."""
    return [f"[RECV] @0 [ActionCastSpell] CrocBait<0000ba17> --> {target}",
            "[RECV] @0 [ActionMoveCard] CrocBait<0000ba17> --> Spell[0]",
            f"[RECV] @0 [ActionRemoveCard] {target}",
            create('CaptainCroc', croc_uid, 'Char', slot, '10/10', flags='M')]


def fight(my_board, their_board=(), events=()):
    """A fight: the boards (as fight-board lines, with fresh uids) and what happens in it."""
    return [BRAWL, create('Hero', '0000e001', 'Hero', 0, '0/20', player=OPP),
            create('Hero', '0000e000', 'Hero', 0, '0/20'), *my_board, *their_board,
            *events, DONE]


def pop(croc, *came_out):
    """A Croc dying and what comes out of it: (create line, name<uid>) pairs."""
    lines = [f"[RECV] @0 [ActionDeath] {croc}", fx('FX_GENERIC_LASTBREATH', croc)]
    for line, ref in came_out:
        lines += [line, fx('FX_UNIQUE_CAPTAINCROC_SUMMON', ref)]
    return lines


def run(lines):
    state = log_parser.LogState()
    updates = []
    for action in log_parser.parse(iter(line + '\n' for line in lines)):
        updates.extend(state.handle(action))
    return updates


def boards(updates, job=log_parser.JOB_BOARDINFO):
    return [update.state for update in updates if update.job == job]


def crocs(board, player=ME):
    """{slot: [(name, attack, health, golden)] of what it holds, or None when that isn't known} of the Crocs."""
    return {card.slot: None if card.swallowed is None else
            [(c.content_id, c.cardattack, c.cardhealth, c.is_golden) for c in card.swallowed]
            for card in board[player] if card.content_id == 'CaptainCroc'}


WITCH = 'WickedWitchoftheEast<0000a001>'
MY_WITCH = create('WickedWitchoftheEast', '0000a001', 'Char', 3, '208/52', flags='MG')


class YourCrocTest(unittest.TestCase):
    def test_a_croc_holds_what_croc_bait_swallowed_with_the_stats_it_had(self):
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       update('CaptainCroc', '0000c001', 'Char', 3, '11/11'),  # (a buff on the Croc stays its own)
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '11/11')])])
        board = boards(updates)[0]
        self.assertEqual(crocs(board), {'3': [('WickedWitchoftheEast', 208, 52, True)]})
        # The simulator is given it in the Croc's slot, with the spells cast before the swallow, and the spells
        # cast by now (Croc Bait itself is one): what a Scion of the Storm would count since. (The card's id is the
        # game's: "WEST" for the East.)
        data = sim_input.to_sim_input(board)[ME]
        self.assertEqual(data['characters'][0]['swallowed'], [{
            'id': 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', 'attack': 208, 'health': 52, 'golden': True, 'cost': 3,
            'position': 4, 'tribes': ['evil', 'mage'], 'quest_counter': -1, 'spells_cast': 0}])
        self.assertEqual(data['spells_cast'], 1)

    def test_the_spells_cast_since_the_swallow_are_counted(self):
        spell = '[RECV] @0 [ActionCastSpell] {}<0000d00{}> --> NONE<00000000>'
        updates = run([SHOP, spell.format('FreeRoll', 1), MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       spell.format('ForGlory!', 2), spell.format('FreeRoll', 3),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10')])])
        data = sim_input.to_sim_input(boards(updates)[0])[ME]
        self.assertEqual((data['characters'][0]['swallowed'][0]['spells_cast'], data['spells_cast']), (1, 4))

    def test_your_spell_count_is_always_given_and_an_opponents_never(self):
        # A Scion of the Storm arriving mid-fight counts your spells this game. The log's CastSpell lines are that
        # count (2026-12-10: four Scions out of Crocs, each exact); without it the simulator reads the board's
        # Scions, which over-count by what they gained themselves.
        spell = '[RECV] @0 [ActionCastSpell] {}<0000d00{}> --> NONE<00000000>'
        updates = run([SHOP, spell.format('FreeRoll', 1), spell.format('ForGlory!', 2),
                       *fight([create('Cat', 'f0000001', 'Char', 3, '7/7')])])
        data = sim_input.to_sim_input(boards(updates)[0])
        self.assertEqual(data[ME]['spells_cast'], 2)
        self.assertEqual([d.get('spells_cast') for who, d in data.items() if who != ME], [None])

    def test_a_croc_is_found_on_the_fight_board_by_its_slot(self):
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionMoveCard] CaptainCroc<0000c001> --> Char[5]",
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 5, '10/10'),
                               create('Cat', 'f0000002', 'Char', 3, '1/1')])])
        self.assertEqual(crocs(boards(updates)[0]), {'5': [('WickedWitchoftheEast', 208, 52, True)]})

    def test_three_crocs_combined_hold_all_they_held_in_order(self):
        lines = [SHOP]
        for n, slot in enumerate((0, 1, 2)):
            lines += [create('Cat', f'0000a00{n}', 'Char', slot, f'{n + 1}/{n + 1}', flags='M'),
                      *cast_croc_bait(f'Cat<0000a00{n}>', f'0000c00{n}', slot)]
        lines += [fx('FX_TRIPLECARDS_START', 'CaptainCroc<0000c000>', 'CaptainCroc<0000c000>',
                     'CaptainCroc<0000c001>', 'CaptainCroc<0000c002>'),
                  *[f"[RECV] @0 [ActionRemoveCard] CaptainCroc<0000c00{n}>" for n in range(3)],
                  create('CaptainCroc', '0000c00g', 'Char', 1, '20/20', flags='MG'),
                  *fight([create('CaptainCroc', 'f0000001', 'Char', 1, '20/20', flags='G')])]
        self.assertEqual(crocs(boards(run(lines))[0]),
                         {'1': [('Cat', 1, 1, False), ('Cat', 2, 2, False), ('Cat', 3, 3, False)]})

    def test_an_upgraded_croc_keeps_what_it_held(self):
        # Knighthood (or Hand of Midas) turns a card into its golden self: a transform, and a new card
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionCastSpell] Knighthood<0000b002> --> CaptainCroc<0000c001>",
                       "[RECV] @0 [ActionTransformCard] CaptainCroc<0000c001>",
                       "[RECV] @0 [ActionRemoveCard] CaptainCroc<0000c001>",
                       create('CaptainCroc', '0000c002', 'Char', 3, '20/20', flags='MG'),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '20/20', flags='G')])])
        self.assertEqual(crocs(boards(updates)[0]), {'3': [('WickedWitchoftheEast', 208, 52, True)]})

    def test_croc_bait_cast_twice_swallows_the_croc_it_made(self):
        # Wand of Weirding casts a bought spell twice; the log shows only the first cast. The second Croc Bait shows
        # as the new Croc removed and another made in its place: a Croc holding a Croc holding the Witch.
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionRemoveCard] CaptainCroc<0000c001>",
                       create('CaptainCroc', '0000c002', 'Char', 3, '10/10', flags='M'),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10')])])
        board = boards(updates)[0]
        self.assertEqual(crocs(board), {'3': [('CaptainCroc', 10, 10, False)]})
        inner = sim_input.to_sim_input(board)[ME]['characters'][0]['swallowed'][0]
        self.assertEqual([(c['id'], c['attack'], c['health']) for c in inner['swallowed']],
                         [('SBB_CHARACTER_WICKEDWITCHOFTHEWEST', 208, 52)])

    def test_a_croc_removed_later_is_not_swallowed(self):
        # (selling the Croc after the cast is no second cast: the next card made holds nothing of it)
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionCastSpell] FreeRoll<0000d001> --> NONE<00000000>",
                       "[RECV] @0 [ActionRemoveCard] CaptainCroc<0000c001>",
                       create('CaptainCroc', '0000c002', 'Char', 3, '10/10', flags='M'),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10')])])
        self.assertEqual(crocs(boards(updates)[0]), {'3': None})

    def test_a_plain_copy_of_a_croc_holds_nothing(self):
        # Evil Twin: "Create a plain copy of a Good character". Cast twice (Wand of Weirding), it makes two.
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionCastSpell] EvilTwin<0000b003> --> CaptainCroc<0000c001>",
                       create('CaptainCroc', '0000c002', 'Hand', 0, '10/10'),
                       create('CaptainCroc', '0000c003', 'Hand', 1, '10/10'),
                       "[RECV] @0 [ActionMoveCard] CaptainCroc<0000c003> --> Char[4]",
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10'),
                               create('CaptainCroc', 'f0000002', 'Char', 4, '10/10')])])
        # (the one left in the hand, slot 0, holds nothing too)
        self.assertEqual(crocs(boards(updates)[0]), {'3': [('WickedWitchoftheEast', 208, 52, True)], '4': [], '0': []})

    def test_a_croc_in_your_hand_is_followed_too(self):
        # (a card summons from the hand: Time Flies, Mordred)
        updates = run([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionMoveCard] CaptainCroc<0000c001> --> Hand[2]",
                       *fight([create('CaptainCroc', 'f0000001', 'Hand', 2, '10/10')])])
        self.assertEqual(crocs(boards(updates)[0]), {'2': [('WickedWitchoftheEast', 208, 52, True)]})

    def test_a_croc_made_before_the_tracker_was_watching_is_learned_when_it_comes_out(self):
        first = fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10')],
                      events=pop('CaptainCroc<f0000001>',
                                 (create('Cat', 'f0000002', 'Char', 3, '7/7'), 'Cat<f0000002>')))
        updates = run([SHOP, create('CaptainCroc', '0000c001', 'Char', 3, '10/10'), *first,
                       SHOP, create('CaptainCroc', '0000c001', 'Char', 3, '10/10'),
                       *fight([create('CaptainCroc', 'f0000009', 'Char', 3, '10/10')])])
        before, after = boards(updates)
        self.assertEqual(crocs(before), {'3': None})
        self.assertEqual(crocs(after), {'3': [('Cat', 7, 7, False)]})
        # (what came out had its own stats: the simulator takes no aura off them)
        inside = sim_input.to_sim_input(after)[ME]['characters'][0]['swallowed'][0]
        self.assertTrue(inside['own_stats'])
        self.assertEqual(sim_input.to_sim_input(after)[ME]['spells_cast'], 0)  # (yours is always given)
        # (and that fight's odds are worked out again with it)
        hindsight, revealed = boards(updates, log_parser.JOB_HINDSIGHT)[0]
        self.assertEqual(revealed, {'croc': {ME: Counter({('Cat', False): 1})}})
        self.assertEqual(crocs(hindsight), {'3': [('Cat', 7, 7, False)]})


class TheirCrocTest(unittest.TestCase):
    def their_croc(self, uid, slot, golden=False):
        return create('CaptainCroc', uid, 'Char', slot, '20/20' if golden else '10/10', player=OPP,
                      flags='G' if golden else '')

    def came_out(self, name, uid, slot, stats):
        return create(name, uid, 'Char', slot, stats, player=OPP), f'{name}<{uid}>'

    def test_a_fight_where_their_croc_came_out_is_worked_out_again(self):
        updates = run([SHOP, *fight([create('Cat', 'f0000001', 'Char', 0, '50/50')],
                                    [self.their_croc('f0000002', 0, golden=True)],
                                    pop('CaptainCroc<f0000002>', self.came_out('Aon', 'f0000003', 0, '30/30'),
                                        self.came_out('Cat', 'f0000004', 1, '2/2')))])
        board = boards(updates)[0]
        self.assertEqual(crocs(board, OPP), {'0': None})  # (the odds before the fight couldn't know)
        [(hindsight, revealed)] = boards(updates, log_parser.JOB_HINDSIGHT)
        self.assertEqual(revealed, {'croc': {OPP: Counter({('Aon', False): 1, ('Cat', False): 1})}})
        self.assertEqual(crocs(hindsight, OPP), {'0': [('Aon', 30, 30, False), ('Cat', 2, 2, False)]})
        # the hindsight boards are new: the boards the other threads were given stay as they were
        self.assertIsNone(next(c for c in board[OPP] if c.content_id == 'CaptainCroc').swallowed)

    def test_no_re_run_while_a_croc_of_theirs_stays_shut(self):
        updates = run([SHOP, *fight([create('Cat', 'f0000001', 'Char', 0, '50/50')],
                                    [self.their_croc('f0000002', 0), self.their_croc('f0000003', 1)],
                                    pop('CaptainCroc<f0000002>', self.came_out('Aon', 'f0000004', 0, '30/30')))])
        self.assertEqual(boards(updates, log_parser.JOB_HINDSIGHT), [])

    def test_a_croc_summoned_twice_by_a_doubled_last_breath_counts_once(self):
        events = pop('CaptainCroc<f0000002>', self.came_out('Aon', 'f0000003', 0, '30/30'))
        events += pop('CaptainCroc<f0000002>', self.came_out('Aon', 'f0000004', 1, '30/30'))[1:]
        updates = run([SHOP, *fight([create('Cat', 'f0000001', 'Char', 0, '50/50')],
                                    [self.their_croc('f0000002', 0)], events)])
        [(hindsight, revealed)] = boards(updates, log_parser.JOB_HINDSIGHT)
        self.assertEqual(crocs(hindsight, OPP), {'0': [('Aon', 30, 30, False)]})


class PlayedFightTest(unittest.TestCase):
    """The corpus game of 2026-12-09 (b): a golden Wicked Witch of the East swallowed in round 17's shop."""

    def test_one_cast_that_swallows_several_gives_each_croc_the_card_in_its_place(self):
        # One Croc Bait can swallow several of your cards, board and hand: each is removed and its Croc made in its
        # place on the next line. The cast's target is only one of them, here the last (as on 2026-12-16).
        scion = create('ScionoftheStorm', '0000a002', 'Char', 1, '40/30', flags='M')
        lordy = create('Lordy', '0000a003', 'Hand', 0, '25/25', flags='M')
        updates = run([SHOP, MY_WITCH, scion, lordy,
                       f"[RECV] @0 [ActionCastSpell] CrocBait<0000ba17> --> {WITCH}",
                       "[RECV] @0 [ActionMoveCard] CrocBait<0000ba17> --> Spell[0]",
                       "[RECV] @0 [ActionRemoveCard] ScionoftheStorm<0000a002>",
                       create('CaptainCroc', '0000c001', 'Char', 1, '10/10', flags='M'),
                       "[RECV] @0 [ActionRemoveCard] Lordy<0000a003>",
                       create('CaptainCroc', '0000c002', 'Hand', 0, '10/10', flags='M'),
                       f"[RECV] @0 [ActionRemoveCard] {WITCH}",
                       create('CaptainCroc', '0000c003', 'Char', 3, '10/10', flags='M'),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 1, '10/10'),
                               create('CaptainCroc', 'f0000002', 'Hand', 0, '10/10'),
                               create('CaptainCroc', 'f0000003', 'Char', 3, '10/10')])])
        self.assertEqual(crocs(boards(updates)[0]), {'1': [('ScionoftheStorm', 40, 30, False)],
                                                     '0': [('Lordy', 25, 25, False)],
                                                     '3': [('WickedWitchoftheEast', 208, 52, True)]})

    def test_a_card_removed_without_a_croc_right_after_is_not_swallowed(self):
        # (a card sold while the cast is still the last spell: the next Croc made isn't holding it)
        scion = create('ScionoftheStorm', '0000a002', 'Char', 1, '40/30', flags='M')
        updates = run([SHOP, MY_WITCH, scion, *cast_croc_bait(WITCH, '0000c001', 3),
                       "[RECV] @0 [ActionRemoveCard] ScionoftheStorm<0000a002>",
                       create('Lordy', '0000a003', 'Hand', 0, '25/25', flags='M'),
                       create('CaptainCroc', '0000c002', 'Char', 1, '10/10', flags='M'),
                       *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10'),
                               create('CaptainCroc', 'f0000002', 'Char', 1, '10/10')])])
        self.assertEqual(crocs(boards(updates)[0]), {'3': [('WickedWitchoftheEast', 208, 52, True)], '1': None})

    def test_the_croc_holds_the_witch(self):
        path = Path(__file__).parent / 'fixtures' / 'logs' / 'corpus' / '2026-12-09-b.log.gz'
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as log:
            updates = run(line.rstrip('\n') for line in log)
        held = [crocs(board) for board in boards(updates) if crocs(board)]
        self.assertEqual(held, [{'3': [('WickedWitchoftheEast', 208, 52, True)]}])


class RecordedGameTest(unittest.TestCase):
    """
    The game of 2026-12-06 23:22 (the game's record file: record_4ec9dc53, read with the record layout of
    docs/data-sources.md section 2), its Crocs as the text log shows them, with the record's uids. Wand of Weirding
    came in between the first triple and the next Croc Bait.
    """

    def test_two_golden_crocs_one_made_of_crocs_holding_crocs(self):
        def bait(name, uid, slot, croc, twice=None):
            lines = [create(name, uid, 'Char', slot, '30/30', flags='M'),
                     *cast_croc_bait(f'{name}<{uid}>', croc, slot)]
            if twice:  # (Wand of Weirding: the second cast swallows the Croc the first made)
                lines += [f"[RECV] @0 [ActionRemoveCard] CaptainCroc<{croc}>",
                          create('CaptainCroc', twice, 'Char', slot, '10/10', flags='M')]
            return lines

        def triple(crocs, golden, slot):
            return [fx('FX_TRIPLECARDS_START', f'CaptainCroc<{crocs[0]}>', *[f'CaptainCroc<{c}>' for c in crocs]),
                    *[f"[RECV] @0 [ActionRemoveCard] CaptainCroc<{c}>" for c in crocs],
                    create('CaptainCroc', golden, 'Char', slot, '20/20', flags='MG')]

        lines = [SHOP,
                 *bait('ScionoftheStorm', 'ee0cadac', 2, '6263ca33'),
                 *bait('MonsterBook', '05222928', 3, '38cad386'),
                 *bait('TheGreatPumpkin', '55f0e776', 1, '33b4b3a7'),
                 *triple(['6263ca33', '38cad386', '33b4b3a7'], '26efbc40', 2),
                 "[RECV] @0 [ActionMoveCard] CaptainCroc<26efbc40> --> Char[6]",
                 *bait('ScionoftheStorm', '2e3ad995', 1, '69c03bc5', twice='aab203a6'),
                 *bait('TheGreatPumpkin', '5e765cb0', 3, '0032892e', twice='e4384d51'),
                 "[RECV] @0 [ActionCastSpell] EvilTwin<c6368e5d> --> CaptainCroc<26efbc40>",
                 create('CaptainCroc', 'e6069621', 'Hand', 1, '10/10'),
                 create('CaptainCroc', '1839de2a', 'Hand', 2, '10/10'),
                 *triple(['aab203a6', 'e4384d51', 'e6069621'], 'b17cf01d', 5),
                 "[RECV] @0 [ActionMoveCard] CaptainCroc<1839de2a> --> Char[3]",
                 *fight([create('CaptainCroc', '35411cbc', 'Char', 3, '10/10'),
                         create('CaptainCroc', '3c6e93b1', 'Char', 5, '74/26', flags='G'),
                         create('CaptainCroc', 'beebf6cc', 'Char', 6, '81/47', flags='G')])]
        board = boards(run(lines))[0]
        names = {slot: None if held is None else [name for name, *_ in held] for slot, held in crocs(board).items()}
        # In the fight, slot 6 gave Scion, Monster Book, Great Pumpkin; slot 5 two Crocs, which gave the Scion and
        # the Great Pumpkin; slot 3 (Evil Twin's copy) nothing.
        self.assertEqual(names, {'6': ['ScionoftheStorm', 'MonsterBook', 'TheGreatPumpkin'],
                                 '5': ['CaptainCroc', 'CaptainCroc'], '3': []})
        golden = next(card for card in board[ME] if card.content_id == 'CaptainCroc' and card.slot == '5')
        self.assertEqual([inner.swallowed[0].content_id for inner in golden.swallowed],
                         ['ScionoftheStorm', 'TheGreatPumpkin'])
        # (and the fight can be simulated: no Croc is unknown)
        from sbbbattlesim.simulate import simulate_brawl
        self.assertEqual(len(simulate_brawl(sim_input.to_sim_input(board), 2)), 2)


    def test_the_cast_that_swallowed_eleven(self):
        # 2026-12-16 round 16: one Croc Bait on a Scion swallowed all eleven cards on the board and in the hand (the
        # Scion last), then three triples made golden Crocs. The final fight gave back what each held (slot 5's
        # golden Croc had no room for its Time Flies).
        path = Path(__file__).parent / 'fixtures' / 'logs' / 'croc-bait-eleven.log.gz'
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as log:
            updates = run(line.rstrip('\n') for line in log)
        last = [crocs(board) for board in boards(updates) if crocs(board)][-1]
        names = {slot: [name + (' golden' if golden else '') for name, _, _, golden in held]
                 for slot, held in last.items()}
        self.assertEqual(names, {'0': ['ScionoftheStorm'], '1': ['TimeFlies golden'],
                                 '3': ['BabaYaga', 'SpellWeaver', 'Aon golden'],
                                 '5': ['ScionoftheStorm golden', 'Lordy', 'TimeFlies'],
                                 '6': ['CaptainCroc golden', 'BabaYaga', 'Lordy golden']})


class ShopViewTest(unittest.TestCase):
    """What the overlay is told of your Crocs in the shop (JOB_CROCS): by where each is, what it holds."""

    @staticmethod
    def views(lines):
        return [update.state for update in run(lines) if update.job == log_parser.JOB_CROCS]

    def test_your_croc_and_what_it_holds_by_its_place(self):
        views = self.views([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                            "[RECV] @0 [ActionMoveCard] CaptainCroc<0000c001> --> Hand[2]"])
        witch = {'id': 'WickedWitchoftheEast', 'golden': True, 'attack': 208, 'health': 52, 'own_stats': False,
                 'held': []}
        self.assertEqual(views[-2:], [{('Char', 3): [witch]}, {('Hand', 2): [witch]}])

    def test_a_croc_inside_says_what_it_holds(self):
        views = self.views([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                            "[RECV] @0 [ActionRemoveCard] CaptainCroc<0000c001>",
                            create('CaptainCroc', '0000c002', 'Char', 3, '10/10', flags='M')])
        (inner,) = views[-1][('Char', 3)]
        self.assertEqual((inner['id'], [held['id'] for held in inner['held']]),
                         ('CaptainCroc', ['WickedWitchoftheEast']))

    def test_a_croc_whose_contents_are_unknown_says_so(self):
        # (made before the tracker was watching: no cast seen)
        views = self.views([SHOP, create('CaptainCroc', '0000c001', 'Char', 2, '10/10', flags='M')])
        self.assertEqual(views[-1], {('Char', 2): None})

    def test_nothing_during_a_fight_and_back_in_the_next_shop(self):
        views = self.views([SHOP, MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3),
                            *fight([create('CaptainCroc', 'f0000001', 'Char', 3, '10/10')]), SHOP])
        self.assertEqual([list(view) for view in views], [[('Char', 3)], [], [('Char', 3)]])

    def test_nothing_before_the_shop(self):
        # (the board is shown only in the shop: before the first one there is nothing to point at)
        self.assertEqual(self.views([MY_WITCH, *cast_croc_bait(WITCH, '0000c001', 3)]), [])


class NotesTest(unittest.TestCase):
    def test_the_stats_panel_says_what_your_croc_holds(self):
        from sbbtracker.windows import main_windows as mw
        witch = {'id': 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', 'attack': 208, 'health': 52, 'golden': True}
        from_stated = {ME: {'hero': 'H', 'hand': [], 'characters': [{'id': 'SBB_CHARACTER_CAPTAINCROC',
                                                                     'swallowed': [witch]}]}}
        notes = mw.hand_notes({ME: []}, from_stated, ME)
        self.assertEqual(notes, {'In your Captain Croc': 'Golden Wicked Witch of the East 208/52'})

    def test_a_croc_inside_a_croc_says_what_that_one_holds(self):
        from sbbtracker.windows import main_windows as mw
        witch = {'id': 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', 'attack': 208, 'health': 52, 'golden': True}
        inner = {'id': 'SBB_CHARACTER_CAPTAINCROC', 'attack': 10, 'health': 10, 'golden': False, 'swallowed': [witch]}
        from_stated = {ME: {'hero': 'H', 'hand': [], 'characters': [{'id': 'SBB_CHARACTER_CAPTAINCROC',
                                                                     'swallowed': [inner]}]}}
        self.assertEqual(mw.hand_notes({ME: []}, from_stated, ME),
                         {'In your Captain Croc': 'Captain Croc 10/10 (Golden Wicked Witch of the East 208/52)'})


if __name__ == '__main__':
    unittest.main()
