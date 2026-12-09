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

    def test_update_doc_refreshes_evidence(self):
        text = '### TO-001  x\nRule: y\nEvidence:    old\nConfidence:  z\n'
        out = to.update_doc(text, self.results)
        self.assertIn('held ', out)
        self.assertNotIn('old', out)


if __name__ == '__main__':
    unittest.main()
