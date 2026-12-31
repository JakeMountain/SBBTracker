"""Following Player.log over a whole session: game restarts, reattaching, and input that used to end the thread."""
import tests  # noqa: F401  (isolates APPDATA first)

import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from sbbtracker.parsers import log_parser

ME, THEM, OTHER = "AAAAAAAAAA", "BBBBBBBBBB", "CCCCCCCCCC"


def recv(text):
    return f"[RECV] @0 {text}\n"


def who(player_id, me=False):
    return f"{player_id}{'<U>' if me else '   '}=='Name of {player_id}'=={'glg' if me else 'bot'}-{player_id} "


def player(player_id, health=40, me=False, event="ActionAddPlayer", extra=""):
    return recv(f"[{event}] {who(player_id, me)}Health:{health} Gold:3 XP:1 Level:2 Place:1 Gwen<12> {extra}".rstrip())


def card(player_id, name, zone, slot, stats="3/4"):
    return recv(f"[ActionCreateCard] {name}<77> {player_id}   :{zone}[{slot}] {stats} Cost:2 Subtypes:good,dragon "
                f"Flags: Counter:0")


def new_game(session):
    return recv(f"[ActionConnectionInfo] SessionId:{session} BuildId:1")


def game(session, finished=True, stray_card=""):
    lines = [
        "REQUEST MATCHMAKER FOR Normal\n",
        new_game(session),
        player(ME, me=True), player(THEM),
        recv(f"[ActionEnterShopPhase] {who(ME, True)}--> {who(THEM)}Round:1"),
        recv(f"[ActionModifyGold] {ME}"),
        recv(f"[ActionEnterBrawlPhase] {who(ME, True)}--> {who(THEM)}"),
        card(ME, "Gwen", "Hero", 0, "0/40"), card(ME, "BabyDragon", "Char", 0), card(ME, "BabyDragon", "Char", 1),
        card(THEM, "Gwen", "Hero", 0, "0/40"), card(THEM, "BabyDragon", "Char", 0),
        stray_card,
        recv("[ActionAttack] something"),
        recv("[ActionBrawlComplete] done"),
        recv("[ActionUpdateTurnTimer] 30"),
        player(ME, 35, me=True), player(THEM, 40),
    ]
    if finished:
        lines.append(player(ME, 0, me=True, event="ActionEnterResultsPhase", extra="Rank:-25 Placement:5"))
    return "".join(lines)


class Follower:
    """log_parser.run on a thread, against a log and offset file of its own."""

    def __init__(self, text=""):
        self.folder = Path(tempfile.mkdtemp(prefix="sbbtracker-follow-"))
        self.log = self.folder.joinpath("Player.log")
        self.offset_file = self.folder.joinpath("logfile.offset")
        self.log.write_text(text)
        self.updates = queue.Queue()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=log_parser.run, daemon=True,
                                       args=(self.updates, str(self.log), self.offset_file, self.stop))
        self.thread.start()

    def read(self, wait=0.8):
        """Everything the parser reports until it has been quiet for `wait` seconds."""
        got = []
        while True:
            try:
                got.append(self.updates.get(timeout=wait))
            except queue.Empty:
                return got

    def games(self, wait=0.8):
        return [update.state.session_id for update in self.read(wait) if update.job == log_parser.JOB_NEWGAME]

    def append(self, text):
        with open(self.log, "a") as file:
            file.write(text)

    def restart_game(self, text):
        """What the game does when it launches: the old log becomes Player-prev.log and a new one is started."""
        os.replace(self.log, self.folder.joinpath("Player-prev.log"))
        self.log.write_text(text)

    def close(self):
        self.stop.set()
        self.thread.join(5)


class FollowTestCase(unittest.TestCase):
    def follow(self, text=""):
        follower = Follower(text)
        self.addCleanup(follower.close)
        return follower


class WholeGameTest(FollowTestCase):
    def test_a_game_is_reported_start_to_finish(self):
        follower = self.follow(game("aaaa"))
        updates = follower.read()
        jobs = [update.job for update in updates]
        for job in (log_parser.JOB_MATCHMAKING, log_parser.JOB_NEWGAME, log_parser.JOB_ROUNDINFO,
                    log_parser.JOB_BOARDINFO, log_parser.JOB_ENDCOMBAT, log_parser.JOB_ENDGAME):
            self.assertEqual(jobs.count(job), 1, job)
        self.assertEqual(jobs.count(log_parser.JOB_PLAYERINFO), 4)
        boards = next(update.state for update in updates if update.job == log_parser.JOB_BOARDINFO)
        self.assertEqual({pid: [c.zone for c in cards] for pid, cards in boards.items()},
                         {ME: ["Hero", "Char", "Char"], THEM: ["Hero", "Char"]})
        end = next(update.state for update in updates if update.job == log_parser.JOB_ENDGAME)
        self.assertEqual((end.place, end.mmr, end.health), ("5", "-25", 0))


class GameRestartTest(FollowTestCase):
    def test_new_log_after_the_game_restarts_is_followed(self):
        """The new log is a different, smaller file. The saved offset pointed past its end, so nothing was read
        until the user pressed Reattach (or the new log outgrew the old one)."""
        follower = self.follow("startup line\n" * 2000 + game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa"])
        follower.restart_game("new launch\n" + game("bbbb"))
        self.assertEqual(follower.games(), ["bbbb"])
        follower.append(game("bbbb"))
        self.assertEqual(follower.games(), ["bbbb-1"])

    def test_new_log_bigger_than_the_old_offset_is_read_from_its_start(self):
        follower = self.follow(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa"])
        follower.restart_game("startup line\n" * 2000 + game("bbbb") + game("bbbb"))
        self.assertEqual(follower.games(), ["bbbb", "bbbb-1"])

    def test_log_truncated_in_place_is_read_from_its_start(self):
        follower = self.follow("startup line\n" * 2000 + game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa"])
        follower.log.write_text(game("bbbb"))
        self.assertEqual(follower.games(), ["bbbb"])

    def test_tracker_started_after_the_game_restarted(self):
        first = self.follow("startup line\n" * 2000 + game("aaaa"))
        self.assertEqual(first.games(), ["aaaa"])
        first.close()
        first.restart_game(game("bbbb") + game("bbbb", finished=False))
        second = Follower.__new__(Follower)  # a new tracker run on the same log and offset file
        second.__dict__.update(folder=first.folder, log=first.log, offset_file=first.offset_file,
                               updates=queue.Queue(), stop=threading.Event())
        second.thread = threading.Thread(target=log_parser.run, daemon=True,
                                         args=(second.updates, str(second.log), second.offset_file, second.stop))
        second.thread.start()
        self.addCleanup(second.close)
        self.assertEqual(second.games(), ["bbbb", "bbbb-1"])


class GameRestartWithoutConsoleTest(GameRestartTest):
    """The same, as the installed tracker runs: a windowed program has no console, so sys.stderr is None. pygtail
    writes a warning there when it finds a new log, and that raised on every pass: the tracker stopped following
    the game after each game launch until Reattach (which deletes the offset file) was pressed."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.multiple("sys", stderr=None, stdout=None)
        patcher.start()
        self.addCleanup(patcher.stop)


class ReattachTest(FollowTestCase):
    def test_reattaching_keeps_each_games_id(self):
        """Reattach deletes the offset file so the log is read again. The games must get the ids they had the
        first time, or every one of them is added to the match history a second time."""
        follower = self.follow(game("aaaa") + game("aaaa") + game("aaaa"))
        first = follower.games()
        self.assertEqual(first, ["aaaa", "aaaa-1", "aaaa-2"])
        os.remove(follower.offset_file)
        self.assertEqual(follower.games(), first)
        os.remove(follower.offset_file)
        self.assertEqual(follower.games(), first)


class SurvivalTest(FollowTestCase):
    def test_card_of_a_player_outside_the_fight_does_not_end_the_thread(self):
        follower = self.follow(game("aaaa", stray_card=card(OTHER, "BabyDragon", "Char", 0)))
        updates = follower.read()
        boards = next(update.state for update in updates if update.job == log_parser.JOB_BOARDINFO)
        self.assertEqual(set(boards), {ME, THEM})
        self.assertTrue(follower.thread.is_alive())
        follower.append(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa-1"])

    def test_unreadable_offset_file_is_replaced(self):
        follower = self.follow(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa"])
        follower.offset_file.write_text("12345\n")  # cut short: pygtail can't parse it
        follower.append(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa", "aaaa-1"])  # read again from the start, same ids
        self.assertTrue(follower.thread.is_alive())

    def test_log_that_disappears_and_comes_back(self):
        follower = self.follow(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa"])
        os.remove(follower.log)
        self.assertEqual(follower.games(0.5), [])
        follower.log.write_text(game("bbbb"))
        self.assertEqual(follower.games(3), ["bbbb"])
        self.assertTrue(follower.thread.is_alive())

    def test_half_written_line_is_read_once_it_is_complete(self):
        text = game("aaaa")
        follower = self.follow(text[:-20])
        self.assertNotIn(log_parser.JOB_ENDGAME, [update.job for update in follower.read()])
        follower.append(text[-20:])
        self.assertEqual([update.job for update in follower.read()], [log_parser.JOB_ENDGAME])


class RetryTest(FollowTestCase):
    """A pass over the log that fails is tried again. The retry must not read games twice under new ids."""

    def test_position_that_cannot_be_saved_does_not_repeat_or_renumber_games(self):
        with mock.patch.object(log_parser.Pygtail, "update_offset_file", side_effect=PermissionError("in use")):
            follower = self.follow(game("aaaa"))
            first = follower.read()
            follower.append(game("aaaa"))
            second = follower.read()
        for updates, game_id in ((first, "aaaa"), (second, "aaaa-1")):
            jobs = [update.job for update in updates]
            self.assertEqual([u.state.session_id for u in updates if u.job == log_parser.JOB_NEWGAME], [game_id])
            self.assertEqual(jobs.count(log_parser.JOB_ENDGAME), 1)
            self.assertEqual(jobs.count(log_parser.JOB_BOARDINFO), 1)
        follower.append(game("aaaa"))  # the position can be saved again
        self.assertEqual(follower.games(), ["aaaa-2"])

    def test_error_part_way_through_a_pass_keeps_game_ids(self):
        real_parse = log_parser.parse
        armed, failures = [], []

        def failing_parse(ifs, *args):
            for count, action in enumerate(real_parse(ifs, *args)):
                if armed and count == 6 and not failures:
                    failures.append(count)
                    raise OSError("the log could not be read")
                yield action
        with mock.patch.object(log_parser, "parse", failing_parse):
            follower = self.follow(game("aaaa"))
            self.assertEqual(follower.games(), ["aaaa"])
            armed.append(True)
            follower.append(game("aaaa"))  # fails part way through, after this game's start has been reported
            updates = follower.read(wait=2.5)
        self.assertEqual(failures, [6])
        # the game is read again from its beginning under the same id (it used to come back as "aaaa-2")
        self.assertEqual({u.state.session_id for u in updates if u.job == log_parser.JOB_NEWGAME}, {"aaaa-1"})
        self.assertEqual([u.job for u in updates].count(log_parser.JOB_ENDGAME), 1)
        follower.append(game("aaaa"))
        self.assertEqual(follower.games(), ["aaaa-2"])

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "needs /proc to see open files")
    def test_log_is_not_held_open_while_waiting_to_retry(self):
        """On Windows the game can't replace a Player.log that the tracker holds open."""
        def failing_parse(ifs, *args):
            next(ifs)
            raise OSError("the log could not be read")

        def log_is_open(log):
            for fd in os.listdir("/proc/self/fd"):
                try:
                    if os.readlink(f"/proc/self/fd/{fd}") == str(log):
                        return True
                except OSError:
                    pass
            return False
        import time
        with mock.patch.object(log_parser, "parse", failing_parse):
            follower = self.follow(game("aaaa"))
            time.sleep(0.3)
            samples = []
            for _ in range(40):
                samples.append(log_is_open(follower.log))
                time.sleep(0.05)
        self.assertLess(sum(samples), 8, "the log stayed open between retries")


class NextGameTest(FollowTestCase):
    def test_game_after_one_left_in_the_shop_phase_reports_its_players(self):
        left_in_shop = "".join([
            "REQUEST MATCHMAKER FOR Normal\n", new_game("aaaa"), player(ME, me=True), player(THEM),
            recv(f"[ActionEnterShopPhase] {who(ME, True)}--> {who(THEM)}Round:1"),
            recv(f"[ActionModifyGold] {ME}"),
        ])
        follower = self.follow(left_in_shop + game("aaaa"))
        updates = follower.read()
        second_game = updates[[u.job for u in updates].index(log_parser.JOB_NEWGAME, 2):]
        jobs = [update.job for update in second_game]
        self.assertEqual(jobs.count(log_parser.JOB_PLAYERINFO), 4)
        self.assertLess(jobs.index(log_parser.JOB_PLAYERINFO), jobs.index(log_parser.JOB_ROUNDINFO))


class SkippedLineLoggingTest(unittest.TestCase):
    def test_a_flood_of_unreadable_lines_is_logged_a_few_times_only(self):
        import io
        log_parser._error_counts.clear()
        bad = "[RECV] @0 [ActionAddPlayer] garbage that cannot be parsed\n"
        with self.assertLogs(log_parser.logger, level="ERROR") as logs:
            self.assertEqual(list(log_parser.parse(io.StringIO(bad * 500))), [])
        self.assertLessEqual(len(logs.records), log_parser.MAX_LOGGED_ERRORS + 1)


if __name__ == "__main__":
    unittest.main()
