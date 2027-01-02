"""The odds panel: its size setting, the row and stacked layouts, and staying on screen when it grows."""
import tests  # noqa: F401  (isolates APPDATA first)

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
        small_size, small_font = self.odds.size(), self.odds.win_label.font().pixelSize()
        self.apply("row", 200)
        self.assertEqual(self.odds.size(), small_size * 2)
        self.assertGreater(self.odds.win_label.font().pixelSize(), small_font)
        # the numbers are larger than their names
        self.assertGreater(self.odds.win_label.font().pixelSize(), self.odds.titles[0].font().pixelSize())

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
            sizes[scale] = overlay.simulation_stats.win_label.font().pixelSize()
        self.assertEqual(sizes[200], 2 * sizes[100])
        self.assertTrue(overlay.simulation_stats.win_label.font().bold())


class PercentTextTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))

    def test_whole_percents_by_default(self):
        self.assertEqual([overlays.percent_text(v) for v in (45.67, 0, 100, 12.5)], ["46%", "0%", "100%", "12%"])

    def test_a_fight_that_can_go_either_way_never_shows_as_certain(self):
        self.assertEqual([overlays.percent_text(v) for v in (0.1, 99.9, 99.5)], ["<1%", ">99%", ">99%"])

    def test_decimals_when_asked_for(self):
        settings.set_(settings.odds_decimals, True)
        self.assertEqual(overlays.percent_text(45.67), "45.67%")


class DisplayScalingTest(unittest.TestCase):
    """The app follows Windows' display scaling; the overlay follows the game's window, whose pictures and text
    are a share of its size whatever monitor or display scaling it's on."""

    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.disable_scaling, False)

    def overlay(self):
        overlay = overlays.OverlayWindow(QWidget())
        self.addCleanup(overlay.close)
        overlay.show()  # a saved spot is used only if it's inside the laid-out overlay
        return overlay

    def odds_share_of_game(self, overlay):
        return overlay.simulation_stats.height() / overlay.sbb_rect.height()  # (sizes follow the height)

    def test_the_overlay_covers_the_game_on_a_150_percent_monitor(self):
        overlay = self.overlay()
        overlay.set_rect(0, 0, 2560, 1440, 144)
        self.assertEqual(overlay.sbb_rect.size().toTuple(), (1707, 960))

    def test_the_odds_are_the_same_share_of_the_game_at_any_window_size_and_scaling(self):
        """On the laptop (150%, a large game window) the odds were a fixed number of pixels, so they looked small."""
        overlay = self.overlay()
        overlay.set_rect(345, 383, 345 + 1693, 383 + 856, 96)  # windowed on the 100% monitor
        self.assertEqual(overlay.simulation_stats.size().toTuple(), overlays.simulator_size())  # sizes are for this
        shares = [self.odds_share_of_game(overlay)]
        for rect, dpi in (((0, 0, 2266, 1200), 144), ((0, 0, 2560, 1440), 96), ((0, 0, 1280, 720), 96)):
            overlay.set_rect(*rect, dpi)
            shares.append(self.odds_share_of_game(overlay))
        for share in shares[1:]:
            self.assertAlmostEqual(share, shares[0], delta=0.005)

    def test_a_dragged_position_stays_at_the_same_spot_in_the_game(self):
        overlay = self.overlay()
        overlay.set_rect(0, 0, 1712, 1712 * 9 // 16, 96)  # twice the tuned size
        odds = overlay.simulation_stats
        odds.move(600, 300)
        odds._mousePressed = True
        odds.mouseReleaseEvent(None)
        self.assertEqual(tuple(settings.get(settings.simulator_position)), (round(600 * 856 / 963), round(300 * 856 / 963)))
        overlay.set_rect(0, 0, 2560, 1440, 144)  # to the 150% monitor, full screen
        self.assertAlmostEqual(odds.x() / overlay.sbb_rect.width(), 600 / 1712, delta=0.002)
        self.assertAlmostEqual(odds.y() / overlay.sbb_rect.height(), 300 / 963, delta=0.002)

    def test_closing_the_game_keeps_the_sizes(self):
        overlay = self.overlay()
        overlay.set_rect(0, 0, 2560, 1440, 96)
        size = overlay.simulation_stats.size()
        overlay.set_rect(-1, -1, -1, -1, 96)  # the watcher's "no window"
        self.assertEqual(overlay.simulation_stats.size(), size)

    def test_the_advanced_stats_follow_their_size_setting(self):
        overlay = overlays.OverlayWindow(QWidget())
        self.addCleanup(overlay.close)
        overlay.show()
        sizes = []
        for scale in (100, 200):
            settings.set_(settings.simulator_adv_scale, scale)
            overlay.set_transparency()
            app.processEvents()
            label = overlay.adv_simulation_stats.labels[1]
            label.ensurePolished()
            sizes.append(label.font().pixelSize())
        self.assertEqual(sizes[1], 2 * sizes[0])


class PortraitHoverTest(unittest.TestCase):
    """The hover areas against the portraits of a real game: a 2272x1209 window on a 150% monitor. Measured in
    screen pixels from the window's left edge: portrait i's picture spans 697 + 112i to 788 + 112i, its frame
    689 + 112i to 797 + 112i, and its health bar ends 108 px down."""

    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.disable_scaling, False)
        self.overlay = overlays.OverlayWindow(QWidget())
        self.addCleanup(self.overlay.close)
        self.overlay.set_rect(0, 0, 2272, 1209, 144)

    def screen_px(self, region):
        g = region.geometry()
        return g.left() * 1.5, (g.right() + 1) * 1.5, (g.bottom() + 1) * 1.5

    def test_each_area_covers_its_portrait_and_none_of_the_next(self):
        for i, region in enumerate(self.overlay.hover_regions):
            left, right, bottom = self.screen_px(region)
            self.assertLessEqual(left, 697 + 112 * i, f"portrait {i}")
            self.assertGreaterEqual(right, 788 + 112 * i, f"portrait {i}")
            self.assertLess(right, 809 + 112 * i, f"portrait {i} reaches into the next picture")
            self.assertGreaterEqual(bottom, 108)
            self.assertLess(bottom, 125)

    def test_the_areas_meet_without_overlapping(self):
        regions = self.overlay.hover_regions
        for a, b in zip(regions, regions[1:]):
            self.assertEqual(a.geometry().right() + 1, b.geometry().left())

    def test_on_a_smaller_game_too(self):
        """The areas had a minimum size of 100x100, more than a portrait on a small window or a scaled monitor."""
        self.overlay.set_rect(0, 0, 1280, 720, 144)
        spacing = 100 * self.overlay.sbb_rect.height() / 1080
        for region in self.overlay.hover_regions:
            self.assertAlmostEqual(region.width(), spacing, delta=1)


class SettingsMigrationTest(unittest.TestCase):
    def test_old_board_popup_settings_keep_their_size_and_get_the_new_transparency(self):
        migrated = settings.migrate({"overlay-comps-scaling": 80, "boardcomp-transparency": 0})
        self.assertEqual(migrated["overlay-comps-scaling"], 70)  # 100% is now what 80% was, and then the default
        self.assertEqual(migrated["boardcomp-transparency"], 30)
        self.assertEqual(migrated["settings-version"], settings.VERSION)

    def test_chosen_values_are_kept_and_the_range_holds(self):
        migrated = settings.migrate({"overlay-comps-scaling": 200, "boardcomp-transparency": 30})
        self.assertEqual((migrated["overlay-comps-scaling"], migrated["boardcomp-transparency"]), (250, 30))

    def test_migrated_settings_are_not_migrated_again(self):
        once = settings.migrate({"overlay-comps-scaling": 80, "boardcomp-transparency": 0})
        once["boardcomp-transparency"] = 0  # chosen after the migration
        self.assertEqual(settings.migrate(dict(once)), once)

    def test_the_tracker_starts_with_the_settings_file_of_any_older_one(self):
        """The file is read while the module loads, so this takes a fresh Python: migrating to version 5 worked when
        called, and stopped everyone who had settings from starting the tracker."""
        old = {"number-simulations": 1000, "number-threads": 3, "overlay-comps-scaling": 100, "boardcomp-transparency": 0}
        show = "import json; from sbbtracker import settings; print(json.dumps(settings.settings_dict))"
        for version in range(settings.VERSION + 1):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as appdata:
                folder = Path(appdata, "SBBTracker")
                folder.mkdir()
                folder.joinpath("settings.json").write_text(json.dumps({**old, "settings-version": version}))
                run = subprocess.run([sys.executable, "-c", show], env={**os.environ, "APPDATA": appdata},
                                     cwd=Path(__file__).parents[1], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                loaded = json.loads(run.stdout)
                self.assertEqual(loaded["settings-version"], settings.VERSION)
                self.assertEqual(loaded["number-simulations"], 10_000 if version < 5 else 1000)

    def test_new_install_gets_the_defaults(self):
        self.assertEqual(settings.migrate({}), {"settings-version": settings.VERSION})
        self.assertEqual(settings.boardcomp_transparency.default, 30)

    def test_the_4_18_default_moves_to_the_new_one_and_choices_stay(self):
        self.assertEqual(settings.migrate({"settings-version": 1, "boardcomp-transparency": 50})["boardcomp-transparency"], 30)
        self.assertEqual(settings.migrate({"settings-version": 1, "boardcomp-transparency": 70})["boardcomp-transparency"], 70)
        self.assertEqual(settings.migrate({"settings-version": 2, "boardcomp-transparency": 50})["boardcomp-transparency"], 50)

    def test_the_old_board_popup_defaults_move_to_the_smaller_one_and_choices_stay(self):
        for saved, expected in ((100, 70), (125, 70), (69, 69), (90, 90), (150, 150)):
            migrated = settings.migrate({"settings-version": 3, "overlay-comps-scaling": saved})
            self.assertEqual(migrated["overlay-comps-scaling"], expected, saved)
        # chosen since: not moved again
        self.assertEqual(settings.migrate({"settings-version": 4, "overlay-comps-scaling": 100})
                         ["overlay-comps-scaling"], 100)


if __name__ == "__main__":
    unittest.main()
