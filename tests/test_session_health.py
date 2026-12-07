"""Things that wore a long session down: worker threads ended by one bad input, work done for graphs nobody is
looking at, the simulator pool restarted every turn, and settings that didn't hold."""
import concurrent.futures
import json
import queue
import unittest
from types import SimpleNamespace
from unittest import mock

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

app = QApplication.instance() or QApplication([])

import pandas as pd  # noqa: E402
from sbbbattlesim.exceptions import SBBBSCrocException  # noqa: E402

from sbbtracker import graphs, settings, stats, updater  # noqa: E402
from sbbtracker.utils import sbb_window_utils  # noqa: E402
from sbbtracker.windows import main_windows as mw  # noqa: E402
from sbbtracker.windows.board_comps import BoardComp  # noqa: E402
from sbbtracker.windows.overlays import OverlayBoardComp, OverlayWindow  # noqa: E402
from sbbtracker.windows.settings_window import SettingsWindow  # noqa: E402
from tests import sim_fakes  # noqa: E402
from tests.test_stats import make_stats, random_matches  # noqa: E402


def live_states(players=8, rounds=6):
    states = graphs.LivePlayerStates()
    for player in range(players):
        for round_number in range(1, rounds + 1):
            states.update_player(f"player{player}", round_number, 40 - round_number * (player % 4),
                                 f"{min(6, 2 + round_number // 3)}.{round_number % 3}", f"Hero {player}", f"H{player}")
    return states


class SimulatorPoolTest(unittest.TestCase):
    def setUp(self):
        self.thread = mw.SimulationThread(queue.Queue())
        self.addCleanup(self.thread.shutdown_executor)

    def simulate(self, fake, **kwargs):
        with mock.patch.object(mw, "simulate_brawl", fake):
            return self.thread.simulate({}, 1, 4, **kwargs)

    def test_pool_survives_a_board_the_simulator_rejects(self):
        """Captain Croc raises in every worker. Tearing the pool down for it meant starting (and re-importing the
        simulator in) every worker process again on each turn the card stayed on a board."""
        self.assertEqual(len(self.simulate(sim_fakes.fights).results), 4)
        pool = self.thread.executor
        with self.assertRaises(SBBBSCrocException):
            self.simulate(sim_fakes.unsupported_board)
        self.assertIs(self.thread.executor, pool)
        self.assertEqual(len(self.simulate(sim_fakes.fights).results), 4)
        self.assertIs(self.thread.executor, pool)

    def test_pool_is_replaced_after_a_timeout(self):
        self.simulate(sim_fakes.fights)
        with self.assertRaises(concurrent.futures.TimeoutError):
            self.simulate(sim_fakes.never_finishes, timeout=0.5)
        self.assertIsNone(self.thread.executor)  # its workers are still busy: the next board gets a new pool
        self.assertEqual(len(self.simulate(sim_fakes.fights).results), 4)


class HiddenGraphsTest(unittest.TestCase):
    """matplotlib renders a canvas in full whether or not anyone can see it."""

    def test_live_graphs_draw_only_the_graph_on_screen(self):
        live = mw.LiveGraphs()
        self.addCleanup(live.close)
        drawn = []
        for plot in live.plots:
            plot[2] = (lambda states, ax, palette, name=plot[2].__name__: drawn.append(name))
        live.update_graph(live_states())
        live.redraw()
        self.assertEqual(drawn, [])  # the tab isn't showing
        live.show()
        app.processEvents()
        self.assertEqual(drawn, ["live_health_graph"])  # the health tab is in front; the XP tab waits
        live.redraw()
        self.assertEqual(drawn, ["live_health_graph"])  # nothing new to draw
        live.findChild(QTabWidget).setCurrentIndex(1)
        app.processEvents()
        self.assertEqual(drawn, ["live_health_graph", "xp_graph"])
        live.update_graph()
        live.redraw()
        self.assertEqual(drawn, ["live_health_graph", "xp_graph", "xp_graph"])

    def test_stats_graph_waits_until_it_is_shown(self):
        player_stats = make_stats(random_matches(60))
        with mock.patch.object(mw.graphs, "stats_graph") as draw:
            graph = mw.StatsGraph(player_stats)
            self.addCleanup(graph.close)
            graph.update_graph()  # a game ended while another tab was open
            self.assertEqual(draw.call_count, 0)
            graph.show()
            app.processEvents()
            self.assertEqual(draw.call_count, 1)
            graph.update_graph()
            self.assertEqual(draw.call_count, 2)

    def test_live_graphs_draw_more_players_than_the_palette_has_colors(self):
        states = live_states(players=11)
        for draw in (graphs.live_health_graph, graphs.xp_graph):
            ax = mw.plt.Figure().subplots()
            draw(states, ax, "paired")
            self.assertEqual(len(ax.get_lines()), 11)
            draw(states, ax, "a palette this version doesn't have")

    def test_drawing_a_graph_does_not_open_a_pyplot_figure(self):
        before = mw.plt.get_fignums()
        ax = mw.plt.Figure().subplots()
        figure = graphs.stats_graph(stats.normalize_types(random_matches(30)), graphs.mmr_change, ax, 25)
        self.assertIs(figure, ax.figure)
        self.assertEqual(mw.plt.get_fignums(), before)


class MainWindowTest(unittest.TestCase):
    def test_a_ninth_player_gets_no_board_instead_of_an_error(self):
        window = SimpleNamespace(player_ids=[], comps=[None] * 8)
        indexes = [mw.SBBTracker.get_player_index(window, f"player{i}") for i in range(10)]
        self.assertEqual(indexes, [0, 1, 2, 3, 4, 5, 6, 7, None, None])
        self.assertEqual(mw.SBBTracker.get_player_index(window, "player3"), 3)

    def test_all_hero_challenge_tables_follow_their_lists(self):
        player_stats = make_stats(pd.DataFrame(columns=stats.stats_columns))
        player_stats.save = lambda: None
        tables = mw.AroundTheWorld(None, player_stats)
        heroes = tables.to_win_table.rowCount()
        self.assertEqual(tables.winner_table.rowCount(), 0)
        player_stats.update_stats("Gwen", "Gwen", "1", "35", "game-1", mode="Ranked")
        tables.update_tables()
        self.assertEqual((tables.winner_table.rowCount(), tables.to_win_table.rowCount()), (1, heroes - 1))
        self.assertEqual(tables.winner_table.item(0, 0).text(), "Gwen")


class StatsTest(unittest.TestCase):
    def test_update_stats_says_whether_the_match_was_new(self):
        player_stats = make_stats(pd.DataFrame(columns=stats.stats_columns))
        player_stats.save = lambda: None
        self.assertTrue(player_stats.update_stats("Gwen", "Gwen", "3", "10", "game-1", mode="Ranked"))
        self.assertFalse(player_stats.update_stats("Gwen", "Gwen", "3", "10", "game-1", mode="Ranked"))

    def test_deleting_an_empty_row_of_the_history_deletes_nothing(self):
        player_stats = make_stats(random_matches(5))
        before = player_stats.df["SessionId"].tolist()
        player_stats.delete_entry(7, reverse=True)  # the table has 20 rows; only the first 5 hold matches
        self.assertEqual(player_stats.df["SessionId"].tolist(), before)
        player_stats.delete_entry(0, reverse=True)  # the newest match, shown first
        self.assertEqual(player_stats.df["SessionId"].tolist(), before[:-1])

    def test_a_failed_save_leaves_no_temp_file_behind(self):
        player_stats = make_stats(random_matches(5))
        created = []
        real = stats.NamedTemporaryFile

        def tracking(*args, **kwargs):
            file = real(*args, **kwargs)
            created.append(file.name)
            return file
        with mock.patch.object(stats, "NamedTemporaryFile", tracking), mock.patch.object(stats, "backup_stats"), \
                mock.patch.object(stats.shutil, "move", side_effect=OSError("disk full")):
            player_stats.save()
        self.assertEqual(len(created), 1)
        self.assertFalse(stats.os.path.exists(created[0]))


class SettingsTest(unittest.TestCase):
    def test_saving_settings_keeps_the_chosen_thread_count(self):
        before = dict(settings.settings_dict)
        self.addCleanup(settings.settings_dict.update, before)
        with mock.patch.object(settings, "save"):
            window = SettingsWindow(mock.MagicMock())
            self.addCleanup(window.close)
            for chosen, saved in ((1, 1), (2, 2), (4, 4)):
                window.num_threads_slider.slider.setValue(chosen)
                window.save()
                self.assertEqual(settings.get(settings.number_threads), saved)
            window.num_sims_silder.editor.setText("7")
            window.save()
            self.assertEqual(settings.get(settings.number_simulations), 100)

    def test_a_settings_file_that_is_not_a_dict_is_ignored(self):
        import tempfile
        from pathlib import Path
        file = Path(tempfile.mkdtemp()).joinpath("settings.json")
        with mock.patch.object(settings, "settings_file", file):
            file.write_text(json.dumps(["not", "settings"]))
            self.assertEqual(settings.load(), {})
            file.write_text(json.dumps({"lang": "en"}))
            self.assertEqual(settings.load(), {"lang": "en"})


class WindowWatcherTest(unittest.TestCase):
    def patch(self, **functions):
        for name, function in functions.items():
            patcher = mock.patch.object(sbb_window_utils, name, function, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_window_that_closes_while_being_measured(self):
        def gone(*args):
            raise OSError("Invalid window handle")
        self.patch(FindWindow=lambda *a: 1234, GetClientRect=gone, get_sbb_scale=lambda: 0)
        self.assertEqual(sbb_window_utils.get_sbb_rect(), sbb_window_utils.NO_WINDOW)

    def test_window_rect(self):
        self.patch(FindWindow=lambda *a: 1234, GetClientRect=lambda window: (0, 0, 800, 600),
                   ClientToScreen=lambda window, point: (point[0] + 10, point[1] + 20), get_sbb_scale=lambda: 120)
        self.assertEqual(sbb_window_utils.get_sbb_rect(), (10, 20, 810, 620, 120))

    def test_no_game_and_no_foreground_window_is_not_visible(self):
        self.patch(FindWindow=lambda *a: 0, GetForegroundWindow=lambda: 0)
        self.assertFalse(sbb_window_utils.sbb_is_visible())
        self.patch(FindWindow=lambda *a: 55, GetForegroundWindow=lambda: 55)
        self.assertTrue(sbb_window_utils.sbb_is_visible())


class OverlayTest(unittest.TestCase):
    def test_a_dpi_of_zero_does_not_divide_by_zero(self):
        overlay = OverlayWindow(QWidget())
        self.addCleanup(overlay.close)
        overlay.set_rect(0, 0, 800, 600, 0)
        self.assertEqual(overlay.dpi_scale, 1)
        overlay.set_rect(0, 0, 800, 600, 192)
        self.assertEqual(overlay.dpi_scale, 0.5)

    def test_scaled_treasure_cache_is_bounded(self):
        from PySide6.QtGui import QPainter, QPixmap
        comp = OverlayBoardComp(None)
        target = QPixmap(200, 200)
        painter = QPainter(target)
        try:
            for _ in range(OverlayBoardComp.MAX_SCALED_TREASURES * 3):
                comp.draw_treasure(painter, (0, 0), QPixmap(20, 20))  # a reloaded card image has a new cacheKey
        finally:
            painter.end()
        self.assertLessEqual(len(OverlayBoardComp.scaled_treasures), OverlayBoardComp.MAX_SCALED_TREASURES)

    def test_a_card_that_cannot_be_drawn_does_not_stop_the_board_painting(self):
        def card(slot, counter="0", name="BabyDragon"):
            return SimpleNamespace(zone="Char", slot=slot, content_id=name, cardhealth=3, cardattack=2,
                                   is_golden=False, subtypes=["good"], counter=counter)
        comp = BoardComp(None)
        comp.resize(1350, 820)
        comp.composition = [card("0"), card("not a slot", name="Cat"), card("2", counter="soon", name="Lonely Prince")]
        BoardComp.paint_errors.clear()
        with self.assertLogs(level="ERROR") as logs:
            for _ in range(3):
                comp.grab()
        self.assertEqual(len(logs.records), 2)  # each bad card once, not once per repaint


class UpdaterTest(unittest.TestCase):
    def test_update_check_without_a_network(self):
        with mock.patch.object(updater.requests, "get", side_effect=updater.requests.ConnectionError("offline")):
            available, notes = updater.check_updates()
        self.assertFalse(available)
        self.assertIsInstance(notes, str)

    def test_release_without_notes(self):
        with mock.patch.object(updater.requests, "get") as get:
            get.return_value.text = json.dumps({"tag_name": "v999.0.0", "body": None})
            self.assertEqual(updater.check_updates(), (True, ""))

    def test_download_passes_a_timeout_and_reports_progress(self):
        import io
        import tempfile
        from pathlib import Path
        body = b"x" * (updater.BLOCK_SIZE * 2 + 10)
        response = io.BytesIO(body)
        response.headers = {"Content-Length": str(len(body))}
        progress = []
        destination = Path(tempfile.mkdtemp()).joinpath("installer.exe")
        with mock.patch.object(updater, "urlopen", return_value=response) as urlopen:
            updater.download("https://example.invalid/i.exe", destination, lambda *args: progress.append(args))
        self.assertEqual(urlopen.call_args.kwargs["timeout"], updater.DOWNLOAD_TIMEOUT)
        self.assertEqual(destination.read_bytes(), body)
        self.assertEqual(progress[-1], (3, updater.BLOCK_SIZE, len(body)))


if __name__ == "__main__":
    unittest.main()
