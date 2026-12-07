"""Overlay settings apply while their controls move, and Cancel puts them back."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import overlays  # noqa: E402
from sbbtracker.windows.settings_window import SettingsWindow  # noqa: E402


class FakeMainWindow:
    """Real overlays; anything else the settings window connects to is a stand-in."""
    def __init__(self):
        self.overlay = overlays.OverlayWindow(QWidget())
        self.streamer_overlay = overlays.StreamerOverlayWindow(QWidget())

    def __getattr__(self, name):
        stand_in = MagicMock()
        setattr(self, name, stand_in)
        return stand_in


class LiveSettingsTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.simulator_scale, 100)
        settings.set_(settings.boardcomp_transparency, 30)
        self.main = FakeMainWindow()
        self.main.overlay.show()
        self.addCleanup(self.main.overlay.close)
        self.window = SettingsWindow(self.main)
        self.addCleanup(self.window.hide)
        self.window.show()

    def test_moving_the_odds_size_resizes_the_odds_at_once(self):
        before = self.main.overlay.simulation_stats.size()
        self.window.simulator_scale_slider.slider.setValue(200)
        self.assertEqual(self.main.overlay.simulation_stats.size(), before * 2)

    def test_the_board_popup_shows_while_its_sliders_move(self):
        self.window.comp_transparency_slider.slider.setValue(60)
        self.assertTrue(self.main.overlay.comp_widget.isVisible())
        self.assertIn("0.4)", self.main.overlay.comp_widget.comps[0].styleSheet())  # 60% transparent
        self.window.cancel()
        self.assertFalse(self.main.overlay.comp_widget.isVisible())

    def test_cancel_puts_everything_back(self):
        before = self.main.overlay.simulation_stats.size()
        self.window.simulator_scale_slider.slider.setValue(200)
        self.window.comp_transparency_slider.slider.setValue(80)
        self.window.cancel()
        self.assertEqual(settings.get(settings.simulator_scale), 100)
        self.assertEqual(settings.get(settings.boardcomp_transparency), 30)
        self.assertEqual(self.main.overlay.simulation_stats.size(), before)
        # and the controls show the settings again next time
        self.window.show()
        self.assertEqual(self.window.simulator_scale_slider.get_value(), 100)

    def test_the_turn_font_size_box_stores_a_number(self):
        self.window.turn_display_font.setText("31")
        self.window.turn_display_font.textChanged.emit("31")
        self.assertEqual(settings.get(settings.turn_display_font_size), 31)


if __name__ == "__main__":
    unittest.main()
