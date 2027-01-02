"""The two overlay windows show one shared state: every update reaches each window once, they agree on the order of
the portraits, a new game clears both, and a window made later draws what is already there."""
import tests  # noqa: F401  (isolates APPDATA first)

import inspect
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import overlays  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402


class OverlayStateTestCase(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        for setting in (settings.enable_hero_stats, settings.enable_comps, settings.enable_sim,
                        settings.enable_adv_sim_stats):
            settings.set_(setting, True)
        settings.set_(settings.streaming_mode, False)
        patcher = mock.patch.object(overlays, "get_sbb_rect", return_value=(0, 0, 0, 0, 0))  # (no game window)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = OverlayState()
        self.game = self.window(overlays.OverlayWindow)
        self.stream = self.window(overlays.StreamerOverlayWindow)

    def window(self, cls):
        window = cls(QWidget(), self.state)
        self.addCleanup(window.close)
        return window

    def windows(self):
        return (self.game, self.stream)

    def players(self, place=1):
        for index in range(8):
            self.state.update_player(index, 40 - index, f"3.{index}", 4, place, gold=index, hero=f"SBB_HERO_{index}")


class EachUpdateReachesEachWindowOnceTest(OverlayStateTestCase):
    def test_a_board(self):
        board = [object()]
        for window in self.windows():
            window.comp_widget.update_comp = mock.Mock()
        self.state.update_comp(2, board, 5)
        for window in self.windows():
            window.comp_widget.update_comp.assert_called_once_with(2, board, 5)

    def test_a_player(self):
        for window in self.windows():
            window.comp_widget.get_comp = mock.Mock(wraps=window.comp_widget.get_comp)
        self.state.update_player(3, 30, "4.2", 6, 2, gold=10, hero="SBB_HERO_GWEN")
        for window in self.windows():
            window.comp_widget.get_comp.assert_called_once_with(3)
            comp = window.comp_widget.comps[3]
            self.assertEqual((comp.xps, comp.healths, comp.current_round), (["4.2"], [30], 6))

    def test_the_round(self):
        for window in self.windows():
            window.turn_display.update_label = mock.Mock()
        self.state.set_round(7)
        for window in self.windows():
            window.turn_display.update_label.assert_called_once()
            self.assertIn("Turn 7", window.turn_display.update_label.call_args.args[0])

    def test_hover(self):
        self.state.new_game(False)
        self.players()
        for window in self.windows():
            window.comp_widget.change_widget = mock.Mock()
        self.state.set_hover(1, True)
        for window in self.windows():
            window.comp_widget.change_widget.assert_called_once_with(self.state.places[1])

    def test_hero_rates(self):
        for window in self.windows():
            window.hero_rates[1].update_info = mock.Mock()
        self.state.update_hero_rates(1, 3.5, 20)
        for window in self.windows():
            window.hero_rates[1].update_info.assert_called_once_with(3.5, 20)
            self.assertTrue(window.hero_rates[1].isVisibleTo(window))
        self.state.hide_hero_rates()
        for window in self.windows():
            self.assertFalse(window.hero_rates[1].isVisibleTo(window))

    def test_hero_rates_stay_off_when_the_setting_is_off(self):
        settings.set_(settings.enable_hero_stats, False)
        for window in self.windows():
            window.hero_rates[0].update_info = mock.Mock()
        self.state.update_hero_rates(0, 3.5, 20)
        for window in self.windows():
            window.hero_rates[0].update_info.assert_not_called()

    def test_the_odds(self):
        for window in self.windows():
            window.simulation_stats.update_chances = mock.Mock()
            window.adv_simulation_stats.update_chances = mock.Mock()
            window.simulation_stats.show_error = mock.Mock()
        self.state.update_chances(60.0, 10.0, 30.0, 5.0, 7.0, 4, {"a": "b"})
        self.state.show_sim_error("boom", 4)
        for window in self.windows():
            window.simulation_stats.update_chances.assert_called_once_with(60.0, 10.0, 30.0, 5.0, 7.0, 4, {"a": "b"})
            window.adv_simulation_stats.update_chances.assert_called_once_with(60.0, 10.0, 30.0, 5.0, 7.0, 4,
                                                                               {"a": "b"})
            window.simulation_stats.show_error.assert_called_once_with("boom", 4)

    def test_the_streamer_window_is_not_a_forwarding_copy_of_the_game_window(self):
        self.assertNotIn("self.stream_overlay", inspect.getsource(overlays))
        self.assertFalse(hasattr(self.game, "stream_overlay"))


class SharedPlacesTest(OverlayStateTestCase):
    def test_both_windows_show_the_order_the_game_window_read(self):
        self.state.new_game(False)
        self.players(place=1)  # all tied: the log can't settle the order
        self.game.portrait_order_read.emit(self.state.portrait_generation, [3, 1, 2, 0])  # as a read finishes
        self.assertEqual(self.state.places[:4], [3, 1, 2, 0])
        for window in self.windows():
            self.state.set_hover(0, True)
            self.assertIs(window.comp_widget.visible_comp, window.comp_widget.comps[3])
            self.state.set_hover(0, False)

    def test_a_read_while_hovering_changes_the_board_in_both(self):
        self.state.new_game(False)
        self.players(place=1)
        for window in self.windows():
            window.show()  # (the popup is refreshed only while it is on screen)
        self.state.set_hover(0, True)
        first = self.state.places[0]  # (more gold first among the tied)
        for window in self.windows():
            self.assertIs(window.comp_widget.visible_comp, window.comp_widget.comps[first])
        self.game.portrait_order_read.emit(self.state.portrait_generation, [5, 1, 2, 3, 4, 0, 6, 7])
        for window in self.windows():
            self.assertIs(window.comp_widget.visible_comp, window.comp_widget.comps[5])

    def test_the_stream_window_does_not_read_the_portraits(self):
        self.state.new_game(False)
        self.players()
        reader = mock.Mock()
        overlays.get_sbb_rect.return_value = (0, 0, 100, 100, 0)  # a game window to read
        self.game.portrait_reader = reader
        self.stream.portrait_reader = mock.Mock()
        self.state.set_hover(0, True)
        reader.request.assert_called_once()
        self.stream.portrait_reader.request.assert_not_called()


class OddsDuringCombatTest(OverlayStateTestCase):
    ODDS = (60.0, 10.0, 30.0, 5.0, 7.0, 4, {"Avg": "1.5"})

    def shown(self):
        return [(window.simulation_stats.win_label.text(), window.adv_simulation_stats.widgets[0][2].text())
                for window in self.windows()]

    def fight_starts(self, during_combat):
        before = settings.get(settings.odds_during_combat)
        self.addCleanup(settings.set_, settings.odds_during_combat, before)
        settings.set_(settings.odds_during_combat, during_combat)
        self.state.reset_chances()
        self.state.update_chances(*self.ODDS)

    def test_they_wait_for_the_end_of_the_fight(self):
        self.fight_starts(during_combat=False)
        self.assertEqual(self.shown(), [("-", "-")] * 2)
        self.state.show_chances()
        self.assertEqual(self.shown(), [("60%", "1.5")] * 2)

    def test_with_the_setting_they_show_at_once_and_stay(self):
        self.fight_starts(during_combat=True)
        self.assertEqual(self.shown(), [("60%", "1.5")] * 2)
        self.state.show_chances()
        self.assertEqual(self.shown(), [("60%", "1.5")] * 2)
        self.state.reset_chances()  # the next fight's board
        self.assertEqual(self.shown(), [("-", "-")] * 2)


class NewGameTest(OverlayStateTestCase):
    def test_it_clears_both_windows(self):
        self.state.new_game(True)
        self.players(place=3)
        self.state.set_round(5)
        self.state.update_comp(1, ["board"], 5)
        self.state.update_hero_rates(0, 3.0, 10)
        self.state.update_chances(60.0, 10.0, 30.0, 5.0, 7.0, 5, {"a": "b"})
        self.state.show_chances()
        self.state.new_game(False)
        self.assertEqual(self.state.places, list(range(8)))
        self.assertEqual((self.state.player_places, self.state.player_gold, self.state.player_heroes), ({}, {}, {}))
        for window in self.windows():
            comp = window.comp_widget.comps[1]
            self.assertIsNone(comp.composition)
            self.assertEqual((comp.xps, comp.healths), ([], []))
            self.assertFalse(window.hero_rates[0].isVisibleTo(window))
            self.assertEqual(window.simulation_stats.win_label.text(), "-")
            self.assertFalse(window.turn_display.isVisibleTo(window))
            self.assertTrue(window.in_brawl)

    def test_the_end_of_a_game_ends_the_hovers_in_both(self):
        self.state.new_game(True)
        for window in self.windows():
            self.assertTrue(window.turn_display.isVisibleTo(window))
        self.state.end_game()
        for window in self.windows():
            self.assertFalse(window.in_brawl)
            self.assertFalse(window.turn_display.isVisibleTo(window))


class WindowMadeLaterTest(OverlayStateTestCase):
    def test_it_draws_the_current_state(self):
        self.state.new_game(True)
        self.players(place=2)
        self.state.set_round(6)
        self.state.update_comp(4, ["board"], 6)
        self.state.update_hero_rates(2, 4.25, 31)
        self.state.update_chances(60.0, 10.0, 30.0, 5.0, 7.0, 6, {"Avg": "1.5"})
        self.state.show_chances()
        self.state.add_adv_lines({"Extra": "yes"})
        later = self.window(overlays.StreamerOverlayWindow)
        for window in (self.game, later):
            self.assertEqual(window.comp_widget.comps[4].composition, ["board"])
            self.assertEqual(window.comp_widget.comps[4].last_seen, 6)
            self.assertEqual(window.comp_widget.comps[3].xps, ["3.3"])
            self.assertEqual(window.comp_widget.comps[3].healths, [37])
            self.assertIn("Turn 6", window.turn_display.label.text())
            self.assertTrue(window.turn_display.isVisibleTo(window))
            self.assertIn("4.25", window.hero_rates[2].placement_label.text())
            self.assertTrue(window.hero_rates[2].isVisibleTo(window))
            self.assertFalse(window.hero_rates[0].isVisibleTo(window))
            self.assertEqual(window.simulation_stats.win_label.text(), overlays.percent_text(60.0))
            self.assertIn("Extra", window.adv_simulation_stats.adv_stats)
            self.assertTrue(window.in_brawl)
        # and it follows from here on
        self.state.set_round(7)
        self.assertIn("Turn 7", later.turn_display.label.text())

    def test_turning_streaming_on_mid_game_shows_the_game_as_it_is(self):
        # (the window exists all along, hidden, and hears everything: it is shown with what it has been given)
        self.state.new_game(False)
        self.players()
        self.state.update_comp(0, ["board"], 4)
        settings.set_(settings.streaming_mode, True)
        self.stream.show()
        self.addCleanup(self.stream.hide)
        self.assertEqual(self.stream.comp_widget.comps[0].composition, ["board"])
        self.assertEqual(self.stream.comp_widget.comps[7].xps, ["3.7"])

    def test_it_follows_the_standings_it_missed(self):
        self.state.new_game(False)
        self.players(place=1)
        self.state.set_place(7, 1, gold=100)  # more gold: first among the tied
        later = self.window(overlays.StreamerOverlayWindow)
        self.state.set_hover(0, True)
        self.assertIs(later.comp_widget.visible_comp, later.comp_widget.comps[7])


class StreamWindowRectTest(OverlayStateTestCase):
    def test_it_follows_the_game_only_while_streaming(self):
        settings.set_(settings.streamer_overlay_size, (1, 1))
        self.stream.set_rect(0, 0, 800, 600, 96)
        self.assertEqual(settings.get(settings.streamer_overlay_size), (1, 1))
        settings.set_(settings.streaming_mode, True)
        self.stream.set_rect(0, 0, 800, 600, 96)
        self.assertEqual(tuple(settings.get(settings.streamer_overlay_size)), (800, 600))


if __name__ == "__main__":
    unittest.main()
