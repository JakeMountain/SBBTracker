import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path

from sbbtracker import history_index, match_backup, paths, stats
from sbbtracker.history_index import HistoryIndex

STATS_HEADER = "StartingHero,EndingHero,Placement,Timestamp,+/-MMR,SessionId,Mode\n"


def board(units, hero="SBB_HERO_LOKI", level=2, treasures=()):
    return {"characters": [{"id": unit, "attack": 3, "health": 4, "golden": golden, "cost": 3, "position": i + 1,
                            "tribes": [], "quest_counter": 0} for i, (unit, golden) in enumerate(units)],
            "treasures": list(treasures), "hero": hero, "spells": [], "level": level, "hand": []}


def match(session_id, fights, placement=1, mode="Ranked", board_format=2, me="Me"):
    """fights: [(result, my units, their units)]"""
    combat = []
    for number, (result, mine, theirs) in enumerate(fights, start=1):
        entry = {me: board(mine), f"Opp{number} ": board(theirs, hero="SBB_HERO_MERLIN"), "round": number,
                 "sim-results": {"win-percent": 60.0, "tie-percent": 5.0, "loss-percent": 35.0}}
        if result:
            entry.update({"result": result, "damage": 3})
        combat.append(entry)
    data = {"tracker-version": "4.21.0", "player-id": me, "match-id": session_id, "combat-info": combat,
            "placement": str(placement), "players": [], "game-mode": mode, "queue": "8P_RANKED_Atlantis"}
    if board_format:
        data["board-format"] = board_format
    return data


MIM, MEDUSA, CUPID = "SBB_CHARACTER_MADMADAMMIM", "SBB_CHARACTER_MEDUSA", "SBB_CHARACTER_CUPID"


class IndexTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="history-index-test-"))
        self.matches = self.folder / "matches"
        self.matches.mkdir()
        self.stats_file = self.folder / "stats.csv"
        self.index = HistoryIndex(self.folder / "history.db", self.stats_file, self.matches)
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(self.index.close)

    def write_stats(self, *rows):
        """rows: (session id, placement, mode)"""
        lines = [f"Loki,Loki,{place},2026-12-0{n + 1},{place * 10},{sid},{mode}\n"
                 for n, (sid, place, mode) in enumerate(rows)]
        self.stats_file.write_text(STATS_HEADER + "".join(lines))

    def write_match(self, session_id, data=None, raw=None):
        (self.matches / f"{session_id}.json").write_text(raw if raw is not None else json.dumps(data))

    def scalar(self, sql, *args):
        return self.index._conn().execute(sql, args).fetchone()[0]


class TestRebuild(IndexTestCase):
    def populate(self):
        self.write_stats(("g1", 1, "Ranked"), ("g2", 5, "Ranked"), ("g3", 3, "Ranked"), ("g4", 2, "Ranked"),
                         ("nofile", 4, "Ranked"))
        self.write_match("g1", match("g1", [("win", [(MIM, False), (MEDUSA, False)], [(CUPID, False)]),
                                            ("loss", [(MIM, True), (MIM, False)], [(CUPID, False)])]))
        self.write_match("g2", match("g2", [("loss", [(MEDUSA, False)], [(CUPID, False)])], placement=5))
        self.write_match("g3", raw='{"combat-info": [{"Me": {"charac')  # cut off
        # an old board: the log's names, no hero level, no board-format
        old = match("g4", [("draw", [("MadMim", False)], [("Cupid", False)])], placement=2, board_format=None)
        self.write_match("g4", old)
        self.write_match("orphan", match("orphan", [("win", [(MIM, False)], [(CUPID, False)])]))  # not in stats.csv

    def test_rebuild_from_files(self):
        self.populate()
        report = self.index.rebuild()
        self.assertEqual(list(report.skipped), ["g3.json"])  # the truncated file, once
        self.assertEqual(self.index.counts()["matches"], 6)  # g1 g2 g3 g4 nofile orphan
        self.assertEqual(report.fights, 5)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM boards"), 10)
        self.assertEqual(self.scalar("SELECT has_details FROM matches WHERE session_id='g3'"), 0)
        self.assertEqual(self.scalar("SELECT in_history FROM matches WHERE session_id='g3'"), 1)
        self.assertEqual(self.scalar("SELECT board_format FROM matches WHERE session_id='nofile'"), None)
        self.assertEqual(self.scalar("SELECT in_history FROM matches WHERE session_id='orphan'"), 0)
        self.assertEqual(self.scalar("SELECT board_format FROM matches WHERE session_id='g4'"), 1)
        self.assertEqual(self.scalar("SELECT board_format FROM matches WHERE session_id='g1'"), 2)
        self.assertEqual(self.scalar("SELECT placement FROM matches WHERE session_id='g1'"), 1)
        self.assertEqual(self.scalar("SELECT win_pct FROM fights WHERE session_id='g1' AND fight_no=0"), 60.0)
        self.assertEqual(self.scalar("SELECT opponent_id FROM fights WHERE session_id='g1' AND fight_no=0"), "Opp1")
        self.assertEqual(self.scalar("SELECT hero_level FROM boards WHERE session_id='g4' LIMIT 1"), 2)
        self.assertEqual(json.loads(self.scalar("SELECT json FROM boards WHERE session_id='g1' AND side='me'"
                                                " AND fight_no=0"))["hero"], "SBB_HERO_LOKI")
        self.assertEqual(self.scalar("SELECT is_last FROM fights WHERE session_id='g1' AND fight_no=1"), 1)
        self.assertEqual(self.scalar("SELECT SUM(is_last) FROM fights WHERE session_id='g1'"), 1)

    def test_old_and_new_board_ids_share_a_display_name(self):
        self.populate()
        self.index.rebuild()
        self.assertEqual(self.scalar("SELECT COUNT(DISTINCT unit_name) FROM board_units WHERE unit_id IN (?, ?)",
                                     MIM, "Mad Mim"), 1)

    def test_no_files_at_all(self):
        report = self.index.rebuild()
        self.assertEqual(report.matches, 0)
        self.assertTrue(self.index.is_current())

    def test_unreadable_stats_file_is_not_fatal(self):
        self.stats_file.write_text("not,a,history\n1,2,3\n")
        self.write_match("g1", match("g1", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.index.rebuild()
        self.assertEqual(self.scalar("SELECT in_history FROM matches WHERE session_id='g1'"), 0)

    def test_signature_triggers_rebuild(self):
        self.populate()
        self.assertTrue(self.index.ensure_current().rebuilt)
        self.assertFalse(self.index.ensure_current().rebuilt)  # nothing changed
        self.write_match("g2", match("g2", [("win", [(MIM, False)], [(CUPID, False)]),
                                            ("win", [(MIM, False)], [(CUPID, False)])], placement=5))
        report = self.index.ensure_current()  # a match file changed size
        self.assertTrue(report.rebuilt)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM fights WHERE session_id='g2'"), 2)
        self.assertFalse(self.index.ensure_current().rebuilt)
        self.write_stats(("g1", 8, "Ranked"))  # stats.csv changed
        self.assertTrue(self.index.ensure_current().rebuilt)
        self.assertEqual(self.scalar("SELECT placement FROM matches WHERE session_id='g1'"), 8)
        os.remove(self.matches / "g1.json")  # a match file went away
        self.assertTrue(self.index.ensure_current().rebuilt)
        self.assertEqual(self.scalar("SELECT has_details FROM matches WHERE session_id='g1'"), 0)

    def test_schema_version_triggers_rebuild(self):
        self.populate()
        self.index.ensure_current()
        self.index.close()
        con = sqlite3.connect(self.folder / "history.db")
        con.execute(f"PRAGMA user_version = {history_index.SCHEMA_VERSION - 1}")
        con.close()
        report = self.index.ensure_current()
        self.assertTrue(report.rebuilt)
        self.assertEqual(self.index.counts()["matches"], 6)
        self.assertEqual(self.scalar("PRAGMA user_version"), history_index.SCHEMA_VERSION)

    def test_a_missing_or_garbage_db_is_recreated(self):
        self.populate()
        self.index.ensure_current()
        self.index.close()
        (self.folder / "history.db").write_bytes(b"this is not a database" * 100)
        report = self.index.ensure_current()
        self.assertTrue(report.rebuilt)
        self.assertEqual(self.index.counts()["matches"], 6)

    def test_build_does_not_change_the_sources(self):
        self.populate()
        before = {p.name: p.read_bytes() for p in self.matches.iterdir()}
        stats_before = self.stats_file.read_bytes()
        self.index.rebuild()
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.matches.iterdir()})
        self.assertEqual(stats_before, self.stats_file.read_bytes())

    def test_each_thread_has_its_own_connection(self):
        self.populate()
        self.index.rebuild()
        results = []
        thread = threading.Thread(target=lambda: results.append(self.index.counts()["matches"]))
        thread.start()
        thread.join()
        self.assertEqual(results, [6])


class TestIncremental(IndexTestCase):
    def test_add_replace_and_remove(self):
        self.write_stats(("g1", 1, "Ranked"))
        self.write_match("g1", match("g1", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.index.ensure_current()
        row = {"StartingHero": "Loki", "EndingHero": "Loki", "Placement": 2, "Timestamp": "2026-12-07",
               "+/-MMR": -5, "SessionId": "g2", "Mode": "Ranked"}
        data = match("g2", [("loss", [(MEDUSA, False)], [(CUPID, False)]), ("win", [(MEDUSA, True)], [(MIM, False)])],
                     placement=2)
        self.index.add_match("g2", data, row)
        self.assertEqual(self.index.counts()["matches"], 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM fights WHERE session_id='g2'"), 2)
        self.assertEqual(self.scalar("SELECT mmr FROM matches WHERE session_id='g2'"), -5)
        self.index.add_match("g2", data, row)  # again: replaced, not doubled
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM fights WHERE session_id='g2'"), 2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM matches"), 2)
        self.index.remove_match("g2")
        self.assertEqual(self.index.counts(), {"matches": 1, "fights": 1, "boards": 2, "board_units": 2, "finals": 1})
        self.index.clear()
        self.assertEqual(self.index.counts()["matches"], 0)

    def test_adds_keep_the_index_current(self):
        """The tracker's own writes (stats.csv, a match file, the index) must not look like a change at the next
        start: that would rebuild every time."""
        self.write_stats(("g1", 1, "Ranked"))
        self.write_match("g1", match("g1", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.index.ensure_current()
        self.write_stats(("g1", 1, "Ranked"), ("g2", 3, "Ranked"))
        data = match("g2", [("win", [(MIM, False)], [(CUPID, False)])], placement=3)
        self.write_match("g2", data)
        self.index.add_match("g2", data, {"Placement": 3, "SessionId": "g2", "Mode": "Ranked",
                                          "Timestamp": "2026-12-02"})
        self.assertTrue(self.index.is_current())
        self.assertFalse(self.index.ensure_current().rebuilt)

    def test_signature_is_left_alone_before_the_first_check(self):
        self.write_stats(("g1", 1, "Ranked"))
        self.write_match("g1", match("g1", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.index.add_match("g1", match("g1", [("win", [(MIM, False)], [(CUPID, False)])]), None)
        self.assertFalse(self.index.is_current())  # a start-up check still has to rebuild
        self.assertTrue(self.index.ensure_current().rebuilt)

    def test_a_bad_match_is_refused(self):
        with self.assertRaises(ValueError):
            self.index.add_match("x", {"nothing": 1})
        self.assertEqual(self.index.counts()["matches"], 0)


class TestQueries(IndexTestCase):
    def setUp(self):
        super().setUp()
        self.write_stats(("g1", 1, "Ranked"), ("g2", 5, "Ranked"), ("g3", 3, "Practice"), ("g4", 2, "Ranked"))
        # g1: Mim in both fights (twice on the board in the second: counted once), Medusa in the first; Mim on the
        # final board
        self.write_match("g1", match("g1", [("win", [(MIM, False), (MEDUSA, False)], [(CUPID, False)]),
                                            ("loss", [(MIM, True), (MIM, False)], [(CUPID, False)])]))
        self.write_match("g2", match("g2", [("loss", [(MEDUSA, False)], [(MIM, False)]),
                                            ("draw", [(MEDUSA, False)], [(CUPID, False)])], placement=5))
        self.write_match("g3", match("g3", [("win", [(MIM, False)], [(CUPID, False)])], placement=3, mode="Practice"))
        self.write_match("g4", match("g4", [("win", [("MadMim", False)], [("Cupid", False)]),
                                            (None, [("MadMim", False)], [("Cupid", False)])], placement=2,
                                     board_format=None))
        self.write_match("orphan", match("orphan", [("win", [(MIM, False)], [(CUPID, False)])]))
        self.index.rebuild()

    def by_unit(self, rows):
        return {row["unit"]: row for row in rows}

    def test_fight_results_by_unit(self):
        rows = self.by_unit(self.index.fight_results_by_unit())
        # Mim: g1 (win, loss), g4 (win; the second fight has no result). Not g3 (practice), not the orphan.
        self.assertEqual({k: rows["Mad Mim"][k] for k in ("fights", "wins", "losses", "draws")},
                         {"fights": 3, "wins": 2, "losses": 1, "draws": 0})
        self.assertAlmostEqual(rows["Mad Mim"]["win_rate"], 2 / 3)
        self.assertEqual({k: rows["Medusa"][k] for k in ("fights", "wins", "losses", "draws")},
                         {"fights": 3, "wins": 1, "losses": 1, "draws": 1})
        self.assertAlmostEqual(rows["Medusa"]["win_rate"], 0.5)  # draws aren't in the rate
        self.assertNotIn("Cupid", rows)  # opponents' boards aren't counted

    def test_fight_results_filters(self):
        self.assertEqual(self.index.fight_results_by_unit("Mad Mim", mode="Practice")[0]["fights"], 1)
        self.assertEqual(self.index.fight_results_by_unit("Mad Mim", min_board_format=2)[0]["fights"], 2)
        self.assertEqual(self.index.fight_results_by_unit("Mad Mim", golden=True)[0]["fights"], 1)
        self.assertEqual(self.index.fight_results_by_unit("Mad Mim", start="2026-12-02", end="2026-12-02"), [])
        self.assertEqual(self.index.fight_results_by_unit("Nobody"), [])

    def test_endgame_by_unit(self):
        rows = self.by_unit(self.index.endgame_by_unit())
        # final boards: g1 {Mim, Mim golden} (counted once), g2 {Medusa}, g4 {Mim}; g3 is practice
        self.assertEqual(rows["Mad Mim"]["games"], 2)
        self.assertAlmostEqual(rows["Mad Mim"]["avp"], 1.5)
        self.assertEqual((rows["Mad Mim"]["top4"], rows["Mad Mim"]["wins"]), (2, 1))
        self.assertEqual((rows["Medusa"]["games"], rows["Medusa"]["avp"]), (1, 5))
        self.assertEqual(rows["Medusa"]["top4"], 0)
        self.assertEqual(self.index.endgame_by_unit("Mad Mim", min_board_format=2)[0]["games"], 1)

    def test_games_with_unit_on_final_board(self):
        games = self.index.games_with_unit_on_final_board("Mad Mim")
        self.assertEqual([(g["session_id"], g["placement"]) for g in games], [("g1", 1), ("g4", 2)])
        self.assertEqual(self.index.games_with_unit_on_final_board("Cupid"), [])

    def test_deleted_matches_leave_the_queries(self):
        self.index.remove_match("g1")
        self.assertEqual(self.index.fight_results_by_unit("Mad Mim")[0]["fights"], 1)

    def test_uncounted_modes_match_stats(self):
        self.assertEqual(history_index.UNCOUNTED_MODES, tuple(stats.UNCOUNTED_MODES))
        self.assertEqual(history_index.GROUP_MODES, tuple(stats.GROUP_MODES))


class TestMatchBackup(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="match-backup-test-"))
        self.matches, self.backups = self.folder / "matches", self.folder / "backups"
        self.matches.mkdir()
        self.backups.mkdir()
        self.addCleanup(shutil.rmtree, self.folder, True)
        (self.matches / "a.json").write_text("{}")
        (self.matches / "b.json").write_text('{"x": 1}')
        (self.matches / "c.tmp").write_text("not a match")

    def test_daily_zip(self):
        zip_path = match_backup.backup_matches(matches_dir=self.matches, backup_dir=self.backups)
        self.assertEqual(zip_path.name, f"matches_{date.today():%Y-%m-%d}.zip")
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(sorted(archive.namelist()), ["a.json", "b.json"])
            self.assertEqual(archive.read("b.json"), b'{"x": 1}')
        self.assertEqual([p.name for p in self.backups.iterdir()], [zip_path.name])  # no temp file left
        (self.matches / "d.json").write_text("{}")
        self.assertIsNone(match_backup.backup_matches(matches_dir=self.matches, backup_dir=self.backups))  # once a day
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(len(archive.namelist()), 2)
        match_backup.backup_matches(force=True, matches_dir=self.matches, backup_dir=self.backups)
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(len(archive.namelist()), 3)

    def test_retention_keeps_the_newest_seven(self):
        for days_ago in range(1, 11):
            (self.backups / f"matches_{date.today() - timedelta(days=days_ago):%Y-%m-%d}.zip").write_bytes(b"x")
        (self.backups / "backup_2026-01-01.csv").write_text("stats")  # the stats backups are not ours to prune
        match_backup.backup_matches(matches_dir=self.matches, backup_dir=self.backups)
        zips = sorted(p.name for p in self.backups.glob("matches_*.zip"))
        self.assertEqual(len(zips), 7)
        self.assertEqual(zips[-1], f"matches_{date.today():%Y-%m-%d}.zip")
        self.assertEqual(zips[0], f"matches_{date.today() - timedelta(days=6):%Y-%m-%d}.zip")
        self.assertTrue((self.backups / "backup_2026-01-01.csv").exists())

    def test_nothing_to_back_up(self):
        for file in self.matches.iterdir():
            file.unlink()
        self.assertIsNone(match_backup.backup_matches(matches_dir=self.matches, backup_dir=self.backups))
        self.assertEqual(list(self.backups.iterdir()), [])


class TestPlayerStatsHooks(unittest.TestCase):
    """PlayerStats keeps the real (test) APPDATA folder's index and match files in step."""

    def setUp(self):
        history_index.default_index().close()  # (an earlier test may have it open, and Windows then won't delete it)
        for path in (paths.statsfile, paths.sbbtracker_folder / history_index.DB_NAME):
            if path.exists():
                path.unlink()
        for file in paths.matches_dir.glob("*"):
            file.unlink()
        self.addCleanup(self.clean)

    def clean(self):
        history_index.default_index().close()
        for file in paths.matches_dir.glob("*"):
            file.unlink()
        for path in paths.backup_dir.glob("matches_*.zip"):
            path.unlink()

    def play(self, player_stats, session_id, placement):
        self.assertTrue(player_stats.update_stats("Loki", "Loki", str(placement), "5", session_id, mode="Ranked"))
        player_stats.save_match_info(match(session_id, [("win", [(MIM, False)], [(CUPID, False)])],
                                           placement=placement, me="Me"), session_id)

    def test_game_saved_then_deleted(self):
        player_stats = stats.PlayerStats()
        self.play(player_stats, "s1", 2)
        self.play(player_stats, "s2", 4)
        index = history_index.default_index()
        index.ensure_current()
        self.assertEqual(index.counts()["matches"], 2)
        self.assertTrue(index.is_current())
        self.assertEqual(index.endgame_by_unit("Mad Mim")[0]["games"], 2)
        player_stats.delete_entry(0)  # the oldest row
        self.assertFalse((paths.matches_dir / "s1.json").exists())
        self.assertTrue((paths.matches_dir / "s2.json").exists())
        self.assertEqual(index.counts()["matches"], 1)
        player_stats.save()  # (the window saves after a delete)
        self.assertTrue(index.is_current())
        # restarting finds nothing to rebuild
        history_index.default_index().close()
        self.assertFalse(history_index.default_index().ensure_current().rebuilt)

    def test_deleting_everything_backs_up_the_match_files_first(self):
        player_stats = stats.PlayerStats()
        self.play(player_stats, "s1", 2)
        player_stats.delete()
        self.assertEqual(list(paths.matches_dir.glob("*.json")), [])
        zips = list(paths.backup_dir.glob("matches_*.zip"))
        self.assertEqual(len(zips), 1)
        with zipfile.ZipFile(zips[0]) as archive:
            self.assertEqual(archive.namelist(), ["s1.json"])
        self.assertEqual(history_index.default_index().counts()["matches"], 0)

    def test_a_broken_index_never_stops_a_save(self):
        (paths.sbbtracker_folder / history_index.DB_NAME).mkdir()  # a folder where the file should be
        try:
            player_stats = stats.PlayerStats()
            self.play(player_stats, "s1", 2)
            self.assertTrue((paths.matches_dir / "s1.json").exists())
        finally:
            (paths.sbbtracker_folder / history_index.DB_NAME).rmdir()


if __name__ == "__main__":
    unittest.main()
