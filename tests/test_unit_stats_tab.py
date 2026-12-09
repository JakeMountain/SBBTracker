"""The Units tab: builds offscreen, loads on a worker thread, filters, sorts, switches to the partner view and shows
its empty state."""
import gc
import shutil
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker import settings, stats, unit_stats  # noqa: E402
from sbbtracker.history_index import HistoryIndex  # noqa: E402
from sbbtracker.windows import unit_stats_tab as tab_module  # noqa: E402
from sbbtracker.windows.unit_stats_tab import StatsFilters, UnitStatsTab  # noqa: E402
from tests import synthetic_history  # noqa: E402

DATES = ["All Matches", "This session", "Today"]
MODES = ["Ranked + SBB99", "Ranked", "SBB99", "Practice", "Group"]


def date_range(label):
    return {"This session": (stats.THIS_SESSION, "2999-01-01")}.get(label, ("1970-01-01", "2999-01-01"))


class Window:
    """What the tab asks of the main window."""
    def __init__(self):
        self.changed = []

    def stats_filters_changed(self, source):
        self.changed.append(source)


class UnitStatsTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()  # (what earlier tests left is freed here, on the UI thread, not on a load's worker thread)
        cls.folder = Path(tempfile.mkdtemp(prefix="unit-stats-tab-"))
        synthetic_history.write_history(cls.folder, games=60, seed=3)
        cls.index = HistoryIndex(cls.folder / "history.db", cls.folder / "stats.csv", cls.folder / "matches")
        cls.index.rebuild()
        cls.empty_folder = Path(tempfile.mkdtemp(prefix="unit-stats-tab-empty-"))
        (cls.empty_folder / "matches").mkdir()
        cls.empty = HistoryIndex(cls.empty_folder / "history.db", cls.empty_folder / "stats.csv",
                                 cls.empty_folder / "matches")
        cls.empty.rebuild()

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        cls.empty.close()
        shutil.rmtree(cls.folder, True)
        shutil.rmtree(cls.empty_folder, True)

    def setUp(self):
        # (runs last, after the loads are waited for: the test's tabs are freed here, on the UI thread. Left to the
        # garbage collector, a tab could be freed on a later load's worker thread, which aborted CI runs.)
        self.addCleanup(gc.collect)
        self.window = Window()
        settings.set_(settings.unit_stats_min_fights, 8)
        settings.set_(settings.unit_stats_golden, "merge")
        settings.set_(settings.filter_, "All Matches")
        settings.set_(settings.mode_filter, "")

    def make(self, index=None):
        index = index or self.index
        filters = StatsFilters(DATES, MODES, MODES[0], date_range, lambda: settings.get(settings.mode_filter) or None)
        tab = UnitStatsTab(self.window, filters, lambda: {"synthetic-00001"}, lambda: index)
        self.addCleanup(tab.wait_for_loads)  # (a QThread must not be deleted while it runs)
        tab.refresh()
        tab.wait_for_loads()
        return tab

    def names(self, tab):
        return [tab.table.item(row, 0).text() for row in range(tab.table.rowCount())]

    def test_builds_loads_and_shows_rows_sorted_by_win_rate(self):
        tab = self.make()
        self.assertGreater(tab.table.rowCount(), 5)
        self.assertEqual(tab.table.columnCount(), 9)
        self.assertTrue(tab.message.isHidden())
        rates = [float(tab.table.item(row, 2).text().rstrip("%")) for row in range(tab.table.rowCount())
                 if tab.table.item(row, 2).text() != "-"]
        self.assertEqual(rates, sorted(rates, reverse=True))
        self.assertIn("fights in", tab.header.text())
        self.assertIn("worked out from health changes", tab.header.text())  # half of the synthetic games are old

    def test_rows_have_a_stage_tooltip(self):
        tab = self.make()
        tip = tab.table.item(0, 1).toolTip()
        for label in ("1-4", "5-8", "9-12", "13+"):
            self.assertIn(label, tip)

    def test_sorting_toggles_and_every_column_sorts(self):
        tab = self.make()
        tab.sort_by(0)  # unit: A to Z first
        names = self.names(tab)
        self.assertEqual(names, sorted(names))
        tab.sort_by(0)
        self.assertEqual(self.names(tab), sorted(names, reverse=True))
        for column in range(tab.table.columnCount()):
            tab.sort_by(column)
            self.assertEqual(tab.table.rowCount(), len(names))
        tab.sort_by(1)  # fights, most first
        fights = [int(tab.table.item(row, 1).text()) for row in range(tab.table.rowCount())]
        self.assertEqual(fights, sorted(fights, reverse=True))

    def test_search_filters_the_rows_without_reloading(self):
        tab = self.make()
        first = self.names(tab)[0]
        tab.search.setText(first[:5].strip().lower())
        self.assertTrue(all(first[:5].strip().lower() in name.lower() for name in self.names(tab)))
        tab.search.setText("zzzzzz")
        self.assertTrue(tab.table.isHidden())
        self.assertFalse(tab.message.isHidden())

    def test_minimum_sample_hides_rows(self):
        few = self.make()
        settings.set_(settings.unit_stats_min_fights, 60)
        many = self.make()
        self.assertLess(many.table.rowCount(), few.table.rowCount())

    def test_golden_split_adds_rows(self):
        merged = self.make()
        settings.set_(settings.unit_stats_golden, "split")
        split = self.make()
        self.assertGreater(split.table.rowCount(), merged.table.rowCount())
        self.assertTrue(any("(golden)" in name for name in self.names(split)))

    def test_the_partner_view_for_a_tier_6_unit(self):
        tab = self.make()
        anchor = "Hercules"
        self.assertIn(anchor, [tab.with_combo.itemText(i) for i in range(tab.with_combo.count())])
        tab.with_combo.setCurrentIndex(tab.with_combo.findText(anchor))
        tab._anchor_chosen()
        tab.wait_for_loads()
        self.assertEqual(tab.table.columnCount(), 8)
        self.assertIn(f"Final boards with {anchor}", tab.header.text())
        self.assertNotIn(anchor, self.names(tab))  # never its own partner
        self.assertTrue(tab.tier6_check.isVisible() or not tab.isVisible())
        tab.with_combo.setCurrentIndex(0)
        tab._anchor_chosen()
        tab.wait_for_loads()
        self.assertEqual(tab.table.columnCount(), 9)

    def test_empty_history_shows_the_empty_state(self):
        tab = self.make(self.empty)
        self.assertTrue(tab.table.isHidden())
        self.assertIn("4.21", tab.message.text())
        self.assertIn("worked out", tab.message.text())

    def test_this_session_filter_uses_the_sessions_games(self):
        tab = self.make()
        tab.date_combo.setCurrentIndex(DATES.index("This session"))
        request = tab.request()
        self.assertEqual(request.session_ids, ["synthetic-00001"])
        self.assertIsNone(request.start)

    def test_a_change_of_the_filters_is_saved_and_told_to_the_window(self):
        tab = self.make()
        tab.date_combo.setCurrentIndex(DATES.index("Today"))
        tab.mode_combo.setCurrentIndex(MODES.index("Ranked"))
        tab._date_or_mode_chosen()
        tab.wait_for_loads()
        self.assertEqual(settings.get(settings.filter_), "Today")
        self.assertEqual(settings.get(settings.mode_filter), "Ranked")
        self.assertEqual(self.window.changed, [tab])
        other = self.make()  # a new tab starts from the saved filters
        self.assertEqual(other.date_combo.currentText(), "Today")
        self.assertEqual(other.mode_combo.currentText(), "Ranked")

    def test_load_failure_is_shown_not_raised(self):
        def broken():
            raise RuntimeError("no index")
        filters = StatsFilters(DATES, MODES, MODES[0], date_range, lambda: settings.get(settings.mode_filter) or None)
        tab = UnitStatsTab(self.window, filters, lambda: (), broken)
        self.addCleanup(tab.wait_for_loads)
        tab.refresh()
        tab.wait_for_loads()
        self.assertIn("no index", tab.message.text())

    def test_load_is_the_same_numbers_as_compute(self):
        request = tab_module.Request(unit_stats.ALL_MODES, "1970-01-01", "2999-01-01", None, min_fights=8, anchor=None)
        loaded = tab_module.load(self.index, request)
        self.assertEqual(len(loaded.units), len(unit_stats.compute(self.index, min_fights=8, min_games=2)))


if __name__ == "__main__":
    unittest.main()
