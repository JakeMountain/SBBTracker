import tests  # noqa: F401  (isolates APPDATA first)

import math
import random
import unittest

import pandas as pd

from sbbtracker import stats
from sbbtracker.utils import asset_utils


def reference_generate_stats(df, sort_col, sort_asc):
    """The per-hero scan generate_stats used before (4.17.2), kept to check the groupby version against."""
    df = df.copy()
    df["Placement"] = pd.to_numeric(df["Placement"])
    df["+/-MMR"] = pd.to_numeric(df["+/-MMR"])
    result = []
    for hero_type in ["StartingHero", "EndingHero"]:
        data = []
        for value in asset_utils.hero_list:
            hero = value['Name']
            if value['InPool']:
                bool_df = df[hero_type] == hero
                avg = round(df.loc[bool_df, 'Placement'].mean(), 2)
                if math.isnan(avg):
                    avg = 0
                data.append([hero, str(sum(bool_df)), str(avg),
                             str(len(df.loc[bool_df & (df['Placement'] <= 4)])),
                             str(len(df.loc[bool_df & (df['Placement'] == 1)])),
                             str(df.loc[bool_df, '+/-MMR'].sum())])
        data += [["", "", "", "", "", ""] for _ in range(asset_utils.get_num_heroes() - len(data))]
        global_avg = round(df["Placement"].mean(), 2)
        if math.isnan(global_avg):
            global_avg = 0
        sorter = stats.sorting_key(sort_col)
        data = sorted(data, key=lambda x: sorter(x[sort_col]), reverse=sort_asc)
        data.insert(0, ["All Heroes", str(len(df)), str(global_avg), str(len(df.loc[df['Placement'] <= 4])),
                        str(len(df.loc[df['Placement'] == 1])), str(df["+/-MMR"].sum())])
        result.append(data)
    return result


def random_matches(n, seed=1):
    rng = random.Random(seed)
    heroes = [h['Name'] for h in asset_utils.hero_list if h['InPool']]
    rows = []
    for i in range(n):
        start = rng.choice(heroes)
        rows.append({"StartingHero": start, "EndingHero": start if rng.random() < .8 else rng.choice(heroes),
                     "Placement": rng.randint(1, 8), "Timestamp": f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                     "+/-MMR": rng.randint(-60, 80), "SessionId": f"s{i}",
                     "Mode": rng.choice(["Ranked", "Practice", "SBB99", "-"])})
    return pd.DataFrame(rows, columns=stats.stats_columns)


def make_stats(df):
    player_stats = stats.PlayerStats()
    player_stats.df = stats.normalize_types(df).reset_index(drop=True)
    return player_stats


class GenerateStatsTest(unittest.TestCase):
    def test_matches_the_old_algorithm(self):
        df = random_matches(800)
        player_stats = make_stats(df)
        for sort_col in range(6):
            for sort_asc in (False, True):
                with self.subTest(sort_col=sort_col, sort_asc=sort_asc):
                    self.assertEqual(player_stats.generate_stats(sort_col, sort_asc),
                                     reference_generate_stats(df, sort_col, sort_asc))

    def test_empty_history(self):
        empty = make_stats(pd.DataFrame(columns=stats.stats_columns))
        rows = empty.generate_stats(0, False)
        self.assertEqual(rows[0][0], ["All Heroes", "0", "0", "0", "0", "0"])

    def test_date_and_mode_filter(self):
        df = random_matches(400, seed=2)
        player_stats = make_stats(df)
        selected = player_stats.select("2026-03-01", "2026-03-31", "Ranked")
        expected = df[(df.Timestamp >= "2026-03-01") & (df.Timestamp <= "2026-03-31") & (df.Mode == "Ranked")]
        self.assertEqual(sorted(selected.SessionId), sorted(expected.SessionId))
        # no date filter, default mode: everything but practice (and group) games
        self.assertEqual(len(player_stats.select("1970-01-01", "2026-12-31")), len(df[df.Mode != "Practice"]))

    def test_hero_stats_respect_mode(self):
        df = pd.DataFrame([
            {"StartingHero": "Gwen", "EndingHero": "Gwen", "Placement": 1, "Timestamp": "2026-12-01",
             "+/-MMR": 0, "SessionId": "a", "Mode": "Practice"},
            {"StartingHero": "Gwen", "EndingHero": "Gwen", "Placement": 7, "Timestamp": "2026-12-01",
             "+/-MMR": -40, "SessionId": "b", "Mode": "Ranked"},
        ], columns=stats.stats_columns)
        player_stats = make_stats(df)
        # the practice win doesn't count by default
        self.assertEqual(player_stats.get_stats_for_hero("1970-01-01", "2026-12-31", "Gwen")[:2], (7.0, 1))
        self.assertEqual(player_stats.get_stats_for_hero("1970-01-01", "2026-12-31", "Gwen", "Practice")[:2], (1, 1))
        self.assertEqual(player_stats.get_stats_for_hero("1970-01-01", "2026-12-31", "Gwen", "Ranked")[:2], (7, 1))


class NewMatchTest(unittest.TestCase):
    def test_new_win_counts_right_away(self):
        """A match arrives with string fields from the log. It must count as a win immediately (it used to only
        count after a restart, or after the stats table happened to convert the column)."""
        player_stats = make_stats(pd.DataFrame(columns=stats.stats_columns))
        player_stats.save = lambda: None
        player_stats.update_stats("Gwen", "Gwen", "1", "35", "game-1", mode="Ranked")
        winners, _ = player_stats.generate_around_the_world_stats()
        self.assertIn("Gwen", [row[0] for row in winners])
        self.assertEqual(player_stats.df["Placement"].dtype.kind, "i")
        self.assertEqual(player_stats.df["+/-MMR"].tolist(), [35])

    def test_duplicate_match_ignored(self):
        player_stats = make_stats(pd.DataFrame(columns=stats.stats_columns))
        player_stats.save = lambda: None
        player_stats.update_stats("Gwen", "Gwen", "3", "0", "game-1", mode="Practice")
        player_stats.update_stats("Gwen", "Gwen", "3", "0", "game-1", mode="Practice")
        self.assertEqual(len(player_stats.df), 1)

    def test_save_and_load_round_trip(self):
        player_stats = make_stats(random_matches(50, seed=3))
        player_stats.save()
        loaded = stats.PlayerStats()
        self.assertEqual(loaded.df["Placement"].tolist(), player_stats.df["Placement"].tolist())
        self.assertEqual(loaded.df["Mode"].tolist(), player_stats.df["Mode"].tolist())
        self.assertEqual(loaded.get_page(1), player_stats.get_page(1))


def reference_around_the_world(df, strict_mode, start_date):
    """The per-hero filtering generate_around_the_world_stats used before, kept to check the one-pass version."""
    winners, yet_to_win = [], []
    heroes = sorted((h for h in asset_utils.hero_list if h['InPool'] == True), key=lambda h: h["Name"])
    filtered_df = df[df["Timestamp"].astype(str) >= start_date]
    for hero_dict in heroes:
        hero = hero_dict['Name']
        if strict_mode:
            if hero != "Mask":
                hero_games_df = filtered_df[(filtered_df["StartingHero"] == hero) & (filtered_df["EndingHero"] == hero)]
            else:
                hero_games_df = filtered_df[(filtered_df["StartingHero"] == "Mask")]
        else:
            hero_games_df = filtered_df[(filtered_df["StartingHero"] == hero)]
        wins = hero_games_df[hero_games_df["Placement"] == 1]
        if len(wins) > 0:
            first_win_label = wins.index[0]
            winners.append([hero, len(hero_games_df), len(wins), int(first_win_label) + 1,
                            len(hero_games_df.loc[:first_win_label])])
        else:
            yet_to_win.append([hero, len(hero_games_df)])
    return winners, yet_to_win


class AllHeroChallengeTest(unittest.TestCase):
    def test_matches_the_old_algorithm(self):
        from sbbtracker import settings
        before = dict(settings.settings_dict)
        self.addCleanup(settings.settings_dict.update, before)
        df = random_matches(600, seed=5)
        df.loc[df.index % 37 == 0, "StartingHero"] = "Mask"  # Mask never ends as itself
        df.loc[df.index % 37 == 0, "EndingHero"] = "Gwen"
        for history in (df, df.head(3), df.head(0)):
            player_stats = make_stats(history)
            for strict_mode in (False, True):
                for start_date in ("1970-01-01", "2026-06-15", "2099-01-01"):
                    with self.subTest(matches=len(history), strict_mode=strict_mode, start_date=start_date):
                        settings.set_(settings.atw_strict_mode, strict_mode)
                        settings.set_(settings.atw_start_date, start_date)
                        self.assertEqual(player_stats.generate_around_the_world_stats(),
                                         reference_around_the_world(stats.counted_games(player_stats.df),
                                                                    strict_mode, start_date))

    def test_attempts_count_games_up_to_the_first_win(self):
        rows = [("Gwen", 5), ("Gwen", 3), ("Mrs. Claus", 1), ("Gwen", 1), ("Gwen", 1), ("Gwen", 2)]
        df = pd.DataFrame([{"StartingHero": h, "EndingHero": h, "Placement": p, "Timestamp": "2026-12-01",
                            "+/-MMR": 0, "SessionId": str(i), "Mode": "Ranked"} for i, (h, p) in enumerate(rows)],
                          columns=stats.stats_columns)
        winners, _ = make_stats(df).generate_around_the_world_stats()
        gwen = next(row for row in winners if row[0] == "Gwen")
        # plays, wins, game number of the first win, attempts up to and including that win
        self.assertEqual(gwen[1:], [5, 2, 4, 3])


if __name__ == "__main__":
    unittest.main()
