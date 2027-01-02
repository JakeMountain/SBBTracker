"""Things that wore a long session down: worker threads ended by one bad input, work done for graphs nobody is
looking at, a simulation that fails, and settings that didn't hold."""
import dataclasses
import json
import queue
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

app = QApplication.instance() or QApplication([])

import matplotlib  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
import sbbfight  # noqa: E402

from sbbtracker import graphs, settings, stats, updater  # noqa: E402
from sbbtracker.parsers.log_parser import Card  # noqa: E402
from sbbtracker.utils import sbb_window_utils  # noqa: E402
from sbbtracker.windows import main_windows as mw  # noqa: E402
from sbbtracker.windows.board_comps import BoardComp  # noqa: E402
from sbbtracker.windows.overlays import OverlayBoardComp, OverlayWindow  # noqa: E402
from sbbtracker.windows.settings_window import SettingsWindow  # noqa: E402
from tests.test_stats import make_stats, random_matches  # noqa: E402


def live_states(players=8, rounds=6):
    states = graphs.LivePlayerStates()
    for player in range(players):
        for round_number in range(1, rounds + 1):
            states.update_player(f"player{player}", round_number, 40 - round_number * (player % 4),
                                 f"{min(6, 2 + round_number // 3)}.{round_number % 3}", f"Hero {player}", f"H{player}")
    return states


class SimulationThreadTest(unittest.TestCase):
    """The odds of a fight, from its boards to what the overlay is told."""

    def setUp(self):
        self.thread = mw.SimulationThread(queue.Queue())
        self.odds, self.errors = [], []
        self.thread.end_simulation.connect(lambda *result: self.odds.append(result))
        self.thread.error_simulation.connect(lambda *error: self.errors.append(error))
        self.boards = {player: [Card(action_type='ActionCreateCard', playerid=player, content_id='BlackCat', zone='Char',
                                     slot='0', cardattack=attack, cardhealth='3', is_golden=False, cost='2',
                                     subtypes=None, counter=-1),
                                Card(action_type='ActionCreateCard', playerid=player, content_id='Gwen', zone='Hero',
                                     slot='0', cardattack='0', cardhealth='30', is_golden=False, cost='0',
                                     subtypes=None, counter=-1, level='3')]
                       for player, attack in (('me', '5'), ('them', '1'))}

    def simulate(self):
        self.thread.simulate_board(self.boards, 'me', 1000, 2, 4)

    def test_a_fight_gets_its_odds_and_what_its_cards_do(self):
        self.simulate()
        self.assertEqual(self.errors, [])
        (win, tie, loss, win_damage, _, round_number, figures), = self.odds
        self.assertEqual((win, tie, loss, round_number), (100, 0, 0, 4))
        self.assertGreater(win_damage, 0)
        self.assertGreaterEqual(float(figures['Average Number of Summons']), 0)  # (a Black Cat's Cat)

    def test_a_board_the_simulator_refuses_is_an_error_and_the_next_one_gets_its_odds(self):
        cat = self.boards['them'][0]
        self.boards['them'][0] = dataclasses.replace(cat, content_id='CaptainCroc')
        self.simulate()
        self.assertEqual((self.odds, self.errors), ([], [('Captain Croc: contents unknown', 4)]))
        self.boards['them'][0] = cat
        self.simulate()
        self.assertEqual((len(self.odds), len(self.errors)), (1, 1))

    def test_a_failure_inside_the_simulator_is_an_error_too(self):
        with mock.patch.object(sbbfight, 'simulate', side_effect=RuntimeError('the fight engine failed')):
            self.simulate()
        self.assertEqual((self.odds, self.errors), ([], [('Error in simulation!', 4)]))


class HiddenGraphsTest(unittest.TestCase):
    """matplotlib renders a canvas in full whether or not anyone can see it."""

    def test_live_graphs_draw_only_the_graph_on_screen(self):
        live = mw.LiveGraphs()
        self.addCleanup(live.close)
        drawn = []
        for plot in live.plots:
            plot.draw = (lambda states, ax, palette, name=plot.draw.__name__: drawn.append(name))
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

    def test_hero_pick_histograms_wait_until_they_are_shown(self):
        heroes = mw.HeroSelection(None)
        self.addCleanup(heroes.close)
        draws = []
        for widget in heroes.heroes:
            # (count what the widget plots: matplotlib also renders a canvas by itself when it first gets a size)
            widget.histogram.build()
            widget.histogram.ax.bar = lambda *args, widget=widget, **kwargs: draws.append(widget)
        overlay = mock.MagicMock()
        player_stats = make_stats(random_matches(60))
        heroes.update_heroes(["SBB_HERO_GWEN", "SBB_HERO_MERLIN", "SBB_HERO_MORDRED", "SBB_HERO_MUERTE"],
                             player_stats, overlay)
        self.assertEqual(draws, [])  # another tab is open: nothing is rendered
        self.assertEqual(overlay.update_hero_rates.call_count, 4)  # the overlay still gets its numbers
        heroes.show()
        app.processEvents()
        self.assertEqual(len(draws), 4)
        heroes.draw_when_shown()  # e.g. the window restored again: nothing new to draw
        app.processEvents()
        self.assertEqual(len(draws), 4)
        heroes.update_heroes(["SBB_HERO_GWEN"], player_stats, overlay)
        self.assertEqual(len(draws), 5)  # visible: drawn right away

    def test_hero_pick_wins_count_the_same_games_as_the_other_numbers(self):
        heroes = mw.HeroSelection(None)
        self.addCleanup(heroes.close)
        games = random_matches(40)
        games["StartingHero"] = games["EndingHero"] = "Merlin"
        games["Mode"] = "Ranked"
        games["Timestamp"] = ["2022-05-01"] * 30 + ["2026-12-01"] * 10
        games["Placement"] = [1] * 20 + [5] * 10 + [1] * 3 + [5] * 7
        player_stats = make_stats(games)
        widget = heroes.heroes[0]
        for chosen, matches, wins in ((mw.all_matches, 40, 23), (mw.since_revival, 10, 3)):
            with mock.patch.dict(settings.settings_dict, {settings.filter_.key: chosen}):
                heroes.update_heroes(["Merlin"], player_stats, mock.MagicMock())  # (the log names heroes)
            self.assertEqual(widget.num_matches.text(), f"# Matches: {matches}")
            self.assertEqual(widget.num_wins.text(), f"Wins: {wins}")

    def test_live_graphs_draw_more_players_than_the_palette_has_colors(self):
        states = live_states(players=11)
        for draw in (graphs.live_health_graph, graphs.xp_graph):
            ax = Figure().subplots()
            draw(states, ax, "paired")
            self.assertEqual(len(ax.get_lines()), 11)
            draw(states, ax, "a palette this version doesn't have")

    def test_matplotlib_is_loaded_after_the_window_is_up_not_before(self):
        """In a fresh interpreter: building and showing the main window must not import matplotlib; it is loaded
        in the background afterwards, and the graphs then get their canvases without being opened."""
        import subprocess
        import sys
        script = """
import sys, time
import tests
from PySide6.QtWidgets import QApplication
app = QApplication([])
from sbbtracker.windows import main_windows as mw
window = mw.SBBTracker()
assert "matplotlib" not in sys.modules, "matplotlib was imported while building the window"
window.show()
app.processEvents()
assert "matplotlib" not in sys.modules, "matplotlib was imported before the first paint"
graphs = [window.live_graphs, window.stats_graph] + [hero.histogram for hero in window.hero_selection.heroes]
assert not any(graph.built for graph in graphs)
deadline = time.time() + 60
while not all(graph.built for graph in graphs) and time.time() < deadline:
    app.processEvents()
    time.sleep(0.01)
assert all(graph.built for graph in graphs), "the graphs were not set up in the background"
import matplotlib
from sbbtracker.windows.constants import default_bg_color
assert matplotlib.rcParams["axes.facecolor"] == default_bg_color, "the graph style was not applied"
assert "matplotlib.pyplot" not in sys.modules and "seaborn" not in sys.modules and "scipy" not in sys.modules
print("ok")
sys.stdout.flush()
import os
os._exit(0)
"""
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                                cwd=str(Path(__file__).parent.parent))
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["ok"], result.stderr[-2000:])

    def test_a_graph_opened_before_the_background_load_builds_itself(self):
        player_stats = make_stats(random_matches(30))
        graph = mw.StatsGraph(player_stats)
        self.addCleanup(graph.close)
        self.assertFalse(graph.built)
        graph.show()
        app.processEvents()
        self.assertTrue(graph.built)
        self.assertFalse(graph.stale)
        self.assertGreater(len(graph.ax.patches) + len(graph.ax.lines), 0)  # something was drawn on it

    def test_graph_style_needs_no_seaborn(self):
        """seaborn was imported at start-up only to set these, and it loads all of scipy."""
        import inspect
        from sbbtracker import application
        from sbbtracker.windows.constants import default_bg_color, graph_style
        with matplotlib.rc_context(graph_style):  # every name and value is one matplotlib accepts
            self.assertEqual(matplotlib.rcParams["axes.facecolor"], default_bg_color)
            self.assertTrue(matplotlib.rcParams["axes.grid"])
        self.assertNotIn("seaborn", inspect.getsource(application))

    def test_drawing_a_graph_does_not_open_a_pyplot_figure(self):
        from matplotlib import pyplot
        before = pyplot.get_fignums()
        ax = Figure().subplots()
        figure = graphs.stats_graph(stats.normalize_types(random_matches(30)), graphs.mmr_change, ax, 25)
        self.assertIs(figure, ax.figure)
        self.assertEqual(pyplot.get_fignums(), before)


class MainWindowTest(unittest.TestCase):
    def test_a_ninth_player_gets_no_board_instead_of_an_error(self):
        window = SimpleNamespace(player_ids=[], comps=[None] * 8)
        indexes = [mw.SBBTracker.get_player_index(window, f"player{i}") for i in range(10)]
        self.assertEqual(indexes, [0, 1, 2, 3, 4, 5, 6, 7, None, None])
        self.assertEqual(mw.SBBTracker.get_player_index(window, "player3"), 3)

    def test_match_history_sort_arrows_and_page_after_deletes(self):
        show_practice(self)  # every match is listed, so the page arithmetic below holds
        player_stats = make_stats(random_matches(45))
        player_stats.save = lambda: None
        history = mw.MatchHistory(None, player_stats)
        self.addCleanup(history.close)
        history.sort_stats(1)
        self.assertEqual(history.stats_table.horizontalHeaderItem(1).text(), "# Matches\u25b2")
        history.sort_stats(1)
        self.assertEqual(history.stats_table.horizontalHeaderItem(1).text(), "# Matches\u25bc")
        history.page_up()
        history.page_up()
        self.assertEqual(history.page, 3)
        for _ in range(5):
            player_stats.delete_entry(0)
        history.update_history_table()  # 40 matches left: the third page no longer exists
        self.assertEqual(history.page, 2)
        self.assertIn("2 of 2", history.page_indicator.text())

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
        show_practice(self)
        player_stats = make_stats(random_matches(5))
        before = player_stats.df["SessionId"].tolist()
        player_stats.delete_entry(7, reverse=True)  # the table has 20 rows; only the first 5 hold matches
        self.assertEqual(player_stats.df["SessionId"].tolist(), before)
        player_stats.delete_entry(0, reverse=True)  # the newest match, shown first
        self.assertEqual(player_stats.df["SessionId"].tolist(), before[:-1])

    def test_deleting_counts_rows_of_the_history_as_listed(self):
        """With practice games hidden, row 0 is the newest listed match, not a hidden practice game."""
        settings_before = settings.get(settings.track_practice)
        self.addCleanup(settings.set_, settings.track_practice, settings_before)
        settings.set_(settings.track_practice, False)
        df = random_matches(4)
        df["Mode"] = ["Ranked", "Ranked", "Ranked", stats.PRACTICE_MODE]
        player_stats = make_stats(df)
        player_stats.delete_entry(0, reverse=True)
        self.assertEqual(player_stats.df["SessionId"].tolist(), ["s0", "s1", "s3"])
        self.assertEqual(player_stats.df.index.tolist(), [0, 1, 2])  # renumbered for the All Hero Challenge
        player_stats.delete_entry(2, reverse=True)  # past the last listed match: nothing
        self.assertEqual(player_stats.df["SessionId"].tolist(), ["s0", "s1", "s3"])

    def test_a_game_without_a_rank_change_is_recorded(self):
        """The parser reports the number 0 when the results line has no Rank field. That was treated as a missing
        field and the game never reached the history."""
        player_stats = make_stats(pd.DataFrame(columns=stats.stats_columns))
        player_stats.save = lambda: None
        self.assertTrue(player_stats.update_stats("Gwen", "Gwen", "3", 0, "game-1", mode="Practice"))
        self.assertTrue(player_stats.update_stats("Gwen", "Gwen", "2", None, "game-2", mode="Practice"))
        self.assertEqual(player_stats.df["+/-MMR"].tolist(), [0, 0])
        self.assertFalse(player_stats.update_stats("Gwen", "", "2", "10", "game-3", mode="Ranked"))

    def test_loading_keeps_matches_that_have_a_blank_field(self):
        """Any blank field used to drop the whole match on load, and the next save made that permanent. A column
        added in a spreadsheet program did it to every match."""
        import tempfile
        from pathlib import Path
        file = Path(tempfile.mkdtemp()).joinpath("stats.csv")
        file.write_text("StartingHero,EndingHero,Placement,Timestamp,+/-MMR,SessionId,Mode,Notes\n"
                        "Gwen,Gwen,1,2026-01-01,35,game-1,Ranked,\n"
                        "Gwen,Gwen,2,2026-01-02,20,,Ranked,\n"            # no session id
                        "Gwen,Gwen,3,2026-01-03,,game-3,Ranked,\n"        # no MMR
                        ",Gwen,4,2026-01-04,-5,game-4,Ranked,good game\n"  # no starting hero
                        "Gwen,Gwen,,2026-01-05,10,game-5,Ranked,\n"       # no placement: unusable
                        "Gwen,,6,2026-01-06,10,game-6,Ranked,\n")         # no ending hero: unusable
        with mock.patch.object(stats, "statsfile", file):
            loaded = stats.PlayerStats()
        self.assertEqual(loaded.df["Placement"].tolist(), [1, 2, 3, 4])
        self.assertEqual(loaded.df["+/-MMR"].tolist(), [35, 20, 0, -5])
        self.assertEqual(loaded.generate_stats(0, False)[0][0][:2], ["All Heroes", "4"])
        self.assertEqual(len([row for row in loaded.get_page(1) if row[1]]), 4)

    def test_deleting_matches_saves_and_refreshes_every_view(self):
        player_stats = make_stats(random_matches(5))
        player_stats.save = mock.Mock()
        views = SimpleNamespace(update_history_table=mock.Mock(), update_stats_table=mock.Mock(),
                                update_tables=mock.Mock(), update_graph=mock.Mock(), mark_stale=mock.Mock())
        window = SimpleNamespace(player_stats=player_stats, match_history=views, around_the_world=views,
                                 stats_graph=views, unit_stats_tab=views, reload_accounts=mock.Mock(),
                                 luck_tab=SimpleNamespace(mark_stale=mock.Mock()))
        window.refresh_stats_views = lambda: mw.SBBTracker.refresh_stats_views(window)
        window.stats_edited = lambda: mw.SBBTracker.stats_edited(window)
        with mock.patch.object(mw.QMessageBox, "question", return_value=mw.QMessageBox.Yes):
            mw.SBBTracker.delete_stats(window, None)
        self.assertEqual(len(player_stats.df), 0)
        player_stats.save.assert_called_once()
        for refresh in (views.update_history_table, views.update_stats_table, views.update_tables,
                        views.update_graph, views.mark_stale):  # (the Units tab reloads too)
            refresh.assert_called_once()
        window.luck_tab.mark_stale.assert_called_once()  # (and so does the Luck tab)

    def test_match_numbers_stay_in_step_after_a_delete(self):
        player_stats = make_stats(random_matches(5))
        player_stats.delete_entry(1)
        self.assertEqual(player_stats.df.index.tolist(), [0, 1, 2, 3])

    def test_a_failed_save_leaves_no_temp_file_behind(self):
        player_stats = make_stats(random_matches(5))
        created = []
        real = stats.NamedTemporaryFile

        def tracking(*args, **kwargs):
            file = real(*args, **kwargs)
            created.append(file.name)
            return file
        with mock.patch.object(stats, "NamedTemporaryFile", tracking), mock.patch.object(stats, "backup_stats"), \
                mock.patch.object(stats.os, "replace", side_effect=OSError("disk full")):
            player_stats.save()
        self.assertEqual(len(created), 1)
        self.assertFalse(stats.os.path.exists(created[0]))

    def stats_folder(self):
        import tempfile
        from pathlib import Path
        folder = Path(tempfile.mkdtemp())
        backups = folder.joinpath("backups")
        backups.mkdir()
        patches = [mock.patch.object(stats, "statsfile", folder.joinpath("stats.csv")),
                   mock.patch.object(stats, "backup_dir", backups)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return folder, backups

    def test_save_swaps_the_new_file_in_from_the_same_folder(self):
        folder, _ = self.stats_folder()
        player_stats = make_stats(random_matches(5))
        with mock.patch.object(stats.os, "replace", wraps=stats.os.replace) as replace:
            player_stats.save()
        source, target = replace.call_args.args
        self.assertEqual(Path(source).parent, folder)  # a rename within one folder: all or nothing
        self.assertEqual(Path(target), folder.joinpath("stats.csv"))
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["backups", "stats.csv"])
        self.assertEqual(len(stats.PlayerStats().df), 5)

    def test_an_unreadable_stats_file_is_not_backed_up_and_an_older_backup_is_used(self):
        folder, backups = self.stats_folder()
        make_stats(random_matches(7)).df.to_csv(backups.joinpath("backup_2026-01-01.csv"), index=False)
        newest = backups.joinpath("backup_2026-01-02.csv")
        newest.write_bytes(b"\x00\x00 not a csv")  # a copy of a damaged file, from before damaged files were skipped
        stats.os.utime(backups.joinpath("backup_2026-01-01.csv"), (1_000_000, 1_000_000))
        folder.joinpath("stats.csv").write_bytes(b"")  # cut off to nothing
        stats.backup_stats()
        self.assertEqual(sorted(f.name for f in backups.iterdir()), ["backup_2026-01-01.csv", "backup_2026-01-02.csv"])
        self.assertEqual(len(stats.PlayerStats().df), 7)  # not the unreadable newest backup, and not an empty history


class SettingsTest(unittest.TestCase):
    def test_a_checkbox_shows_and_sets_the_setting_as_it_is_now(self):
        from sbbtracker.windows.settings_window import SettingsCheckbox
        before = dict(settings.settings_dict)
        self.addCleanup(settings.settings_dict.update, before)
        settings.set_(settings.share_game_logs, False)
        box = SettingsCheckbox(settings.share_game_logs)
        self.addCleanup(box.close)
        settings.set_(settings.share_game_logs, True)  # the first-run question, answered after the box was built
        box.show()
        app.processEvents()
        self.assertTrue(box.isChecked())
        box.setChecked(False)
        self.assertIs(settings.get(settings.share_game_logs), False)
        box.setChecked(True)
        self.assertIs(settings.get(settings.share_game_logs), True)
        settings.set_(settings.share_game_logs, False)
        box.setChecked(True)  # already ticked on screen: nothing to change, and the setting isn't flipped
        self.assertIs(settings.get(settings.share_game_logs), False)

    def test_settings_are_swapped_in_from_the_same_folder(self):
        import tempfile
        from pathlib import Path
        target = Path(tempfile.mkdtemp()).joinpath("settings.json")
        with mock.patch.object(settings, "settings_file", target), \
                mock.patch.object(settings.os, "replace", wraps=settings.os.replace) as replace:
            settings.save()
        self.assertEqual(Path(replace.call_args.args[0]).parent, target.parent)
        self.assertEqual([f.name for f in target.parent.iterdir()], ["settings.json"])
        self.assertIsInstance(json.loads(target.read_text()), dict)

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
            get.return_value.json.return_value = {"tag_name": "v999.0.0", "body": None}
            self.assertEqual(updater.check_updates(), (True, ""))

    def test_beta_updates_take_the_newest_release_of_any_kind(self):
        assets = [{"name": updater.INSTALLER}]
        releases = [{"tag_name": "v4.20.0", "assets": assets},
                    {"tag_name": "v4.22.0-beta.1", "prerelease": True, "assets": assets},
                    {"tag_name": "v4.21.0", "assets": assets}, {"tag_name": "v9.0.0", "draft": True, "assets": assets}]
        with mock.patch.object(updater.requests, "get") as get:
            get.return_value.json.return_value = releases
            self.assertEqual(updater.latest_release(beta=True)["tag_name"], "v4.22.0-beta.1")
            self.assertEqual(get.call_args.args[0], updater.releases_url)
            updater.latest_release(beta=False)
            self.assertEqual(get.call_args.args[0], updater.latest_release_url)

    def test_a_pep440_prerelease_is_offered_to_beta_users_only(self):
        assets = [{"name": updater.INSTALLER}]
        full = {"tag_name": "v4.21.0", "assets": assets}
        beta = {"tag_name": "v4.22.0b1", "prerelease": True, "assets": assets}

        def get(url, **kwargs):
            response = mock.Mock()
            response.json.return_value = [beta, full] if url == updater.releases_url else full
            return response
        with mock.patch.object(updater.requests, "get", side_effect=get), \
                mock.patch.object(updater, "__version__", "4.21.0"):
            with mock.patch.object(updater, "beta_updates", return_value=True):
                self.assertTrue(updater.check_for_update()[0])
                self.assertEqual(updater.latest_release()["tag_name"], "v4.22.0b1")
            with mock.patch.object(updater, "beta_updates", return_value=False):
                self.assertFalse(updater.check_for_update()[0])
                self.assertEqual(updater.latest_release()["tag_name"], "v4.21.0")

    def test_the_card_art_release_is_never_offered_as_an_update(self):
        art = {"tag_name": "card-art-1", "prerelease": True, "assets": [{"name": "cards-1.zip"}]}
        app = {"tag_name": "v4.21.0", "assets": [{"name": updater.INSTALLER}]}
        self.assertEqual(updater.newest([art, app])["tag_name"], "v4.21.0")
        # even if its tag parsed as a high version, it has no installer
        self.assertEqual(updater.newest([dict(art, tag_name="v99.0.0"), app])["tag_name"], "v4.21.0")
        # and a release whose installer isn't attached yet is not offered either
        self.assertEqual(updater.newest([dict(app, tag_name="v5.0.0", assets=[]), app])["tag_name"], "v4.21.0")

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

    def test_the_installer_download_reports_each_percent_once(self):
        def fake_update(report):
            for block in range(1, 2001):
                report(block, 10, 20_000)
            return True
        thread = updater.InstallUpdateThread()
        seen, done = [], []
        thread.progress.connect(lambda percent: seen.append(percent))
        thread.done.connect(lambda started: done.append(started))
        with mock.patch.object(updater, "self_update", fake_update):
            thread.start()
            self.assertTrue(thread.wait(10000))
        app.processEvents()
        self.assertEqual(seen, list(range(101)))
        self.assertEqual(done, [True])

    def test_a_manual_check_runs_off_the_ui_thread_and_always_answers(self):
        import threading
        ran_on, results = [], []

        def fake_check():
            ran_on.append(threading.current_thread())
            return False, "", True
        thread = updater.ManualCheckThread()
        thread.checked.connect(lambda *result: results.append(result))
        with mock.patch.object(updater, "check_for_update", fake_check):
            thread.start()
            self.assertTrue(thread.wait(10000))
        app.processEvents()
        self.assertEqual(results, [(False, "", True)])
        self.assertIsNot(ran_on[0], threading.main_thread())

        window = SimpleNamespace(handle_update=mock.Mock(), settings_window=None)
        with mock.patch.object(mw.QMessageBox, "information") as message:
            mw.SBBTracker.manual_update_checked(window, False, "", True)
            mw.SBBTracker.manual_update_checked(window, False, "", False)
            mw.SBBTracker.manual_update_checked(window, True, "notes", True)
        self.assertEqual([call.args[2] for call in message.call_args_list],
                         ["You have the latest version.",
                          "Couldn't check for updates. Is the internet connection working?"])
        self.assertEqual(window.handle_update.call_args_list[-1].args, (True, "notes"))

    def test_installing_an_update_does_not_hold_the_window(self):
        release = threading_event()
        window = QWidget()
        self.addCleanup(window.close)
        window.update_install = None
        window.open_github_release = mock.Mock()
        finished = []
        window.update_installed = lambda started: finished.append(started)

        def slow_update(report):
            report(1, 50, 100)
            release.wait(10)
            return False
        with mock.patch.object(mw.paths, "os_name", "Windows"), \
                mock.patch.object(updater, "self_update", slow_update):
            mw.SBBTracker.install_update(window)  # returns while the download is still going
            self.assertTrue(window.update_install.isRunning())
            self.assertEqual(finished, [])
            mw.SBBTracker.install_update(window)  # a second click doesn't start a second download
            release.set()
            self.assertTrue(window.update_install.wait(10000))
        app.processEvents()
        self.assertEqual(finished, [False])
        self.assertEqual(window.download_progress.value(), 50)


class LogSharingTest(unittest.TestCase):
    def test_a_shared_game_is_only_its_own_part_of_the_log(self):
        import tempfile
        from pathlib import Path
        from sbbtracker import log_sharing
        ticket = "a" * 20
        log = Path(tempfile.mkdtemp()).joinpath("Player.log")
        log.write_text(f"start\n[RECV] [ActionConnectionInfo] SessionId:{ticket} BuildId:1\nfirst game\n"
                       f"[RECV] [ActionConnectionInfo] SessionId:{ticket} BuildId:1\nsecond game\n"
                       f"[RECV] [ActionConnectionInfo] SessionId:{ticket} BuildId:1\nthird game\n")
        parts = [log_sharing.game_log(game_id, log) for game_id in (ticket, f"{ticket}-1", f"{ticket}-2")]
        for part, own, others in zip(parts, ("first", "second", "third"),
                                     (("second", "third"), ("first", "third"), ("first", "second"))):
            self.assertIn(f"{own} game", part)
            self.assertFalse(any(f"{other} game" in part for other in others))
            self.assertNotIn(ticket, part)
        self.assertEqual(log_sharing.game_log(f"{ticket}-3", log), "")


class FetchToolTest(unittest.TestCase):
    def test_a_bad_upload_is_skipped_and_the_rest_are_still_fetched(self):
        import gzip
        import importlib.util
        import tempfile
        spec = importlib.util.spec_from_file_location("fetch_shared_logs",
                                                      Path(__file__).parent.parent.joinpath("tools/fetch_shared_logs.py"))
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        client = "12345678-1234-1234-1234-123456789abc"
        uploads = {1: ("..", gzip.compress(b"climbs out of its folder")),
                   2: ("bomb.log", gzip.compress(b"x" * 5000)),
                   3: ("Player.log", gzip.compress(b"a real log")),
                   4: ("broken.log", b"not gzip at all")}
        rows = [{"id": i, "kind": "bundle", "client_id": client, "ref": "b-1", "name": name, "part": 0, "parts": 1}
                for i, (name, _) in uploads.items()]

        def fake_get(url, params=None, **kwargs):
            response = mock.Mock()
            if params is not None:
                response.json.return_value = rows if params["after"] == 0 else []
            else:
                response.content = uploads[int(url.rsplit("/", 1)[1])][1]
            return response
        out = Path(tempfile.mkdtemp()).joinpath("logs")
        with mock.patch.object(tool.requests, "get", fake_get), mock.patch.object(tool, "MAX_UNPACKED", 1000), \
                mock.patch.dict("os.environ", {"SBBTRACKER_LOGS_TOKEN": "t"}), \
                mock.patch.object(tool.sys, "argv", ["fetch", str(out)]), mock.patch("builtins.print"):
            tool.main()
        written = sorted(f.relative_to(out).as_posix() for f in out.rglob("*") if f.is_file())
        self.assertEqual(written, [".last-id", f"bundle/{client}/b-1/Player.log"])
        self.assertEqual(out.joinpath(".last-id").read_text(), "4")  # the next run starts after these


def show_practice(test):
    """List practice games in Match History for the rest of `test`."""
    before = settings.get(settings.track_practice)
    test.addCleanup(settings.set_, settings.track_practice, before)
    settings.set_(settings.track_practice, True)


def threading_event():
    import threading
    return threading.Event()


if __name__ == "__main__":
    unittest.main()
