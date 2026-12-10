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
        self.assertNotIn('spells_cast', sim_input.to_sim_input(after)[ME])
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

    def test_the_croc_holds_the_witch(self):
        path = Path(__file__).parent / 'fixtures' / 'logs' / 'corpus' / '2026-12-09-b.log.gz'
        with gzip.open(path, 'rt', encoding='utf-8', errors='replace') as log:
            updates = run(line.rstrip('\n') for line in log)
        held = [crocs(board) for board in boards(updates) if crocs(board)]
        self.assertEqual(held, [{'3': [('WickedWitchoftheEast', 208, 52, True)]}])


class NotesTest(unittest.TestCase):
    def test_the_stats_panel_says_what_your_croc_holds(self):
        from sbbtracker.windows import main_windows as mw
        witch = {'id': 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', 'attack': 208, 'health': 52, 'golden': True}
        from_stated = {ME: {'hero': 'H', 'hand': [], 'characters': [{'id': 'SBB_CHARACTER_CAPTAINCROC',
                                                                     'swallowed': [witch]}]}}
        notes = mw.hand_notes({ME: []}, from_stated, ME)
        self.assertEqual(notes, {'In your Captain Croc': 'Golden Wicked Witch of the East 208/52'})


if __name__ == '__main__':
    unittest.main()
