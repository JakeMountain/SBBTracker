import tests  # noqa: F401  (isolates APPDATA first)

import os
import random
import shutil
import struct
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from sbbtracker import history_index, paths, record_import, stats
from sbbtracker.parsers import record_parser

# Record files are built here, never copied from a real game: real ones hold players' names and account ids.
FAKE_NAMES = {"Me", "Alice", "Bob", "Carol", "Dave", "Erin", "Frank", "Grace"}
ME = "A" * 32
OPPONENTS = [f"{chr(ord('B') + i)}" * 32 for i in range(7)]
GEPPETTO, MERLIN, GWEN, LOKI, MASK, TUTORIAL_HERO = 51, 56, 67, 75, 78, 414
SESSION = "0123456789abcdef" * 3
OPTIONS = {"track_sbb99": False, "track_practice": False, "matchmaking_only": False}
ALL_OPTIONS = {"track_sbb99": True, "track_practice": True, "matchmaking_only": False}


def string(text):
    return struct.pack("<i", len(text)) + text.encode("utf-16-le")


def action(action_id, payload, timestamp=0):
    return struct.pack("<Hq", action_id, timestamp) + payload


def player_block(player_id, name, hero, health=40, place=1, level=2):
    return (struct.pack("<8i", health, 2, 0, 3, level, place, 0, 0) + struct.pack("<H", 0x7FFF)
            + string(player_id) + string(name) + b"\x01" + uuid.uuid4().bytes + struct.pack("<i", hero))


def connection_info(session=SESSION):
    return action(0x01, string(session) + string("0.74.16|Atlantis") + string("0.0.0.0")
                  + string("cardFile_1667806682820_set1only"))


def add_player(player_id, name, hero, **kwargs):
    return action(0x02, player_block(player_id, name, hero, **kwargs))


def results(hero, placement, mmr, player_id=ME, name="Me"):
    return action(0x13, player_block(player_id, name, hero, health=0, place=placement)
                  + struct.pack("<8i", 0, placement, 40, mmr, 0, 0, 0, 0))


def noise(rng, size=400):
    """Bytes standing in for the actions that aren't read (cards, fx, ...), full of 0x02 0x00 and 0x13 0x00 pairs
    and a player's id, as real cards are."""
    body = bytearray()
    while len(body) < size:
        body += rng.choice([b"\x02\x00\x00\x00", b"\x13\x00", b"\x00" * 9, b"\x01\x01\x01", string(ME),
                            bytes(rng.randrange(256) for _ in range(rng.randrange(1, 20)))])
    return action(0x0B, bytes(body))


def record_file(start_hero=MASK, end_hero=GWEN, placement=3, mmr=25, opponents=None, session=SESSION,
                transport="0.16.9", finished=True, seed=1):
    rng = random.Random(seed)
    names = sorted(FAKE_NAMES - {"Me"})
    opponents = OPPONENTS if opponents is None else opponents
    data = (f"ClientVersion:[0.74.16]|TransportVersion:[{transport}]|"
            f"CardDatabaseVersion:[cardFile_1667806682820_set1only]\n").encode("ascii")
    data += connection_info(session) + noise(rng)
    for round_number in range(3):
        data += add_player(ME, "Me", start_hero if round_number < 2 else end_hero, place=2)
        for i, player_id in enumerate(opponents):
            data += add_player(player_id, names[i % len(names)], LOKI, place=i + 1) + noise(rng, 50)
        data += noise(rng)
    if finished:
        data += results(end_hero, placement, mmr) + noise(rng, 200)
    return data


class RecordParserTest(unittest.TestCase):
    def test_reads_a_game(self):
        game = record_parser.parse(record_file())
        self.assertEqual(game.client_version, "0.74.16")
        self.assertEqual(game.session_ids, [SESSION])
        self.assertEqual(game.build_id, "0.74.16|Atlantis")
        self.assertEqual(game.my_id, ME)
        self.assertEqual((game.starting_hero, game.ending_hero, game.placement, game.mmr), (MASK, GWEN, 3, 25))
        self.assertEqual(len(game.players), 8)
        self.assertTrue(game.finished)
        self.assertFalse(game.bot_game)

    def test_the_fixture_only_holds_fake_names(self):
        for data in (record_file(), record_file(opponents=[f"bot-{i}" for i in range(1, 8)])):
            game = record_parser.parse(data)
            self.assertLessEqual(set(game.players.values()), FAKE_NAMES)
            self.assertLessEqual({player_id for player_id in game.players if not player_id.startswith("bot-")},
                                 {ME, *OPPONENTS})

    def test_a_negative_mmr_change(self):
        self.assertEqual(record_parser.parse(record_file(placement=7, mmr=-67)).mmr, -67)

    def test_an_unfinished_game(self):
        game = record_parser.parse(record_file(finished=False))
        self.assertFalse(game.finished)
        self.assertEqual(game.session_id, SESSION)

    def test_a_cut_off_file(self):
        data = record_file()
        game = record_parser.parse(data[:len(data) // 2])
        self.assertFalse(game.finished)

    def test_another_transport_version_is_refused(self):
        with self.assertRaises(record_parser.UnsupportedVersion):
            record_parser.parse(record_file(transport="0.17.0"))

    def test_no_preamble(self):
        with self.assertRaises(record_parser.RecordFileError):
            record_parser.parse(record_file()[record_file().index(b"\n") + 1:])
        with self.assertRaises(record_parser.RecordFileError):
            record_parser.parse(b"")

    def test_session_id_from_the_first_bytes(self):
        self.assertEqual(record_parser.read_session_id(record_file()[:record_parser.HEAD_SIZE]), SESSION)
        # the original servers' ids were GUIDs
        guid = "3c1b5a81-c7ba-f9f9-985b-82e7d1670000"
        self.assertEqual(record_parser.read_session_id(record_file(session=guid)), guid)


class GameModeTest(unittest.TestCase):
    def mode(self, **kwargs):
        return record_import.game_mode(record_parser.parse(record_file(**kwargs)))

    def test_modes(self):
        bots = [f"bot-{i}" for i in range(1, 8)]
        self.assertEqual(self.mode(opponents=bots, mmr=0), stats.PRACTICE_MODE)
        # a ranked lobby with a bot or two filling in
        self.assertEqual(self.mode(opponents=bots[:2] + OPPONENTS[2:], mmr=-52), "Ranked")
        self.assertEqual(self.mode(mmr=25), "Ranked")
        self.assertEqual(self.mode(mmr=0), stats.UNKNOWN_MODE)
        many = [f"{i:032X}" for i in range(20)]
        self.assertEqual(self.mode(opponents=many, placement=15, mmr=0), "SBB99")


class RecordFolder(unittest.TestCase):
    """A folder of synthetic record files, and a memory file, in a temp folder."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.memory_path = self.folder / "memory.json"
        self.now = datetime(2026, 12, 8, 12, 0)

    def write(self, name, data, time):
        path = self.folder / f"record_{name}.txt"
        path.write_bytes(data)
        os.utime(path, (time.timestamp(), time.timestamp()))
        return path

    def find(self, **kwargs):
        memory = record_import.load_memory(self.memory_path)
        return record_import.find_games(self.folder, memory, now=self.now, **kwargs)


class FindGamesTest(RecordFolder):
    def test_ids_are_numbered_per_launch_in_time_order(self):
        t = datetime(2026, 12, 7, 20, 0)
        self.write("c", record_file(seed=3), t + timedelta(hours=2))
        self.write("a", record_file(seed=1), t)
        self.write("b", record_file(seed=2), t + timedelta(hours=1))
        self.write("d", record_file(session="fedcba9876543210" * 3), t + timedelta(minutes=30))
        ids = {game.file: game.match_id for game in self.find()}
        self.assertEqual(ids, {"record_a.txt": SESSION, "record_b.txt": f"{SESSION}-1",
                               "record_c.txt": f"{SESSION}-2", "record_d.txt": "fedcba9876543210" * 3})

    def test_unfinished_and_unreadable_files(self):
        self.write("old", record_file(finished=False), self.now - timedelta(days=2))
        self.write("recent", record_file(finished=False), self.now - timedelta(minutes=5))
        self.write("other", record_file(transport="0.17.0"), self.now - timedelta(days=3))
        self.write("junk", b"not a record file", self.now - timedelta(days=3))
        outcomes = {game.file: game.outcome for game in self.find()}
        self.assertEqual(outcomes, {"record_old.txt": record_import.UNFINISHED,
                                    "record_recent.txt": None,  # maybe still being played: looked at again
                                    "record_other.txt": record_import.UNREADABLE,
                                    "record_junk.txt": record_import.UNREADABLE})

    def test_tutorial_is_left_out(self):
        self.write("t", record_file(start_hero=TUTORIAL_HERO, end_hero=TUTORIAL_HERO,
                                    opponents=[f"bot-{i}" for i in range(1, 8)], placement=8, mmr=0),
                   self.now - timedelta(days=1))
        self.assertEqual([game.outcome for game in self.find()], [record_import.TUTORIAL])

    def test_the_current_launch_is_left_to_the_log_reader(self):
        self.write("a", record_file(), self.now - timedelta(hours=3))
        self.write("b", record_file(session="fedcba9876543210" * 3), self.now - timedelta(hours=2))
        self.write("c", record_file(seed=2), self.now - timedelta(hours=1))
        found = self.find(current_session=SESSION)
        self.assertEqual([game.file for game in found], ["record_b.txt"])

    def test_current_launch_session_from_the_log(self):
        log = self.folder / "Player.log"
        log.write_bytes(b"noise\n[RECV] @0 [ActionConnectionInfo] SessionId:" + SESSION.encode() +
                        b" BuildId:0.74.16|Atlantis\n")
        self.assertEqual(record_import.current_launch_session(log), SESSION)
        self.assertIsNone(record_import.current_launch_session(self.folder / "missing.log"))


def history(rows):
    df = pd.DataFrame(rows, columns=stats.stats_columns)
    return stats.normalize_types(df).reset_index(drop=True)


def row(start, end, placement, timestamp, mmr, session_id, mode="Ranked"):
    return [start, end, placement, timestamp, mmr, session_id, mode, ""]


def found_game(start="Mask", end="Gwen", placement=3, mmr=25, match_id=SESSION, time=datetime(2026, 12, 7, 22, 0),
               mode="Ranked", file="record_x.txt"):
    session = match_id.split("-")[0]
    return record_import.FoundGame(file, time, match_id, session, start, end, placement, mmr, mode)


class DedupeTest(unittest.TestCase):
    def test_same_id_and_result(self):
        df = history([row("Mask", "Gwen", 3, "2026-12-07", 25, f"{SESSION}-1")])
        self.assertEqual(record_import.is_duplicate(df, found_game(match_id=f"{SESSION}-1")), 0)

    def test_same_id_other_result_is_another_game(self):
        """The tracker numbered the launch differently (seen on a real machine): the id is taken by another game.
        That game is added under a different id."""
        df = history([row("Loki", "Loki", 8, "2026-12-07", -79, f"{SESSION}-1")])
        game = found_game(match_id=f"{SESSION}-1")
        self.assertIsNone(record_import.is_duplicate(df, game))
        merged, outcomes, added = record_import.merge(df, [game], OPTIONS)
        self.assertEqual(added, [f"{SESSION}-1-record"])
        self.assertEqual(len(merged), 2)

    def test_same_result_in_the_same_launch_with_another_number(self):
        df = history([row("Mask", "Gwen", 3, "2026-12-07", 25, f"{SESSION}-2")])
        self.assertEqual(record_import.is_duplicate(df, found_game(match_id=f"{SESSION}-1")), 0)
        # a game just after midnight is still the same game
        self.assertEqual(record_import.is_duplicate(df, found_game(match_id=SESSION,
                                                                   time=datetime(2026, 12, 8, 0, 3))), 0)

    def test_same_result_in_another_launch_is_another_game(self):
        df = history([row("Mask", "Gwen", 3, "2026-12-07", 25, "fedcba9876543210" * 3)])
        self.assertIsNone(record_import.is_duplicate(df, found_game()))

    def test_rows_without_an_id_compare_by_day(self):
        df = history([row("Mask", "Gwen", 3, "2026-12-07", 25, " ")])
        self.assertEqual(record_import.is_duplicate(df, found_game()), 0)
        self.assertIsNone(record_import.is_duplicate(df, found_game(time=datetime(2026, 12, 8, 22, 0))))

    def test_different_result(self):
        df = history([row("Mask", "Gwen", 4, "2026-12-07", 25, SESSION)])
        self.assertIsNone(record_import.is_duplicate(df, found_game()))


class MergeTest(unittest.TestCase):
    def test_new_games_go_in_date_order_and_existing_rows_keep_theirs(self):
        df = history([row("Loki", "Loki", 1, "2026-12-01", 50, "s1"),
                      row("Merlin", "Merlin", 2, "2026-12-05", 25, "s2"),
                      row("Loki", "Loki", 5, "2026-12-09", -20, "s3")])
        games = [found_game(match_id="aa" * 24, time=datetime(2026, 12, 6, 20), file="record_1.txt"),
                 found_game(match_id="bb" * 24, time=datetime(2026, 11, 30, 20), file="record_2.txt"),
                 found_game(match_id="cc" * 24, time=datetime(2026, 12, 6, 18), file="record_3.txt")]
        merged, outcomes, added = record_import.merge(df, games, OPTIONS)
        self.assertEqual(list(merged["SessionId"]), ["bb" * 24, "s1", "s2", "cc" * 24, "aa" * 24, "s3"])
        self.assertEqual(list(merged["Timestamp"]), ["2026-11-30", "2026-12-01", "2026-12-05", "2026-12-06",
                                                     "2026-12-06", "2026-12-09"])
        self.assertEqual(set(outcomes.values()), {record_import.ADDED})

    def test_settings_decide_what_is_saved(self):
        df = history([])
        games = [found_game(mode=stats.PRACTICE_MODE, match_id="aa" * 24, file="p"),
                 found_game(mode="SBB99", match_id="bb" * 24, file="s"),
                 found_game(mode=stats.UNKNOWN_MODE, match_id="cc" * 24, file="u"),
                 found_game(mode="Ranked", match_id="dd" * 24, file="r")]
        _, outcomes, _ = record_import.merge(df, games, OPTIONS)
        self.assertEqual(outcomes, {"p": record_import.NOT_SAVED, "s": record_import.NOT_SAVED,
                                    "u": record_import.ADDED, "r": record_import.ADDED})
        _, outcomes, _ = record_import.merge(df, games, dict(OPTIONS, matchmaking_only=True))
        self.assertEqual(outcomes["u"], record_import.NOT_SAVED)  # maybe a group lobby
        _, outcomes, added = record_import.merge(df, games, ALL_OPTIONS)
        self.assertEqual(len(added), 4)


class AddGamesTest(RecordFolder):
    """The whole path, with PlayerStats on the tests' own APPDATA folder."""

    def setUp(self):
        super().setUp()
        for path in (paths.statsfile, paths.sbbtracker_folder / history_index.DB_NAME):
            if path.exists():
                path.unlink()
        history_index.default_index().close()
        self.addCleanup(history_index.default_index().close)
        self.player_stats = stats.PlayerStats()
        t = datetime(2026, 12, 6, 20, 0)
        bots = [f"bot-{i}" for i in range(1, 8)]
        self.write("1", record_file(start_hero=LOKI, end_hero=LOKI, placement=1, mmr=0, opponents=bots), t)
        self.write("2", record_file(start_hero=MASK, end_hero=GWEN, placement=3, mmr=25, seed=2),
                   t + timedelta(hours=1))
        self.write("3", record_file(start_hero=MERLIN, end_hero=MERLIN, placement=5, mmr=-52, seed=3),
                   t + timedelta(hours=2))

    def add(self, found, options=OPTIONS):
        return record_import.add_games(self.player_stats, found, options, self.memory_path)

    def test_adds_new_games_once(self):
        # the tracker recorded the second game of the launch
        self.player_stats.update_stats("Mask", "Gwen", "3", "25", f"{SESSION}-1", mode="Ranked")
        added = self.add(self.find())
        self.assertEqual(added, [f"{SESSION}-2"])  # the practice game isn't saved with these settings
        self.assertEqual(list(self.player_stats.df["SessionId"]), [f"{SESSION}-1", f"{SESSION}-2"])
        self.assertEqual(self.player_stats.df.iloc[1][["EndingHero", "Placement", "+/-MMR", "Mode"]].tolist(),
                         ["Merlin", 5, -52, "Ranked"])
        # saved, once
        self.assertEqual(len(stats.read_stats_file(paths.statsfile)), 2)
        memory = record_import.load_memory(self.memory_path)
        self.assertEqual(memory["files"], {"record_1.txt": record_import.NOT_SAVED,
                                           "record_2.txt": record_import.DUPLICATE,
                                           "record_3.txt": record_import.ADDED})
        # the next start reads nothing
        self.assertEqual(self.find(), [])

    def test_a_deleted_match_stays_deleted(self):
        self.add(self.find())
        self.player_stats.delete_entry(len(self.player_stats.df) - 1)
        self.assertEqual(self.add(self.find()), [])
        self.assertEqual(len(self.player_stats.df), 1)
        # Reimport (every file) brings it back: that is what it is for
        self.assertEqual(len(self.add(self.find(everything=True))), 1)
        self.assertEqual(self.add(self.find(everything=True)), [])

    def test_practice_games_with_the_setting_on(self):
        added = self.add(self.find(), ALL_OPTIONS)
        self.assertEqual(len(added), 3)
        self.assertEqual(list(self.player_stats.df["Mode"]), [stats.PRACTICE_MODE, "Ranked", "Ranked"])

    def test_unreadable_files_are_read_again_by_a_newer_reader(self):
        self.write("4", record_file(transport="0.17.0"), self.now - timedelta(days=3))
        self.add(self.find())
        self.assertEqual(self.find(), [])
        memory = record_import.load_memory(self.memory_path)
        memory["reader-version"] = record_import.READER_VERSION - 1
        record_import.save_memory(memory, self.memory_path)
        self.assertEqual([game.file for game in self.find()], ["record_4.txt"])

    def test_imported_games_are_in_the_history_index(self):
        index = history_index.default_index()
        index.ensure_current()
        added = self.add(self.find())
        self.assertEqual(len(added), 2)
        self.assertEqual(index.counts()["matches"], 2)
        self.assertTrue(index.is_current())
        stored = index._conn().execute("SELECT session_id, ending_hero, placement, in_history, has_details "
                                       "FROM matches ORDER BY session_id").fetchall()
        stored = [tuple(match) for match in stored]
        self.assertEqual(stored, [(f"{SESSION}-1", "Gwen", 3, 1, 0), (f"{SESSION}-2", "Merlin", 5, 1, 0)])
        # and a restart finds nothing to rebuild
        history_index.default_index().close()
        self.assertFalse(history_index.default_index().ensure_current().rebuilt)

    def test_a_broken_memory_file_means_reading_everything_again(self):
        self.memory_path.write_text("{not json")
        self.assertEqual(len(self.find()), 3)


if __name__ == "__main__":
    unittest.main()
