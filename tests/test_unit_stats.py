"""Unit statistics (docs/specs/unit-stats.md): results worked out for older matches, the index's new columns, the
per-unit win rates and endgame AVP, and the partner view of a tier 6 unit."""
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401  (points APPDATA at a throwaway folder)
from sbbtracker import fight_results, history_index, stats, unit_stats
from sbbtracker.history_index import HistoryIndex
from tests.test_history_index import STATS_HEADER, board

MIM, MEDUSA, CUPID = "SBB_CHARACTER_MADMADAMMIM", "SBB_CHARACTER_MEDUSA", "SBB_CHARACTER_CUPID"
# two tier 6 characters (anchor and a partner) and a second partner
PUMPKIN, HERCULES, JORM = "SBB_CHARACTER_PUMPKINKING", "SBB_CHARACTER_HERCULES", "SBB_CHARACTER_WORLDSERPENT"
PUMPKIN_NAME, HERCULES_NAME = "The Great Pumpkin", "Hercules"


def players_of(**healths):
    return [{"player-id": name, "heroes": [], "healths": {str(k): v for k, v in by_round.items()}, "xps": {}}
            for name, by_round in healths.items()]


def game(session_id, fights, placement=1, mode="Ranked", players=None, board_format=2, record_results=True):
    """fights: [(result, my units, their units, opponent)] with units as [(id, golden)]. Rounds are 1, 2, ..."""
    combat = []
    for round_number, (result, mine, theirs, *opponent) in enumerate(fights, start=1):
        entry = {"Me": board(mine), (opponent[0] if opponent else "Opp"): board(theirs, hero="SBB_HERO_MERLIN"),
                 "round": round_number}
        if result and record_results:
            entry.update({"result": result, "damage": 3})
        combat.append(entry)
    data = {"tracker-version": "4.21.0", "player-id": "Me", "match-id": session_id, "combat-info": combat,
            "placement": str(placement), "players": players or [], "game-mode": mode}
    if board_format:
        data["board-format"] = board_format
    return data


class UnitStatsCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="unit-stats-test-"))
        (self.folder / "matches").mkdir()
        self.index = HistoryIndex(self.folder / "history.db", self.folder / "stats.csv", self.folder / "matches")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(self.index.close)
        self.rows = []

    def add(self, data, place=None, mode=None, day=None, in_history=True):
        """Save a match's JSON and (unless in_history is False) its stats.csv row."""
        session_id = data["match-id"]
        place = place if place is not None else int(data["placement"])
        mode = mode or data["game-mode"]
        (self.folder / "matches" / f"{session_id}.json").write_text(json.dumps(data))
        if in_history:
            day = day or f"2026-12-0{len(self.rows) + 1}"
            self.rows.append(f"Loki,Loki,{place},{day},{place * 10},{session_id},{mode}\n")

    def build(self):
        (self.folder / "stats.csv").write_text(STATS_HEADER + "".join(self.rows))
        self.index.rebuild()
        return self.index

    def scalar(self, sql, *args):
        return self.index._conn().execute(sql, args).fetchone()[0]

    def unit(self, rows, name):
        return next(row for row in rows if row.unit == name)


class TestFightResults(unittest.TestCase):
    """Matches saved before 4.21: results from the health history (the health lost in round R's fight shows at R + 1)."""

    def infer(self, healths, fights, placement=3):
        return fight_results.infer_results(fight_results.player_healths({"players": players_of(**healths)}), "Me",
                                           fights, placement)

    def test_who_lost_health_lost_the_fight(self):
        healths = {"Me": {1: 40, 2: 40, 3: 36, 4: 36, 5: 36}, "A": {1: 40, 2: 30, 3: 30, 4: 30, 5: 28},
                   "B": {1: 40, 2: 40, 3: 40, 4: 40, 5: 40}}
        results = self.infer(healths, [("A", 1), ("B", 2), ("A", 3), ("B", 9)])  # (no health at all for round 9)
        self.assertEqual([r and r["result"] for r in results], ["win", "loss", "draw", None])
        self.assertEqual((results[0]["damage"], results[1]["damage"]), (10, 4))

    def test_both_losing_health_or_a_missing_number_is_skipped(self):
        healths = {"Me": {1: 40, 2: 35, 3: 35}, "A": {1: 40, 2: 30}, "B": {1: 40, 2: 40, 3: 40}}
        # round 1: both lost health (ambiguous); round 2: A's round 3 health is missing
        results = self.infer(healths, [("A", 1), ("A", 2), ("B", 3)], placement=1)
        self.assertEqual(results[0], None)
        self.assertEqual(results[1], None)

    def test_a_ghost_cannot_lose_health(self):
        healths = {"Me": {1: 40, 2: 40, 3: 35, 4: 35}, "G": {1: -5, 2: -5, 3: -5, 4: -5}}
        results = self.infer(healths, [("G", 1), ("G", 2), ("G", 3)], placement=1)
        self.assertEqual([r and r["result"] for r in results], ["win", "loss", "win"])  # (round 3 is the last)
        self.assertEqual(fight_results.opponent_kinds(fight_results.player_healths({"players": players_of(**healths)}),
                                                      [("G", 1)]), ["ghost"])

    def test_the_last_fight_has_no_later_health_so_the_placement_says(self):
        healths = {"Me": {1: 40, 2: 40}, "A": {1: 40, 2: 40}}
        self.assertEqual(self.infer(healths, [("A", 2)], placement=1)[0]["result"], "win")
        self.assertEqual(self.infer(healths, [("A", 2)], placement=4)[0]["result"], "loss")

    def test_places_from_the_order_of_elimination(self):
        healths = fight_results.player_healths({"players": players_of(
            Me={0: 40, 1: 40, 2: 40, 3: 40, 4: 20},
            A={0: 40, 1: 40, 2: 40, 3: -3, 4: -3},  # out in round 2
            B={0: 40, 1: 40, 2: 40, 3: 10, 4: -2},  # B and C out in round 3: they share places 2 and 3
            C={0: 40, 1: 40, 2: 40, 3: 12, 4: -1})})
        self.assertEqual(fight_results.final_places(healths, "Me", 1), {"Me": 1, "A": 4, "B": 2.5, "C": 2.5})

    def test_players_still_alive_share_the_places_above_a_knocked_out_you(self):
        healths = fight_results.player_healths({"players": players_of(
            Me={0: 40, 1: 40, 2: -4}, A={0: 40, 1: 40, 2: 40}, B={0: 40, 1: 20, 2: 20}, C={0: 40, 1: 40, 2: -9})})
        # C out in round 1 (4th), Me 3rd (placement 3), A and B alive: places 1 and 2, order not recorded
        self.assertEqual(fight_results.final_places(healths, "Me", 3), {"Me": 3, "C": 4, "A": 1.5, "B": 1.5})

    def test_no_places_without_a_usable_placement(self):
        healths = fight_results.player_healths({"players": players_of(Me={1: 40}, A={1: 40})})
        self.assertEqual(fight_results.final_places(healths, "Me", None), {})
        self.assertEqual(fight_results.final_places(healths, "Me", 5), {})


class TestIndexedResults(UnitStatsCase):
    def test_a_match_without_results_gets_them_inferred(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 40, 3: 36}, A={0: 40, 1: 40, 2: 33, 3: 33})
        self.add(game("old", [("win", [(MIM, False)], [(CUPID, False)], "A"),
                              ("loss", [(MIM, False)], [(CUPID, False)], "A")], placement=2, players=healths,
                         board_format=None, record_results=False))
        self.build()
        rows = self.index._conn().execute("SELECT round, result, result_source, damage FROM fights ORDER BY fight_no")
        self.assertEqual([tuple(row) for row in rows], [(1, "win", "inferred", 7), (2, "loss", "inferred", 4)])

    def test_recorded_results_are_left_alone(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 36}, A={0: 40, 1: 40, 2: 40})
        self.add(game("new", [("win", [(MIM, False)], [(CUPID, False)], "A")], placement=1, players=healths))
        self.build()
        self.assertEqual(self.scalar("SELECT result_source FROM fights"), None)
        self.assertEqual(self.scalar("SELECT result FROM fights"), "win")  # (the health history says a loss)

    def test_ghost_fights_are_marked_when_recorded_or_not(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 40, 3: 40}, A={0: 40, 1: 40, 2: -2, 3: -2})
        self.add(game("g", [("win", [(MIM, False)], [(CUPID, False)], "A"),
                            ("win", [(MIM, False)], [(CUPID, False)], "A")], players=healths, record_results=False))
        self.build()
        kinds = self.index._conn().execute("SELECT opponent_kind FROM fights ORDER BY fight_no").fetchall()
        self.assertEqual([row[0] for row in kinds], ["player", "ghost"])

    def test_final_boards_with_places(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 40, 3: 40, 4: 20}, A={0: 40, 1: 40, 2: 40, 3: -3, 4: -3},
                             B={0: 40, 1: 40, 2: 40, 3: 10, 4: -2}, C={0: 40, 1: 40, 2: 40, 3: 12, 4: -1})
        self.add(game("f", [("win", [(MIM, False)], [(CUPID, False)], "A"),
                            ("win", [(MIM, False)], [(MEDUSA, False)], "B"),
                            ("win", [(MIM, False)], [(MIM, False)], "C")], placement=1, players=healths))
        self.build()
        rows = self.index._conn().execute("SELECT player_id, side, place FROM finals ORDER BY player_id").fetchall()
        self.assertEqual([tuple(row) for row in rows], [("A", "opponent", 4.0), ("B", "opponent", 2.5),
                                                        ("C", "opponent", 2.5), ("Me", "me", 1.0)])

    def test_a_board_seen_long_before_elimination_is_not_their_final_board(self):
        healths = players_of(Me={n: 40 for n in range(8)}, A={0: 40, 1: 40, 2: 40, 3: 40, 4: 40, 5: 40, 6: -4, 7: -4})
        fights = [("win", [(MIM, False)], [(CUPID, False)], "A")] + [("win", [(MIM, False)], [(MEDUSA, False)], "Z")] * 6
        self.add(game("old-board", fights, placement=2, players=healths))
        self.build()  # A was last seen in round 1 and knocked out in round 5
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM finals WHERE player_id = 'A'"), 0)


class TestCompute(UnitStatsCase):
    def populate(self):
        # g1: Mim on the board in both fights (twice in the second, which counts once); 1st place
        self.add(game("g1", [("win", [(MIM, False), (MEDUSA, False)], [(CUPID, False)]),
                             ("loss", [(MIM, True), (MIM, False)], [(CUPID, False)]),
                             ("draw", [(MIM, False)], [(CUPID, False)])], placement=1), day="2026-12-01")
        # g2: Mim only in the first fight; the final board has Medusa; 5th place
        self.add(game("g2", [("win", [(MIM, False)], [(CUPID, False)]),
                             ("loss", [(MEDUSA, False)], [(CUPID, False)])], placement=5), day="2026-12-02")
        # g3: Mim golden on the final board; 3rd
        self.add(game("g3", [("win", [(MIM, True)], [(CUPID, False)])], placement=3), day="2026-12-03")
        self.add(game("group", [("win", [(MIM, False)], [(CUPID, False)])], placement=1, mode="Group"))
        self.add(game("practice", [("win", [(MIM, False)], [(CUPID, False)])], placement=1, mode="Practice"))
        self.add(game("deleted", [("win", [(MIM, False)], [(CUPID, False)])], placement=1), in_history=False)
        return self.build()

    def compute(self, **kwargs):
        kwargs.setdefault("min_fights", 1)
        kwargs.setdefault("min_games", 1)
        return unit_stats.compute(self.index, **kwargs)

    def test_fights_wins_losses_and_draws(self):
        self.populate()
        mim = self.unit(self.compute(), "Mad Mim")
        # g1: win, loss, draw; g2: win; g3: win (golden merged)
        self.assertEqual((mim.fights, mim.wins, mim.losses, mim.draws), (5, 3, 1, 1))
        self.assertAlmostEqual(mim.fight_win_rate, 3 / 4)  # draws are not in the rate...
        self.assertAlmostEqual(mim.draw_rate, 1 / 5)  # ...but have their own column
        medusa = self.unit(self.compute(), "Medusa")
        self.assertEqual((medusa.fights, medusa.wins, medusa.losses, medusa.draws), (2, 1, 1, 0))

    def test_endgame_avp_top4_and_wins(self):
        self.populate()
        rows = self.compute()
        mim = self.unit(rows, "Mad Mim")  # final boards: g1 (1st, draw fight), g3 (3rd, golden)
        self.assertEqual(mim.endgame_games, 2)
        self.assertAlmostEqual(mim.endgame_avp, 2.0)
        self.assertAlmostEqual(mim.endgame_top4, 1.0)
        self.assertEqual(mim.endgame_wins, 1)
        medusa = self.unit(rows, "Medusa")  # g2's final board
        self.assertEqual((medusa.endgame_games, medusa.endgame_avp, medusa.endgame_top4), (1, 5.0, 0.0))

    def test_golden_options(self):
        self.populate()
        merged = self.unit(self.compute(golden="merge"), "Mad Mim")
        self.assertEqual(merged.fights, 5)
        split = {row.unit: row for row in self.compute(golden="split")}
        self.assertEqual((split["Mad Mim"].fights, split["Mad Mim (golden)"].fights), (5 - 1, 2))  # g1 f2 and g3
        # g1's second fight has both a golden and a plain Mim: it is one fight for each row
        self.assertEqual((split["Mad Mim (golden)"].wins, split["Mad Mim (golden)"].losses), (1, 1))
        self.assertEqual(split["Mad Mim (golden)"].endgame_games, 1)
        only = {row.unit: row for row in self.compute(golden="golden-only")}
        self.assertEqual(set(only), {"Mad Mim"})
        self.assertEqual((only["Mad Mim"].fights, only["Mad Mim"].endgame_games), (2, 1))
        with self.assertRaises(ValueError):
            self.compute(golden="shiny")

    def test_group_practice_and_deleted_games_are_left_out_by_default(self):
        self.populate()
        self.assertEqual(self.unit(self.compute(), "Mad Mim").fights, 5)
        self.assertEqual(self.unit(self.compute(mode="Group"), "Mad Mim").fights, 1)
        self.assertEqual(self.unit(self.compute(mode="Practice"), "Mad Mim").fights, 1)
        self.assertEqual(self.unit(self.compute(mode="Ranked"), "Mad Mim").fights, 5)

    def test_date_filter_matches_the_stats_table(self):
        self.populate()
        self.assertEqual(self.unit(self.compute(start="2026-12-02", end="2026-12-02"), "Mad Mim").fights, 1)
        player_stats = stats.PlayerStats()
        player_stats.df = stats.pd.read_csv(self.folder / "stats.csv")
        selected = player_stats.select("2026-12-02", "2026-12-03")
        by_stats = set(selected["SessionId"])
        self.assertEqual(by_stats, {"g2", "g3"})
        self.assertEqual(self.unit(self.compute(start="2026-12-02", end="2026-12-03"), "Mad Mim").fights, 2)

    def test_this_session_filter(self):
        self.populate()
        rows = self.compute(session_ids=["g2", "g3"])
        self.assertEqual(self.unit(rows, "Mad Mim").fights, 2)
        self.assertEqual(self.compute(session_ids=[]), [])

    def test_minimum_sample(self):
        self.populate()
        names = {row.unit for row in unit_stats.compute(self.index, min_fights=5, min_games=3)}
        self.assertEqual(names, {"Mad Mim"})  # Medusa: 2 fights, 1 game
        names = {row.unit for row in unit_stats.compute(self.index, min_fights=5, min_games=1)}
        self.assertEqual(names, {"Mad Mim", "Medusa"})  # (enough endgame games)
        self.assertEqual({row.unit for row in unit_stats.compute(self.index)}, set())  # the defaults: 20 / 5

    def test_fights_without_a_result_are_skipped(self):
        self.add(game("unknown", [("win", [(MIM, False)], [(CUPID, False)]), (None, [(MIM, False)], [(CUPID, False)])],
                      placement=1, record_results=True))
        self.build()
        self.assertEqual(self.unit(self.compute(), "Mad Mim").fights, 1)

    def test_old_boards_with_log_names_count_with_new_ones(self):
        self.add(game("old", [("win", [("MadMim", False)], [(CUPID, False)])], board_format=None))
        self.add(game("new", [("loss", [(MIM, False)], [(CUPID, False)])]))
        self.build()
        self.assertEqual(self.unit(self.compute(), "Mad Mim").fights, 2)

    def test_stages_and_vs_average(self):
        fights = [("win", [(MIM, False)], [(CUPID, False)])] * 4 + [("loss", [(MIM, False)], [(CUPID, False)])] * 4 \
            + [("win", [(MEDUSA, False)], [(CUPID, False)])] * 4 + [("loss", [(MEDUSA, False)], [(CUPID, False)])] * 2
        self.add(game("long", fights, placement=2))
        self.build()
        rows = self.compute()
        mim = self.unit(rows, "Mad Mim")
        self.assertEqual(mim.stages, [(4, 0, 0), (0, 4, 0), (0, 0, 0), (0, 0, 0)])  # rounds 1-4, 5-8, ...
        self.assertEqual(self.unit(rows, "Medusa").stages, [(0, 0, 0), (0, 0, 0), (4, 0, 0), (0, 2, 0)])
        # Mim won every fight in rounds 1-4, where you win 100%, and lost all in 5-8, where you win 0%: no better
        # or worse than you usually are in the rounds it was there
        self.assertAlmostEqual(mim.fight_win_rate, 0.5)
        self.assertAlmostEqual(mim.vs_average, 0.5 - 0.5)

    def test_sorting_puts_missing_values_last(self):
        self.populate()
        rows = self.compute(min_fights=0, min_games=0)
        rows.append(unit_stats.UnitRow("Nothing", 0, 0, 0, 0, None, None, None, 0, None, None, 0))
        ordered = unit_stats.sort_rows(rows, "fight_win_rate", True)
        self.assertEqual(ordered[-1].unit, "Nothing")
        self.assertEqual(unit_stats.sort_rows(rows, "fight_win_rate", False)[-1].unit, "Nothing")

    def test_result_counts_split_recorded_and_inferred(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 36}, A={0: 40, 1: 40, 2: 40})
        self.add(game("old", [("win", [(MIM, False)], [(CUPID, False)], "A")], placement=1, players=healths,
                      board_format=None, record_results=False))
        self.add(game("new", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.build()
        counts = unit_stats.result_counts(self.index)
        self.assertEqual((counts["recorded"], counts["inferred"], counts["games"]), (1, 1, 2))

    def test_modes_equal_the_stats_tables(self):
        self.assertEqual(unit_stats.ALL_MODES, stats.ALL_MODES)
        self.assertEqual(history_index.UNCOUNTED_MODES, stats.UNCOUNTED_MODES)


class TestConditional(UnitStatsCase):
    """Final boards with The Great Pumpkin, and which partners go with a better place."""

    def final(self, session_id, units, place):
        self.add(game(session_id, [("win", units, [(CUPID, False)])], placement=place))

    def populate(self):
        # place with Hercules: 1, 2, 3 (avg 2); without: 5, 6, 7, 8 (avg 6.5); Jormungand on one 8th place board
        for number, place in enumerate([1, 2, 3]):
            self.final(f"h{number}", [(PUMPKIN, False), (HERCULES, number == 0), (HERCULES, False), (MIM, False)], place)
        for number, place in enumerate([5, 6, 7, 8]):
            self.final(f"n{number}", [(PUMPKIN, False), (MIM, False)] + ([(JORM, False)] if place == 8 else []), place)
        self.final("elsewhere", [(MIM, False), (HERCULES, False)], 1)  # no Pumpkin: not in the table
        return self.build()

    def conditional(self, **kwargs):
        kwargs.setdefault("min_games", 1)
        kwargs.setdefault("include_opponents", False)
        return unit_stats.conditional(self.index, PUMPKIN_NAME, **kwargs)

    def test_with_and_without_split(self):
        self.populate()
        rows = {row.unit: row for row in self.conditional()}
        hercules = rows[HERCULES_NAME]
        self.assertEqual((hercules.games_with, hercules.games_without), (3, 4))  # two copies, golden or not: once
        self.assertAlmostEqual(hercules.avp_with, 2.0)
        self.assertAlmostEqual(hercules.avp_without, 6.5)
        self.assertAlmostEqual(hercules.change, 4.5)
        self.assertNotIn(PUMPKIN_NAME, rows)  # the anchor is never its own partner

    def test_a_unit_on_every_board_has_nothing_to_compare_with(self):
        self.populate()
        self.assertNotIn("Mad Mim", {row.unit for row in self.conditional()})

    def test_shrinkage_pulls_a_rare_partner_toward_the_anchors_average(self):
        self.populate()
        rows = {row.unit: row for row in self.conditional(prior_games=10)}
        anchor_avp = (1 + 2 + 3 + 5 + 6 + 7 + 8) / 7
        hercules = rows[HERCULES_NAME]
        shrunk = (3 * 2.0 + 10 * anchor_avp) / 13
        self.assertAlmostEqual(hercules.adjusted_change, 6.5 - shrunk)
        self.assertLess(hercules.adjusted_change, hercules.change)
        # Jormungand: one 8th place board is not "the worst partner" so much as one data point
        jorm = rows["Jormungand"]
        self.assertAlmostEqual(jorm.avp_with, 8.0)
        self.assertLess(jorm.change, 0)
        self.assertGreater(jorm.adjusted_change, jorm.change)
        self.assertEqual(self.conditional()[0].unit, HERCULES_NAME)  # best first

    def test_margin_and_uncertainty(self):
        self.populate()
        hercules = {row.unit: row for row in self.conditional()}[HERCULES_NAME]
        self.assertAlmostEqual(hercules.margin, 1.645 * 2.3 * math.sqrt(1 / 3 + 1 / 4))
        self.assertFalse(hercules.uncertain)  # 4.5 places is far outside +-2.9
        jorm = {row.unit: row for row in self.conditional()}["Jormungand"]
        self.assertTrue(jorm.uncertain)

    def test_minimum_games(self):
        self.populate()
        self.assertEqual({row.unit for row in self.conditional(min_games=3)}, {HERCULES_NAME})
        self.assertEqual(self.conditional(min_games=4), [])

    def test_partners_can_be_limited_to_tier_6(self):
        self.populate()
        self.assertEqual({row.unit for row in self.conditional(partners_tier6_only=True)},
                         {HERCULES_NAME, "Jormungand"})
        self.assertIn(HERCULES_NAME, unit_stats.tier6_units())
        self.assertNotIn("Mad Mim", unit_stats.tier6_units())

    def test_anchor_summary_header(self):
        self.populate()
        games, avp = unit_stats.anchor_summary(self.index, PUMPKIN_NAME, include_opponents=False)
        self.assertEqual(games, 7)
        self.assertAlmostEqual(avp, 32 / 7)
        self.assertEqual(unit_stats.anchor_summary(self.index, "Nobody"), (0, None))

    def test_opponents_boards_add_games_and_tied_eliminations_share_the_place(self):
        healths = players_of(Me={0: 40, 1: 40, 2: 40, 3: 40, 4: 20}, A={0: 40, 1: 40, 2: 40, 3: -3, 4: -3},
                             B={0: 40, 1: 40, 2: 40, 3: 10, 4: -2}, C={0: 40, 1: 40, 2: 40, 3: 12, 4: -1})
        # B and C went out together (places 2 and 3: 2.5 each); A went out first (4th)
        self.add(game("lobby", [("win", [(MIM, False)], [(PUMPKIN, False), (HERCULES, False)], "A"),
                                ("win", [(MIM, False)], [(PUMPKIN, False)], "B"),
                                ("win", [(MIM, False)], [(PUMPKIN, False), (HERCULES, False)], "C")],
                         placement=1, players=healths))
        self.build()
        mine_only = unit_stats.anchor_summary(self.index, PUMPKIN_NAME, include_opponents=False)
        self.assertEqual(mine_only, (0, None))
        games, avp = unit_stats.anchor_summary(self.index, PUMPKIN_NAME)
        self.assertEqual(games, 3)
        self.assertAlmostEqual(avp, (4 + 2.5 + 2.5) / 3)
        rows = unit_stats.conditional(self.index, PUMPKIN_NAME, min_games=1)
        hercules = rows[0]
        self.assertEqual((hercules.unit, hercules.games_with, hercules.games_without), (HERCULES_NAME, 2, 1))
        self.assertAlmostEqual(hercules.avp_with, 3.25)
        self.assertAlmostEqual(hercules.avp_without, 2.5)
        self.assertAlmostEqual(hercules.change, 2.5 - 3.25)

    def test_no_boards_no_rows(self):
        self.populate()
        self.assertEqual(unit_stats.conditional(self.index, "Nobody", min_games=1), [])


class TestRecordedOpponentKinds(unittest.TestCase):
    def test_a_finished_game_marks_ghost_fights(self):
        from sbbtracker import game
        combats = [{"Me": {"characters": []}, "A ": {"characters": []}, "round": 1},
                   {"Me": {"characters": []}, "A ": {"characters": []}, "round": 2}]
        players = [{"player-id": "Me", "healths": {0: 40, 1: 40, 2: 40}},
                   {"player-id": "A ", "healths": {0: 40, 1: 40, 2: -3}}]
        game.record_opponent_kinds(combats, players, "Me")
        self.assertEqual([c["opponent-kind"] for c in combats], ["player", "ghost"])


class TestInferenceAgainstRealLogs(unittest.TestCase):
    def test_inferred_results_equal_the_logged_ones(self):
        """The fixture logs have each fight's real result: the health history must say the same."""
        from sbbtracker.game import Game
        from sbbtracker.parsers import log_parser
        from tests import test_game
        checked = 0
        for path in test_game.LOGS:
            game = Game(tracker_id="tracker", tracker_version="1.0")
            out = [emit for update in log_parser.replay(test_game.unpack(path)) for emit in game.apply(update)]
            for data in test_game.match(out):
                me = data["player-id"].strip()
                healths = fight_results.player_healths(data)
                fights = [(fight_results.fight_sides(c, me)[1], c["round"]) for c in data["combat-info"]]
                inferred = fight_results.infer_results(healths, me, fights, data["placement"])
                for combat, guess in zip(data["combat-info"], inferred):
                    self.assertIn(combat["opponent-kind"], ("player", "ghost"))
                    if guess:
                        checked += 1
                        self.assertEqual(guess["result"], combat["result"], f"round {combat['round']}")
        self.assertGreater(checked, 10)
