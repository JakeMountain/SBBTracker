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
        stats.session_games.discard("earlier-game")
        player_stats.update_stats("Gepetto", "Gepetto", "1", "0", "this-game", mode="Ranked")
        selected = player_stats.select(*mw.get_date_range(mw.this_session))
        self.assertEqual(list(selected["SessionId"]), ["this-game"])

    def test_since_revival_starts_in_2024(self):
        self.assertEqual(mw.get_date_range(mw.since_revival)[0], mw.REVIVAL_START)

    def test_filter_saved_by_an_older_version_means_all_matches(self):
        self.assertEqual(mw.get_date_range("Latest Patch (74.13)")[0], "1970-01-01")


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
                mock.patch.object(updater, "urlretrieve", fake_download), \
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
