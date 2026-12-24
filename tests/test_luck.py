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


class Fake:
    def __init__(self, luck_, health=None):
        self.luck, self.health_luck = luck_, health


class AggregateTest(unittest.TestCase):
    def test_mean_z_and_percentile(self):
        result = luck.aggregate([Fake(0.5, 4), Fake(0.1, -1), Fake(0.3, None), Fake(0.5, 2)])
        self.assertEqual(result.n, 4)
        self.assertAlmostEqual(result.mean, 0.35)
        self.assertAlmostEqual(result.z, 0.35 * math.sqrt(12))
        self.assertAlmostEqual(result.percentile, luck.normal_cdf(result.z))
        self.assertEqual(result.label, "a bit lucky")  # z = 1.21
        self.assertAlmostEqual(result.health_luck, 5)  # an unknown one adds nothing
        self.assertEqual(luck.percentile_text(result), f"Luckier than {round(result.percentile * 100)}% of runs like this")

    def test_below_zero_is_less_lucky(self):
        result = luck.aggregate([Fake(-0.8)] * 9)
        self.assertLess(result.z, -3)
        self.assertEqual(result.label, "very unlucky")
        self.assertEqual(luck.percentile_text(result), "More than 99.9% of runs like this are luckier")

    def test_the_percentile_is_never_100_or_0(self):
        cases = {0.5: "50", 0.874: "87", 0.99: "99.0", 0.994: "99.4", 0.9994: "99.9", 0.999999: "99.9"}
        for share, text in cases.items():
            self.assertEqual(luck.percent_str(share * 100), text, share)
        self.assertEqual(luck.percent_str(0.01), "0.1")  # (clamped: it can't read 0)
        self.assertEqual(luck.percent_str(0.4), "0.4")
        mild = luck.aggregate([Fake(0.0)] * 20 + [Fake(0.27)] * 4)  # z ~ 1.6: about 94%... a decimal only from 99%
        self.assertNotIn(".", luck.percentile_text(mild))
        strong = luck.aggregate([Fake(0.5)] * 20)  # z = 3.9: 99.995%
        self.assertEqual(luck.percentile_text(strong), "More than 99.9% of runs like this are less lucky")
        near = luck.aggregate([Fake(0.35)] * 16)  # z = 2.42: 99.2%
        self.assertEqual(luck.percentile_text(near), "Luckier than 99.2% of runs like this")

    def test_one_fight(self):
        result = luck.aggregate([Fake(0.6)])
        self.assertEqual((result.n, result.mean), (1, 0.6))
        self.assertAlmostEqual(result.z, 0.6 * math.sqrt(3))
        self.assertEqual(result.label, "a bit lucky")  # z = 1.04

    def test_no_fights(self):
        result = luck.aggregate([])
        self.assertEqual((result.n, result.mean, result.z, result.percentile, result.label, result.health_luck),
                         (0, None, None, None, None, 0))
        self.assertEqual(luck.percentile_text(result), "")

    def test_even_luck_is_remarkable_only_over_many_fights(self):
        self.assertEqual(luck.aggregate([Fake(0.2)] * 3).label, "about even")
        self.assertEqual(luck.aggregate([Fake(0.2)] * 100).label, "very lucky")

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
        self.assertEqual([round(r["luck"], 9) for r in stored], [round(e.luck, 9) for e in expected])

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

    def test_game_luck_is_the_average_of_a_games_fights(self):
        rows = self.index.luck_fights(session_ids=["luck-00001"], any_mode=True)
        mean, fights = self.index.game_luck(["luck-00001"])["luck-00001"]
        self.assertEqual(fights, len(rows))
        self.assertAlmostEqual(mean, sum(row["luck"] for row in rows) / len(rows))

    def test_the_schema_version_was_bumped(self):
        con = self.index._conn()
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 4)
        columns = {row[1] for row in con.execute("PRAGMA table_info(fights)")}
        self.assertTrue({"luck", "luck_basis", "health_luck"} <= columns)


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
        return luck.aggregate(type("F", (), {"luck": r["luck"], "health_luck": r["health_luck"]}) for r in rows), \
            luck.histogram((r["luck"] for r in rows), 5)

    def test_a_fair_simulator_gives_zero_and_a_flat_histogram(self):
        aggregate, bins = self.mean_and_histogram(0.0, 11)
        self.assertEqual(aggregate.n, 2000)
        self.assertLess(abs(aggregate.mean), 0.03)
        for count in bins:  # (an even spread: 400 per bin, give or take chance)
            self.assertLess(abs(count - 400), 90)

    def test_older_games_ranked_by_outcome_are_fair_too(self):
        aggregate, _ = self.mean_and_histogram(0.0, 13, old_share=1.0)
        self.assertLess(abs(aggregate.mean), 0.04)

    def test_a_lucky_player_reads_clearly_positive(self):
        aggregate, _ = self.mean_and_histogram(0.25, 12)
        self.assertGreater(aggregate.mean, 0.1)
        self.assertGreater(aggregate.health_luck, 0)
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
