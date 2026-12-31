"""The luck meter's numbers (docs/specs/luck.md): one fight, a run of fights, the margins the simulator summary saves,
and the luck the history index stores. No Qt."""
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from sbbtracker import luck, settings
from sbbtracker.history_index import HistoryIndex
from sbbtracker.utils.sim_summary import summarize_simulation
from tests import luck_history


def sim(margins=None, win=None, tie=None, loss=None, win_dmg=0, loss_dmg=0):
    summary = {"win-percent": win, "tie-percent": tie, "loss-percent": loss, "win-dmg": win_dmg, "loss-dmg": loss_dmg}
    if margins is not None:
        summary["margins"] = margins
    return summary


# a fight that went -6 or -2 (a quarter each), 0 (a quarter) or +4 (a quarter)
MARGINS = {-6: 25, -2: 25, 0: 25, 4: 25}


class FightLuckTest(unittest.TestCase):
    def test_the_median_is_zero_the_best_plus_one_the_worst_minus_one(self):
        margins = {-6: 1, -2: 1, 2: 1, 6: 1}
        self.assertEqual(luck.fight_luck(sim(margins), "draw", 0).luck, 0)  # between the middle two
        self.assertEqual(luck.fight_luck(sim(margins), "win", 4).luck, 0.5)  # three below it, one above
        self.assertEqual(luck.fight_luck(sim(margins), "win", 7).luck, 1)  # better than every run
        self.assertEqual(luck.fight_luck(sim(margins), "loss", 7).luck, -1)  # worse than every run
        self.assertEqual(luck.fight_luck(sim(margins), "win", 4).basis, "margin")

    def test_a_tie_splits_evenly(self):
        self.assertAlmostEqual(luck.fight_luck(sim(MARGINS), "draw", 0).luck, 0.25)  # two below it, one above
        self.assertAlmostEqual(luck.fight_luck(sim({0: 4}), "draw", 0).luck, 0)  # every run ties it
        self.assertAlmostEqual(luck.fight_luck(sim({3: 1, 5: 2, 8: 1}), "win", 5).luck, 0)  # two runs equal it
        self.assertAlmostEqual(luck.fight_luck(sim({3: 1, 5: 2, 8: 1}), "win", 3).luck, -0.75)

    def test_the_margin_keys_may_be_text_as_read_from_json(self):
        self.assertEqual(luck.fight_luck(json.loads(json.dumps(sim({-3: 2, 3: 2}))), "win", 1).luck, 0)

    def test_health_luck_is_the_real_margin_minus_the_average(self):
        result = luck.fight_luck(sim({-4: 1, 4: 1, 10: 2}), "win", 10)  # average 5
        self.assertAlmostEqual(result.health_luck, 5)
        self.assertAlmostEqual(luck.fight_luck(sim({-4: 1, 4: 1, 10: 2}), "loss", 4).health_luck, -9)

    def test_the_outcome_basis_matches_the_formulas(self):
        odds = sim(win=50, tie=10, loss=40, win_dmg=6, loss_dmg=4)
        win, draw, loss = (luck.fight_luck(odds, result, 5) for result in ("win", "draw", "loss"))
        self.assertAlmostEqual(win.luck, 0.4 + 0.1)  # loss% + tie%
        self.assertAlmostEqual(draw.luck, 0.4 - 0.5)  # loss% - win%
        self.assertAlmostEqual(loss.luck, -(0.5 + 0.1))  # -(win% + tie%)
        self.assertEqual({win.basis, draw.basis, loss.basis}, {"outcome"})
        # health luck from the average damage: 0.5 * 6 - 0.4 * 4 = 1.4 expected, 5 dealt
        self.assertAlmostEqual(win.health_luck, 5 - 1.4)

    def test_a_missing_or_empty_margin_map_falls_back_to_the_outcome_basis(self):
        for margins in (None, {}):
            result = luck.fight_luck(sim(margins, win=70, tie=0, loss=30), "win", 5)
            self.assertEqual((result.basis, round(result.luck, 2)), ("outcome", 0.3))

    def test_a_result_without_its_damage_ranks_by_outcome(self):
        result = luck.fight_luck(sim({-5: 1, 5: 3}), "win", None)
        self.assertEqual(result.basis, "outcome")
        self.assertAlmostEqual(result.luck, 0.25)
        self.assertIsNone(result.health_luck)

    def test_the_odds_worked_out_again_after_the_fight_count_when_there_are_some(self):
        after = sim({-6: 3, 6: 1})  # (what the fight showed made it much harder than the odds before it said)
        for before in (sim({-6: 1, 6: 3}), sim(win=75, tie=0, loss=25), {"error": "Captain Croc: contents unknown"}):
            with self.subTest(before=before):
                fight = luck.fight_luck({**before, "hindsight": after}, "win", 6)
                self.assertEqual(fight, luck.fight_luck(after, "win", 6))
                self.assertEqual(fight.luck, 0.75)
        for unusable in (None, {}, {"error": "x"}):
            fight = luck.fight_luck({**sim({-6: 1, 6: 3}), "hindsight": unusable}, "win", 6)
            self.assertEqual(fight.luck, 0.25)

    def test_what_cant_be_ranked_is_none(self):
        self.assertIsNone(luck.fight_luck({"error": "Simulation timed out!"}, "win", 3))
        self.assertIsNone(luck.fight_luck(None, "win", 3))
        self.assertIsNone(luck.fight_luck(sim(MARGINS), None, 3))
        self.assertIsNone(luck.fight_luck(sim(MARGINS), "unknown", 3))

    def test_a_loss_counts_its_damage_as_a_negative_margin_whatever_the_sign_saved(self):
        self.assertEqual(luck.real_margin("loss", 4), -4)
        self.assertEqual(luck.real_margin("loss", -4), -4)
        self.assertEqual(luck.real_margin("draw", None), 0)


class HpLuckTest(unittest.TestCase):
    """The luck shown: the damage the simulator expected you to take minus the damage you took."""

    def hp(self, margins, result, damage):
        return luck.fight_luck(sim(margins), result, damage).hp

    def test_damage_dealt_never_counts(self):
        sure = {3: 5, 8: 4, 27: 1}  # can't lose: only how hard you hit is open
        for damage in (3, 8, 27):
            self.assertEqual(self.hp(sure, "win", damage), 0)
        mixed = {-10: 1, 3: 1, 9: 1}
        self.assertEqual(self.hp(mixed, "win", 3), self.hp(mixed, "win", 9))
        self.assertGreater(luck.fight_luck(sim(sure), "win", 27).luck, 0.8)  # (raw luck does count it)

    def test_a_flipped_result_counts_as_much_as_it_was_unlikely(self):
        favorite, underdog = {-10: 1, 5: 9}, {-10: 9, 5: 1}
        self.assertAlmostEqual(self.hp(favorite, "win", 5), 1)
        self.assertAlmostEqual(self.hp(favorite, "loss", 10), -9)
        self.assertAlmostEqual(self.hp(underdog, "win", 5), 9)
        self.assertAlmostEqual(self.hp(underdog, "loss", 10), -1)

    def test_a_draw_takes_no_damage(self):
        self.assertAlmostEqual(self.hp({-10: 1, 0: 1}, "draw", 0), 5)

    def test_losing_by_less_than_usual_is_good_luck(self):
        sure_loss = {-4: 1, -12: 1}
        self.assertAlmostEqual(self.hp(sure_loss, "loss", 4), 4)
        self.assertAlmostEqual(self.hp(sure_loss, "loss", 12), -4)

    def test_it_averages_zero_when_the_simulator_is_right(self):
        margins = {-12: 3, -4: 2, 0: 1, 6: 4}
        results = {-12: ("loss", 12), -4: ("loss", 4), 0: ("draw", 0), 6: ("win", 6)}
        self.assertAlmostEqual(sum(self.hp(margins, *results[m]) * count for m, count in margins.items()), 0)

    def test_older_fights_use_the_average_loss(self):
        old = sim(win=60, tie=10, loss=30, win_dmg=8, loss_dmg=10)
        self.assertAlmostEqual(luck.fight_luck(old, "win", 8).hp, 3)
        self.assertAlmostEqual(luck.fight_luck(old, "loss", 12).hp, -9)

    def test_a_loss_without_its_damage_counts_as_an_average_one(self):
        self.assertAlmostEqual(self.hp({-10: 1, -6: 1, 5: 2}, "loss", None), 4 - 8)
        self.assertAlmostEqual(luck.fight_luck(sim(win=50, tie=0, loss=50, loss_dmg=8), "loss", None).hp, -4)

    def test_it_is_unknown_when_a_loss_nobody_foresaw_has_no_damage(self):
        fight = luck.fight_luck(sim({5: 10}), "loss", None)
        self.assertIsNone(fight.hp)
        self.assertEqual(fight.luck, -1)

    def test_the_odds_worked_out_again_after_the_fight_count(self):
        before = dict(sim({-10: 1, 5: 1}, win=50, tie=0, loss=50), hindsight=sim({-10: 9, 5: 1}, win=10, tie=0, loss=90))
        self.assertAlmostEqual(luck.fight_luck(before, "win", 5).hp, 9)


class LabelsTest(unittest.TestCase):
    def test_a_fight_is_labelled_by_its_own_value(self):
        cases = {-0.9: "very unlucky", -0.6: "unlucky", -0.3: "unlucky", -0.2: "about even", 0: "about even",
                 0.2: "about even", 0.3: "lucky", 0.6: "lucky", 0.61: "very lucky", 1: "very lucky"}
        for value, label in cases.items():
            self.assertEqual(luck.fight_label(value), label, value)

    def test_a_run_is_labelled_by_its_z(self):
        cases = {0: "about even", 0.99: "about even", -0.99: "about even", 1: "a bit lucky", -1.5: "a bit unlucky",
                 2: "lucky", -2.9: "unlucky", 3: "very lucky", -4: "very unlucky"}
        for z, label in cases.items():
            self.assertEqual(luck.z_label(z), label, z)


def fight(hp=0.0, var=1.0, raw=0.0, result="win", win=1.0, loss=0.0, expected=5.0):
    return luck.FightLuck(raw, "margin", None, hp, None if hp is None else expected, var, result, win, loss)


class AggregateTest(unittest.TestCase):
    def test_the_sum_and_how_remarkable_it_is(self):
        result = luck.aggregate([fight(4, 4, 0.5), fight(-1, 3, 0.1), fight(2, 9, 0.3)])
        self.assertEqual((result.n, result.hp), (3, 5))
        self.assertAlmostEqual(result.z, 5 / math.sqrt(16))
        self.assertAlmostEqual(result.percentile, luck.normal_cdf(1.25))
        self.assertAlmostEqual(result.score, 2 * luck.normal_cdf(1.25) - 1)
        self.assertEqual(result.label, "a bit lucky")
        self.assertAlmostEqual(result.raw, 0.3)
        self.assertEqual((result.expected_taken, result.taken), (15, 10))
        self.assertEqual(luck.percentile_text(result), "Luckier than 89% of runs like this")

    def test_wins_against_the_odds(self):
        result = luck.aggregate([fight(result="win", win=0.2, loss=0.8), fight(result="win", win=0.9, loss=0.1),
                                 fight(result="loss", win=0.7, loss=0.3), fight(result="loss", win=0.1, loss=0.9),
                                 fight(result="draw", win=0.5, loss=0.4), fight(result="loss", win=0.5, loss=0.5)])
        self.assertEqual((result.wins, result.underdog_wins, result.favorite_losses), (2, 1, 1))
        self.assertAlmostEqual(result.expected_wins, 2.9)

    def test_a_fight_of_unknown_hp_still_counts_for_the_rest(self):
        result = luck.aggregate([fight(3), fight(None, 0, -1, "loss", 0.75, 0.25)])
        self.assertEqual((result.hp, result.n, result.raw, result.favorite_losses, result.taken), (3, 2, -0.5, 1, 2))

    def test_below_zero_is_less_lucky(self):
        result = luck.aggregate([fight(-4)])
        self.assertEqual((result.z, result.label), (-4, "very unlucky"))
        self.assertEqual(luck.percentile_text(result), "More than 99.9% of runs like this are luckier")

    def test_the_percentile_is_never_100_or_0(self):
        cases = {0.5: "50", 0.874: "87", 0.99: "99.0", 0.994: "99.4", 0.9994: "99.9", 0.999999: "99.9"}
        for share, text in cases.items():
            self.assertEqual(luck.percent_str(share * 100), text, share)
        self.assertEqual(luck.percent_str(0.01), "0.1")  # (clamped: it can't read 0)
        self.assertEqual(luck.percent_str(0.4), "0.4")
        cases = {1.6: "Luckier than 95% of runs like this", 2.42: "Luckier than 99.2% of runs like this",
                 3.9: "More than 99.9% of runs like this are less lucky"}
        for z, text in cases.items():
            self.assertEqual(luck.percentile_text(luck.aggregate([fight(z)])), text)

    def test_fights_that_went_the_only_way_they_could_are_even(self):
        sure = [luck.fight_luck(sim({5: 10}), "win", 5), luck.fight_luck(sim({-7: 10}), "loss", 7)]
        result = luck.aggregate(sure)
        self.assertEqual((result.hp, result.z, result.label), (0, 0, "about even"))

    def test_an_outcome_the_simulator_never_saw_has_a_finite_verdict(self):
        result = luck.aggregate([luck.fight_luck(sim({5: 1000}), "loss", 9)])
        self.assertEqual((result.hp, result.label), (-9, "very unlucky"))
        self.assertGreater(result.z, -100)

    def test_no_fights(self):
        result = luck.aggregate([])
        self.assertEqual((result.n, result.hp, result.z, result.percentile, result.label, result.score),
                         (0, None, None, None, None, None))
        self.assertEqual(luck.percentile_text(result), "")

    def test_hp_is_written_with_a_decimal_below_10(self):
        cases = {2.44: "+2.4", -9.9: "−9.9", 9.97: "+10", -12.4: "−12", 0: "0.0", -0.01: "0.0", None: "-"}
        for hp, text in cases.items():
            self.assertEqual(luck.signed_hp(hp), text, hp)

    def test_hp_colours_are_full_at_the_limit_and_beyond(self):
        self.assertEqual(luck.color_for_hp(10, 10), luck.color_for(1))
        self.assertEqual(luck.color_for_hp(-35, 20), luck.color_for(-1))
        self.assertEqual(luck.color_for_hp(None, 20), luck.color_for(None))

    def test_colours_run_from_red_through_grey_to_green(self):
        self.assertEqual(luck.color_for(-1), "#e3365c")
        self.assertEqual(luck.color_for(0), "#9aa0a6")
        self.assertEqual(luck.color_for(1), "#4cc37a")
        self.assertEqual(luck.color_for(5), luck.color_for(1))
        self.assertEqual(luck.signed(0.624), "+0.62")
        self.assertEqual(luck.signed(-0.3), "−0.30")
        self.assertEqual(luck.signed(None), "-")

    def test_the_histogram_covers_minus_one_to_plus_one(self):
        self.assertEqual(luck.histogram([-1, -0.99, 0, 0.99, 1], 4), [2, 0, 1, 2])

    def test_exactly_zero_luck_is_counted_apart(self):
        self.assertEqual(luck.histogram_with_even([-1, -0.01, 0, 0.0, 0.01, 1], 4), ([1, 1, 1, 1], 2))

    def test_a_certain_fight_that_goes_as_expected_is_exactly_zero(self):
        self.assertEqual(luck.fight_luck({"margins": {"0": 1000}}, "draw", 0).luck, 0)
        self.assertEqual(luck.fight_luck({"margins": {"3": 1000}}, "win", 3).luck, 0)


class SummaryMarginsTest(unittest.TestCase):
    class Run:
        def __init__(self, win_id, damage):
            self.win_id, self.damage = win_id, damage

    def test_margins_are_from_your_side(self):
        runs = [self.Run("me", 5), self.Run("me", 5), self.Run("them", 3), self.Run(None, 0), self.Run("me", 9)]
        summary = summarize_simulation(runs, "me")
        self.assertEqual(summary["margins"], {-3: 1, 0: 1, 5: 2, 9: 1})
        self.assertEqual(sum(summary["margins"].values()), 5)
        # the odds are unchanged
        self.assertEqual((summary["win-percent"], summary["tie-percent"], summary["loss-percent"]), (60, 20, 20))
        # and they survive being saved as JSON
        self.assertEqual(luck.fight_luck(json.loads(json.dumps(summary)), "win", 9).basis, "margin")


class IndexLuckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="luck-index-"))
        luck_history.write_history(cls.folder, games=40, seed=5, fights=6, old_share=0.5, modes=("Ranked", "Practice"))
        cls.index = HistoryIndex(cls.folder / "history.db", cls.folder / "stats.csv", cls.folder / "matches")
        cls.index.rebuild()

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        shutil.rmtree(cls.folder, True)

    def test_luck_is_stored_on_both_bases(self):
        rows = self.index.luck_fights(mode="Ranked")
        bases = {row["luck_basis"] for row in rows}
        self.assertEqual(bases, {"margin", "outcome"})
        for row in rows:
            self.assertTrue(-1 <= row["luck"] <= 1)
        # each game has one basis: the old games have no margins
        by_game = {}
        for row in rows:
            by_game.setdefault(row["session_id"], set()).add(row["luck_basis"])
        self.assertTrue(all(len(bases) == 1 for bases in by_game.values()))

    def test_it_is_what_luck_py_says_about_the_saved_fight(self):
        data = json.loads((self.folder / "matches" / "luck-00000.json").read_text())
        expected = [luck.fight_luck(c["sim-results"], c["result"], c["damage"]) for c in data["combat-info"]]
        stored = [r for r in self.index.luck_fights(any_mode=True, session_ids=["luck-00000"])]
        for key, field in (("luck", "luck"), ("hp_luck", "hp"), ("expected_taken", "expected_taken"), ("hp_var", "hp_var")):
            self.assertEqual([round(r[key], 9) for r in stored], [round(getattr(e, field), 9) for e in expected], key)

    def test_practice_games_are_left_out_unless_asked_for(self):
        every = {row["session_id"] for row in self.index.luck_fights(any_mode=True)}
        counted = {row["session_id"] for row in self.index.luck_fights()}
        practice = {row["session_id"] for row in self.index.luck_fights(mode="Practice")}
        self.assertTrue(practice)
        self.assertFalse(counted & practice)
        self.assertEqual(counted | practice, every)

    def test_mode_date_and_session_filters(self):
        rows = self.index.luck_fights()
        dates = sorted({row["timestamp"] for row in rows})
        middle = dates[len(dates) // 2]
        later = self.index.luck_fights(start=middle)
        self.assertTrue(0 < len(later) < len(rows))
        self.assertTrue(all(row["timestamp"] >= middle for row in later))
        sessions = sorted({row["session_id"] for row in rows})[:3]
        picked = self.index.luck_fights(session_ids=sessions)
        self.assertEqual({row["session_id"] for row in picked}, set(sessions))
        self.assertEqual(self.index.luck_fights(session_ids=[]), [])

    def test_games_come_oldest_first(self):
        order = []
        for row in self.index.luck_fights():
            if not order or order[-1] != row["session_id"]:
                order.append(row["session_id"])
        self.assertEqual(order, sorted(order))  # (the history was written in id order)

    def test_a_game_with_no_simulator_results_has_no_luck(self):
        folder = Path(tempfile.mkdtemp(prefix="luck-none-"))
        self.addCleanup(shutil.rmtree, folder, True)
        luck_history.write_history(folder, games=2, seed=1, fights=3)
        path = folder / "matches" / "luck-00000.json"
        data = json.loads(path.read_text())
        for combat in data["combat-info"]:
            del combat["sim-results"]
        combat = data["combat-info"][0]
        combat["sim-results"] = {"error": "Simulation timed out!"}
        path.write_text(json.dumps(data))
        index = HistoryIndex(folder / "history.db", folder / "stats.csv", folder / "matches")
        self.addCleanup(index.close)
        index.rebuild()
        self.assertEqual({row["session_id"] for row in index.luck_fights()}, {"luck-00001"})
        self.assertEqual(set(index.game_luck()), {"luck-00001"})

    def test_the_odds_stored_are_the_ones_its_luck_was_measured_against(self):
        folder = Path(tempfile.mkdtemp(prefix="luck-after-"))
        self.addCleanup(shutil.rmtree, folder, True)
        luck_history.write_history(folder, games=1, seed=1, fights=2)
        path = folder / "matches" / "luck-00000.json"
        data = json.loads(path.read_text())
        after = sim({-6: 3, 6: 1}, win=25, tie=0, loss=75)
        data["combat-info"][0].update(result="win", damage=6)
        data["combat-info"][0]["sim-results"]["hindsight"] = after
        path.write_text(json.dumps(data))
        index = HistoryIndex(folder / "history.db", folder / "stats.csv", folder / "matches")
        self.addCleanup(index.close)
        index.rebuild()
        first = min(index.luck_fights(any_mode=True), key=lambda row: row["fight_no"])
        self.assertEqual((first["win_pct"], first["loss_pct"], first["luck"]), (25, 75, 0.75))

    def test_game_luck_is_the_hp_luck_of_a_games_fights_added_up(self):
        rows = self.index.luck_fights(session_ids=["luck-00001"], any_mode=True)
        hp, fights = self.index.game_luck(["luck-00001"])["luck-00001"]
        self.assertEqual(fights, len(rows))
        self.assertAlmostEqual(hp, sum(row["hp_luck"] for row in rows))

    def test_the_schema_version_was_bumped(self):
        con = self.index._conn()
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 5)
        columns = {row[1] for row in con.execute("PRAGMA table_info(fights)")}
        self.assertTrue({"luck", "luck_basis", "health_luck", "hp_luck", "expected_taken", "hp_var"} <= columns)


class SanityTest(unittest.TestCase):
    """The meter must read 0 when the simulator is right about you, and clearly above it when you are lucky."""

    def mean_and_histogram(self, bias, seed, old_share=0.0):
        folder = Path(tempfile.mkdtemp(prefix="luck-sanity-"))
        self.addCleanup(shutil.rmtree, folder, True)
        luck_history.write_history(folder, games=200, seed=seed, bias=bias, fights=10, old_share=old_share)
        index = HistoryIndex(folder / "history.db", folder / "stats.csv", folder / "matches")
        self.addCleanup(index.close)
        index.rebuild()
        rows = index.luck_fights()
        return luck.aggregate(luck.FightLuck(r["luck"], r["luck_basis"], None, r["hp_luck"], r["expected_taken"], r["hp_var"])
                              for r in rows), \
            luck.histogram((r["luck"] for r in rows), 5)

    def test_a_fair_simulator_gives_zero_and_a_flat_histogram(self):
        aggregate, bins = self.mean_and_histogram(0.0, 11)
        self.assertEqual(aggregate.n, 2000)
        self.assertLess(abs(aggregate.raw), 0.03)
        self.assertLess(abs(aggregate.z), 2.5)
        for count in bins:  # (an even spread: 400 per bin, give or take chance)
            self.assertLess(abs(count - 400), 90)

    def test_older_games_ranked_by_outcome_are_fair_too(self):
        aggregate, _ = self.mean_and_histogram(0.0, 13, old_share=1.0)
        self.assertLess(abs(aggregate.raw), 0.04)
        self.assertLess(abs(aggregate.z), 2.5)

    def test_a_lucky_player_reads_clearly_positive(self):
        aggregate, _ = self.mean_and_histogram(0.25, 12)
        self.assertGreater(aggregate.raw, 0.1)
        self.assertGreater(aggregate.hp, 0)
        self.assertIn("lucky", aggregate.label)


class SettingTest(unittest.TestCase):
    def test_the_luck_meter_is_on_by_default(self):
        self.assertTrue(settings.luck_meter.default)
        saved = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(saved)))
        settings.settings_dict.pop(settings.luck_meter.key, None)  # a fresh settings file has no entry for it
        self.assertTrue(settings.get(settings.luck_meter))


if __name__ == "__main__":
    unittest.main()
