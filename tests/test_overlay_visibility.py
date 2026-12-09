"""The game overlay is on screen only while the game is open: it stayed up over other windows after the game was
closed or minimized."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import overlays  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402


class OverlayVisibilityTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.enable_overlay, True)
        settings.set_(settings.hide_overlay_in_bg, False)
        patcher = mock.patch.object(overlays, "get_sbb_rect", return_value=(0, 0, 0, 0, 0))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.overlay = overlays.OverlayWindow(QWidget(), OverlayState())
        self.addCleanup(self.overlay.close)

    def test_closing_or_minimizing_the_game_hides_it_and_opening_shows_it(self):
        self.overlay.set_game_open(True)
        self.assertTrue(self.overlay.isVisible())
        self.overlay.set_game_open(False)
        self.assertFalse(self.overlay.isVisible())
        self.overlay.set_game_open(True)
        self.assertTrue(self.overlay.isVisible())

    def test_turned_off_stays_hidden_when_the_game_opens(self):
        settings.set_(settings.enable_overlay, False)
        self.overlay.set_game_open(True)
        self.assertFalse(self.overlay.isVisible())

    def test_hotkey_hidden_stays_hidden_when_the_game_opens(self):
        self.overlay.set_game_open(True)
        self.overlay.toggle_hidden()
        self.overlay.set_game_open(False)
        self.overlay.set_game_open(True)
        self.assertFalse(self.overlay.isVisible())
        self.overlay.toggle_hidden()
        self.assertTrue(self.overlay.isVisible())

    def test_hide_in_background_still_applies(self):
        settings.set_(settings.hide_overlay_in_bg, True)
        self.overlay.set_game_open(True)
        self.overlay.visible_in_bg(False)
        self.assertFalse(self.overlay.isVisible())
        self.overlay.visible_in_bg(True)
        self.assertTrue(self.overlay.isVisible())

    def test_the_hotkey_does_nothing_while_the_game_is_closed(self):
        self.overlay.set_game_open(False)
        self.overlay.toggle_hidden()  # hides
        self.overlay.toggle_hidden()  # would bring it back, but the game is still closed
        self.assertFalse(self.overlay.isVisible())
