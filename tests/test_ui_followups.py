"""Date filters for the revived game, the installer checksum check, the overlay drag lock and the board popup's
placement."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings, stats, updater  # noqa: E402
from sbbtracker.windows import main_windows as mw  # noqa: E402
from sbbtracker.windows.overlays import MovableWidget, OverlayWindow  # noqa: E402


class DateFilterTest(unittest.TestCase):
    def test_this_session_only_counts_games_recorded_since_start(self):
        player_stats = stats.PlayerStats()
        player_stats.update_stats("Merlin", "Merlin", "3", "0", "earlier-game", mode="Ranked")
        stats.session_games.clear()  # (with the games other tests recorded in this process)
        player_stats.update_stats("Geppetto", "Geppetto", "1", "0", "this-game", mode="Ranked")
        selected = player_stats.select(*mw.get_date_range(mw.this_session))
        self.assertEqual(list(selected["SessionId"]), ["this-game"])

    def test_since_revival_starts_in_2024(self):
        self.assertEqual(mw.get_date_range(mw.since_revival)[0], mw.REVIVAL_START)

    def test_filter_saved_by_an_older_version_means_all_matches(self):
        self.assertEqual(mw.get_date_range("Latest Patch (74.13)")[0], "1970-01-01")


class UncountedGamesTest(unittest.TestCase):
    """Practice and group games are left out of win rates, hero picks and the All Hero Challenge. Group games stay
    in Match History; practice games show there only while saving them is turned on."""
    def setUp(self):
        self.player_stats = stats.PlayerStats()
        self.player_stats.df = self.player_stats.df.iloc[0:0]
        for game_id, mode in [("r1", "Ranked"), ("p1", "Practice"), ("g1", stats.GROUP_MODE), ("o1", "Other")]:
            # every game a first place with Geppetto, so a counted group game would show as an extra win
            self.player_stats.update_stats("Geppetto", "Geppetto", "1", "0", game_id, mode=mode)

    def all_heroes_row(self, mode):
        table = self.player_stats.filter("1970-01-01", "2999-01-01", 0, False, mode)[0]
        return table[0]  # ["All Heroes", matches, avg place, top 4s, wins, mmr]

    def test_group_games_are_still_saved(self):
        self.assertEqual(set(self.player_stats.df["SessionId"]), {"r1", "p1", "g1", "o1"})

    def test_default_stats_count_only_matchmade_games(self):
        row = self.all_heroes_row(stats.ALL_MODES)
        self.assertEqual((row[1], row[4]), ("1", "1"))
        _, picks, _ = self.player_stats.get_stats_for_hero("1970-01-01", "2999-01-01", "Geppetto")
        self.assertEqual(picks, 1)

    def test_practice_filter_still_shows_practice_games(self):
        self.assertEqual(self.all_heroes_row(stats.PRACTICE_MODE)[1], "1")

    def test_practice_games_hidden_from_history_unless_saving_them(self):
        def listed():
            return [row[4] for row in self.player_stats.get_page(1) if row[0]]
        try:
            settings.set_(settings.track_practice, False)
            self.assertEqual(sorted(listed()), ["Group", "Other", "Ranked"])
            settings.set_(settings.track_practice, True)
            self.assertEqual(sorted(listed()), ["Group", "Other", "Practice", "Ranked"])
        finally:
            settings.set_(settings.track_practice, False)

    def test_deleting_from_history_skips_hidden_practice_games(self):
        settings.set_(settings.track_practice, False)
        # history, newest first: o1, g1, r1 (p1 is hidden), so row 2 is r1
        self.player_stats.delete_entry(2, reverse=True)
        self.assertEqual(set(self.player_stats.df["SessionId"]), {"p1", "g1", "o1"})

    def test_group_filter_shows_group_games_including_old_other_rows(self):
        self.assertEqual(self.all_heroes_row(stats.GROUP_MODE)[1], "2")

    def test_all_hero_challenge_leaves_out_practice_and_group_games(self):
        winners, _ = self.player_stats.generate_around_the_world_stats()
        self.assertEqual([row[:3] for row in winners if row[0] == "Geppetto"], [["Geppetto", 1, 1]])


class InstallerChecksumTest(unittest.TestCase):
    def run_update(self, published_digest):
        installer = b"pretend installer"
        release = {"assets": [{"name": updater.INSTALLER, "browser_download_url": "https://example.invalid/i.exe",
                               "digest": published_digest}]}
        folder = tempfile.mkdtemp()
        def fake_download(url, destination, progress):
            Path(destination).write_bytes(installer)
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": folder}), \
                mock.patch.object(updater.requests, "get") as get, \
                mock.patch.object(updater, "download", fake_download), \
                mock.patch.object(updater.subprocess, "Popen") as popen:
            Path(folder, "Temp").mkdir()
            get.return_value.json.return_value = release
            ok = updater.self_update(lambda *a: None)
        return ok, popen.called, Path(folder, "Temp", updater.INSTALLER).exists(), installer

    def test_matching_checksum_runs_the_installer(self):
        digest = "sha256:" + hashlib.sha256(b"pretend installer").hexdigest()
        ok, ran, _, _ = self.run_update(digest)
        self.assertTrue(ok)
        self.assertTrue(ran)

    def test_mismatched_checksum_is_deleted_and_not_run(self):
        ok, ran, kept, _ = self.run_update("sha256:" + "0" * 64)
        self.assertFalse(ok)
        self.assertFalse(ran)
        self.assertFalse(kept)

    def test_missing_checksum_is_not_run(self):
        ok, ran, _, _ = self.run_update(None)
        self.assertFalse(ok)
        self.assertFalse(ran)


class OverlayLockTest(unittest.TestCase):
    def drag(self, widget):
        def send(kind, x, buttons):
            local = QPointF(x, x)
            QApplication.sendEvent(widget, QMouseEvent(kind, local, QPointF(widget.mapToGlobal(local.toPoint())),
                                                       Qt.LeftButton, buttons, Qt.NoModifier))
        start = widget.pos()
        send(QEvent.MouseButtonPress, 10, Qt.LeftButton)
        send(QEvent.MouseMove, 80, Qt.LeftButton)
        send(QEvent.MouseButtonRelease, 80, Qt.NoButton)
        moved = widget.pos() != start
        widget.move(start)
        return moved

    def test_lock_stops_dragging(self):
        host = QWidget()
        widget = MovableWidget(host, None)
        widget.setGeometry(50, 50, 100, 100)
        try:
            settings.set_(settings.lock_overlay, False)
            self.assertTrue(self.drag(widget))
            settings.set_(settings.lock_overlay, True)
            self.assertFalse(self.drag(widget))
        finally:
            settings.set_(settings.lock_overlay, False)


class BoardPopupPlacementTest(unittest.TestCase):
    def test_popup_stays_inside_an_overlay_on_a_lower_monitor(self):
        # the game on a second monitor whose top edge is 706px down the virtual desktop
        overlay = OverlayWindow(QWidget())
        overlay.sbb_rect = QRect(-2558, 706, 2554, 1317)
        overlay.place_comp_widget()
        popup = overlay.comp_widget.geometry()
        self.assertTrue(QRect(0, 0, 2554, 1317).contains(popup), popup)
        self.assertEqual(popup.bottom(), 1316)  # flush with the bottom of the game


if __name__ == "__main__":
    unittest.main()
