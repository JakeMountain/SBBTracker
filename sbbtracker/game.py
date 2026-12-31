"""
The game being played, as the main window follows it: the bookkeeping that turns the log parser's Updates into what
the window is told (round, players, boards, the finished match). No Qt and no threads: LogThread feeds it Updates and
emits what it returns, and tests and tools can replay a log through it.
"""
import copy
import logging
from dataclasses import dataclass

from sbbtracker import fight_results, graphs, sim_input, stats
from sbbtracker.parsers import log_parser
from sbbtracker.utils import asset_utils

BOARD_FORMAT = 2  # matches/*.json boards: 2 = what the simulator was given (card ids, tribes, hero level)

# Not a signal: your player id, which LogThread saves to the settings
YOUR_PLAYER_ID = "your_player_id"


@dataclass(frozen=True)
class Emit:
    """Emit LogThread's signal `signal` with `args`."""
    signal: str
    args: tuple = ()


def fight_result(action) -> dict:
    """An ActionBrawlComplete, from your side: {"result": "win" / "loss" / "draw", "damage": n}."""
    if action.draw:
        return {"result": "draw", "damage": 0}
    if action.won or action.lost:
        return {"result": "win" if action.won else "loss", "damage": action.damage}
    return {}  # (a fight you weren't in: never seen)


def record_fight_result(combats: list, action, round_number):
    """Attach the result to the fight it ends: the latest one, if it was in this round and has none yet."""
    if not combats:
        return False
    combat = combats[-1]
    if "result" in combat or combat.get("round") != round_number:
        return False  # (that fight's boards were never seen: don't put this result on an earlier one)
    for player_id in (action.winner, action.loser):
        if player_id is not None and player_id not in combat:
            return False
    combat.update(fight_result(action))
    return "result" in combat  # (False for a fight you weren't in)


def fill_last_result(combats: list, placement, health):
    """A guard for a game that ended without its last fight's result (a disconnect, a log cut short)."""
    if combats and "result" not in combats[-1]:
        if str(placement) == "1":
            combats[-1].update({"result": "win", "result-source": "placement"})
        elif health is not None and int(health) <= 0:
            combats[-1].update({"result": "loss", "result-source": "placement"})


def record_opponent_kinds(combats: list, players: list, me: str):
    """Mark each fight "ghost" (the opponent was already knocked out, so a unit's result against them says less) or
    "player". Needs the whole game's health history, so it runs when the game ends."""
    healths = fight_results.player_healths({"players": players})
    for combat in combats:
        _, opponent, _ = fight_results.fight_sides(combat, str(me).strip())
        round_number = combat.get("round")
        combat["opponent-kind"] = "ghost" if fight_results.is_ghost(healths, opponent, round_number) else "player"


def mode_of(matchmaking, all_bots: bool) -> str:
    """The saved game mode, from the matchmaker request's mode ("SBB99", "Normal" or None) and whether every
    opponent was a bot. The revived server fills ranked lobbies with a bot or two (4 of 31 ranked games on one
    machine), so a bot in the lobby doesn't make it a practice game."""
    if all_bots:
        return stats.PRACTICE_MODE
    if matchmaking == "SBB99":
        return "SBB99"
    if matchmaking == "Normal":
        return "Ranked"
    return stats.GROUP_MODE  # no matchmaker request and no bots: a group lobby


class Game:
    """
    The game in progress. apply() takes each Update from log_parser.LogState and returns the Emits for it. A game
    starts at JOB_NEWGAME; the same game id again (the log re-read from the start) starts that game over.
    """

    def __init__(self, tracker_id=None, tracker_version=None):
        self.tracker_id = tracker_id
        self.tracker_version = tracker_version
        # Shared with the UI thread (player_info_update), so it is cleared for a new game, never replaced
        self.states = graphs.LivePlayerStates()
        self.matchmaking = None  # the latest matchmaker request's mode, for the next game
        self.matchmaking_queue = None
        self.game_mode = None  # the game in progress's
        self.queue_name = None
        self._new_game(None)

    def _new_game(self, start):
        self.states.clear()
        # new objects, not clear(): the last game's are still queued to the UI thread for its stats
        self.match_data = {}
        self.combats = []
        self.current_player = None
        self.round_number = 0
        self.opponent_bots = {}  # player id -> whether that opponent is a bot
        self.after_first_combat = False
        self.session_id = start.session_id if start else None
        self.build_id = start.build_id if start else None

    def apply(self, update) -> list:
        """The Emits for one Update."""
        out = []
        try:
            self._apply(update.job, update.state, out)
        except Exception:
            # One bad line (an unknown card, a log format change) must not end tracking for the whole session.
            # What was emitted before the error still goes out, as it always did.
            logging.exception(f"Error handling a {update.job} update")
        return out

    def _apply(self, job, state, out):
        if job == log_parser.JOB_MATCHMAKING:
            self.matchmaking = state.game_mode
            self.matchmaking_queue = state.queue
        elif job == log_parser.JOB_NEWGAME:
            # Every game start has its own id (log_parser.GameIds). The same id again means the log is being re-read
            # from the start (Reattach): start that game over rather than add to it.
            self._new_game(state)
            out.append(Emit("new_game", (self.matchmaking,)))
            out.append(Emit("round_update", (0,)))
            self.game_mode = self.matchmaking
            self.queue_name = self.matchmaking_queue
            self.matchmaking = None
            self.matchmaking_queue = None
        elif job == log_parser.JOB_HERODISCOVER:
            if self.round_number < 1:
                out.append(Emit("hero_discover", (state.choices,)))
        elif job == log_parser.JOB_ROUNDINFO:
            self.round_number = state.round_num
            out.append(Emit("round_update", (self.round_number,)))
        elif job == log_parser.JOB_PLAYERINFO:
            self._player_info(state, out)
        elif job == log_parser.JOB_HINDSIGHT:
            boards, revealed = state
            out.append(Emit("hindsight", (boards, revealed, self.round_number)))
        elif job == log_parser.JOB_BOARDINFO:
            out.append(Emit("comp_update", (state, self.round_number)))
            # Saved as the simulator is given it (card ids, tribes, hero level), so it can be re-simulated.
            combat = sim_input.to_sim_input(state)  # (a copy: the boards are shared with other threads)
            combat["round"] = self.round_number
            self.combats.append(combat)
        elif job == log_parser.JOB_FIGHTRESULT:
            if record_fight_result(self.combats, state, self.round_number):
                # the main window ranks it among the simulator's results (the luck meter)
                out.append(Emit("fight_result", (self.round_number, self.combats[-1]["result"],
                                                 self.combats[-1].get("damage", 0))))
        elif job == log_parser.JOB_ENDGAME:
            out.append(Emit("end_combat", (True,)))
            if state and self.current_player and self.session_id and self.build_id:
                self._finish(state)
                out.append(Emit("stats_update", (self.states.ids_to_heroes[self.current_player.playerid][0], state,
                                                 self.session_id, self.match_data)))
        elif job == log_parser.JOB_HEALTHUPDATE:
            out.append(Emit("health_update", (state,)))
        elif job == log_parser.JOB_CARDUPDATE:
            out.append(Emit("update_card", (state,)))
        elif job == log_parser.JOB_CROCS:
            out.append(Emit("crocs_update", (state,)))
        elif job == log_parser.JOB_UNREADABLE:
            out.append(Emit("log_unreadable", (state, self.build_id or "")))

    def _player_info(self, player, out):
        if not player.current_player:
            self.opponent_bots[player.playerid] = str(player.glg_id).startswith("bot-")
        out.append(Emit("player_update", (player, self.round_number)))
        xp = f"{player.level}.{player.experience}"
        self.states.update_player(player.playerid, self.round_number, player.health, xp,
                                  asset_utils.get_card_name(player.heroid), player.heroid)
        if player.current_player:
            self.current_player = player
            out.append(Emit(YOUR_PLAYER_ID, (player.playerid,)))
        out.append(Emit("player_info_update", (self.states,)))
        if self.after_first_combat:
            out.append(Emit("end_combat", (False,)))
        self.after_first_combat = True

    def _finish(self, results):
        """Fill in match_data for the finished game."""
        match_data = self.match_data
        match_data["tracker-id"] = self.tracker_id
        match_data["tracker-version"] = self.tracker_version
        match_data["player-id"] = self.current_player.playerid
        match_data["display-name"] = self.current_player.displayname
        match_data["match-id"] = self.session_id
        match_data["build-id"] = self.build_id
        match_data["board-format"] = BOARD_FORMAT
        if self.queue_name:
            match_data["queue"] = self.queue_name  # e.g. 8P_RANKED_Atlantis (the mode is read from it)
        fill_last_result(self.combats, results.place, results.health)
        match_data["combat-info"] = self.combats
        match_data["placement"] = results.place
        # a copy: the UI thread saves this while this thread keeps updating `states`
        match_data["players"] = copy.deepcopy(self.states.json_friendly())
        record_opponent_kinds(self.combats, match_data["players"], match_data["player-id"])
        all_bots = bool(self.opponent_bots) and all(self.opponent_bots.values())
        match_data["game-mode"] = mode_of(self.game_mode, all_bots)
