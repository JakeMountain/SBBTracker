"""Accounts: whose game each match was, limiting the stats to one account, and combining accounts."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import pandas as pd

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker import accounts, history_index, paths, record_import, settings, stats  # noqa: E402
from sbbtracker.windows import luck_tab, main_windows, unit_stats_tab  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402
from sbbtracker.windows.account_picker import COMBINE, AccountPicker, CombineDialog, OldAccountBar  # noqa: E402

OLD, MINE, THEIRS = "0123456789ABCDEF", "A" * 32, "B" * 32
LAUNCH = "0123456789abcdef" * 3


def row(session_id, account="", day="2026-12-01", hero="Merlin", place=1, mmr=10):
    return {"StartingHero": hero, "EndingHero": hero, "Placement": place, "Timestamp": day, "+/-MMR": mmr,
            "SessionId": session_id, "Mode": "Ranked", "AccountId": account}


def history(*rows):
    return pd.DataFrame(list(rows), columns=stats.stats_columns)


def record(session_id, account, name="Me", day="2026-12-01", hero="Merlin", place=1):
    return record_import.FoundGame("record_x.txt", datetime.fromisoformat(day + "T20:00"), session_id, session_id, hero,
                                   hero, place, account_id=account, name=name)


class AccountsTest(unittest.TestCase):
    def setUp(self):
        for setting in (settings.account_filter, settings.account_names, settings.account_groups,
                        settings.asked_old_account):
            settings.settings_dict.pop(setting.key, None)
            self.addCleanup(settings.settings_dict.pop, setting.key, None)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for target, name in ((stats, "statsfile"), (paths, "statsfile")):
            patch = mock.patch.object(target, name, self.folder.joinpath("stats.csv"))
            patch.start()
            self.addCleanup(patch.stop)
        # (before the stats file is put back, which gives the index another one: this one would stay open)
        self.addCleanup(lambda: history_index.default_index().close())

    def player_stats(self, *rows):
        player_stats = stats.PlayerStats()
        player_stats.df = history(*rows)
        return player_stats

    def two_accounts(self):
        accounts.remember(OLD, "Old Me", "2023-04-30")
        accounts.remember(MINE, "New Me", "2026-12-02")
        return self.player_stats(row("a", OLD, "2023-04-30", place=8), row("b", MINE), row("c", MINE, "2026-12-02"),
                                 row("d"))


class WorkOutTest(AccountsTest):
    def work_out(self, df, games, names=None):
        return accounts.work_out(df, games, lambda session_id: (names or {}).get(session_id, ""))

    def test_a_launch_is_one_account(self):
        df = history(row(LAUNCH), row(LAUNCH + "-1"), row(LAUNCH + "-12"), row(LAUNCH + "-2-record"), row("f" * 48))
        self.assertEqual(self.work_out(df, [record(LAUNCH, MINE)]), {0: MINE, 1: MINE, 2: MINE, 3: MINE})

    def test_an_old_game_id_with_dashes_is_not_cut(self):
        game_id = "dc1c3761-24e2-fcfe-9f26-123456789012"
        self.assertEqual(accounts.launch_of(game_id), game_id)
        self.assertEqual(self.work_out(history(row(game_id)), [record(game_id, OLD)]), {0: OLD})

    def test_a_known_match_tells_for_its_launch(self):
        self.assertEqual(self.work_out(history(row(LAUNCH, MINE), row(LAUNCH + "-1")), []), {1: MINE})

    def test_the_name_tells_only_when_one_account_had_it(self):
        df = history(row("x"), row("y"))
        games = [record("other", MINE, "Mine"), record("other2", MINE, "Shared"), record("other3", THEIRS, "Shared")]
        self.assertEqual(self.work_out(df, games, {"x": "Mine", "y": "Shared"}), {0: MINE})

    def test_a_row_without_a_game_id_is_told_by_its_result(self):
        df = history(row(" "), row(" ", hero="Mask"))
        self.assertEqual(self.work_out(df, [record("g", MINE)]), {0: MINE})
        self.assertEqual(self.work_out(df, [record("g", MINE), record("h", THEIRS)]), {})

    def test_the_name_is_read_from_the_saved_match(self):
        with mock.patch.object(paths, "matches_dir", self.folder):
            self.folder.joinpath("g.json").write_text(json.dumps({"tracker-id": "1", "display-name": 'Zo\u00eb "Z"'}))
            self.assertEqual(accounts.saved_display_name("g"), 'Zo\u00eb "Z"')
            self.assertEqual(accounts.saved_display_name("missing"), "")

    def test_filling_in_is_saved_and_never_changes_a_known_account(self):
        player_stats = self.player_stats(row(LAUNCH, THEIRS), row("g"))
        self.assertEqual(player_stats.fill_in_accounts([record(LAUNCH, MINE), record("g", MINE, "Mine")]), 1)
        self.assertEqual(list(stats.PlayerStats().df["AccountId"]), [THEIRS, MINE])
        self.assertEqual(accounts.name_of(MINE), "Mine")


class StatsFileTest(AccountsTest):
    def test_a_file_from_before_accounts_loads_with_every_match(self):
        self.folder.joinpath("stats.csv").write_text(
            "StartingHero,EndingHero,Placement,Timestamp,+/-MMR,SessionId,Mode\nMerlin,Merlin,2,2026-12-01,5,g,Ranked\n")
        df = stats.PlayerStats().df
        self.assertEqual((len(df), df["AccountId"][0]), (1, ""))

    def test_ids_that_look_like_numbers_survive_the_file(self):
        for account in ("0000000012345678", "12345678901E2345", "1" * 32):
            player_stats = self.player_stats()
            player_stats.update_stats("Merlin", "Merlin", "1", "0", "g", account_id=account)
            player_stats.update_stats("Merlin", "Merlin", "1", "0", "h")
            self.assertEqual(list(stats.PlayerStats().df["AccountId"]), [account, ""])

    def test_imported_games_have_their_account(self):
        options = {"track_sbb99": True, "track_practice": True, "matchmaking_only": False}
        merged, _, _ = record_import.merge(history(), [record("g", MINE)], options)
        self.assertEqual(list(merged["AccountId"]), [MINE])


class ChoosingTest(AccountsTest):
    def test_every_view_follows_the_chosen_account(self):
        player_stats = self.two_accounts()
        everything = ("1970-01-01", "2999-01-01")
        self.assertEqual((len(player_stats.history()), player_stats.account_games()), (4, None))
        accounts.choose(OLD)
        self.assertEqual(list(player_stats.history()["SessionId"]), ["a"])
        self.assertEqual(player_stats.account_games(), {"a"})
        self.assertEqual(player_stats.generate_stats(0, False)[0][0][1], "1")
        self.assertEqual(player_stats.get_stats_for_hero(*everything, "Merlin")[:2], (8, 1))
        self.assertEqual(player_stats.generate_around_the_world_stats()[0], [])
        accounts.choose(MINE)
        self.assertEqual(player_stats.get_stats_for_hero(*everything, "Merlin")[:2], (1, 2))
        self.assertEqual(player_stats.generate_around_the_world_stats()[0], [["Merlin", 2, 2, 1, 1]])

    def test_deleting_a_row_deletes_the_one_shown(self):
        player_stats = self.two_accounts()
        accounts.choose(OLD)
        player_stats.delete_entry(0, reverse=True)
        self.assertEqual(list(player_stats.df["SessionId"]), ["b", "c", "d"])
        self.assertEqual(len(player_stats.history()), 3)  # (nothing left of that account: all of them)

    def test_the_tabs_that_read_the_index_ask_for_the_accounts_games(self):
        filters = unit_stats_tab.StatsFilters(["All"], ["Any"], "Any", lambda _: ("1970-01-01", "2999-01-01"),
                                              lambda: None, lambda: {"b", "c"})
        units = unit_stats_tab.UnitStatsTab(None, filters)
        self.assertEqual(units.request().session_ids, ["b", "c"])
        luck = luck_tab.LuckTab(None, filters, lambda: {"a", "b"})
        self.assertEqual((luck.request().games, luck.request().session_ids), (["b", "c"], ["b"]))
        filters.date_range = lambda _: (stats.THIS_SESSION, "2999-01-01")
        units.session_ids = lambda: {"a", "b"}
        self.assertEqual(units.request().session_ids, ["b"])

    def test_heroes_on_offer_follow_a_switch_but_the_overlay_only_while_picking(self):
        player_stats, overlay = self.two_accounts(), OverlayState()
        heroes = main_windows.HeroSelection(None)
        heroes.show_account(player_stats, overlay)  # (nothing offered yet)
        heroes.update_heroes(["Merlin"], player_stats, overlay)
        accounts.choose(OLD)
        heroes.show_account(player_stats, overlay)
        self.assertEqual(overlay.hero_rates, {0: (8, 1)})
        self.assertTrue(heroes.heroes[0].num_matches.text().endswith(": 1"))
        overlay.hide_hero_rates()
        accounts.choose(MINE)
        heroes.show_account(player_stats, overlay)
        self.assertEqual(overlay.hero_rates, {})
        self.assertTrue(heroes.heroes[0].num_matches.text().endswith(": 2"))


class CombiningTest(AccountsTest):
    def test_combined_accounts_count_as_one_and_separate_again(self):
        player_stats = self.two_accounts()
        accounts.choose(OLD)
        accounts.combine([OLD, MINE])
        (group,) = accounts.groups(player_stats.df)
        self.assertEqual((group.ids, group.games, group.name), ((MINE, OLD), 3, "New Me + Old Me"))
        self.assertEqual(len(player_stats.history()), 3)
        self.assertEqual(list(player_stats.df["AccountId"]), [OLD, MINE, MINE, ""])  # the matches aren't touched
        accounts.separate(group.ids)
        self.assertEqual(len(accounts.groups(player_stats.df)), 2)
        self.assertEqual(len(player_stats.history()), 1)

    def test_combining_with_a_combined_account_joins_them_all(self):
        accounts.combine([OLD, MINE])
        accounts.combine([MINE, THEIRS])
        self.assertEqual(settings.get(settings.account_groups), [sorted([OLD, MINE, THEIRS])])

    def test_the_latest_name_is_shown_and_a_shared_one_told_apart(self):
        accounts.remember(MINE, "Later", "2026-12-02")
        accounts.remember(MINE, "Earlier", "2026-12-01")
        self.assertEqual(accounts.name_of(MINE), "Later")
        accounts.remember(THEIRS, "Later", "2026-12-01")
        self.assertEqual(accounts.name_of(THEIRS), "Later (BBBB)")
        accounts.remember("bot-1", "Bot", "2026-12-01")
        self.assertNotIn("bot-1", settings.get(settings.account_names))


class QuestionTest(AccountsTest):
    def test_it_is_asked_once(self):
        df = self.two_accounts().df
        old, new = accounts.old_account_question(df)
        self.assertEqual((old.key, new.key), (OLD, MINE))
        accounts.answer_old_account(df, False)
        self.assertIsNone(accounts.old_account_question(df))
        self.assertEqual(len(accounts.groups(df)), 2)

    def test_yes_combines_them(self):
        df = self.two_accounts().df
        accounts.answer_old_account(df, True)
        self.assertEqual(len(accounts.groups(df)), 1)

    def test_it_is_only_asked_for_one_old_and_one_current_account(self):
        self.assertIsNone(accounts.old_account_question(history(row("a", MINE), row("b", THEIRS))))
        self.assertIsNone(accounts.old_account_question(history(row("a", OLD), row("b", MINE), row("c", THEIRS))))
        self.assertIsNone(accounts.old_account_question(history(row("a", MINE), row("b"))))


class WidgetsTest(AccountsTest):
    def test_the_selector_is_only_there_for_two_accounts(self):
        picker = AccountPicker()
        self.assertFalse(picker.reload(history(row("a", MINE), row("b"))))
        self.assertFalse(picker.reload(history()))
        self.assertTrue(picker.reload(self.two_accounts().df))
        self.assertIn("1 older game", picker.toolTip())
        accounts.combine([OLD, MINE])
        self.assertTrue(picker.reload(self.two_accounts().df))  # (to separate them again)

    def test_picking_an_account_and_combine(self):
        picker = AccountPicker()
        df = self.two_accounts().df
        picker.reload(df)
        chosen, asked = mock.Mock(), mock.Mock()
        picker.chosen.connect(chosen)
        picker.combine_asked.connect(asked)
        picker.setCurrentIndex(picker.findText("Old Me"))
        picker.activated.emit(picker.currentIndex())
        self.assertEqual(settings.get(settings.account_filter), OLD)
        picker.setCurrentIndex(picker.findData(COMBINE))
        picker.activated.emit(picker.currentIndex())
        self.assertEqual((chosen.call_count, asked.call_count, picker.currentText()), (1, 1, "Old Me"))
        picker.reload(df)
        self.assertEqual(picker.currentText(), "Old Me")

    def test_the_combine_window(self):
        dialog = CombineDialog(None, self.two_accounts())
        self.assertFalse(dialog.combine_button.isEnabled())
        for box, _ in dialog.boxes:
            box.setChecked(True)
        dialog.combine_button.click()
        self.assertEqual(len(dialog.boxes), 1)
        dialog.separate_buttons[0].click()
        self.assertEqual(len(dialog.boxes), 2)

    def test_the_bar(self):
        bar = OldAccountBar(None, "#000", "#fff")
        df = self.two_accounts().df
        bar.ask(df)
        self.assertEqual(bar.label.text(), "Is Old Me (1 game, Apr 2023) also you, New Me?")
        self.assertFalse(bar.isHidden())
        accounts.answer_old_account(df, True)
        bar.ask(df)
        self.assertTrue(bar.isHidden())


if __name__ == "__main__":
    unittest.main()
