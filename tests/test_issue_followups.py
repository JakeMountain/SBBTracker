"""What used to be lost without a word: a stats file that can't be read, cancelled settings, a log the parser can't
read any more, and the tracker's own log of the run before."""
import tests  # noqa: F401  (isolates APPDATA first)

import gzip
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

app = QApplication.instance() or QApplication([])

from sbbtracker import application, game, settings, stats  # noqa: E402
from sbbtracker.parsers import log_parser  # noqa: E402
from sbbtracker.windows import main_windows  # noqa: E402
from sbbtracker.windows.settings_window import SettingsCheckbox, SettingsWindow  # noqa: E402
from tests.test_live_settings import FakeMainWindow  # noqa: E402
from tests.test_stats import make_stats, random_matches  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "logs" / "ranked-2games.log.gz"


class UnreadableStatsTest(unittest.TestCase):
    DAMAGED = b"\x00\x00 not a csv"

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.backups = self.folder / "backups"
        self.backups.mkdir()
        self.file = self.folder / "stats.csv"
        for name, value in (("statsfile", self.file), ("backup_dir", self.backups)):
            patch = mock.patch.object(stats, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        index = mock.patch.object(stats.history_index, "on_stats_saved")  # (it opens the shared history.db)
        index.start()
        self.addCleanup(index.stop)

    def kept(self):
        return [f.read_bytes() for f in self.folder.glob("stats-damaged-*.csv")]

    def test_the_file_is_kept_when_no_backup_can_be_read(self):
        self.file.write_bytes(self.DAMAGED)
        loaded = stats.PlayerStats()
        self.assertEqual((loaded.unreadable, len(loaded.df)), ("empty", 0))
        loaded.save()
        loaded.save()
        self.assertEqual(self.kept(), [self.DAMAGED])  # once, not again at every save
        self.assertIsNone(stats.PlayerStats().unreadable)

    def test_the_file_is_kept_when_a_backup_is_shown_instead(self):
        """It can hold games the backup doesn't."""
        make_stats(random_matches(3)).df.to_csv(self.backups / "backup_2026-01-01.csv", index=False)
        self.file.write_bytes(self.DAMAGED)
        loaded = stats.PlayerStats()
        self.assertEqual((loaded.unreadable, len(loaded.df)), ("backup", 3))
        loaded.save()
        self.assertEqual(self.kept(), [self.DAMAGED])
        self.assertEqual(len(stats.PlayerStats().df), 3)

    def test_the_file_is_not_replaced_if_it_cannot_be_kept(self):
        self.file.write_bytes(self.DAMAGED)
        loaded = stats.PlayerStats()
        with mock.patch.object(stats.shutil, "copy2", side_effect=OSError("disk full")):
            loaded.save()
        self.assertEqual(self.file.read_bytes(), self.DAMAGED)
        loaded.save()  # and the next save tries again
        self.assertEqual(self.kept(), [self.DAMAGED])

    def test_a_readable_file_is_not_copied(self):
        make_stats(random_matches(3)).save()
        stats.PlayerStats().save()
        self.assertEqual(self.kept(), [])

    def test_there_is_a_message_for_each_case(self):
        self.assertEqual(set(application.UNREADABLE_STATS_TEXT), {"backup", "empty"})


class CancelSettingsTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        self.main = FakeMainWindow()
        self.window = SettingsWindow(self.main)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.boxes = self.window.findChildren(SettingsCheckbox)

    def change_everything(self):
        window = self.window
        for box in self.boxes:
            box.setChecked(not box.isChecked())
        for setting, control, _ in window.live_sliders():
            control.slider.setValue(control.slider.value() + (1 if control.slider.value() < 100 else -1))
        window.simulator_layout_chooser.setCurrentIndex(1 - window.simulator_layout_chooser.currentIndex())
        window.turn_display_font.setText("31")
        window.language_select.setCurrentIndex(1 - window.language_select.currentIndex())
        window.language_select.activated.emit(window.language_select.currentIndex())
        window.atw_start_date.click()
        window.graph_color_chooser.setCurrentIndex(window.graph_color_chooser.count() - 1)
        window.num_sims_silder.slider.setValue(4321)
        window.num_threads_slider.slider.setValue(1 if window.num_threads_slider.get_value() > 1 else 2)
        window.stream_overlay_color.editor.setText("#123456")
        window.max_scores.setText("7")

    def test_cancel_puts_every_setting_back(self):
        before = dict(settings.settings_dict)
        self.change_everything()
        self.assertNotEqual(settings.settings_dict, before)
        self.window.cancel()
        self.assertEqual(settings.settings_dict, before)

    def test_nothing_cancelled_is_saved_by_the_next_save(self):
        """Some controls are only read by Save: they kept showing, and then saved, what had been cancelled."""
        self.window.save()
        before = dict(settings.settings_dict)
        self.window.show()
        self.change_everything()
        self.window.close()  # the window's X is Cancel
        self.window.show()
        self.window.save()
        self.assertEqual(settings.settings_dict, before)

    def test_save_keeps_the_changes(self):
        shown = {box.setting: box.isChecked() for box in self.boxes}
        self.change_everything()
        self.window.save()
        self.window.cancel()  # nothing left to put back
        for setting, was in shown.items():
            self.assertEqual(settings.get(setting), not was, setting.key)
        self.assertEqual(settings.get(settings.number_simulations), 4321)

    def test_cancel_undoes_what_the_luck_meter_box_did_to_the_main_window(self):
        seen = []
        self.main.luck_meter_changed = lambda: seen.append(settings.get(settings.luck_meter))
        box, = [b for b in self.boxes if b.setting is settings.luck_meter]
        was = box.isChecked()
        box.setChecked(not was)
        self.window.cancel()
        self.assertEqual(seen[-1], was)

    def test_coming_back_from_minimized_does_not_forget_what_to_put_back(self):
        box = self.boxes[0]
        was = box.isChecked()
        box.setChecked(not was)
        self.window.hide()
        self.window.show()
        self.window.cancel()
        self.assertEqual(settings.get(box.setting), was)


class UnreadableLogTest(unittest.TestCase):
    def setUp(self):
        log_parser._error_counts.clear()
        self.text = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")

    def warnings(self, text):
        """The log_unreadable signals' arguments for a log."""
        log = Path(tempfile.mkdtemp()) / "Player.log"
        log.write_text(text, encoding="utf-8")
        followed = game.Game()
        return [emit.args for update in log_parser.replay(log) for emit in followed.apply(update)
                if emit.signal == "log_unreadable"]

    def test_a_real_log_gives_no_warning(self):
        self.assertEqual(self.warnings(self.text), [])

    def test_a_changed_line_gives_a_warning_whether_or_not_it_raises(self):
        for name, old, new in (("round", r"\bRound:", "Turn="), ("card zone", r":(\w+)\[(\d+)\]", r":\1/\2"),
                               ("fight result", r"(\[ActionBrawlComplete\].*?)-->", r"\1==>"),
                               ("moved card", r"(\[ActionMoveCard\].*?)-->", r"\1==>")):
            with self.subTest(name):
                changed = re.sub(old, new, self.text)
                self.assertNotEqual(changed, self.text)
                with self.assertLogs(level="ERROR") if name in ("round", "card zone") else mock.MagicMock():
                    (count, build), = self.warnings(changed)
                self.assertGreaterEqual(count, log_parser.UNREADABLE_LIMIT)
                self.assertEqual(build, log_parser.TESTED_BUILD)  # (the build the fixture's game had)

    def test_a_few_bad_lines_are_not_a_format_change_and_each_game_counts_its_own(self):
        state = log_parser.LogState()
        for _ in range(log_parser.UNREADABLE_LIMIT - 1):
            state.count_unreadable()
        self.assertEqual(state.problems(), [])
        state.count_unreadable()
        self.assertEqual([u.state for u in state.problems()], [log_parser.UNREADABLE_LIMIT])
        self.assertEqual(state.problems(), [])  # told once, until there are more
        state.new_game()
        self.assertEqual(state.problems(), [])

    def test_the_message_names_the_build_only_when_it_is_another(self):
        window = mock.Mock(log_warning=QLabel())
        main_windows.SBBTracker.show_log_warning(window, 12, "0.99|Camelot")
        self.assertIn("12", window.log_warning.text())
        self.assertIn("0.99|Camelot", window.log_warning.text())
        main_windows.SBBTracker.show_log_warning(window, 12, log_parser.TESTED_BUILD)
        self.assertNotIn(log_parser.TESTED_BUILD, window.log_warning.text())


class PreviousLogTest(unittest.TestCase):
    def test_the_last_runs_log_is_kept(self):
        folder = Path(tempfile.mkdtemp())
        application.keep_previous_log(folder)  # the first run: nothing to keep
        for text in ("one", "two"):
            (folder / "sbbtracker.log").write_text(text)
            application.keep_previous_log(folder)
        self.assertEqual((folder / "sbbtracker-prev.log").read_text(), "two")
        self.assertFalse((folder / "sbbtracker.log").exists())


if __name__ == "__main__":
    unittest.main()
