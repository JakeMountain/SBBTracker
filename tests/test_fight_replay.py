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

import sbbfight
from sbbfight import Who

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
        cls.clean = fr.detail_replay(cls.fights[23])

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


class BeatsTest(unittest.TestCase):
    """Each step is cut finer into beats (fight_replay.Beat): its attack (or the fight's start), then each effect that
    changed the board, on both sides; the detailed view matches the two sides' beats by the card that acted."""

    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights(FIXTURE)
        cls.sim = [fr.replay_with_steps(fight)[1] for fight in cls.fights]
        cls.diverging = fr.detail_replay(cls.fights[21])
        cls.clean = fr.detail_replay(cls.fights[23])

    def sides(self):
        for fight, sim_steps in zip(self.fights, self.sim):
            for name, steps in (('log', fight.steps), ('sim', sim_steps)):
                for step in steps:
                    yield f'fight {fight.index} {name} step {step.index}', step

    def test_beats_cut_each_step_without_losing_anything(self):
        for where, step in self.sides():
            beats = step.beats
            self.assertEqual(beats[0].kind, 'start' if step.index == 0 else 'attack', where)
            self.assertTrue(all(b.kind == 'effect' for b in beats[1:]), where)
            self.assertEqual([k for b in beats for k in b.summons], step.summons, where)
            self.assertEqual([k for b in beats for k in b.deaths], step.deaths, where)
            self.assertEqual([d for b in beats for d in b.damage], [d[:2] for d in step.damage], where)
            self.assertEqual(beats[-1].stats, step.stats, where)  # (the last beat ends where the step does)

    def test_an_effect_beat_always_changes_the_board(self):
        for where, step in self.sides():
            for before, beat in zip(step.beats, step.beats[1:]):
                self.assertTrue(beat.summons or beat.deaths or beat.damage or beat.stats != before.stats, where)
                self.assertTrue(beat.source.startswith('SBB_'), (where, beat.source))  # (it says who acted)

    def test_the_logs_beats_start_at_its_effect_lines_and_cover_the_step(self):
        for fight in self.fights:
            for step in fight.steps:
                ranges = fr.beat_line_ranges(fight, step.index)
                self.assertEqual(len(ranges), len(step.beats))
                self.assertTrue(all(a[1] == b[0] for a, b in zip(ranges, ranges[1:])))
                for beat in step.beats[1:]:
                    line = fight.lines[beat.line - 1]
                    self.assertTrue('[ActionPlayFX]' in line or '[ActionCastSpell]' in line, line)
                    self.assertNotIn('FX_GENERIC_ATTACK_EXTRA', line)  # (that one goes with the bonus attack)

    def captions(self, detail, step):
        def caption(side):
            return side.caption if side is not None and side.beat is not None else None
        return [(caption(b.log), caption(b.sim)) for b in detail.beats(step)]

    def test_the_two_sides_beats_are_matched_by_what_acted(self):
        # The game does the Water Wraith's buff before Wombats in Disguise's Last Breath, the simulator after the
        # Shoulder Faeries it summons: matched, the rest line up and the Water Wraith stands alone on each side.
        self.assertEqual(self.captions(self.diverging, 8), [
            ('Wombats in Disguise attacks Nian, Sea Terror', 'Wombats in Disguise attacks Nian, Sea Terror'),
            ('Water Wraith', None),
            ('Last Breath: Wombats in Disguise', 'Last Breath: Wombats in Disguise'),
            ('Shoulder Faeries', 'Shoulder Faeries'),
            (None, 'Water Wraith')])
        last_breath = self.diverging.beats(8)[2]
        faeries = ('Player13  ', 6, 'SBB_CHARACTER_GOODANDEVILSISTERS')
        self.assertEqual((last_breath.log.summons, last_breath.sim.summons), ([faeries], [faeries]))
        attack = self.diverging.beats(8)[0]
        self.assertNotIn(faeries, [c.key for c in attack.log.board['Player13  '] if c.alive])  # (not yet)

    def test_where_it_parts_ways_is_the_beat_whose_difference_lasts(self):
        d = self.diverging
        water_wraith = ('Me        ', 2, 'SBB_CHARACTER_WATERWRAITH')
        faeries = ('Player13  ', 6, 'SBB_CHARACTER_GOODANDEVILSISTERS')
        self.assertEqual(d.divergence_beat(), (8, 3))  # (the Shoulder Faeries' buff, not the Water Wraith's order)
        self.assertEqual(d.beats(8)[1].differences, {water_wraith: ['stats']})
        self.assertEqual(d.for_now(8, 1), {water_wraith})  # (only the order: the step ends with it the same)
        self.assertEqual(set(d.beats(8)[3].differences) - d.for_now(8, 3), {faeries})
        self.assertEqual(d.beats(8)[-1].differences, d.steps[8].differences)

    def test_a_clean_fight_differs_at_no_steps_end(self):
        d = self.clean
        self.assertIsNone(d.divergence_beat())
        for step in range(len(d.steps)):
            beats = d.beats(step)
            self.assertEqual(beats[-1].differences, {})
            for beat in range(len(beats)):
                self.assertEqual(d.for_now(step, beat), set(beats[beat].differences))

    def test_a_step_worked_out_without_beats_is_one_beat(self):
        step = copy.copy(self.diverging.steps[8])
        step.beats = []
        detail = copy.copy(self.diverging)
        detail.steps = list(detail.steps)
        detail.steps[8] = step
        (only,) = detail.beats(8)
        self.assertEqual((only.kind, only.log.beat, only.sim.beat, only.differences), ('attack', 0, 0, step.differences))
        self.assertEqual(only.log.board, step.log.board)


class WithoutThePlantedBugTest(unittest.TestCase):
    def setUp(self):
        planted_bug.remove()
        self.addCleanup(planted_bug.plant)

    def test_the_fixture_replays_cleanly(self):
        """Every fight of the fixture log, fight 21's Shoulder Faeries included, since the simulator plays deaths in
        the game's order (SBBBattleSim's action.die_together) and Shoulder Faeries and Three of Swords as written.
        Fight 24 is from before the game changed what Romeo's Juliet comes back with (TO-045): under that rule."""
        replays = [fr.replay_fight(fight) for fight in fr.read_fights(FIXTURE)]
        self.assertEqual([r.index for r in replays if r.status != 'clean'], [])
        self.assertEqual([r.index for r in replays if r.old_rules], [24])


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

    def _three_in_a_column(self):
        reader = fr._FightReader({}, '')
        for uid, slot, card in (('a05439c4', 2, "SBB_CHARACTER_WIZARD'SFAMILIAR"), ('fd1f42fd', 5, 'SBB_CHARACTER_SPELLWEAVER'),
                                ('4be4cf9e', 6, 'SBB_CHARACTER_BABYROOT')):
            reader.cards[uid] = fr._LogCard('Me        ', 'Char', slot, card, 9, 9)
        return reader

    def test_fireball_points_at_its_pick_and_not_at_the_characters_behind_it(self):
        """"Fireball --> Familiar,Spell Weaver,Baby Root": the random front-row pick comes first, the characters behind
        it follow from it (every Fireball in the logs is so)."""
        reader = self._three_in_a_column()
        reader.event('ActionPlayFX', "FX_UNIQUE_FIREBALL Fireball<bb1fed33> --> Wizard'sFamiliar<a05439c4>,"
                                     "SpellWeaver<fd1f42fd>,BabyRoot<4be4cf9e>", 1)
        self.assertEqual([(key[1], source) for key, source in reader.steps[0].hints], [(3, 'SBB_SPELL_FIREBALL')])

    def test_an_effect_on_several_characters_picked_none_of_them(self):
        reader = self._three_in_a_column()
        reader.event('ActionPlayFX', "FX_UNIQUE_EARTHQUAKE Earthquake<bb1fed33> --> Wizard'sFamiliar<a05439c4>,"
                                     "SpellWeaver<fd1f42fd>,BabyRoot<4be4cf9e>", 1)
        self.assertEqual(reader.steps[0].hints, [])


class WhatTheFightShowedTest(unittest.TestCase):
    def shown(self, step, treasures=(), spells=()):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        data = {player: {'treasures': list(treasures), 'spells': list(spells), 'hand': [], 'characters': []}
                for player in ('Me', 'Them')}
        return fr.with_what_the_fight_showed(fight, data)

    @staticmethod
    def hand_card(golden, attack, health, id='SBB_CHARACTER_LEAPFROG'):
        return {'id': id, 'golden': golden, 'attack': attack, 'health': health, 'position': 0}

    def test_an_opponents_card_is_put_in_their_hand_with_the_stats_it_came_out_with(self):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [], from_hand={
            'Them': [self.hand_card(True, 20, 20, 'SBB_CHARACTER_LOBO'), self.hand_card(False, 5, 3)],
            'Me': [self.hand_card(False, 2, 2)]})
        data = fr.with_what_the_fight_showed(fight, {player: {'treasures': [], 'hand': [], 'characters': []}
                                                     for player in ('Me', 'Them')})
        self.assertEqual([(card['id'], card['attack'], card['health'], card['own_stats'], card['position'])
                          for card in data['Them']['hand']],
                         [('SBB_CHARACTER_LOBO', 20, 20, True, 0), ('SBB_CHARACTER_LEAPFROG', 5, 3, True, 1)])
        self.assertEqual(data['Me']['hand'], [])  # (mine is logged)

    def hand_after(self, hand, shown):
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [], from_hand={'Them': [self.hand_card(*card) for card in shown]})
        cards = [self.hand_card(golden, *([4, 4] if golden else [2, 2])) for golden in hand]
        data = {player: {'treasures': [], 'characters': [], 'hand': list(cards) if player == 'Them' else []} for player in ('Me', 'Them')}
        return [(card['golden'], card['attack']) for card in fr.with_what_the_fight_showed(fight, data)['Them']['hand']]

    def test_the_hand_is_only_what_the_fight_took_out_of_it(self):
        # what earlier fights made the tracker assume there (the first list) is a guess the played fight settled
        self.assertEqual(self.hand_after([False, True], [(True, 4, 4)]), [(True, 4)])
        self.assertEqual(self.hand_after([False, False], [(False, 7, 7)]), [(False, 7)])
        self.assertEqual(self.hand_after([False, False], []), [])

    def test_a_captains_croc_gets_what_its_last_breath_summoned(self):
        step = fr.Step(0, swallowed=[('Them', 'SBB_CHARACTER_WICKEDWITCHOFTHEWEST', True, 208, 52, 3)])
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        croc = {'id': fr.CAPTAIN_CROC, 'attack': 11, 'health': 11, 'golden': False, 'position': 4}
        data = {'Me': {'treasures': [], 'hand': [], 'characters': []},
                'Them': {'treasures': [], 'hand': [], 'characters': [croc]}}
        swallowed = fr.with_what_the_fight_showed(fight, data)['Them']['characters'][0]['swallowed']
        self.assertEqual([(c['id'], c['golden'], c['attack'], c['health']) for c in swallowed],
                         [('SBB_CHARACTER_WICKEDWITCHOFTHEWEST', True, 208, 52)])

    def test_each_croc_gets_what_its_own_last_breath_summoned_and_one_never_seen_holds_nothing(self):
        # Two Crocs on a side, each releasing one card (shared game, round 17: a Baby Bear from the Croc in slot 3, the
        # Three Big Pigs from the one in slot 5). All of it went to the first Croc, and the second, "unknown", stopped
        # the replay. A third that never released anything holds nothing as far as the replay goes.
        step = fr.Step(0, swallowed=[('Them', 'SBB_CHARACTER_BABYBEAR', False, 4, 4, 2),
                                     ('Them', 'SBB_CHARACTER_THREEBIGPIGS', False, 11, 11, 4)])
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        crocs = [{'id': fr.CAPTAIN_CROC, 'attack': 14, 'health': 14, 'golden': False, 'position': position}
                 for position in (3, 5, 7)]
        data = {'Me': {'treasures': [], 'hand': [], 'characters': []},
                'Them': {'treasures': [], 'hand': [], 'characters': crocs}}
        shown = fr.with_what_the_fight_showed(fight, data)['Them']['characters']
        self.assertEqual([[c['id'] for c in croc['swallowed']] for croc in shown],
                         [['SBB_CHARACTER_BABYBEAR'], ['SBB_CHARACTER_THREEBIGPIGS'], []])

    def test_what_a_croc_was_seen_to_hold_comes_out_with_those_stats_and_the_sides_auras_on_top(self):
        # What came out of a Croc is logged before the side's auras are lent to it (CreateCard 20/20, then 21/20
        # with Corrupted Heartwood's +1 Attack: game.log 2026-12-14, round 14). Those stats are its own: the Croc
        # must not take the auras away from them first, so it comes out the same again.
        step = fr.Step(0, swallowed=[('Them', 'SBB_CHARACTER_THREEBIGPIGS', True, 20, 20, None)])
        fight = fr.LoggedFight('x', 0, 1, 'Me', {}, [step])
        croc = {'id': fr.CAPTAIN_CROC, 'attack': 11, 'health': 1, 'golden': False, 'position': 1,
                'tribes': ['evil', 'animal'], 'cost': 6}
        striker = {'id': 'SBB_CHARACTER_BABYROOT', 'attack': 50, 'health': 50, 'golden': False, 'position': 1,
                   'tribes': ['good', 'treant'], 'cost': 1}
        data = {'Me': {'hero': '', 'treasures': ["SBB_TREASURE_HERMES'BOOTS"], 'hand': [], 'characters': [striker]},
                'Them': {'hero': '', 'treasures': ['SBB_TREASURE_CORRUPTEDHEARTWOOD'], 'hand': [],
                         'characters': [croc]}}
        data = fr.with_what_the_fight_showed(fight, data)
        ending = sbbfight.watch(data, sbbfight.Watcher(), turns=1)
        pigs, = ending.sides['Them']['characters']
        self.assertEqual((pigs['id'], pigs['attack'], pigs['health']), ('SBB_CHARACTER_THREEBIGPIGS', 21, 20))

    def test_a_spell_that_would_be_repeated_cast_once_was_not_bought(self):
        once = fr.Step(0, casts=[('Them', 'SBB_SPELL_LIGHTNINGBOLT', None)])
        for treasure in ('SBB_TREASURE_COMPACTMIRROR', 'SBB_TREASURE_ELDERWAND'):
            shown = self.shown(once, [treasure], ['SBB_SPELL_LIGHTNINGBOLT'])
            self.assertEqual(shown['Them']['unbought_spells'], ['SBB_SPELL_LIGHTNINGBOLT'])
            self.assertEqual(shown['Me']['unbought_spells'], [])
        # Forking Rod doesn't repeat a Smite, which costs 3: cast once, it may have been bought. And a Falling Stars shows
        # no effect of its own, so nothing says how often it was cast.
        smite = fr.Step(0, casts=[('Them', 'SBB_SPELL_DISINTEGRATE', None)])
        self.assertEqual(self.shown(smite, ['SBB_TREASURE_COMPACTMIRROR'], ['SBB_SPELL_DISINTEGRATE'])
                         ['Them']['unbought_spells'], [])
        self.assertEqual(self.shown(fr.Step(0), ['SBB_TREASURE_ELDERWAND'], ['SBB_SPELL_FALLINGSTARS'])
                         ['Them']['unbought_spells'], [])

    def test_a_spell_that_acted_though_the_board_shows_another_was_cast_that_round_too(self):
        apple = fr.Step(0, casts=[('Them', 'SBB_SPELL_POISONAPPLE', None)], not_on_board=[('Them', 'SBB_SPELL_POISONAPPLE')])
        shown = self.shown(apple, [], ['SBB_SPELL_HERMESMAGICBEANS'])
        self.assertEqual(shown['Them']['spells'], ['SBB_SPELL_HERMESMAGICBEANS', 'SBB_SPELL_POISONAPPLE'])
        self.assertEqual(shown['Me']['spells'], ['SBB_SPELL_HERMESMAGICBEANS'])

    def test_a_dear_spell_cast_twice_marks_forking_rod(self):
        twice = fr.Step(0, casts=[(None, 'SBB_SPELL_PIGOMORPH', 'Me')] * 2)
        rod = ['SBB_TREASURE_COMPACTMIRROR']
        self.assertEqual(self.shown(twice, rod)['Them']['forked_spells'], ['SBB_SPELL_PIGOMORPH'])
        self.assertEqual(self.shown(twice, rod)['Me']['forked_spells'], [])
        with_wand = rod + ['SBB_TREASURE_ELDERWAND']  # the Wand alone casts it twice
        self.assertEqual(self.shown(twice, with_wand)['Them']['forked_spells'], [])


class SteeringTest(unittest.TestCase):
    """fight_replay._Steered: the simulator's random choices, made as the log shows them."""
    DUM = Who('Them', 4, 'SBB_CHARACTER_TWEEDLEDUM')
    ROMEO = Who('Them', 7, 'SBB_CHARACTER_ROMEO')
    CAT = Who('Them', 1, 'SBB_CHARACTER_CAT')

    def test_choices_the_log_does_not_show_are_left_to_the_seed(self):
        steered = fr._Steered([fr.Step(0)])
        for kind, options in (('first', ['Me', 'Them']), ('target', [self.DUM, self.ROMEO]),
                              ('character', [self.DUM, self.ROMEO]), ('order', [self.DUM, self.ROMEO]),
                              ('card', ['SBB_CHARACTER_CAT', 'SBB_CHARACTER_MEDUSA'])):
            self.assertIsNone(steered.choose(kind, None, options), kind)
        self.assertEqual((steered.steered, steered.unsteered), (0, 5))
        # (and the same seed then makes them the same way)
        fight = fr.read_fights(FIXTURE)[0]
        ends = []
        for _ in range(2):
            recorder = fr._Recorder()  # (it makes no choices)
            sbbfight.watch(fight.data, recorder, 3)
            ends.append([(step.attack, step.stats) for step in recorder.steps])
        self.assertEqual(ends[0], ends[1])

    def test_a_hint_steers_to_the_card_it_named_not_to_whoever_took_its_slot_since(self):
        """A step's effect lines name characters in slots; by the time the simulator picks, another card can stand in
        that slot. A Mummy's slay line named the Tweedle Dee it killed (slot 4), whose Tweedle Dum then took slot 4
        before the Mummy's Last Breath picked: the pick follows the line that named a card still there, Romeo
        (shared log 2c3b3ed0 s1d55708-10, fight 9)."""
        mummy = Who('Me', 2, 'SBB_CHARACTER_WRETCHEDMUMMY')
        log = fr.Step(0, hints=[(('Them', 4, 'SBB_CHARACTER_TWEEDLEDEE'), mummy.id),
                                (('Them', 7, 'SBB_CHARACTER_ROMEO'), mummy.id)])
        self.assertEqual(fr._Steered([log]).choose('character', mummy, [self.DUM, self.ROMEO]), 1)
        # (with no card left that a line named, whoever is in a named slot)
        self.assertEqual(fr._Steered([log]).choose('character', mummy, [self.CAT, self.DUM]), 1)

    def test_a_band_the_game_plays_in_a_random_order_follows_the_log(self):
        """Robin Wood and the Helm of the Ugly Gosling play in either order (TO-007): the pick of the next one is steered
        to the card the log shows acting first, of the right player, each card once."""
        def effect(source, uid, player):
            return fr.Beat('effect', source, actor=uid, player=player)
        log = fr.Step(0, beats=[fr.Beat('start'), effect('SBB_TREASURE_HELMOFTHEUGLYGOSLING', 'h1', 'Me'),
                                effect('SBB_CHARACTER_ROBINWOOD', 'r2', 'Them'),
                                effect('SBB_CHARACTER_ROBINWOOD', 'r1', 'Me')])
        robin, helm, their_robin = (Who('Me', 3, 'SBB_CHARACTER_ROBINWOOD'),
                                    Who('Me', None, 'SBB_TREASURE_HELMOFTHEUGLYGOSLING'),
                                    Who('Them', 3, 'SBB_CHARACTER_ROBINWOOD'))
        steered, order, left = fr._Steered([log]), [], [robin, helm, their_robin]
        while len(left) > 1:
            order.append(left.pop(steered.choose('order', None, left)))
        self.assertEqual(order + left, [helm, their_robin, robin])
        self.assertEqual((steered.steered, steered.unsteered), (2, 0))


if __name__ == '__main__':
    unittest.main()
