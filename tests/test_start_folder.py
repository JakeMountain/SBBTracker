import unittest
from pathlib import Path

from sbbtracker import paths


class StartFolderTest(unittest.TestCase):
    """File dialogs start somewhere useful, not in the tracker's install folder."""

    def test_logs_start_in_the_games_log_folder(self):
        expected = paths.sbb_root if paths.sbb_root.is_dir() else Path.home()
        self.assertEqual(paths.start_folder("logs"), str(expected))

    def test_every_kind_gives_a_folder_that_exists(self):
        for kind in ("logs", "downloads", "documents", "anything"):
            self.assertTrue(Path(paths.start_folder(kind)).is_dir(), kind)
