"""The luck meter on screen (offscreen): the Luck tab (empty state, cards, tables, filters), the overlay line after a
fight in both overlay windows, and the main window ranking a fight whichever of its result and odds arrives first."""
import tests  # noqa: F401  (isolates APPDATA first)

import functools
import gc
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import game, luck, settings, stats  # noqa: E402
from sbbtracker.history_index import HistoryIndex  # noqa: E402
from sbbtracker.windows import main_windows as mw, overlays  # noqa: E402
from sbbtracker.windows.luck_tab import FightTable, LuckTab, extremes, odds_text  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402
from sbbtracker.windows.unit_stats_tab import StatsFilters  # noqa: E402
from tests import luck_history  # noqa: E402

DATES = ["All Matches", "This session", "Today"]
MODES = ["Ranked + SBB99", "Ranked", "SBB99", "Practice", "Group"]


def date_range(label):
    return {"This session": (stats.THIS_SESSION, "2999-01-01")}.get(label, ("1970-01-01", "2999-01-01"))


def live_fight(hp):
    return luck.FightLuck(0.5, "margin", None, hp, 10.0, 4.0, "win", 0.5, 0.5)


class Window:
    def __init__(self):
        self.changed = []

    def stats_filters_changed(self, source):
        self.changed.append(source)


class LuckTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gc.collect()  # (what earlier tests left is freed here, on the UI thread, not on a load's worker thread)
        cls.folder = Path(tempfile.mkdtemp(prefix="luck-tab-"))
        luck_history.write_history(cls.folder, games=60, seed=3, fights=8, bias=0.1, old_share=0.3,
                                   modes=("Ranked", "Ranked", "Ranked", "Practice"))
        cls.index = HistoryIndex(cls.folder / "history.db", cls.folder / "stats.csv", cls.folder / "matches")
        cls.index.rebuild()
        cls.empty_folder = Path(tempfile.mkdtemp(prefix="luck-tab-empty-"))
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
        settings.set_(settings.filter_, "All Matches")
        settings.set_(settings.mode_filter, "")

    def make(self, index=None, live=lambda: [], last="luck-00059"):
        index = index or self.index
        filters = StatsFilters(DATES, MODES, MODES[0], date_range, lambda: settings.get(settings.mode_filter) or None)
        tab = LuckTab(self.window, filters, lambda: {"luck-00054", "luck-00058", "luck-00059"}, lambda: last, live,
                      lambda: index)
        self.addCleanup(tab.wait_for_loads)  # (a QThread must not be deleted while it runs)
        tab.refresh()
        tab.wait_for_loads()
        return tab

    def test_it_builds_and_shows_an_empty_state(self):
        tab = self.make(self.empty, last=None)
        self.assertTrue(tab.scroll.isHidden())
        self.assertFalse(tab.message.isHidden())
        self.assertIn("4.21", tab.message.text())

    def test_the_cards_and_tables_fill_from_the_history(self):
        tab = self.make()
        self.assertTrue(tab.message.isHidden())
        self.assertFalse(tab.scroll.isHidden())
        lifetime = tab.loaded.lifetime
        self.assertGreater(len(lifetime), 100)
        total, games = sum(row["hp_luck"] for row in lifetime), len({row["session_id"] for row in lifetime})
        self.assertEqual(tab.lifetime_card.fights.text(), f"{len(lifetime)} fights - {luck.signed_hp(total)} HP in all")
        self.assertEqual(tab.lifetime_card.number.text(), f"{luck.signed_hp(total / games)} HP")  # (a game, on average)
        session_hp = sum(row["hp_luck"] for row in tab.loaded.session)
        self.assertEqual(tab.session_card.number.text(), f"{luck.signed_hp(session_hp)} HP")  # (in all)
        self.assertIn("of runs like this", tab.lifetime_card.percentile.text())
        wins = sum(row["result"] == "win" for row in lifetime)
        self.assertIn(f"Won {wins}, expected ", tab.lifetime_card.wins.text())
        taken = sum(row["damage"] for row in lifetime if row["result"] == "loss")
        self.assertIn(f"Took {taken} damage, expected ", tab.lifetime_card.taken.text())
        self.assertTrue(-1 <= tab.lifetime_card.gauge.value <= 1)
        self.assertEqual(tab.session_card.fights.text(), f"{len(self.index.luck_fights(session_ids=['luck-00054', 'luck-00058', 'luck-00059']))} fights")
        self.assertEqual(tab.game_card.fights.text(), "8 fights")  # the newest game, whatever its mode
        self.assertIn("fights in", tab.header.text())
        self.assertIn("with averages only", tab.header.text())  # older games have no margins
        for table in (tab.best_table, tab.worst_table):
            self.assertEqual(table.rowCount(), 5)
        for table, result, chance in ((tab.best_table, "win", "win_pct"), (tab.worst_table, "loss", "loss_pct")):
            self.assertEqual([row[chance] for row in table.rows],
                             sorted(row[chance] for row in lifetime if row["result"] == result)[:5])
        self.assertIn(" vs ", tab.best_table.item(0, 2).text())

    def test_heroes_show_their_display_names(self):
        from sbbtracker.windows.luck_tab import hero_name, percentile_line
        self.assertEqual(hero_name("SBB_HERO_GEPETTO"), "Geppetto")  # an SBB_ id
        self.assertEqual(hero_name("Geppetto"), "Geppetto")  # an old log name or a display name
        self.assertEqual(hero_name("SBB_HERO_NOSUCHHERO"), "Nosuchhero")  # unknown: never the raw id
        tab = self.make()
        for table in (tab.best_table, tab.worst_table):
            for row in range(table.rowCount()):
                self.assertNotIn("SBB_", table.item(row, 2).text())
        tab.best_table.show_rows([dict(tab.best_table.rows[0], hero="SBB_HERO_GANDALF", opponent_hero="BigBadWolf")])
        self.assertEqual(tab.best_table.item(0, 2).text(), "Pup the Magic Dragon vs Big Bad Wolf")
        # the verdict reads "more than 99.9%", never 100%
        lucky = percentile_line(luck.aggregate([live_fight(9)] * 50))
        self.assertNotIn("100", lucky)
        self.assertIn("More than 99.9%", lucky)

    def test_the_tables_are_the_unlikeliest_wins_and_losses_not_the_most_hp(self):
        def fight(result, win, loss, hp):
            return {"result": result, "win_pct": win, "loss_pct": loss, "hp_luck": hp}
        early, late = fight("win", 5, 90, 3), fight("win", 30, 65, 14)  # (more HP at stake later in a game)
        bad_beat, coin_flip = fight("loss", 92, 6, -4), fight("loss", 48, 45, -15)
        rest = [fight("win", 80, 15, 2), fight("loss", 10, 85, -1), fight("draw", 1, 98, 20), fight("win", None, None, 9)]
        self.assertEqual(extremes([late, coin_flip, *rest, bad_beat, early]), ([early, late], [bad_beat, coin_flip]))
        bigger = fight("win", 5, 90, 8)
        self.assertEqual(extremes([early, bigger])[0], [bigger, early])  # (equal chances: the HP at stake)

    def test_a_small_chance_never_reads_as_0(self):
        cases = {0: "0", 0.3: "<1", 1.2: "1", 45.6: "46", 99.6: ">99", 100: "100", None: "-"}
        for percent, text in cases.items():
            self.assertEqual(odds_text(percent), text, percent)

    def test_the_graphs_use_a_layout_that_follows_the_size(self):
        tab = self.make()
        self.assertEqual(type(tab.hist_canvas.figure.get_layout_engine()).__name__, "ConstrainedLayoutEngine")

    def test_the_graphs_are_drawn(self):
        tab = self.make()
        self.assertIsNotNone(tab.bar_canvas)
        self.assertIsNotNone(tab.hist_canvas)
        self.assertEqual(len(tab.bar_ax.patches), len({row["session_id"] for row in tab.loaded.lifetime}))
        self.assertEqual(len(tab.hist_ax.patches), 11)  # ten slices and the exact-0 bar

    def test_fights_of_exactly_zero_luck_get_the_middle_bar(self):
        tab = self.make()
        rows = [{"luck": 0.0}] * 6 + [{"luck": 0.05}] * 3 + [{"luck": -0.05}, {"luck": 1.0}]
        tab._draw_histogram(rows)
        heights = {round(bar.get_x() + bar.get_width() / 2): bar.get_height() for bar in tab.hist_ax.patches}
        self.assertEqual(heights[5], 6)  # the 0.00 bar, in the middle
        self.assertEqual((heights[4], heights[6], heights[10]), (1, 3, 1))  # just below 0, just above, +1
        labels = [tick.get_text() for tick in tab.hist_ax.get_xticklabels()]
        self.assertEqual((labels[0], labels[5], labels[-1]), ("-1.00", "0.00", "1.00"))
        fair = tab.hist_ax.collections[0].get_segments()[0][0][1]
        self.assertEqual(fair, 0.5)  # the 5 other fights over 10 slices: the exact-0 ones aren't spread out

    def test_practice_games_are_left_out_of_the_default_mode(self):
        tab = self.make()
        modes = {row["session_id"] for row in self.index.luck_fights(mode="Practice")}
        self.assertTrue(modes)
        self.assertFalse(modes & {row["session_id"] for row in tab.loaded.lifetime})

    def test_the_game_in_progress_is_shown_live(self):
        live = [live_fight(4), live_fight(2.5)]
        tab = self.make(live=lambda: live)
        self.assertEqual(tab.game_card.fights.text(), "2 fights")
        self.assertIn("in progress", tab.game_card.title.text())
        self.assertEqual(tab.game_card.number.text(), "+6.5 HP")
        self.assertEqual(tab.game_card.taken.text(), "Took 14 damage, expected 20.0")
        live.append(live_fight(-1))
        tab.live_updated()
        self.assertEqual(tab.game_card.fights.text(), "3 fights")

    def test_a_live_game_alone_is_enough_to_show_the_tab(self):
        tab = self.make(self.empty, live=lambda: [live_fight(1)], last=None)
        self.assertFalse(tab.scroll.isHidden())

    def test_the_session_filter_restricts_the_lifetime_card(self):
        tab = self.make()
        tab.date_combo.setCurrentIndex(DATES.index("This session"))
        tab.refresh()
        tab.wait_for_loads()
        self.assertEqual({row["session_id"] for row in tab.loaded.lifetime} - {"luck-00054", "luck-00058", "luck-00059"},
                         set())

    def test_a_change_of_the_filters_is_saved_and_told_to_the_window(self):
        tab = self.make()
        tab.date_combo.setCurrentIndex(DATES.index("Today"))
        tab.mode_combo.setCurrentIndex(MODES.index("Practice"))
        tab._date_or_mode_chosen()
        tab.wait_for_loads()
        self.assertEqual(settings.get(settings.filter_), "Today")
        self.assertEqual(settings.get(settings.mode_filter), "Practice")
        self.assertEqual(self.window.changed, [tab])

    def kept(self, tab, session_ids):
        """Make the tab's tables see only these games' logs as kept."""
        for table in (tab.best_table, tab.worst_table):
            table.replayable = lambda session_id: session_id in session_ids
            table.show_rows(table.rows)

    def test_double_clicking_a_fight_opens_it(self):
        tab = self.make()
        self.kept(tab, {row["session_id"] for row in tab.best_table.rows})
        opened = []
        tab.fight_activated.connect(lambda session_id, fight_no: opened.append((session_id, fight_no)))
        tab.best_table.cellDoubleClicked.emit(1, 0)
        row = tab.best_table.rows[1]
        self.assertEqual(opened, [(row["session_id"], row["fight_no"])])

    def test_each_fight_has_a_replay_button_when_its_game_log_was_kept(self):
        tab = self.make()
        worst = tab.worst_table.rows
        kept = worst[0]["session_id"]
        self.kept(tab, {kept})
        opened = []
        tab.fight_activated.connect(lambda session_id, fight_no: opened.append((session_id, fight_no)))
        button = tab.worst_table.cellWidget(0, FightTable.REPLAY)
        self.assertGreaterEqual(tab.worst_table.columnWidth(FightTable.REPLAY), button.sizeHint().width())  # not cut off
        button.click()
        self.assertEqual(opened, [(kept, worst[0]["fight_no"])])
        lost = [number for number, row in enumerate(worst) if row["session_id"] != kept]
        self.assertTrue(lost)
        button = tab.worst_table.cellWidget(lost[0], FightTable.REPLAY)
        self.assertFalse(button.isEnabled())  # (a game from before logs were kept: nothing to replay)
        self.assertIn("wasn't kept", button.toolTip())
        tab.worst_table.cellDoubleClicked.emit(lost[0], 0)
        self.assertEqual(len(opened), 1)

    def test_a_failed_load_is_shown_not_raised(self):
        def broken():
            raise RuntimeError("no index")
        filters = StatsFilters(DATES, MODES, MODES[0], date_range, lambda: None)
        tab = LuckTab(self.window, filters, lambda: (), lambda: None, lambda: [], broken)
        self.addCleanup(tab.wait_for_loads)
        tab.refresh()
        tab.wait_for_loads()
        self.assertIn("no index", tab.message.text())


class OverlayLuckTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.luck_meter, True)
        settings.set_(settings.streaming_mode, False)
        patcher = mock.patch.object(overlays, "get_sbb_rect", return_value=(0, 0, 0, 0, 0))  # (no game window)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = OverlayState()
        self.windows = []
        for cls in (overlays.OverlayWindow, overlays.StreamerOverlayWindow):
            window = cls(QWidget(), self.state)
            self.addCleanup(window.close)
            window.show()
            self.windows.append(window)

    def shown(self, window):
        return window.luck_line.isVisibleTo(window.centralWidget())

    def test_the_line_appears_after_a_fight_under_the_odds_in_both_windows(self):
        for window in self.windows:
            self.assertFalse(self.shown(window))
        self.state.show_luck(6.2, -12.4)
        for window in self.windows:
            self.assertTrue(self.shown(window))
            text = window.luck_line.text()
            self.assertIn("+6.2&nbsp;HP", text)
            self.assertIn("−12&nbsp;HP", text)
            self.assertIn(luck.color_for(0.62), text)  # (full green at 10 HP for a fight, full red at 20 for a game)
            self.assertIn(luck.color_for(-0.62), text)
            odds = window.simulation_stats
            self.assertEqual(window.luck_line.x(), odds.x())
            self.assertGreaterEqual(window.luck_line.y(), min(odds.y() + odds.height(), odds.y()))

    def test_the_next_board_clears_it(self):
        self.state.show_luck(-4, -1)
        self.assertIn("−4.0", self.windows[0].luck_line.text())
        self.state.reset_chances()  # the main window does this with every board
        self.assertIsNone(self.state.luck)
        for window in self.windows:
            self.assertFalse(self.shown(window))

    def test_it_stays_through_the_shop_phase(self):
        self.state.show_luck(0.3, 0.3)
        self.state.set_round(5)  # (the round starts, the shop opens: no new board yet)
        self.state.show_chances()
        for window in self.windows:
            self.assertTrue(self.shown(window))

    def test_a_window_made_later_draws_it(self):
        self.state.show_luck(9, 2)
        late = overlays.OverlayWindow(QWidget(), self.state)
        self.addCleanup(late.close)
        late.show()
        self.assertTrue(self.shown(late))
        self.assertIn("+9.0", late.luck_line.text())

    def test_the_line_follows_the_odds_when_they_move(self):
        window = self.windows[0]
        window.centralWidget().resize(1200, 900)  # (room below the odds)
        self.state.show_luck(0.5, 0.5)
        window.simulation_stats.move(30, 40)
        app.processEvents()
        self.assertEqual((window.luck_line.x(), window.luck_line.y()),
                         (30, 40 + window.simulation_stats.height()))

    def test_the_line_is_as_wide_as_the_odds_in_either_layout(self):
        # (a user's line stayed as wide as the row of odds after switching to the stacked column, its text off to
        # the side: the label's size hint had followed its own fixed width)
        before = settings.get(settings.simulator_layout)
        self.addCleanup(lambda: settings.set_(settings.simulator_layout, before))
        self.state.show_luck(-0.62, 0.0)
        for layout in ("row", "stacked", "row", "stacked"):
            settings.set_(settings.simulator_layout, layout)
            for window in self.windows:
                window.set_transparency()  # (what applying the settings does)
                odds = window.simulation_stats
                self.assertEqual((window.luck_line.x(), window.luck_line.width()), (odds.x(), odds.width()), layout)

    def test_text_too_long_for_the_odds_wraps_at_the_dot_instead_of_spilling_out(self):
        line = self.windows[0].luck_line
        self.state.show_luck(-0.62, 0.0)
        self.assertNotIn("Luck <b>", line.text())  # (each half's space is non-breaking: it can only wrap at the dot)
        line.fit_width(600)
        one_line = line.height()
        line.fit_width(40)
        self.assertEqual(line.width(), 40)
        self.assertGreater(line.height(), one_line)

    def test_nothing_shows_with_the_setting_off(self):
        settings.set_(settings.luck_meter, False)
        self.state.show_luck(0.62, 0.18)
        self.assertIsNone(self.state.luck)
        for window in self.windows:
            self.assertFalse(self.shown(window))

    def test_switching_it_off_takes_the_line_away(self):
        self.state.show_luck(0.62, 0.18)
        settings.set_(settings.luck_meter, False)
        fake = SimpleNamespace(overlay_state=self.state, main_tabs=mock.Mock(), luck_tab_index=5,
                               match_history=mock.Mock())
        mw.SBBTracker.luck_meter_changed(fake)
        fake.main_tabs.setTabVisible.assert_called_with(5, False)
        fake.match_history.show_luck_column.assert_called_with(False)
        for window in self.windows:
            self.assertFalse(self.shown(window))

    def test_a_new_game_starts_without_it(self):
        self.state.show_luck(0.62, 0.18)
        self.state.new_game(True)
        self.assertIsNone(self.state.luck)


class LuckColumnTest(unittest.TestCase):
    def test_it_fills_in_once_the_index_is_built(self):
        """After an update the index is rebuilt in the background, while Match History is already showing: its Luck
        column stayed empty until something else redrew the table."""
        from tests.test_stats import make_stats, random_matches
        matches = random_matches(3)
        matches["Mode"] = "Ranked"
        index = mock.Mock(syncing=True)
        index.wait_until_current.return_value = False
        index.game_luck.return_value = {}
        with mock.patch.object(mw.history_index, "default_index", return_value=index):
            history = mw.MatchHistory(None, make_stats(matches))
            self.addCleanup(history.close)

            def shown():
                return [history.match_history_table.item(row, 5).text() for row in range(3)]
            history.check_index()
            self.assertEqual(shown(), ["", "", ""])
            self.assertTrue(history.index_timer.isActive())
            index.wait_until_current.return_value = True
            index.game_luck.return_value = {"s0": (5.0, 12)}
            history.check_index()
            self.assertEqual(shown(), ["", "", "+5.0"])  # (newest first)
            self.assertFalse(history.index_timer.isActive())


class MainWindowLuckTest(unittest.TestCase):
    """update_luck: the fight's result and the simulator's odds arrive in either order."""

    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        settings.set_(settings.luck_meter, True)
        self.state = OverlayState()
        self.shown = []
        self.state.luck_changed.connect(self.shown.append)
        self.window = SimpleNamespace(fight_results={}, sim_results={}, game_luck={}, overlay_state=self.state,
                                      luck_tab=mock.Mock(), last_fight_round=3, saved_match=None,
                                      player_stats=mock.Mock(), refresh_stats_views=mock.Mock())
        for name in ("update_luck", "end_hindsight", "save_hindsight"):
            setattr(self.window, name, functools.partial(getattr(mw.SBBTracker, name), self.window))
        self.window.end_simulation = lambda round_num, summary: mw.SBBTracker.end_simulation(self.window, round_num,
                                                                                           summary)
        self.window.fight_result_seen = lambda *args: mw.SBBTracker.fight_result_seen(self.window, *args)
        self.summary = {"win-percent": 50, "tie-percent": 0, "loss-percent": 50, "win-dmg": 6, "loss-dmg": 6,
                        "margins": {-6: 1, 6: 1}}

    def test_odds_then_result(self):
        self.window.end_simulation(3, self.summary)
        self.assertEqual(self.shown, [])
        self.window.fight_result_seen(3, "win", 6)
        self.assertEqual(self.shown, [(3, 3)])  # (half the runs took 6)
        self.window.luck_tab.live_updated.assert_called_once()

    def test_result_then_odds(self):
        self.window.fight_result_seen(3, "loss", 6)
        self.assertEqual(self.shown, [])
        self.window.end_simulation(3, self.summary)
        self.assertEqual(self.shown, [(-3, -3)])

    def test_the_game_total_follows_the_fights(self):
        for round_number, result in ((1, "win"), (2, "loss")):
            self.window.last_fight_round = round_number
            self.window.end_simulation(round_number, self.summary)
            self.window.fight_result_seen(round_number, result, 6)
        self.assertEqual(self.shown, [(3, 3), (-3, 0)])

    def test_a_fight_counts_once(self):
        self.window.end_simulation(3, self.summary)
        self.window.fight_result_seen(3, "win", 6)
        self.window.end_simulation(3, self.summary)  # (a repeat)
        self.assertEqual(len(self.shown), 1)

    # what the fight showed (a card from their hand, or none where one was assumed) made it 1 in 4 to win
    AFTER = {"win-percent": 25, "tie-percent": 0, "loss-percent": 75, "win-dmg": 6, "loss-dmg": 6,
             "margins": {-6: 3, 6: 1}}

    def test_odds_worked_out_again_after_the_fight_replace_its_luck(self):
        self.window.end_simulation(3, self.summary)
        self.window.fight_result_seen(3, "win", 6)
        self.window.end_hindsight(3, self.AFTER, {"hand": "Time Flies x1"})
        self.assertEqual(self.shown, [(3, 3), (4.5, 4.5)])
        self.assertEqual([fight.luck for fight in self.window.game_luck.values()], [0.75])  # (still one fight)
        self.window.player_stats.save_match_info.assert_not_called()  # (the game goes on)

    def test_a_fight_with_no_odds_until_it_was_over_gets_its_luck_then(self):
        self.window.sim_results[3] = {"error": "Captain Croc: contents unknown"}
        self.window.fight_result_seen(3, "win", 6)
        self.window.end_hindsight(3, self.AFTER, {"croc": "Cat x1"})
        self.assertEqual(self.shown, [(4.5, 4.5)])

    def test_odds_that_come_after_the_next_board_leave_the_overlay_line_alone(self):
        self.window.end_simulation(3, self.summary)
        self.window.fight_result_seen(3, "win", 6)
        self.state.clear_luck()
        self.window.last_fight_round = 4
        self.window.end_hindsight(3, self.AFTER, {"hand": "Time Flies x1"})
        self.assertIsNone(self.state.luck)
        self.assertEqual(self.window.game_luck[3].luck, 0.75)

    def test_a_game_already_saved_is_saved_again_with_its_last_fights_odds(self):
        match = {"combat-info": [{"round": 3}]}
        self.window.end_simulation(3, self.summary)
        self.window.fight_result_seen(3, "win", 6)
        self.window.saved_match = (match, "game1")
        self.window.end_hindsight(3, self.AFTER, {"hand": "Time Flies x1"})
        self.window.player_stats.save_match_info.assert_called_once_with(match, "game1")
        self.assertEqual(match["combat-info"][0]["sim-results"]["hindsight"]["margins"], self.AFTER["margins"])
        self.window.refresh_stats_views.assert_called_once()

    def test_a_failed_simulation_has_no_luck(self):
        self.window.sim_results[3] = {"error": "Simulation timed out!"}
        self.window.fight_result_seen(3, "win", 6)
        self.assertEqual((self.shown, self.window.game_luck), ([], {}))

    def test_nothing_with_the_setting_off(self):
        settings.set_(settings.luck_meter, False)
        self.window.end_simulation(3, self.summary)
        self.window.fight_result_seen(3, "win", 6)
        self.assertEqual((self.shown, self.window.game_luck), ([], {}))


class GameEmitsResultsTest(unittest.TestCase):
    def test_a_recorded_result_is_emitted_for_the_main_window(self):
        combats = [{"round": 4, "Me": {}, "Opp": {}}]
        action = SimpleNamespace(draw=False, won=True, lost=False, damage=7, winner="Me", loser="Opp")
        self.assertTrue(game.record_fight_result(combats, action, 4))
        self.assertFalse(game.record_fight_result(combats, action, 4))  # (already has one)
        self.assertFalse(game.record_fight_result([{"round": 3}], action, 4))  # (another round's fight)


if __name__ == "__main__":
    unittest.main()
