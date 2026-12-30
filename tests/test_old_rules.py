"""
Fights played before the game changed one of its rules (fight_replay.OLD_RULES): replayed under the rule of the time, and
said so, instead of looking like the simulator got them wrong. The corpus baseline covers which fights these are.
"""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from sbbtracker import fight_file, fight_replay as fr, fight_share, replay_corpus as rc


def fight_of(log: str, index: int):
    return fr.read_fights(rc.CORPUS.joinpath(log))[index]


class OldRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = fr.detail_replay(fight_of('2026-12-23.log.gz', 17))  # (a golden Good Boy's +10/+46)

    def test_a_fight_from_before_a_game_change_replays_under_the_rule_of_the_time(self):
        self.assertEqual((self.old.replay.status, self.old.replay.old_rules), ('clean', ['shrivel-is-damage']))
        self.assertIn('under rules the game has since changed', fight_share.report_text(self.old, 1))
        self.assertIn('old_rules', fight_file.detail_to_dict(self.old)['replay'])

    def test_a_fight_that_matches_the_current_rules_says_nothing_of_it(self):
        detail = fr.detail_replay(fight_of('2026-12-23.log.gz', 0))
        self.assertEqual((detail.replay.status, detail.replay.old_rules), ('clean', []))
        self.assertNotIn('old_rules', fight_file.detail_to_dict(detail)['replay'])
        self.assertNotIn('since changed', fight_share.report_text(detail, 1))


if __name__ == '__main__':
    unittest.main()
