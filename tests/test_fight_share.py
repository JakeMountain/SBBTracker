"""
What the fight replay hands out (sbbtracker/fight_share.py): the report text of a fight at a step, and a fight's
anonymized log; and the per-game log kept next to the match file (sbbtracker/game_logs.py).
"""
import tests  # noqa: F401  (isolates APPDATA first)
from tests import planted_bug

import gzip
import re
import tempfile
import unittest
from pathlib import Path

from sbbtracker import fight_replay as fr, fight_share, game_logs, history_index, match_backup, paths
from sbbtracker.parsers import log_parser

FIXTURE = Path(__file__).parent.joinpath('fixtures', 'logs', 'ranked-2games.log.gz')
SOURCE = gzip.decompress(FIXTURE.read_bytes()).decode('utf-8')
GAME_ID = re.search(r'SessionId:(\w+)', SOURCE).group(1)


def with_real_names(text: str) -> str:
    """The fixture as a player's own log would be: the opponent has a real name and account id, and the log has a
    ticket and a server address."""
    text = text.replace('Player13  <', 'Zorbulax99<').replace("'Player13'", "'Zorbulax99'")
    return text.replace('ServerIP:0.0.0.0', 'ServerIP:203.0.113.7')


def setUpModule():
    planted_bug.plant()  # (fight 21 diverges again: see tests/planted_bug.py)


def tearDownModule():
    planted_bug.remove()


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = with_real_names(SOURCE)
        cls.fights = fr.read_fights_text(text)
        cls.detail = fr.detail_replay(cls.fights[21])
        cls.report = fight_share.report_text(cls.detail, 8, 'the faeries look too weak')

    def test_report_has_its_sections(self):
        for part in ('SBBTracker fight report (tracker ', 'Fight: round 10', 'Boards at the start of the fight',
                     'Me: Celestial Tiger, level 5', 'Opponent: Skip, the Time Skipper', 'Treasures: Power Orb',
                     'Spells: Feed the Kraken', 'Spell Weaver (golden) 17/8', 'Step 8 of 14', 'Log events:',
                     'Simulator events:', 'Log boards after this step:', 'Simulator boards after this step:',
                     'Differences at this step:', 'Opponent slot 6 Shoulder Faeries: stats',
                     'Divergence: At step 8', 'Shoulder Faeries 35/14', 'Shoulder Faeries 16/14',
                     'What looks wrong: the faeries look too weak'):
            self.assertIn(part, self.report)

    def test_report_names_nobody(self):
        self.assertTrue(self.fights[21].data.keys() - {'Me        '})
        self.assertIn('Zorbulax99', next(iter(self.fights[21].data.keys() - {'Me        '})))  # (the name was read)
        for word in ('Zorbulax', 'Player13', 'Player6', '=='):
            self.assertNotIn(word, self.report)
        self.assertIsNone(re.search(r'[0-9A-F]{32}', self.report))

    def test_a_clean_fight_and_the_step_is_kept_in_range(self):
        detail = fr.detail_replay(self.fights[23])
        report = fight_share.report_text(detail, 999)
        self.assertIn('Replay: the simulator matches the log at every step', report)
        self.assertNotIn('Divergence:', report)
        self.assertNotIn('What looks wrong', report)
        last = len(detail.steps) - 1
        self.assertIn(f'Step {last} of {last}', report)


class FightLogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fights = fr.read_fights_text(with_real_names(SOURCE))

    def test_a_fight_log_reads_back_as_the_same_fight_and_only_it(self):
        for index in (0, 12, 21):
            fight = self.fights[index]
            text = fight_share.fight_log_text(fight)
            self.assertEqual(fight_share.leaks(text), [])
            again = fr.read_fights_text(text)[-1]
            self.assertEqual((again.round, again.result, again.damage, len(again.steps)),
                             (fight.round, fight.result, fight.damage, len(fight.steps)))
            self.assertEqual([s.attack and s.attack[0][1:] for s in again.steps],
                             [s.attack and s.attack[0][1:] for s in fight.steps])
            self.assertEqual(fr.replay_fight(again).status, fr.replay_fight(fight).status)

    def test_earlier_fights_events_are_left_out(self):
        fight = self.fights[21]
        text = fight_share.fight_log_text(fight)
        self.assertLess(text.count('[ActionAttack]'), 40)  # (the game had 100+ attacks by then)
        self.assertEqual(text.count('[ActionAttack]'), len(fight.steps) - 1)

    def test_leaks_are_found(self):
        self.assertEqual(fight_share.leaks(SOURCE), [])
        text = with_real_names(SOURCE)
        self.assertTrue(any('Zorbulax99' in p for p in fight_share.leaks(text)))
        self.assertTrue(any('server' in p for p in fight_share.leaks(text)))
        self.assertTrue(fight_share.leaks('Session Ticket: abc'))

    def test_save_writes_a_gzip_the_replay_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = fight_share.save_fight_log(self.fights[21], Path(folder, 'fight.log.gz'))
            self.assertEqual(fr.replay_fight(fr.read_fights(path)[-1]).divergence.step, 8)
            text = gzip.decompress(path.read_bytes()).decode('utf-8')
            self.assertNotIn('Zorbulax99', text)
            self.assertNotIn('203.0.113.7', text)


class GameLogTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.player_log = self.folder.joinpath('Player.log')
        # the game's own log has the lines the parser skips, too
        self.player_log.write_text('some noise\nSession Ticket: 0123456789ABCDEF0123\n' + SOURCE + 'more noise\n',
                                   encoding='utf-8')
        self.matches = self.folder.joinpath('matches')
        self.matches.mkdir()

    def test_a_game_log_is_saved_filtered_and_gzipped(self):
        path = game_logs.save_game_log(GAME_ID, self.player_log, self.matches)
        self.assertEqual(path, self.matches.joinpath(f'{GAME_ID}.log.gz'))
        text = gzip.decompress(path.read_bytes()).decode('utf-8')
        self.assertTrue(all(line.startswith(('[RECV]', 'REQUEST MATCHMAKER FOR', 'Client disconnect'))
                            for line in text.splitlines()))
        self.assertNotIn('noise', text)
        self.assertNotIn('0123456789ABCDEF0123', text)
        self.assertEqual(len(fr.read_fights(path)), 12)  # (the first game's fights)
        self.assertEqual(len(fr.read_fights(game_logs.save_game_log(f'{GAME_ID}-1', self.player_log,
                                                                    self.matches))), 13)

    def test_a_game_not_in_the_log_saves_nothing(self):
        self.assertIsNone(game_logs.save_game_log('nosuchgame', self.player_log, self.matches))
        self.assertEqual(list(self.matches.iterdir()), [])

    def test_find_prefers_the_saved_copy_and_falls_back_to_the_player_logs(self):
        self.assertIsNone(game_logs.find_game_log(GAME_ID, self.matches, logs=[]))
        self.assertIn('[ActionAttack]', game_logs.find_game_log(GAME_ID, self.matches, logs=[self.player_log]))
        self.player_log.unlink()
        self.assertIsNone(game_logs.find_game_log(GAME_ID, self.matches, logs=[self.player_log]))
        self.assertIsNone(game_logs.find_game_log(GAME_ID, self.matches, logs=[]))

    def test_log_sharing_and_the_index_do_not_pick_it_up(self):
        game_logs.save_game_log(GAME_ID, self.player_log, self.matches)
        self.assertEqual(list(self.matches.glob('*.json')), [])  # (the history index reads matches/*.json only)
        from sbbtracker import log_sharing
        self.assertNotIn(self.matches, [p.parent for _, p in log_sharing.bundle_files()])

    def test_it_goes_with_the_match_and_is_in_the_backup(self):
        self.addCleanup(lambda: history_index.default_index().close())  # (a later test replaces history.db)
        game_id = 'testgame'
        for name in (f'{game_id}.json', f'{game_id}{game_logs.SUFFIX}', 'other.json', f'other{game_logs.SUFFIX}'):
            paths.matches_dir.joinpath(name).write_bytes(b'{}')
        backups = self.folder.joinpath('backups')
        backups.mkdir()
        target = match_backup.backup_matches(force=True, matches_dir=paths.matches_dir, backup_dir=backups)
        import zipfile
        names = zipfile.ZipFile(target).namelist()
        self.assertIn(f'{game_id}{game_logs.SUFFIX}', names)
        history_index.on_match_deleted(game_id)
        self.assertFalse(paths.matches_dir.joinpath(f'{game_id}.json').exists())
        self.assertFalse(game_logs.log_path(game_id).exists())
        self.assertTrue(game_logs.log_path('other').exists())
        history_index.on_history_cleared(['other'])
        self.assertFalse(game_logs.log_path('other').exists())


if __name__ == '__main__':
    unittest.main()
