"""The odds panel: its size setting, the row and stacked layouts, and staying on screen when it grows."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import overlays  # noqa: E402


class OddsDisplayTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        self.parent = QWidget()
        self.parent.resize(1000, 700)
        self.parent.show()  # a hidden widget isn't laid out
        self.addCleanup(self.parent.close)
        self.odds = overlays.SimulatorStats(self.parent)
        self.odds.show()

    def apply(self, layout, scale):
        settings.set_(settings.simulator_layout, layout)
        settings.set_(settings.simulator_scale, scale)
        self.odds.set_stacked(overlays.stacked_odds())
        self.odds.resize(*overlays.simulator_size())
        # as the overlay does it: the style sheet last (it used to undo the font sizes)
        self.odds.setStyleSheet(overlays.simulator_style(0.5))
        overlays.keep_inside_parent(self.odds)
        app.processEvents()
        for label in self.odds.labels:
            label.ensurePolished()

    def test_row_puts_the_five_stats_side_by_side(self):
        self.apply("row", 100)
        positions = [stat.pos().toTuple() for stat in self.odds.stats]
        self.assertEqual(len({y for _, y in positions}), 1)
        self.assertEqual([x for x, _ in positions], sorted(x for x, _ in positions))

    def test_stacked_puts_one_stat_per_line(self):
        self.apply("stacked", 100)
        positions = [stat.pos().toTuple() for stat in self.odds.stats]
        self.assertEqual(len({x for x, _ in positions}), 1)
        self.assertEqual(len({y for _, y in positions}), 5)
        self.assertGreater(self.odds.height(), self.odds.width())

    def test_switching_back_and_forth_keeps_five_stats(self):
        for layout in ("stacked", "row", "stacked", "row"):
            self.apply(layout, 100)
        self.assertEqual(self.odds.label_layout.count(), 5)

    def test_scale_changes_the_size_and_the_numbers(self):
        self.apply("row", 100)
        small_size, small_font = self.odds.size(), self.odds.win_label.font().pointSize()
        self.apply("row", 200)
        self.assertEqual(self.odds.size(), small_size * 2)
        self.assertGreater(self.odds.win_label.font().pointSize(), small_font)
        # the numbers are larger than their names
        self.assertGreater(self.odds.win_label.font().pointSize(), self.odds.titles[0].font().pointSize())

    def test_a_panel_that_grows_past_the_edge_is_moved_back_on_screen(self):
        self.apply("row", 100)
        self.odds.move(700, 450)  # in the bottom right corner, as a user might drag it
        self.apply("stacked", 150)
        self.assertLessEqual(self.odds.x() + self.odds.width(), self.parent.width())
        self.assertLessEqual(self.odds.y() + self.odds.height(), self.parent.height())


class OverlayOddsTest(unittest.TestCase):
    def test_the_overlay_applies_the_font_sizes(self):
        """With the app's theme, the numbers stayed at the theme's size whatever the scale."""
        from qt_material import apply_stylesheet
        apply_stylesheet(app, theme='dark_teal.xml')  # as application.py does
        self.addCleanup(app.setStyleSheet, "")
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        overlay = overlays.OverlayWindow(QWidget())
        self.addCleanup(overlay.close)
        overlay.show()
        sizes = {}
        for scale in (100, 200):
            settings.set_(settings.simulator_scale, scale)
            overlay.set_transparency()
            app.processEvents()
            overlay.simulation_stats.win_label.ensurePolished()
            sizes[scale] = overlay.simulation_stats.win_label.font().pointSize()
        self.assertEqual(sizes[200], 2 * sizes[100])
        self.assertTrue(overlay.simulation_stats.win_label.font().bold())


class SettingsMigrationTest(unittest.TestCase):
    def test_old_board_popup_settings_keep_their_size_and_get_the_new_transparency(self):
        migrated = settings.migrate({"overlay-comps-scaling": 80, "boardcomp-transparency": 0})
        self.assertEqual(migrated["overlay-comps-scaling"], 100)  # 100% is now what 80% was
        self.assertEqual(migrated["boardcomp-transparency"], 50)
        self.assertEqual(migrated["settings-version"], settings.VERSION)

    def test_chosen_values_are_kept_and_the_range_holds(self):
        migrated = settings.migrate({"overlay-comps-scaling": 200, "boardcomp-transparency": 30})
        self.assertEqual((migrated["overlay-comps-scaling"], migrated["boardcomp-transparency"]), (250, 30))

    def test_migrated_settings_are_not_migrated_again(self):
        once = settings.migrate({"overlay-comps-scaling": 80, "boardcomp-transparency": 0})
        once["boardcomp-transparency"] = 0  # chosen after the migration
        self.assertEqual(settings.migrate(dict(once)), once)

    def test_new_install_gets_the_defaults(self):
        self.assertEqual(settings.migrate({}), {"settings-version": settings.VERSION})
        self.assertEqual(settings.boardcomp_transparency.default, 50)


if __name__ == "__main__":
    unittest.main()
