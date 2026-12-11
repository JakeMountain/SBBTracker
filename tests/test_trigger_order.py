import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr
from sbbtracker import trigger_order as to

FIXTURE = Path(__file__).parent / 'fixtures' / 'logs' / 'ranked-2games.log.gz'


class TriggerOrderRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights(FIXTURE)
        cls.results = to.check_fights(cls.fights)

    def test_rules_the_fixture_can_check_hold(self):
        for res in self.results.values():
            if res.rule.fixture:
                self.assertEqual([], res.violations, f'{res.rule.id}: {res.rule.title}')

    def test_core_rules_are_exercised(self):
        for rule_id in ('TO-001', 'TO-002', 'TO-003', 'TO-004', 'TO-005', 'TO-006', 'TO-008'):
            self.assertGreater(self.results[rule_id].applicable, 0, f'{rule_id} never applied: the fixture lost its cases')

    def test_a_broken_order_is_reported(self):
        for fight in self.fights:
            for step in fight.steps:
                events = to.step_events(fight, step.index)
                if any(e.kind == 'death' for e in events) and to._lastbreath(events):
                    for e in events:  # move every death after the Last Breath: TO-001 must notice
                        if e.kind == 'death':
                            e.line += 10_000
                    held, why = to.RULES[0].check(events, step.index)
                    self.assertFalse(held)
                    self.assertIn('Last Breath', why)
                    return
        self.fail('no step with a death and a Last Breath')

    def test_before_the_blows_order_is_checked(self):
        # TO-039: Oni Tyrant's buff on the attacker, then the Appletree lowering it, then Medusa's transform
        rule = next(r for r in to.RULES if r.id == 'TO-039')
        oni = to.Event(1, 'fx', 'OniTyrant', 'o1', [('Medusa', 'm1')], 'BUFF_PROJECTILE')
        tree = to.Event(2, 'fx', 'RottenAppletree', 't1', [('Medusa', 'm1')], 'DEBUFF_PROJECTILE')
        medusa = to.Event(3, 'fx', 'Medusa', 'm1', [('RottenAppletree', 't1')], 'MEDUSA')
        self.assertEqual((True, ''), rule.check([oni, tree, medusa], 1))
        self.assertIsNone(rule.check([medusa], 1))
        tree.line = 4  # Medusa's transform before the Appletree's cut: the simulator's old order
        held, why = rule.check([oni, tree, medusa], 1)
        self.assertFalse(held)
        self.assertIn('Appletree', why)

    def test_a_bonus_attacks_own_before_the_blows_effects_may_follow_it(self):
        # TO-004 / TO-039: the bonus attacker is buffed or lowered for its bonus attack after the Attack Extra line
        rule = next(r for r in to.RULES if r.id == 'TO-004')
        extra = to.Event(1, 'fx', 'CourtWizard', 'w1', [('CourtWizard', 'w1')], 'ATTACK_EXTRA')
        oni_on_it = to.Event(2, 'fx', 'OniTyrant', 'o1', [('CourtWizard', 'w1')], 'BUFF_PROJECTILE')
        tree_on_it = to.Event(3, 'damage', 'RottenAppletree', 't1', [('CourtWizard', 'w1')], amount=8)
        self.assertEqual((True, ''), rule.check([extra, oni_on_it, tree_on_it], 1))
        oni_on_other = to.Event(2, 'fx', 'OniTyrant', 'o1', [('Medusa', 'm1')], 'BUFF_PROJECTILE')
        self.assertFalse(rule.check([extra, oni_on_other], 1)[0])

    def test_update_doc_refreshes_evidence(self):
        text = '### TO-001  x\nRule: y\nEvidence:    old\nConfidence:  z\n'
        out = to.update_doc(text, self.results)
        self.assertIn('held ', out)
        self.assertNotIn('old', out)


if __name__ == '__main__':
    unittest.main()
