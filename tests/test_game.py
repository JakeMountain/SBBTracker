"""The game reducer (sbbtracker.game) and the parser state that feeds it, without Qt or threads."""
import tests  # noqa: F401  (isolates APPDATA first)

import dataclasses
import json
import unittest

from sbbtracker import stats
from sbbtracker.game import YOUR_PLAYER_ID, Game
from sbbtracker.parsers import log_parser
from tests.test_fixture_logs import FIXTURES, LOGS, unpack

ME, THEM, OTHER = "Me", "Them", "Other"


def ref(name):
    return name[:10].ljust(10)


def recv(text):
    return f"[RECV] @0 {text}\n"


def who(name, me=False, account=None):
    return f"{ref(name)}{'<U>' if me else '<x>'}=='{name}'=={account or 'acct-' + name} "


def player(name, health=40, me=False, account=None, event="ActionAddPlayer", extra=""):
    return recv(f"[{event}] {who(name, me, account)}Health:{health} Gold:3 XP:1 NextLevelXP:3 Level:2 Place:1 "
                f"Gwen<12> {extra}".rstrip())


def card(name, content, zone, slot, me=False, stats="3/4", event="ActionCreateCard"):
    return recv(f"[{event}] {content}<{abs(hash((name, content, zone, slot))) % 10 ** 8:08d}> "
                f"{ref(name)}{'<U>' if me else '<x>'}:{zone}[{slot}] {stats} Cost:2")


def start(session="aaaa"):
    return recv(f"[ActionConnectionInfo] SessionId:{session} BuildId:1")


def shop(round_number, opponent=THEM):
    return recv(f"[ActionEnterShopPhase] {who(ME, True)}Gwen<12> --> {ref(opponent)}<x> Round:{round_number}")


def brawl(opponent=THEM, account=None):
    return recv(f"[ActionEnterBrawlPhase] {who(ME, True)}Level:2 Gwen<12> --> {who(opponent, account=account)}"
                f"Level:3 Gwen<13>")


def board(opponent=THEM, characters=2):
    return [card(ME, "Gwen", "Hero", 0, me=True, stats="0/40"),
            *[card(ME, "BabyDragon", "Char", slot, me=True) for slot in range(characters)],
            card(opponent, "Gwen", "Hero", 0, stats="0/40"), card(opponent, "BabyDragon", "Char", 0)]


def result(won=True, opponent=THEM, damage=4):
    if won:
        return recv(f"[ActionBrawlComplete] {ref(ME)}<U> --> {damage} --> {ref(opponent)}<x>")
    return recv(f"[ActionBrawlComplete] {ref(opponent)}<x> --> {damage} --> {ref(ME)}<U>")


def fight(round_number, opponent=THEM, won=True, account=None):
    return [shop(round_number, opponent), recv(f"[ActionModifyGold] {ref(ME)}<U> $-2"),
            brawl(opponent, account), *board(opponent), recv("[ActionAttack] a --> Melee!0 --> b"),
            result(won, opponent), recv("[ActionUpdateTurnTimer] Enabled:True Sec:36")]


def results(place=3, health=0):
    return player(ME, health, me=True, event="ActionEnterResultsPhase", extra=f"Rank:-25 Placement:{place}")


def game_lines(session="aaaa", matchmaker="8P_RANKED_Atlantis", opponent_account=None):
    lines = [f"REQUEST MATCHMAKER FOR {matchmaker}\n"] if matchmaker else []
    lines += [start(session), player(ME, me=True), player(THEM, account=opponent_account)]
    lines += fight(1, account=opponent_account) + [player(ME, 36, me=True), player(THEM, 40, account=opponent_account)]
    lines += fight(2, won=False, account=opponent_account) + [player(ME, 30, me=True),
                                                              player(THEM, 40, account=opponent_account)]
    return lines + [results()]


def run(lines, game=None, state=None):
    """Every Emit for these log lines."""
    state = state or log_parser.LogState()
    game = game or Game(tracker_id="tracker", tracker_version="1.0")
    out = []
    for action in log_parser.parse(iter(lines)):
        for update in state.handle(action):
            out.extend(game.apply(update))
    return out


def emitted(out, signal):
    return [emit.args for emit in out if emit.signal == signal]


def match(out):
    """The match_data of each finished game."""
    return [args[3] for args in emitted(out, "stats_update")]


class FixtureTest(unittest.TestCase):
    def test_fixture_games_match_their_summary(self):
        self.assertTrue(LOGS)
        for path in LOGS:
            expected = json.loads(path.with_name(path.name.replace(".log.gz", ".expected.json")).read_text("utf-8"))
            game = Game(tracker_id="tracker", tracker_version="1.0")
            out = [emit for update in log_parser.replay(unpack(path)) for emit in game.apply(update)]
            games = match(out)
            self.assertEqual(len(games), len(expected))
            for data, summary in zip(games, expected):
                self.assertEqual(data["match-id"], summary["game-id"])
                self.assertEqual(data["queue"], summary["queue"])
                self.assertEqual(data["game-mode"], "Ranked")
                self.assertEqual(data["placement"], summary["result"]["place"])
                self.assertEqual((data["player-id"], data["display-name"]), ("Me        ", "Me"))
                self.assertEqual((data["tracker-id"], data["board-format"]), ("tracker", 2))
                self.assertEqual(len(data["players"]), 8)
                self.assertEqual([c["result"] for c in data["combat-info"]],
                                 [f["result"] for f in summary["fights"]])
                self.assertEqual([c["round"] for c in data["combat-info"]],
                                 [f["round"] for f in summary["fights"]])

    def test_every_emit_is_a_log_thread_signal(self):
        from PySide6.QtCore import Signal
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from sbbtracker.windows.main_windows import LogThread
        game = Game()
        out = [emit for update in log_parser.replay(unpack(LOGS[0])) for emit in game.apply(update)]
        names = {emit.signal for emit in out} - {YOUR_PLAYER_ID}
        self.assertGreaterEqual(len(names), 9)
        for name in names:
            self.assertIsInstance(getattr(LogThread, name), Signal, name)


class GameTest(unittest.TestCase):
    def test_a_finished_game(self):
        out = run(game_lines())
        self.assertEqual(emitted(out, "new_game"), [("Normal",)])
        self.assertEqual([args[0] for args in emitted(out, "round_update")], [0, 1, 2])
        self.assertEqual(emitted(out, YOUR_PLAYER_ID)[-1], (ref(ME),))
        [data] = match(out)
        self.assertEqual(data["match-id"], "aaaa")
        self.assertEqual(data["queue"], "8P_RANKED_Atlantis")
        self.assertEqual(data["game-mode"], "Ranked")
        self.assertEqual([(c["round"], c["result"], c["damage"]) for c in data["combat-info"]],
                         [(1, "win", 4), (2, "loss", 4)])
        self.assertEqual(sorted(p["player-id"] for p in data["players"]), [ref(ME), ref(THEM)])
        self.assertEqual(emitted(out, "end_combat")[-1], (True,))

    def test_a_new_game_resets_everything(self):
        game = Game()
        first = run(game_lines("aaaa") + [f"REQUEST MATCHMAKER FOR 100P_SBB99\n"], game)
        self.assertEqual(len(match(first)), 1)
        out = run([start("bbbb"), player(OTHER, me=True)], game)
        self.assertEqual(emitted(out, "new_game"), [("SBB99",)])
        self.assertEqual(emitted(out, "round_update"), [(0,)])
        self.assertEqual((game.round_number, game.combats, game.match_data), (0, [], {}))
        self.assertEqual(game.states.get_ids(), [ref(OTHER)])  # the last game's players are gone
        self.assertEqual(game.session_id, "bbbb")
        self.assertIsNot(game.match_data, match(first)[0])  # (still queued to the UI thread)
        out = run([results(1, 10)], game)
        [data] = match(out)
        self.assertEqual((data["combat-info"], data["game-mode"], data["player-id"]), ([], "SBB99", ref(OTHER)))

    def test_a_reread_game_starts_over(self):
        # Reattach reads the log again from the start: the same game id, and the game must not be counted twice
        game = Game()
        lines = game_lines("aaaa")[:-1]
        run(lines, game, log_parser.LogState())
        out = run(lines + [results()], game, log_parser.LogState())
        [data] = match(out)
        self.assertEqual(data["match-id"], "aaaa")
        self.assertEqual(len(data["combat-info"]), 2)
        self.assertEqual([len(p["healths"]) for p in data["players"]], [3, 3])

    def test_fight_results_attach_to_their_own_fight(self):
        lines = game_lines()[:-1]
        # round 3's boards were never seen (say, a disconnect): its result must not land on round 2's fight
        lines += [shop(3), result(won=True)]
        [data] = match(run(lines + [results(4, 5)]))
        self.assertEqual([(c["round"], c["result"]) for c in data["combat-info"]], [(1, "win"), (2, "loss")])

    def test_a_missing_last_result_comes_from_the_placement(self):
        lines = game_lines()[:-1]
        lines = [line for line in lines if "BrawlComplete" not in line or "--> 4 --> Them" in line]
        [data] = match(run(lines + [results(6, -2)]))
        self.assertEqual(data["combat-info"][-1]["result-source"], "placement")
        self.assertEqual(data["combat-info"][-1]["result"], "loss")

    @staticmethod
    def with_bots(lines, *bots):
        first_round = next(i for i, line in enumerate(lines) if "[ActionEnterShopPhase]" in line)
        return lines[:first_round] + [player(f"Bot{n}", account=f"bot-{n}") for n in bots] + lines[first_round:]

    def test_all_opponents_bots_is_practice(self):
        for matchmaker in ("8P_RANKED_Atlantis", None):
            with self.subTest(matchmaker=matchmaker):
                lines = self.with_bots(game_lines(matchmaker=matchmaker, opponent_account="bot-3"), 1, 2)
                [data] = match(run(lines))
                self.assertEqual(data["game-mode"], stats.PRACTICE_MODE)

    def test_a_ranked_lobby_with_bots_is_ranked(self):
        # the revived server fills ranked lobbies with a bot or two
        [data] = match(run(self.with_bots(game_lines(), 1, 2)))
        self.assertEqual(data["game-mode"], "Ranked")
        self.assertEqual(len(data["players"]), 4)

    def test_no_matchmaker_is_a_group_game(self):
        [data] = match(run(game_lines(matchmaker=None)))
        self.assertEqual(data["game-mode"], stats.GROUP_MODE)
        self.assertNotIn("queue", data)

    def test_an_sbb99_game(self):
        [data] = match(run(game_lines(matchmaker="100P_SBB99")))
        self.assertEqual(data["game-mode"], "SBB99")

    def test_hero_choices_only_before_the_first_round(self):
        choices = recv("[ActionPresentHeroDiscover] Gwen<1>, Evella<2>")
        out = run([start(), choices] + fight(1) + [choices])
        self.assertEqual(emitted(out, "hero_discover"), [(["Gwen", "Evella"],)])

    def test_an_error_keeps_what_was_emitted_before_it(self):
        game = Game()
        run([start()], game)
        broken = log_parser.Update(log_parser.JOB_PLAYERINFO, log_parser.Action(log_parser.process_line(
            player(ME, me=True).split(" ", 2)[2], None)))
        game.states = None  # update_player will fail after player_update went out
        with self.assertLogs(level="ERROR"):
            out = game.apply(broken)
        self.assertEqual([emit.signal for emit in out], ["player_update"])


class BoardEndTest(unittest.TestCase):
    def boards(self, lines):
        state = log_parser.LogState()
        updates = [u for action in log_parser.parse(iter(lines)) for u in state.handle(action)]
        return [u.state for u in updates if u.job == log_parser.JOB_BOARDINFO], updates

    def test_an_unknown_event_mid_board_does_not_cut_it_short(self):
        cards = board(characters=3)
        lines = [start(), player(ME, me=True), player(THEM), brawl(), cards[0],
                 recv("[ActionShopkeeperText] "), recv("[ActionSomethingNew] Whatever<0000abcd>"), *cards[1:3],
                 recv("[ActionPlayVO] x"), *cards[3:], recv("[ActionAttack] a --> Melee!0 --> b")]
        log_parser._unknown_in_board.discard("ActionSomethingNew")
        with self.assertLogs(log_parser.logger, level="WARNING") as logs:
            [boards], _ = self.boards(lines)
        self.assertEqual(len(boards[ref(ME)]), 4)
        self.assertEqual(len(boards[ref(THEM)]), 2)
        self.assertIn("ActionSomethingNew", logs.output[0])

    def test_the_first_fight_event_ends_the_board(self):
        for event in ("[ActionPlayFX] x", "[ActionAttack] a --> Melee!0 --> b", "[ActionDealDamage] a --> 1 --> b"):
            with self.subTest(event=event):
                lines = [start(), brawl(), *board(), recv(event), card(THEM, "Summoned", "Char", 5)]
                [boards], _ = self.boards(lines)
                self.assertEqual([c.content_id for c in boards[ref(THEM)]], ["Gwen", "BabyDragon"])

    def test_a_brawl_complete_ends_the_board_and_is_the_result(self):
        [boards], updates = self.boards([start(), brawl(), *board(), result()])
        self.assertEqual(len(boards[ref(ME)]), 3)
        self.assertEqual([u.job for u in updates][-2:], [log_parser.JOB_BOARDINFO, log_parser.JOB_FIGHTRESULT])

    def test_a_game_event_ends_the_board_and_is_still_handled(self):
        # (a fight cut off: the next round starts while the boards were being read)
        [boards], updates = self.boards([start(), brawl(), *board(), shop(4)])
        self.assertEqual(len(boards[ref(ME)]), 3)
        self.assertEqual(updates[-1].job, log_parser.JOB_ROUNDINFO)


class TypedEventTest(unittest.TestCase):
    def test_a_misspelt_attribute_fails_where_it_is_set(self):
        hero = log_parser.Action(log_parser.process_line(card(ME, "Gwen", "Hero", 0).split(" ", 2)[2], None))
        self.assertIsInstance(hero, log_parser.Card)
        hero.level = 3
        with self.assertRaises(AttributeError):
            hero.levle = 3

    def test_a_missing_field_fails_at_construction(self):
        with self.assertRaises(TypeError):
            log_parser.Card(action_type=log_parser.EVENT_CREATECARD, playerid=ME, content_id="Gwen", zone="Hero")

    def test_each_line_kind_has_its_own_class(self):
        def event(line):
            return log_parser.Action(log_parser.process_line(line.split(" ", 2)[2], None))
        self.assertIsInstance(event(player(ME, me=True)), log_parser.PlayerUpdate)
        self.assertIsInstance(event(results()), log_parser.GameResults)
        self.assertIsInstance(event(brawl()), log_parser.FightStart)
        self.assertIsInstance(event(result()), log_parser.FightResult)
        self.assertIsInstance(event(shop(3)), log_parser.RoundStart)
        self.assertIsInstance(event(start()), log_parser.GameStart)
        self.assertEqual(type(event(recv("[ActionRoll] x"))), log_parser.Event)
        effect = event(recv("[ActionPlayFX] FX_UNIQUE_CAPTAINCROC_SUMMON Aon<0000a001> --> Aon<0000a001>,Cat<0000a002>"))
        self.assertIsInstance(effect, log_parser.CardEffect)
        self.assertEqual((effect.fx, effect.source, effect.targets),
                         ("FX_UNIQUE_CAPTAINCROC_SUMMON", ("Aon", "0000a001"), (("Aon", "0000a001"), ("Cat", "0000a002"))))
        fight_start = event(brawl())
        self.assertEqual(fight_start.levels, {ref(ME): 2, ref(THEM): 3})
        self.assertEqual(fight_start.you, (True, False))
        self.assertEqual(fight_start.glg_ids, ("acct-Me", "acct-Them"))
        fields = {f.name for f in dataclasses.fields(log_parser.Card)}
        self.assertLessEqual({"content_id", "zone", "slot", "cardattack", "cardhealth", "is_golden", "cost",
                              "subtypes", "counter", "playerid", "level", "assumed"}, fields)


class PlayerIdCollisionTest(unittest.TestCase):
    """Two players whose names share their first 10 characters (the log's only key on most lines)."""
    A, B = "SameName10Alpha", "SameName10Beta"

    def lines(self):
        a, b = self.A, self.B
        return [start(),
                player(ME, me=True), player(a, account="acct-a"), player(b, account="acct-b"),
                shop(1, b), brawl(b, account="acct-b"), *board(b), recv("[ActionAttack] x"), result(False, b, 7),
                recv("[ActionUpdateTurnTimer] Enabled:True"),
                player(ME, 33, me=True), player(a, 40, account="acct-a"), player(b, 38, account="acct-b"),
                results(2, 10)]

    def test_each_account_gets_its_own_id(self):
        with self.assertLogs(log_parser.logger, level="WARNING") as logs:
            out = run(self.lines())
        self.assertEqual(len([line for line in logs.output if "same 10 characters" in line]), 1)
        a, b = ref(self.A), ref(self.B) + "#2"
        [data] = match(out)
        self.assertEqual([p["player-id"] for p in data["players"]], [ref(ME), a, b])
        self.assertEqual([p["healths"] for p in data["players"]][1:], [{0: 40, 1: 40}, {0: 40, 1: 38}])
        [combat] = data["combat-info"]
        self.assertEqual(sorted(set(combat) - {"round", "result", "damage", "opponent-kind"}), sorted([ref(ME), b]))
        self.assertEqual((combat["result"], combat["damage"]), ("loss", 7))
        self.assertEqual(data["player-id"], ref(ME))

    def test_you_and_your_opponent_share_a_reference(self):
        me, them = "SameName10Me", "SameName10You"
        shared = ref(me)
        lines = [start(), player(me, me=True, account="acct-me"), player(them, account="acct-them"),
                 recv(f"[ActionEnterBrawlPhase] {who(me, True, 'acct-me')}Level:2 Gwen<12> --> "
                      f"{who(them, account='acct-them')}Level:3 Gwen<13>"),
                 card(me, "Gwen", "Hero", 0, me=True), card(me, "BabyDragon", "Char", 0, me=True),
                 card(them, "Gwen", "Hero", 0), card(them, "Cat", "Char", 0), card(them, "Cat", "Char", 1),
                 recv("[ActionAttack] x"), recv(f"[ActionBrawlComplete] {shared}<x> --> 5 --> {shared}<U>")]
        state = log_parser.LogState()
        with self.assertLogs(log_parser.logger, level="WARNING"):
            updates = [u for action in log_parser.parse(iter(lines)) for u in state.handle(action)]
        [boards] = [u.state for u in updates if u.job == log_parser.JOB_BOARDINFO]
        self.assertEqual({player_id: len(cards) for player_id, cards in boards.items()}, {shared: 2, shared + "#2": 3})
        self.assertEqual({card.playerid for card in boards[shared + "#2"]}, {shared + "#2"})
        [fight_result] = [u.state for u in updates if u.job == log_parser.JOB_FIGHTRESULT]
        self.assertEqual((fight_result.winner, fight_result.loser), (shared + "#2", shared))

    def test_no_collision_no_change(self):
        out = run(game_lines())
        self.assertNotIn("#", json.dumps(match(out)))


if __name__ == "__main__":
    unittest.main()
