"""Overlay parts open where the player left them. They used to land stacked in the top-left corner when the game
opened: the overlay is still hidden then, and was checking saved spots against a hidden window's default 640x480."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QSize
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import overlays  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402

SAVED = {settings.simulator_position: (1200, 700), settings.turn_indicator_position: (900, 40),
         settings.show_tracker_button_position: (1500, 300), settings.simulator_adv_position: (700, 600)}


class OverlayPositionTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.disable_scaling, True)
        for setting, pos in SAVED.items():
            settings.set_(setting, pos)
        patcher = mock.patch.object(overlays, "get_sbb_rect", return_value=(0, 0, 0, 0, 0))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.overlay = overlays.OverlayWindow(QWidget(), OverlayState())
        self.addCleanup(self.overlay.close)

    def widgets(self):
        return {settings.simulator_position: self.overlay.simulation_stats,
                settings.turn_indicator_position: self.overlay.turn_display,
                settings.show_tracker_button_position: self.overlay.show_button,
                settings.simulator_adv_position: self.overlay.adv_simulation_stats}

    def test_saved_spots_hold_when_the_game_opens_before_the_overlay_shows(self):
        self.assertFalse(self.overlay.isVisible())
        height = overlays.GAME_HEIGHT_AT_100 * 2  # a game twice the reference size: spots scale with it
        self.overlay.set_rect(0, 0, 3386, height, 96)
        for setting, widget in self.widgets().items():
            self.assertEqual(widget.pos(), QPoint(*SAVED[setting]) * 2, setting.key)

    def test_a_spot_off_the_game_is_pulled_back_inside_not_to_the_corner(self):
        self.assertEqual(overlays.clamp_into(QPoint(5000, 300), QSize(1693, 856)), QPoint(1673, 300))
        self.assertEqual(overlays.clamp_into(QPoint(-40, 900), QSize(1693, 856)), QPoint(0, 836))
        self.assertEqual(overlays.clamp_into(QPoint(400, 300), QSize(1693, 856)), QPoint(400, 300))


if __name__ == "__main__":
    unittest.main()
