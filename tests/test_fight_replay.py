"""
The fight replay (sbbtracker/fight_replay.py, tools/fight_replay.py) on the committed fixture log: real fights are
cut into steps, replayed through the simulator with its random choices steered to the log, and compared step by step.
"""
import tests  # noqa: F401  (isolates APPDATA first)
from tests import planted_bug

import copy
import gzip
import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr

FIXTURE = Path(__file__).parent.joinpath('fixtures', 'logs', 'ranked-2games.log.gz')


def setUpModule():
    planted_bug.plant()  # (fight 21 diverges again: see tests/planted_bug.py)


def tearDownModule():
    planted_bug.remove()


class FightReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights(FIXTURE)
        cls.replays = [fr.replay_fight(fight) for fight in cls.fights]

    def clean_fight(self, with_winner=True):
        for fight, replay in zip(self.fights, self.replays):
            if replay.status == 'clean' and (fight.winner or not with_winner) and len(fight.steps) > 3:
                return fight
        self.fail('no fight replays cleanly')

    def test_every_fight_is_read_and_replayed(self):
        self.assertEqual(len(self.fights), 25)
        self.assertEqual([r.index for r in self.replays], list(range(25)))
        self.assertTrue(all(r.status in ('clean', 'diverged') for r in self.replays), [r.reason for r in self.replays])
        self.assertTrue(all(fight.result in ('win', 'loss', 'tie') for fight in self.fights))

    def test_steps_follow_the_logged_attacks(self):
        """One step per ActionAttack in the fights, plus each fight's start."""
        text = gzip.decompress(FIXTURE.read_bytes()).decode('utf-8', errors='replace')
        self.assertEqual(sum(len(fight.steps) - 1 for fight in self.fights), text.count('[ActionAttack]'))
        for fight in self.fights:
            self.assertEqual([step.index for step in fight.steps], list(range(len(fight.steps))))
            for step in fight.steps[1:]:
                attacker, defender = step.attack
                self.assertNotEqual(attacker[0], defender[0])  # (players)
                self.assertTrue(attacker[2].startswith('SBB_') and defender[2].startswith('SBB_'), step.attack)

    def test_output_structure(self):
        summary = fr.summarize(self.replays)
        self.assertEqual(summary['fights'], 25)
        self.assertEqual(summary['clean'] + summary['diverged'] + summary['skipped'], 25)
        self.assertGreater(summary['clean'], summary['diverged'])  # (19 and 6 when this was written)
        for card, count in summary['cards']:
            self.assertTrue(card.startswith('SBB_'))
            self.assertGreater(count, 0)
        diverged = [r for r in self.replays if r.status == 'diverged']
        self.assertTrue(diverged)
        for replay in diverged:
            d = replay.divergence
            self.assertIn(d.aspect, fr.ASPECTS + ('result',))
            self.assertTrue(0 <= d.step <= replay.steps)
            self.assertTrue(d.cards or d.aspect == 'result')
            self.assertEqual(set(replay.to_dict()['divergence']),
                             {'step', 'aspect', 'logged', 'simulated', 'cards', 'causes', 'also', 'line'})

    def test_a_fight_replays_cleanly(self):
        fight = self.clean_fight()
        replay = fr.replay_fight(fight)
        self.assertEqual(replay.status, 'clean')
        self.assertIsNone(replay.divergence)
        self.assertEqual(replay.sim_steps, len(fight.steps))
        self.assertGreater(replay.steered, 0)  # (who attacks first and each target came from the log)

    def test_a_misstated_board_diverges_where_expected(self):
        fight = self.clean_fight()
        # the first defender is given more health: the fight's start already differs, on that character
        player, slot, card = fight.steps[1].attack[1]
        data = copy.deepcopy(fight.data)
        target = next(c for c in data[player]['characters'] if c['position'] == slot)
        target['health'] += 50
        replay = fr.replay_fight(fight, data)
        self.assertEqual(replay.status, 'diverged')
        self.assertEqual((replay.divergence.step, replay.divergence.aspect), (0, 'stats'))
        self.assertEqual(replay.divergence.cards, [card])
        # the winner's hero level (only added to the damage it deals) is off: only the result differs, at the end
        data = copy.deepcopy(fight.data)
        data[fight.winner]['level'] += 1
        replay = fr.replay_fight(fight, data)
        self.assertEqual((replay.divergence.step, replay.divergence.aspect), (len(fight.steps), 'result'))
        self.assertEqual(replay.divergence.logged[1] + 1, replay.divergence.simulated[1])

    def test_a_card_bug_is_found_at_its_step(self):
        """Fight 21: a Shoulder Faeries that comes out of Wombats in Disguise mid-fight is 35/14 in the log, and
        16/14 in the simulator with the bug planted back (tests/planted_bug.py: it takes the strongest Evil's attack
        and drops the Wombats' buff). The replay pins that at step 8, on the Faeries."""
        d = self.replays[21].divergence
        self.assertEqual((d.step, d.aspect, d.cards), (8, 'stats', ['SBB_CHARACTER_GOODANDEVILSISTERS']))
        self.assertIn('Shoulder Faeries', d.logged[0])
        self.assertIn('35/14', d.logged[0])


class DetailedReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights(FIXTURE)
        cls.diverging = fr.detail_replay(cls.fights[21])
        cls.clean = fr.detail_replay(cls.fights[24])

    def test_both_step_lists_are_aligned_by_index(self):
        d = self.diverging
        self.assertEqual((d.log_steps, d.sim_steps, len(d.steps)), (13, 15, 15))  # (the simulator goes on)
        self.assertEqual([s.index for s in d.steps], list(range(15)))
        self.assertTrue(all(s.log and s.sim for s in d.steps[:13]))
        self.assertTrue(all(s.log is None and s.sim for s in d.steps[13:]))
        self.assertEqual(self.clean.log_steps, self.clean.sim_steps)

    def test_a_clean_fight_has_no_differences(self):
        self.assertEqual(self.clean.replay.status, 'clean')
        self.assertTrue(all(not s.differences for s in self.clean.steps))
        self.assertEqual(fr.describe_divergence(self.clean), '')

    def test_the_divergence_step_marks_the_differing_character(self):
        d = self.diverging
        self.assertEqual(d.divergence.step, 8)
        self.assertEqual([s.index for s in d.steps if s.differences][0], 8)  # (nothing differs before)
        faeries = ('Player13  ', 6, 'SBB_CHARACTER_GOODANDEVILSISTERS')
        self.assertEqual(d.steps[8].differences, {faeries: ['stats']})
        log = {c.key: c for c in d.steps[8].log.board['Player13  ']}[faeries]
        sim = {c.key: c for c in d.steps[8].sim.board['Player13  ']}[faeries]
        self.assertEqual((log.attack, log.health, sim.attack, sim.health), (35, 14, 16, 14))
        text = fr.describe_divergence(d)
        self.assertIn('step 8', text)
        self.assertIn('Opponent slot 6 Shoulder Faeries 35/14', text)
        self.assertNotIn('Player13', text)

    def test_board_state_at_a_step(self):
        step = self.diverging.steps[8].log
        me = {c.slot: c for c in step.board['Me        ']}
        self.assertEqual((me[2].name, me[2].attack, me[2].health, me[2].alive, me[2].golden),
                         ('Water Wraith', 44, 17, True, True))
        self.assertFalse(me[3].alive)  # (Nian died this step: kept on the board, greyed out)
        self.assertEqual(step.attack[0][1:], (6, 'SBB_CHARACTER_WOMBATSINDISGUISE'))
        self.assertEqual(step.deaths[0], ('Player13  ', 6, 'SBB_CHARACTER_WOMBATSINDISGUISE'))
        self.assertEqual([c.alive for c in self.diverging.steps[0].log.board['Me        ']], [True] * 6)
        opponent = self.diverging.players['Player13  ']
        self.assertEqual((opponent.label, opponent.hero_name, len(opponent.start)), ('Opponent', 'Skip, the Time Skipper', 7))
        self.assertEqual(self.diverging.players['Me        '].treasure_names(), ['Power Orb', 'Noble Steed', 'Treasure Map'])

    def test_each_side_has_its_events_as_text(self):
        step = self.diverging.steps[8]
        self.assertTrue(step.log.events[0].startswith('Attack: Wombats'))
        self.assertTrue(any('ShoulderFaeries Opponent:Char[5] 35/14' in line for line in step.log.events))
        self.assertEqual(step.sim.events[0],
                         'Attack: Opponent slot 6 Wombats in Disguise attacks Me slot 3 Nian, Sea Terror')
        self.assertIn('Summon: Opponent slot 6 Shoulder Faeries', step.sim.events)
        text = '\n'.join(line for s in self.diverging.steps if s.log for line in s.log.events)
        self.assertNotIn('Player13', text)
        self.assertNotIn('==', text)  # (no full names or account ids)
        self.assertFalse(self.diverging.steps[14].log)

    def test_replay_fight_is_unchanged(self):
        self.assertEqual(fr.replay_fight(self.fights[21]).to_dict(), self.diverging.replay.to_dict())


class WithoutThePlantedBugTest(unittest.TestCase):
    def setUp(self):
        planted_bug.remove()
        self.addCleanup(planted_bug.plant)

    def test_the_fixture_replays_cleanly(self):
        """Every fight of the fixture log, fight 21's Shoulder Faeries included, since the simulator plays deaths in
        the game's order (SBBBattleSim's action.die_together) and Shoulder Faeries and Three of Swords as written."""
        replays = [fr.replay_fight(fight) for fight in fr.read_fights(FIXTURE)]
        self.assertEqual([r.index for r in replays if r.status != 'clean'], [])


class LogReaderTest(unittest.TestCase):
    def test_pigomorph_points_at_the_character_it_transformed(self):
        """"FX_UNIQUE_PIGOMORPH Medusa --> Pig": the spell's random pick is the Medusa (the source), not the Pig, which
        at the start of a fight isn't even known yet (its CreateCard comes before the fight's events are read)."""
        reader = fr._FightReader({}, '')
        reader.cards['6f9af8d5'] = fr._LogCard('Me        ', 'Char', 4, 'SBB_CHARACTER_MEDUSA', 3, 3)
        reader.event('ActionPlayFX', 'FX_UNIQUE_PIGOMORPH Medusa<6f9af8d5> --> Pig<ca3f6ad3>', 1)
        self.assertEqual(reader.steps[0].hints, [(('Me        ', 5, 'SBB_CHARACTER_MEDUSA'), 'SBB_SPELL_PIGOMORPH')])

    def test_toil_and_trouble_points_at_both_characters_it_picked(self):
        reader = fr._FightReader({}, '')
        reader.cards['96838bfd'] = fr._LogCard('Opponent', 'Char', 5, 'SBB_CHARACTER_ANGRYDWARF', 10, 9)
        reader.cards['99deccd5'] = fr._LogCard('Opponent', 'Char', 2, 'SBB_CHARACTER_GOLDENGOOSE', 19, 26)
        reader.event('ActionPlayFX',
                     'FX_UNIQUE_TOILANDTROUBLE ToilandTrouble<298bc492> --> Fanny<96838bfd>,Greedy<99deccd5>', 1)
        self.assertEqual([key[1] for key, _ in reader.steps[0].hints], [6, 3])


class WhatTheFightShowedTest(unittest.TestCase):
    def shown(self, step, treasures=()):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        data = {player: {'treasures': list(treasures), 'hand': [], 'characters': []} for player in ('Me', 'Them')}
        return fr.with_what_the_fight_showed(fight, data)

    def test_an_opponents_time_flies_is_put_in_their_hand_with_the_stats_it_came_out_with(self):
        data = self.shown(fr.Step(0, from_hand=[('Them', False, 5, 3), ('Me', False, 2, 2)]))
        self.assertEqual([(card['id'], card['attack'], card['health']) for card in data['Them']['hand']],
                         [(fr.TIME_FLIES, 5, 3)])
        self.assertEqual(data['Me']['hand'], [])  # (mine is logged)

    def hand_after(self, hand, shown):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [fr.Step(0, from_hand=[('Them',) + card for card in shown])])
        cards = [{'id': fr.TIME_FLIES, 'golden': golden, 'attack': 4 if golden else 2, 'health': 4 if golden else 2,
                  'position': 0} for golden in hand]
        data = {player: {'treasures': [], 'characters': [], 'hand': list(cards) if player == 'Them' else []} for player in ('Me', 'Them')}
        return [(card['golden'], card['attack']) for card in fr.with_what_the_fight_showed(fight, data)['Them']['hand']]

    def test_the_card_the_fight_took_comes_first(self):
        # an assumed regular one from an earlier fight, and the golden one the fight took out first
        self.assertEqual(self.hand_after([False, True], [(True, 4, 4)]), [(True, 4)])  # (the golden took the regular's place)
        self.assertEqual(self.hand_after([False, False], [(False, 7, 7)]), [(False, 7), (False, 2)])

    def test_a_captains_croc_gets_what_its_last_breath_summoned(self):
        step = fr.Step(0, swallowed=[('Them', 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', True, 208, 52)])
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        croc = {'id': fr.CAPTAIN_CROC, 'attack': 11, 'health': 11, 'golden': False, 'position': 4}
        data = {'Me': {'treasures': [], 'hand': [], 'characters': []},
                'Them': {'treasures': [], 'hand': [], 'characters': [croc]}}
        swallowed = fr.with_what_the_fight_showed(fight, data)['Them']['characters'][0]['swallowed']
        self.assertEqual([(c['id'], c['golden'], c['attack'], c['health']) for c in swallowed],
                         [('SBB_CHARACTER_WICKEDWITCHOFTHEWEST', True, 208, 52)])

    def test_a_dear_spell_cast_twice_marks_forking_rod(self):
        twice = fr.Step(0, casts=[(None, 'SBB_SPELL_PIGOMORPH', 'Me')] * 2)
        rod = ['SBB_TREASURE_COMPACTMIRROR']
        self.assertEqual(self.shown(twice, rod)['Them']['forked_spells'], ['SBB_SPELL_PIGOMORPH'])
        self.assertEqual(self.shown(twice, rod)['Me']['forked_spells'], [])
        with_wand = rod + ['SBB_TREASURE_ELDERWAND']  # the Wand alone casts it twice
        self.assertEqual(self.shown(twice, with_wand)['Them']['forked_spells'], [])


class ScriptedRandomTest(unittest.TestCase):
    def test_unmatched_choices_fall_back_to_the_seed(self):
        recorder = fr._Recorder([])
        a = fr.ScriptedRandom([fr.Step(0)], recorder, seed=3)
        b = fr.ScriptedRandom([fr.Step(0)], recorder, seed=3)
        self.assertEqual([a.choice(range(100)) for _ in range(5)], [b.choice(range(100)) for _ in range(5)])
        self.assertEqual(a.unsteered, 5)


if __name__ == '__main__':
    unittest.main()
