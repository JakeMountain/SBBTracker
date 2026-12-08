"""
The fight replay (sbbtracker/fight_replay.py, tools/fight_replay.py) on the committed fixture log: real fights are
cut into steps, replayed through the simulator with its random choices steered to the log, and compared step by step.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import copy
import gzip
import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr

FIXTURE = Path(__file__).parent.joinpath('fixtures', 'logs', 'ranked-2games.log.gz')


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
        16/14 in the simulator (it takes the strongest Evil's attack and drops the Wombats' buff). The replay
        pins that at step 8, on the Faeries. Once the simulator gets it right this fight replays cleanly: then pick
        another known bug, or drop this test."""
        d = self.replays[21].divergence
        self.assertEqual((d.step, d.aspect, d.cards), (8, 'stats', ['SBB_CHARACTER_GOODANDEVILSISTERS']))
        self.assertIn('Shoulder Faeries', d.logged[0])
        self.assertIn('35/14', d.logged[0])


class ScriptedRandomTest(unittest.TestCase):
    def test_unmatched_choices_fall_back_to_the_seed(self):
        recorder = fr._Recorder([])
        a = fr.ScriptedRandom([fr.Step(0)], recorder, seed=3)
        b = fr.ScriptedRandom([fr.Step(0)], recorder, seed=3)
        self.assertEqual([a.choice(range(100)) for _ in range(5)], [b.choice(range(100)) for _ in range(5)])
        self.assertEqual(a.unsteered, 5)


if __name__ == '__main__':
    unittest.main()
