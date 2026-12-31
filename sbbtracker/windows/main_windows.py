import calendar
import copy
import concurrent.futures
import datetime
import json
import logging
import os
import threading
import uuid
from collections import Counter, namedtuple
from datetime import date
from pathlib import Path
from queue import Empty, Queue

import numpy as np

from sbbtracker import accounts, fight_file, game_logs, graphs, log_sharing, paths, plotting, record_import, settings, stats, updater, version
from sbbtracker.branding import APP_TITLE
from sbbtracker.game import Game, YOUR_PLAYER_ID
from sbbtracker.languages import tr
from sbbtracker.utils import hotkey
from sbbtracker.utils.qt_utils import FitComboBox, keep_on_screen, open_url
from sbbtracker.utils.sbb_logic_utils import round_to_xp
from sbbtracker.windows.constants import default_bg_color, primary_color
from sbbtracker.windows.overlays import BoardComp, OverlayWindow, StreamableMatchDisplay, StreamerOverlayWindow, \
    percent_text
from sbbtracker.windows.overlay_state import OverlayState
from sbbtracker.windows.patch_notes_dialog import PatchNotesDialog
from sbbtracker.windows.account_picker import AccountPicker, CombineDialog, OldAccountBar
from sbbtracker.windows.settings_window import ImportThread, SettingsWindow
from sbbtracker.windows.shop_display import ShopDisplay
from sbbtracker.windows.luck_tab import LuckTab
from sbbtracker.windows.shop_tab import ShopTab
from sbbtracker.windows.unit_stats_tab import StatsFilters, UnitStatsTab

from PySide6.QtCore import QByteArray, QEvent, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication,
    QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu, QMessageBox, QProgressBar, QPushButton, QSizePolicy, QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from sbbtracker.utils import asset_utils
from sbbtracker.parsers import log_parser

from sbbtracker import sim_input
from sbbbattlesim.simulate import simulate_brawl
from sbbbattlesim.stats import finalize_adv_stats
from sbbtracker.utils.sim_worker import watch_parent
from sbbtracker import history_index, luck
from sbbtracker.utils.sim_summary import summarize_simulation
from sbbbattlesim.exceptions import SBBBSCrocException
from sbbtracker.utils.sbb_window_utils import SBBWindowCheckThread

round_font = QFont("Roboto", 18)

patch_notes_file = paths.sbbtracker_folder.joinpath("patch_notes.txt")


def update_table(table: QTableWidget, data: list[list]):
    for row in range(len(data)):
        for column in range(len(data[0])):
            datum = (data[row][column])
            table.setItem(row, column, QTableWidgetItem(str(datum)))


all_matches = tr("All Matches")
this_session = tr("This session")
since_revival = tr("Since revival")
# The original servers shut down in 2023, so every match from 2024 on was played on the revived game.
REVIVAL_START = "2024-01-01"
today_ = tr("Today")
yesterday = tr("Yesterday")
last_7 = tr("Last 7 days")
last_30 = tr("Last 30 days")
this_month = tr("This month")
last_month = tr("Last month")

default_dates = [all_matches, this_session, since_revival, today_, yesterday, last_7, last_30, this_month, last_month]


def get_date_range(key):
    today = date.today()
    _, days_this_month = calendar.monthrange(today.year, today.month)
    first_day_this_month = today.replace(day=1)
    last_day_this_month = today.replace(day=days_this_month)
    last_day_prev_month = first_day_this_month - datetime.timedelta(days=1)
    first_day_prev_month = last_day_prev_month.replace(day=1)

    if key == all_matches:
        return "1970-01-01", today.isoformat()
    elif key == this_session:
        return stats.THIS_SESSION, today.isoformat()
    elif key == since_revival:
        return REVIVAL_START, today.isoformat()
    elif key == today_:
        return today.isoformat(), today.isoformat()
    elif key == yesterday:
        return (today - datetime.timedelta(1)).isoformat(), (today - datetime.timedelta(1)).isoformat()
    elif key == last_7:
        return (today - datetime.timedelta(days=7)).isoformat(), today.isoformat()
    elif key == last_30:
        return (today - datetime.timedelta(days=30)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d")
    elif key == this_month:
        return first_day_this_month.isoformat(), last_day_this_month.isoformat()
    elif key == last_month:
        return first_day_prev_month.isoformat(), last_day_prev_month.isoformat()
    return "1970-01-01", today.isoformat()  # a filter saved by an older version


all_modes = tr("Ranked + SBB99")
mode_filters = [all_modes] + stats.filterable_modes


def get_mode_filter():
    """The game mode the stats views are filtered to (stats.ALL_MODES for every mode but practice and group games)."""
    mode = settings.get(settings.mode_filter)
    return mode if mode in stats.filterable_modes else stats.ALL_MODES


api_id = settings.get(settings.api_key)
if not api_id:
    api_id = settings.set_(settings.api_key, str(uuid.uuid4()))


SimulationResults = namedtuple("SimulationResults", ["results", "adv_stats"])


def final_place(player) -> str:
    """Your final place. The results line's Placement: is the server's word. Without it (older logs), the
    standings' place is used when you were knocked out, and 1st otherwise."""
    if getattr(player, "placement_logged", False):
        return player.place
    return player.place if int(player.health) <= 0 else "1"


def attach_sim_results(match_data: dict, sim_results: dict):
    """Save each round's odds with that round's fight. Matched on the fight's round, not its place in the list: a
    fight the tracker didn't see (started mid-game, a disconnect) would have shifted every later round's odds onto the
    wrong fight."""
    for combat in match_data.get("combat-info", ()):
        if combat.get("round") in sim_results:
            combat["sim-results"] = sim_results[combat["round"]]


def everywhere_text(bonuses: dict) -> str:
    """'Monster +6/+0' for {playerid: {'monster': [6, 0]}} (log_parser.EverywhereBonuses)."""
    return ", ".join(f"{tribe.capitalize()} +{attack}/+{health}" for bonus in bonuses.values()
                     for tribe, (attack, health) in sorted(bonus.items()))


def revealed_text(revealed: dict, kind: str = "hand") -> str:
    """'Time Flies x2' for {playerid: Counter({('TimeFlies', golden): 2})}; for kind 'everywhere', everywhere_text."""
    if kind == "everywhere":
        return everywhere_text(revealed)
    counts = Counter()
    for cards in revealed.values():
        for (content_id, golden), count in cards.items():
            counts[("Golden " if golden else "") + asset_utils.get_card_name(content_id)] += count
    return ", ".join(f"{name} x{count}" for name, count in sorted(counts.items()))


def hand_notes(board, from_stated, playerid) -> dict:
    """Lines for the advanced stats panel about what the odds assume of an opponent's hand."""
    notes = {}
    assumed = {}
    for player_id, cards in board.items():
        found = Counter((card.content_id, bool(card.is_golden)) for card in cards if getattr(card, "assumed", False))
        if found:
            assumed[player_id] = found
    if assumed:
        notes[tr("Assumed in their hand")] = revealed_text(assumed)
    for player_id, data in from_stated.items():
        if player_id != playerid and data.get('hero') == 'SBB_HERO_MORDRED' and not data.get('hand'):
            notes[tr("Mordred's hand")] = tr("unknown")
    mine = from_stated.get(playerid, {})
    held = [inside for char in [*mine.get('characters', ()), *(c for c in mine.get('hand', ()) if isinstance(c, dict))]
            for inside in char.get('swallowed') or ()]
    if held:
        notes[tr("In your Captain Croc")] = ", ".join(_held_text(inside) for inside in held)
    return notes


def _held_text(inside: dict) -> str:
    """'Golden Wicked Witch of the East 208/52'; a Croc inside a Croc says what that one holds."""
    text = (("Golden " if inside['golden'] else "") + asset_utils.name_of_id(inside['id'])
            + f" {inside['attack']}/{inside['health']}")
    if inside.get('swallowed'):
        text += " (" + ", ".join(_held_text(deeper) for deeper in inside['swallowed']) + ")"
    return text


# What the re-run after a fight learned, by kind (log_parser.LogState.hindsight)
REVEALED_LABELS = {"hand": "Revealed in their hand", "hand_unused": "Didn't come out of their hand",
                   "croc": "Came out of a Captain Croc", "everywhere": "New cards come with"}


class SimulationThread(QThread):
    end_simulation = Signal(float, float, float, float, float, int, dict)
    summary_ready = Signal(int, dict)  # round, summarize_simulation() result: saved with the match
    hindsight_ready = Signal(int, dict, dict)  # round, summary, what the fight revealed ({kind: text}): the re-run
    error_simulation = Signal(str, int)

    def __init__(self, comp_queue):
        super(SimulationThread, self).__init__()
        self.comp_queue = comp_queue
        self.executor = None
        self.executor_threads = 0

    def run(self):
        while True:
            job = self.comp_queue.get()
            # only the newest board matters: boards queued while catching up on a log are already stale
            while True:
                try:
                    job = self.comp_queue.get_nowait()
                except Empty:
                    break
            try:
                self.simulate_board(*job)
            except Exception:
                # never let one board end simulating for the rest of the session
                logging.exception("Error preparing a simulation")
                self.error_simulation.emit(tr("Error in simulation!"), job[4])

    def simulate_board(self, board, playerid, num_simulations, num_threads, round_number, healths=None,
                       revealed=None):
        """`revealed`: for the re-run after a fight that showed the boards were wrong: cards that came out of an
        opponent's hand, or were assumed there and didn't, what a Captain Croc held ({'hand'/'hand_unused'/'croc':
        {player id: counts}})."""
        simulation_stats = None
        # (a failed re-run after a fight mustn't replace the fight's odds with an error)
        emit_error = self.error_simulation.emit if revealed is None else (lambda *args: None)

        if playerid is None:
            playerid = settings.get(settings.player_id)
        from_stated = sim_input.to_sim_input(board)
        notes = hand_notes(board, from_stated, playerid)

        if all([from_stated[player_id]['level'] != 0 for player_id in from_stated]):
            try:
                simulation_stats = self.simulate(from_stated, num_threads, max(1, int(num_simulations / num_threads)))
            except SBBBSCrocException:
                emit_error(tr("Captain Croc: contents unknown"), round_number)
            except concurrent.futures.TimeoutError:
                emit_error(tr("Simulation timed out!"), round_number)
            except Exception:
                logging.exception("Error in simulation!")
                with open(paths.sbbtracker_folder.joinpath("error_board.json"), "w") as file:
                    json.dump(from_stated, file, default=lambda o: o.__dict__)
                emit_error(tr("Error in simulation!"), round_number)

            logging.debug(from_stated)

            if simulation_stats and simulation_stats.results:
                summary = summarize_simulation(simulation_stats.results, playerid, healths)
                adv_stats = {}
                if "lethal-win-percent" in summary:
                    adv_stats[tr("Lethal for you")] = percent_text(summary['lethal-win-percent'])
                if "lethal-loss-percent" in summary:
                    adv_stats[tr("Lethal against you")] = percent_text(summary['lethal-loss-percent'])
                adv_stats.update(notes)
                adv_stats.update(simulation_stats.adv_stats.get(playerid) or {})
                if revealed is not None:
                    self.hindsight_ready.emit(round_number, summary,
                                              {kind: revealed_text(counts, kind) for kind, counts in revealed.items()})
                elif self.comp_queue.empty():  # otherwise a newer board is waiting and these odds are stale
                    self.summary_ready.emit(round_number, summary)
                    self.end_simulation.emit(summary["win-percent"], summary["tie-percent"],
                                             summary["loss-percent"], summary["win-dmg"], summary["loss-dmg"],
                                             round_number, adv_stats)
        else:
            emit_error(tr("Couldn't get player id (try reattaching)"), round_number)

    def simulate(self, sim_data, threads, per_thread, timeout=60):
        """Run the fights on a process pool that lives as long as the tracker. Starting a pool (and importing
        the simulator in each worker) took about as long as the simulation itself."""
        if self.executor is None or self.executor_threads != threads:
            self.shutdown_executor()
            self.executor = concurrent.futures.ProcessPoolExecutor(max_workers=threads, initializer=watch_parent)
            self.executor_threads = threads
        results = []
        try:
            futures = [self.executor.submit(simulate_brawl, sim_data, per_thread) for _ in range(threads)]
        except Exception:
            self.shutdown_executor()  # the pool won't take work (a worker died): start a fresh one next time
            raise
        try:
            for future in concurrent.futures.as_completed(futures, timeout=timeout):
                results.extend(future.result())
        except (concurrent.futures.TimeoutError, concurrent.futures.BrokenExecutor):
            # After a timeout the workers are still busy with this board, and a pool whose worker died is
            # unusable: either way, start a fresh pool for the next board.
            self.shutdown_executor()
            raise
        except Exception:
            # The simulator itself raised on this board (Captain Croc, a card it gets wrong). The workers are
            # fine, so keep them: restarting the pool costs about as much as a simulation, and a board like that
            # usually stays for many turns.
            for future in futures:
                future.cancel()
            raise
        return SimulationResults(results, finalize_adv_stats(results))

    def shutdown_executor(self):
        if self.executor is not None:
            for process in list(getattr(self.executor, "_processes", {}).values()):
                process.terminate()
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.executor = None


class LogThread(QThread):
    round_update = Signal(int)
    player_update = Signal(object, int)
    comp_update = Signal(object, int)
    stats_update = Signal(str, object, str, object)
    player_info_update = Signal(graphs.LivePlayerStates)
    health_update = Signal(object)
    new_game = Signal(str)
    update_card = Signal(object)
    end_combat = Signal(bool)
    hero_discover = Signal(list)
    hindsight = Signal(object, object, int)  # boards with what the fight revealed of a hand, revealed, round
    fight_result = Signal(int, str, int)  # round, "win" / "loss" / "draw", the damage: for the luck meter
    log_unreadable = Signal(int, str)  # lines of this game's log that couldn't be read, the game's build
    crocs_update = Signal(object)  # your Captain Crocs in the shop and what they hold (log_parser.JOB_CROCS)

    def run(self):
        queue = Queue()
        threading.Thread(target=log_parser.run, args=(queue,), daemon=True).start()
        game = Game(tracker_id=api_id, tracker_version=version.__version__)
        while True:
            update = queue.get()
            for output in game.apply(update):
                try:
                    if output.signal == YOUR_PLAYER_ID:
                        settings.set_(settings.player_id, *output.args)
                    else:
                        getattr(self, output.signal).emit(*output.args)
                except Exception:
                    logging.exception(f"Error handling a {update.job} update")


class SBBTracker(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle(APP_TITLE)
        self._replay_window = None
        self.open_requests = QTimer(self)
        self.open_requests.timeout.connect(self.check_open_requests)
        self.open_requests.start(1500)
        self.comps = [BoardComp(self) for _ in range(0, 8)]
        for comp in self.comps:
            comp.fit_to_size = True  # grows and shrinks with the window
        self.round_indicator = QLabel(tr("Waiting for match to start..."))
        self.round_indicator.setFont(round_font)
        self.player_stats = stats.PlayerStats()
        self.player_ids = []
        self.shared_games = set()  # game ids already uploaded this run (a reattach reports every game again)
        self.current_player = None
        self.most_recent_combat = None
        self.matchmaking_mode = None
        self.sim_results = {}
        self.fight_results = {}  # round -> (result, damage) of this game's fights
        self.game_luck = {}  # round -> luck.FightLuck of this game's fights so far
        self.last_fight_round = None  # the round of the newest fight's boards
        self.saved_match = None  # (match data, game id) of the game that just ended, once saved, until the next one
        self.shop_display = ShopDisplay()
        if settings.get(settings.show_id_window):
            self.shop_display.show()

        # What the overlays show lives here; both windows subscribe to it (windows/overlay_state.py)
        self.overlay_state = OverlayState()
        self.overlay = OverlayWindow(self, self.overlay_state)
        self.streamer_overlay = StreamerOverlayWindow(self, self.overlay_state)
        if paths.os_name == "Windows":
            self.overlay_hotkey = hotkey.HotkeyThread(*hotkey.OVERLAY_HOTKEY)
            self.overlay_hotkey.pressed.connect(self.overlay.toggle_hidden)
            self.overlay_hotkey.start()
        settings.get(settings.enable_overlay)
        self.show_overlay()
        if settings.get(settings.streaming_mode):
            self.streamer_overlay.set_transparency()
            self.streamer_overlay.show()
        self.streamable_scores = StreamableMatchDisplay()
        self.show_scores()

        self.comp_tabs = QTabWidget(self)
        for index in range(len(self.comps)):
            self.comp_tabs.addTab(self.comps[index], f"Player{index}")

        self.reset_button = QPushButton(tr("Reattach to Storybook Brawl"))
        self.reset_button.setMaximumWidth(self.reset_button.fontMetrics().boundingRect("Reattach to Storybook Brawl")
                                          .width() * 2)
        self.reset_button.clicked.connect(self.reattach_to_log)
        round_widget = QWidget()
        round_layout = QHBoxLayout(round_widget)
        round_layout.addWidget(self.round_indicator)
        round_layout.addWidget(self.reset_button)
        self.replay_button = QPushButton(tr("▶ Replay"))
        self.replay_button.setToolTip(tr("Watch the fights of this game again, step by step"))
        self.replay_button.clicked.connect(self.open_replay_current_game)
        round_layout.addWidget(self.replay_button)

        comps_widget = QWidget()
        layout = QVBoxLayout(comps_widget)
        layout.addWidget(round_widget)
        layout.addWidget(self.comp_tabs)

        self.match_history = MatchHistory(self, self.player_stats)
        self.live_graphs = LiveGraphs()
        self.stats_graph = StatsGraph(self.player_stats)
        self.unit_stats_tab = UnitStatsTab(
            self, StatsFilters(default_dates, mode_filters, all_modes, get_date_range, get_mode_filter,
                               self.player_stats.account_games),
            lambda: stats.session_games)
        self.luck_tab = LuckTab(
            self, StatsFilters(default_dates, mode_filters, all_modes, get_date_range, get_mode_filter,
                               self.player_stats.account_games),
            lambda: stats.session_games, self.last_game_id, lambda: list(self.game_luck.values()))
        self.luck_tab.fight_activated.connect(self.open_replay_fight)
        self.shop_tab = ShopTab(games=self.shop_luck_games)
        self.hero_selection = HeroSelection(self)
        self.around_the_world = AroundTheWorld(self, self.player_stats)

        main_tabs = QTabWidget()
        main_tabs.addTab(comps_widget, tr("Board Comps"))
        main_tabs.addTab(self.hero_selection, tr("Hero Selection"))
        main_tabs.addTab(self.live_graphs, tr("Live Graphs"))
        main_tabs.addTab(self.match_history, tr("Match History"))
        main_tabs.addTab(self.unit_stats_tab, tr("Units"))
        main_tabs.addTab(self.luck_tab, tr("Luck"))
        main_tabs.addTab(self.shop_tab, tr("Shop"))
        main_tabs.addTab(self.stats_graph, tr("Stats Graphs"))
        main_tabs.addTab(self.around_the_world, tr("All Hero Challenge"))


        self.main_tabs = main_tabs
        self.luck_tab_index = main_tabs.indexOf(self.luck_tab)
        main_tabs.setTabVisible(self.luck_tab_index, bool(settings.get(settings.luck_meter)))
        self.match_history.show_luck_column(bool(settings.get(settings.luck_meter)))

        toolbar = QToolBar(self)
        toolbar.setMinimumHeight(40)
        toolbar.setStyleSheet("QToolBar {border-bottom: none; border-top: none;}")
        bug_action = QAction(QPixmap(asset_utils.get_asset("icons/bug_report.png")), "&"+tr("Report a bug"), self)
        toolbar.addAction(bug_action)
        bug_action.triggered.connect(self.open_issues)

        self.settings_window = SettingsWindow(self)
        settings_action = QAction(QPixmap(asset_utils.get_asset("icons/settings.png")), "&"+tr("Settings"), self)
        toolbar.insertAction(bug_action, settings_action)
        self.account_picker = AccountPicker()
        self.account_picker.chosen.connect(self.account_changed)
        self.account_picker.combine_asked.connect(self.combine_accounts)
        self.account_picker_action = toolbar.insertWidget(settings_action, self.account_picker)
        settings_action.triggered.connect(self.settings_window.show)

        self.export_comp_action = QAction(QPixmap(asset_utils.get_asset("icons/file-export.png")),
                                          "&"+tr("Export last combat"), self)
        toolbar.insertAction(bug_action, self.export_comp_action)
        self.export_comp_action.triggered.connect(self.export_last_comp)
        self.export_comp_action.setVisible(settings.get(settings.export_comp_button))

        patch_notes_action = QAction(QPixmap(asset_utils.get_asset("icons/information.png")), "&"+tr("Patch Notes"), self)
        toolbar.insertAction(self.export_comp_action, patch_notes_action)
        patch_notes_action.triggered.connect(self.show_patch_notes)

        main_tabs.setCornerWidget(toolbar)

        self.update_banner = QToolBar(self)
        self.update_banner.setMinimumHeight(40)
        self.update_banner.setStyleSheet(
            f"QToolBar {{border-bottom: none; border-top: none; background: {primary_color};}}")
        update_text = QLabel(tr("    An update is available! Would you like to install?    "))
        update_text.setStyleSheet(f"QLabel {{ color : {default_bg_color}; }}")
        self.update_banner.addWidget(update_text)

        yes_update = QAction("&"+tr("Yes"), self)
        yes_update.triggered.connect(self.install_update)
        no_update = QAction("&"+tr("Remind me later"), self)
        no_update.triggered.connect(self.update_banner.hide)
        self.update_banner.addAction(yes_update)
        self.update_banner.addAction(no_update)
        self.update_banner.hide()

        self.log_warning = QLabel()  # (above the tabs, so it shows whichever one is open)
        self.log_warning.setWordWrap(True)
        self.log_warning.setStyleSheet("QLabel { background: #ffb300; color: #202020; padding: 8px; }")
        self.log_warning.hide()
        self.old_account_bar = OldAccountBar(self, primary_color, default_bg_color)
        self.old_account_bar.answered.connect(self.old_account_answered)
        self.reload_accounts()

        self.setWindowIcon(QIcon(asset_utils.get_asset("icon.png")))

        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self.update_banner)
        main_layout.addWidget(self.log_warning)
        main_layout.addWidget(self.old_account_bar)
        main_layout.addWidget(main_tabs)

        self.setCentralWidget(main_widget)
        # (was 1200 x 820, to fit the board drawn at a fixed size; it now scales with the window. At 150% display
        # scaling that minimum filled most of a 1440p screen)
        self.setMinimumSize(QSize(960, 600))  # (narrower and the main tabs scroll out of sight)
        self.setBaseSize(QSize(1400, 900))
        self.manual_check = None
        self.update_install = None
        self.graph_loader = None
        self.github_updates = updater.UpdateCheckThread()
        self.github_updates.github_update.connect(self.handle_update)

        self.log_updates = LogThread()
        self.log_updates.comp_update.connect(self.update_comp)
        self.log_updates.player_update.connect(self.update_player)
        self.log_updates.round_update.connect(self.update_round_num)
        self.log_updates.stats_update.connect(self.update_stats)
        self.log_updates.player_info_update.connect(self.live_graphs.update_graph)
        self.log_updates.new_game.connect(self.new_game)
        self.log_updates.health_update.connect(self.update_health)
        self.log_updates.end_combat.connect(self.end_combat)
        self.log_updates.update_card.connect(self.shop_display.update_card)
        self.log_updates.hero_discover.connect(self.update_hero_discover)
        self.log_updates.hindsight.connect(self.simulate_hindsight)
        self.log_updates.fight_result.connect(self.fight_result_seen)
        self.log_updates.crocs_update.connect(self.overlay_state.set_crocs)
        self.log_updates.log_unreadable.connect(self.show_log_warning)

        self.board_queue = Queue()
        self.simulation = SimulationThread(self.board_queue)
        self.simulation.end_simulation.connect(self.overlay_state.update_chances)
        self.simulation.summary_ready.connect(self.end_simulation)
        self.simulation.hindsight_ready.connect(self.end_hindsight)
        self.simulation.error_simulation.connect(self.overlay_state.show_sim_error)
        self.simulation.error_simulation.connect(self.simulation_error)

        self.sbb_watcher_thread = SBBWindowCheckThread()
        self.sbb_watcher_thread.changed_foreground.connect(self.overlay.visible_in_bg)
        self.sbb_watcher_thread.changed_open.connect(self.overlay.set_game_open)
        # (where the game is: each window follows it its own way; the streamer overlay only while streaming)
        self.sbb_watcher_thread.changed_rect.connect(self.overlay.set_rect)
        self.sbb_watcher_thread.changed_rect.connect(self.streamer_overlay.set_rect)

        self.resize(1300, 800)
        geometry = settings.get(settings.main_window_geometry)
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            # (a place saved by 4.18 or older on a 150% monitor is half again larger now, past the monitor's edges)
            keep_on_screen(self)

        self.sbb_watcher_thread.start()
        self.log_updates.start()
        self.github_updates.start()
        self.simulation.start()

        # Games played while the tracker wasn't running, from the game's own record files (record_import)
        self.record_import_thread = None
        if settings.get(settings.save_stats, True):
            # (once: whose the matches saved before accounts were recorded are)
            self.record_import_thread = ImportThread(identify=not settings.get(settings.accounts_worked_out))
            self.record_import_thread.found.connect(self.add_imported_games)
            self.record_import_thread.all_read.connect(self.fill_in_accounts)
            self.record_import_thread.start()

    def replay_window(self):
        """The Fight Replay window (made when first asked for: it brings in the simulator)."""
        if self._replay_window is None:
            from sbbtracker.windows.fight_replay_window import FightReplayWindow
            self._replay_window = FightReplayWindow()
        self._replay_window.show()
        self._replay_window.raise_()
        self._replay_window.activateWindow()
        return self._replay_window

    def open_replay_game(self, game: dict, fight_no: int = None):
        """Replay the fights of a game from Match History (a row of PlayerStats.get_page_games), at a fight (0-based:
        the Luck tab's) if given."""
        from sbbtracker.windows.fight_replay_window import game_title
        info = {'title': game_title({'mode': game.get('Mode'), 'when': str(game.get('Timestamp', ''))[:16],
                                     'start': game.get('StartingHero'), 'end': game.get('EndingHero'),
                                     'place': game.get('Placement')}), 'mode': game.get('Mode') or ''}
        try:  # (the name you may choose to put on a shared fight)
            with open(paths.matches_dir.joinpath(f"{str(game['SessionId']).strip()}.json")) as file:
                info['display_name'] = json.load(file).get("display-name", "")
        except (OSError, ValueError):
            pass
        self.replay_window().open_game(str(game['SessionId']).strip(), info, first=fight_no)

    def open_replay_fight(self, game_id: str, fight_no: int):
        """A fight picked on the Luck tab: the Fight Replay at that game and fight."""
        df = self.player_stats.df
        rows = df[df['SessionId'].astype(str).str.strip() == str(game_id).strip()]
        self.open_replay_game(rows.iloc[-1].to_dict() if len(rows) else {'SessionId': game_id}, fight_no)

    def open_replay_current_game(self):
        self.replay_window().open_current_game()

    def open_fight_file(self, path):
        """Open a log file or a shared fight (.sbbfight) in the fight replay."""
        self.replay_window().open_path(path)

    def check_open_requests(self):
        """A second launch (double-clicking a .sbbfight) leaves the file to open here."""
        path = fight_file.take_open_request()
        if path:
            self.open_fight_file(path)

    def get_player_index(self, player_id: str):
        """The board (0-7) showing this player, or None once all eight boards are taken: a lobby with more players
        (SBB99) used to raise an IndexError in every update for the ninth player on."""
        if player_id not in self.player_ids:
            if len(self.player_ids) >= len(self.comps):
                return None
            self.player_ids.append(player_id)
        return self.player_ids.index(player_id)

    def show_log_warning(self, count, build_id):
        """The game writes its log in a way this version can't read. Shown until the next game starts."""
        text = tr("SBBTracker couldn't read some of this game's log, so boards, odds and results may be missing or "
                  "wrong. The game may have been updated: check for a tracker update in Settings, or report a bug.")
        text += " (" + tr("Unreadable lines") + f": {count}"
        if build_id and build_id != log_parser.TESTED_BUILD:
            text += "; " + tr("game version") + f" {build_id}, " + tr("tested with") + f" {log_parser.TESTED_BUILD}"
        self.log_warning.setText(text + ")")
        self.log_warning.show()

    def new_game(self, matchmaking):
        self.log_warning.hide()
        self.matchmaking_mode = matchmaking
        self.player_ids.clear()
        self.sim_results.clear()
        self.fight_results.clear()
        self.game_luck.clear()
        self.last_fight_round = None
        self.saved_match = None
        self.shop_display.clear()
        self.overlay_state.new_game(settings.get(settings.enable_turn_display))
        for index in range(0, 8):
            self.comp_tabs.tabBar().setTabTextColor(index, "white")
            comp = self.comps[index]
            comp.composition = None
            comp.player = None
            comp.current_round = 0
            comp.last_seen = None

    def end_combat(self, end_of_game):
        self.overlay_state.show_chances()
        if end_of_game:
            self.overlay_state.end_game()

    def get_comp(self, index: int):
        return self.comps[index]

    def update_round_num(self, round_number):
        self.round_indicator.setText(f"Turn {round_number} ({round_to_xp(round_number)})")
        self.round_indicator.update()
        self.overlay_state.set_round(round_number)
        self.overlay_state.hide_hero_rates()

    def update_player(self, player, round_number):
        if player.current_player:
            self.current_player = player
        index = self.get_player_index(player.playerid)
        if index is None:
            return
        real_hero_name = asset_utils.get_card_name(player.heroid)
        title = f"{real_hero_name}"
        if player.health <= 0:
            self.comp_tabs.tabBar().setTabTextColor(index, "red")
            title += tr(" *DEAD*")
        self.comp_tabs.tabBar().setTabText(index, title)
        comp = self.get_comp(index)
        comp.player = player
        comp.current_round = round_number
        self.overlay_state.update_player(index, player.health, f"{player.level}.{player.experience}", round_number,
                                         player.place, getattr(player, "gold", None), getattr(player, "heroid", None))
        self.update()

    def update_comp(self, state, round_number):
        for player_id in state:
            board = state[player_id]
            index = self.get_player_index(player_id)
            if index is None:
                continue
            comp = self.get_comp(index)
            # (the hero's level is on the board already: log_parser.set_hero_levels. The board isn't written to
            # here, because the log and simulator threads read it at the same time)
            comp.composition = board
            comp.last_seen = round_number
            self.overlay_state.update_comp(index, board, round_number)
            self.update()

        self.overlay_state.reset_chances()

        self.most_recent_combat = state
        self.last_fight_round = round_number
        if settings.get(settings.enable_sim):
            current_player_id = self.current_player.playerid if self.current_player else None
            # health going into the fight, for the lethal odds
            healths = {}
            for player_id in state:
                index = self.get_player_index(player_id)
                player = self.get_comp(index).player if index is not None else None
                if player is not None:
                    healths[player_id] = int(player.health)
            self.board_queue.put((state, current_player_id, settings.get(settings.number_simulations, 1000),
                                  settings.get(settings.number_threads, 3), round_number, healths))

    def update_stats(self, starting_hero: str, player, session_id: str, match_data):
        if match_data:
            attach_sim_results(match_data, self.sim_results)
        if settings.get(settings.share_game_logs) and match_data and session_id not in self.shared_games:
            self.shared_games.add(session_id)
            threading.Thread(target=log_sharing.upload_game, args=(copy.deepcopy(match_data), session_id),
                             daemon=True).start()
        mode = match_data.get("game-mode", stats.GROUP_MODE) if match_data else stats.GROUP_MODE
        if mode == "SBB99":
            save = settings.get(settings.track_sbb99)
        elif mode == stats.PRACTICE_MODE:
            save = settings.get(settings.track_practice)
        elif mode in stats.GROUP_MODES:
            save = not settings.get(settings.matchmaking_only)
        else:
            save = True
        if settings.get(settings.save_stats, True) and save:
            place = final_place(player)
            accounts.remember(player.glg_id, player.displayname, date.today().isoformat())
            # Reattaching reports every game in the log again. One that is already in the history (or that can't
            # be added) is not a new score, and its saved details (which hold the simulator's odds from when it
            # was played) are kept.
            new_match = self.player_stats.update_stats(starting_hero, asset_utils.get_card_name(player.heroid),
                                                       place, player.mmr, session_id, mode=mode,
                                                       account_id=player.glg_id)
            if match_data and new_match:
                try:
                    self.player_stats.save_match_info(match_data, session_id)
                    self.saved_match = (match_data, session_id)
                except Exception:
                    # the match is already in the history: a failed write here must not skip the refresh below
                    logging.exception("Couldn't save the match details")
                # (keeps its fights replayable after Player.log rotates; off the UI thread: it reads the log)
                threading.Thread(target=game_logs.save_game_log, args=(session_id,), daemon=True).start()
            self.refresh_stats_views()
            if new_match and settings.get(settings.streamable_score_list):
                self.streamable_scores.add_score(place)

    def add_imported_games(self, found):
        """Games read from the game's record files (on the UI thread: see settings_window.ImportThread)."""
        try:
            added = record_import.add_games(self.player_stats, found)
        except Exception:
            logging.exception("Couldn't add the games from the record files")
            return []
        if added:
            self.refresh_stats_views()
        return added

    def fill_in_accounts(self, games):
        """The record files were read (on the UI thread): give the matches without an account theirs."""
        try:
            self.player_stats.fill_in_accounts(games)
        except Exception:
            logging.exception("Couldn't work out the accounts of the matches")
            return
        settings.set_(settings.accounts_worked_out, True)
        settings.save()
        self.refresh_stats_views()

    def reload_accounts(self):
        """The selector (only there with two accounts or more) and the question about an old account."""
        self.account_picker_action.setVisible(self.account_picker.reload(self.player_stats.df))
        self.old_account_bar.ask(self.player_stats.df)

    def account_changed(self):
        """Another account was picked, or accounts were combined or separated: every stats view follows."""
        settings.save()
        self.match_history.page = 1
        self.refresh_stats_views()
        self.hero_selection.show_account(self.player_stats, self.overlay_state)
        self.shop_tab.refresh_games()

    def combine_accounts(self):
        dialog = CombineDialog(self, self.player_stats)
        dialog.changed.connect(self.account_changed)
        dialog.exec()
        dialog.deleteLater()

    def old_account_answered(self, same_person):
        accounts.answer_old_account(self.player_stats.df, same_person)
        self.account_changed()

    def refresh_stats_views(self):
        """Everything that is drawn from the match history."""
        self.reload_accounts()
        self.match_history.update_history_table()
        self.match_history.update_stats_table()
        self.around_the_world.update_tables()
        self.stats_graph.update_graph()
        self.unit_stats_tab.mark_stale()
        self.luck_tab.mark_stale()

    def stats_filters_changed(self, source):
        """The date or mode filter was changed on one stats tab: the others follow (they share the saved setting)."""
        for view in (self.match_history, self.unit_stats_tab, self.luck_tab):
            if view is not source:
                view.reload_filters()

    def stats_edited(self):
        """Matches were deleted by hand. Save now (it used to wait for the next game or for the tracker to close, so
        a crash brought the matches back) and refresh every view, not just the history table."""
        try:
            self.player_stats.save()
        except Exception:
            logging.exception("Couldn't save the stats after deleting matches")
        self.refresh_stats_views()

    def update_health(self, player):
        # the same ordering rule as player updates (OverlayState.set_place): one rule, so ties can't flip the hover
        index = self.get_player_index(player.playerid)
        if index is not None:
            self.overlay_state.set_place(index, player.place)

    def end_simulation(self, round_num, summary):
        self.sim_results[round_num] = summary
        self.update_luck(round_num)

    def fight_result_seen(self, round_num, result, damage):
        self.fight_results[round_num] = (result, damage)
        self.update_luck(round_num)

    def update_luck(self, round_num, again=False):
        """Measure the fight just played against the simulator's results, once it has both (they arrive in either order):
        the overlay line, and the Luck tab's live card. `again`: its odds were worked out again after it."""
        if not settings.get(settings.luck_meter) or (round_num in self.game_luck and not again):
            return
        result = self.fight_results.get(round_num)
        sim = self.sim_results.get(round_num)
        if result is None or sim is None:
            return
        try:
            fight = luck.fight_luck(sim, *result)
        except Exception:
            logging.exception("Couldn't work out the luck of a fight")
            return
        if fight is None:
            return
        self.game_luck[round_num] = fight
        game = luck.aggregate(self.game_luck.values())
        if round_num == self.last_fight_round:  # (the line belongs to the newest fight: a later board cleared it)
            if fight.hp is not None:
                self.overlay_state.show_luck(fight.hp, game.hp)
        self.luck_tab.live_updated()

    def shop_luck_games(self):
        """The Shop tab's games to pick from: Match History's newest 100, as (game id, title)."""
        from sbbtracker.windows.fight_replay_window import game_title
        try:
            rows = self.player_stats.history().tail(100).iloc[::-1].to_dict("records")
        except Exception:
            return []
        return [(str(row.get('SessionId', '')).strip(),
                 game_title({'mode': row.get('Mode'), 'when': str(row.get('Timestamp', ''))[:16],
                             'start': row.get('StartingHero'), 'end': row.get('EndingHero'),
                             'place': row.get('Placement')}))
                for row in rows if str(row.get('SessionId', '')).strip()]

    def last_game_id(self):
        """The newest game in the history (the Luck tab's "this game" when none is being played)."""
        try:
            ids = self.player_stats.history()['SessionId']
            return str(ids.iloc[-1]).strip() if len(ids) else None
        except Exception:
            return None

    def luck_meter_changed(self):
        """The setting was switched: show or hide the Luck tab, the Match History column and the overlay line."""
        on = bool(settings.get(settings.luck_meter))
        self.main_tabs.setTabVisible(self.luck_tab_index, on)
        self.match_history.show_luck_column(on)
        if not on:
            self.overlay_state.clear_luck()

    def simulate_hindsight(self, boards, revealed, round_number):
        """The fight showed that the odds were wrong about an opponent's hand (or a Croc, or a bonus): work them out
        again with what it showed."""
        if settings.get(settings.enable_sim):
            current_player_id = self.current_player.playerid if self.current_player else None
            self.board_queue.put((boards, current_player_id, settings.get(settings.number_simulations, 1000),
                                  settings.get(settings.number_threads, 3), round_number, None, revealed))

    def end_hindsight(self, round_num, summary, revealed):
        before = self.sim_results.get(round_num) or {}
        self.sim_results.setdefault(round_num, {})["hindsight"] = dict(summary, revealed="; ".join(
            text for kind, text in revealed.items() if kind != "hand_unused"))
        lines = {tr(REVEALED_LABELS[kind]): text for kind, text in revealed.items()}
        lines[tr("Win with it")] = (f"{percent_text(before['win-percent'])} > {percent_text(summary['win-percent'])}"
                                    if 'win-percent' in before else percent_text(summary['win-percent']))
        self.overlay_state.add_adv_lines(lines)
        self.update_luck(round_num, again=True)
        self.save_hindsight()

    def save_hindsight(self):
        """The odds worked out again after a game's last fight can arrive once the game is saved: save it again with
        them (the Luck tab and Match History read the saved game)."""
        if self.saved_match is None:
            return
        match_data, session_id = self.saved_match
        attach_sim_results(match_data, self.sim_results)
        try:
            self.player_stats.save_match_info(match_data, session_id)
        except Exception:
            logging.exception("Couldn't save the match details again")
            return
        self.refresh_stats_views()

    def simulation_error(self, error, round_num):
        self.sim_results[round_num] = {"error": error}

    def show_overlay(self):
        self.overlay.update_visibility()  # (on, and the game open and, if asked, in front: OverlayWindow.should_show)

    def show_scores(self):
        if settings.get(settings.streamable_score_list):
            self.streamable_scores.show()
        else:
            self.streamable_scores.hide()

    def update_hero_discover(self, hero_ids):
        self.hero_selection.update_heroes(hero_ids, self.player_stats, self.overlay_state)
        if settings.get(settings.auto_switch_to_hero_select):
            self.main_tabs.setCurrentIndex(1)

    def export_last_comp(self):
        if self.most_recent_combat:
            with open(paths.sbbtracker_folder.joinpath("last_combat.json"), "w") as file:
                json.dump(sim_input.to_sim_input(self.most_recent_combat), file)

    def open_discord(self):
        open_url(self, 'https://discord.com/invite/2AJctfj239')

    def open_github_release(self):
        open_url(self, f"https://github.com/{updater.GITHUB_REPO}/releases/latest")

    def open_issues(self):
        open_url(self, f"https://github.com/{updater.GITHUB_REPO}/issues")

    def show_patch_notes(self):
        try:
            with open(patch_notes_file, "r", encoding="utf-8", errors="replace") as file:
                patch_notes = file.read()
                PatchNotesDialog(self, patch_notes).exec()
                settings.set_(settings.show_patch_notes, False)
        except Exception:
            logging.exception("Couldn't read patch notes file!")

    def manual_update_check(self):
        if self.manual_check is not None and self.manual_check.isRunning():
            return
        self.manual_check = updater.ManualCheckThread()
        self.manual_check.checked.connect(self.manual_update_checked)
        self.manual_check.start()

    def manual_update_checked(self, update_avail, patch_notes, reached):
        self.handle_update(update_avail, patch_notes)
        if not update_avail:
            # the banner only appears for an update: say something when there isn't one, or the button looks dead
            QMessageBox.information(self.settings_window, tr("Updater"),
                                    tr("You have the latest version.") if reached else
                                    tr("Couldn't check for updates. Is the internet connection working?"))

    def handle_update(self, update_avail, patch_notes):
        if update_avail:
            self.update_banner.show()
            try:
                with open(patch_notes_file, "w", encoding="utf-8") as file:
                    file.write(patch_notes or "")
            except Exception:
                logging.exception("Couldn't write patch notes!")

    def install_update(self):
        if paths.os_name == "Windows":
            if self.update_install is not None and self.update_install.isRunning():
                return
            dialog = QDialog(self)
            dialog.setWindowTitle(tr("Updater"))
            dialog_layout = QVBoxLayout(dialog)
            self.download_progress = QProgressBar(dialog)
            dialog_layout.addWidget(QLabel(tr("Downloading update...")))
            dialog_layout.addWidget(self.download_progress)
            dialog.show()
            self.update_dialog = dialog
            logging.info("Starting download...")
            self.update_install = updater.InstallUpdateThread()
            self.update_install.progress.connect(self.download_progress.setValue)
            self.update_install.done.connect(self.update_installed)
            self.update_install.start()
        else:
            self.open_github_release()

    def update_installed(self, started):
        self.update_dialog.close()
        if not started:
            reply = QMessageBox.warning(self, tr("Updater"),
                                        tr("The update couldn't be downloaded or didn't pass its integrity "
                                           "check, so it wasn't installed.") + "\n\n" +
                                        tr("Open the releases page to download it yourself?"),
                                        QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                self.open_github_release()
            return
        settings.set_(settings.show_patch_notes, True)
        self.close()
        QApplication.quit()

    def export_csv(self):
        filepath, filetype = QFileDialog.getSaveFileName(parent=None, caption='Export to .csv',
                                                         dir=str(Path(os.environ['USERPROFILE']).joinpath("Documents")),
                                                         filter="Text CSV (*.csv)")
        if filepath:
            self.player_stats.export(Path(filepath))

    def delete_stats(self, window):
        reply = QMessageBox.question(window, tr("Delete all Stats"), tr("Do you want to delete *ALL* saved stats?"))
        if reply == QMessageBox.Yes:
            self.player_stats.delete()
            self.stats_edited()

    def reattach_to_log(self):
        try:
            os.remove(log_parser.offsetfile)
        except Exception as e:
            logging.warning(str(e))
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.graph_loader is None:
            # The window is up: now load matplotlib, in the background, so the graphs are ready before anyone
            # opens them without start-up waiting for it. (A moment later, so the first paint isn't competing.)
            self.graph_loader = plotting.PreloadThread()
            self.graph_loader.finished.connect(self.build_graphs)
            QTimer.singleShot(50, self.graph_loader.start)

    def build_graphs(self):
        """Give each graph its canvas, one per pass through the event loop so the window stays responsive."""
        waiting = [graph for graph in (self.live_graphs, self.stats_graph,
                                       *(hero.histogram for hero in self.hero_selection.heroes)) if not graph.built]
        if waiting:
            try:
                waiting[0].build()
            except Exception:
                logging.exception("Couldn't set up the graphs")
                return
            QTimer.singleShot(0, self.build_graphs)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and not self.isMinimized():
            # back from the taskbar: draw the graphs that were left alone while nobody could see them
            for graph in (getattr(self, "live_graphs", None), getattr(self, "stats_graph", None),
                          getattr(self, "hero_selection", None)):
                if graph is not None:
                    graph.draw_when_shown()

    def closeEvent(self, *args, **kwargs):
        settings.set_(settings.main_window_geometry, bytes(self.saveGeometry().toBase64()).decode("ascii"))
        if self._replay_window is not None:
            self._replay_window.close()  # (saves where it is)
        super(QMainWindow, self).closeEvent(*args, **kwargs)
        # Save first. The worker threads are not terminate()d: killing a thread that is running Python
        # can leave the interpreter lock held and freeze the process. application.main() ends the
        # process (threads and simulator workers included) once the event loop returns.
        self.player_stats.save()
        self.overlay.close()
        self.streamer_overlay.close()
        self.streamable_scores.close()
        settings.save()
        # Qt only quits on its own when the last visible window closes; another top-level window (a dialog,
        # an overlay) can keep the event loop, and so the process, alive. Closing this window ends the app.
        QApplication.quit()


class MatchHistory(QWidget):
    def __init__(self, parent, player_stats: stats.PlayerStats):
        super().__init__()
        self.parent = parent
        self.player_stats = player_stats
        self.match_history_table = QTableWidget(stats.stats_per_page, 7)  # (Luck: show_luck_column; Replay)
        self.page = 1
        self.page_games = []  # the games on the page shown, newest first
        self.display_starting_hero = 0
        self.filter_ = settings.get(settings.filter_)
        if self.filter_ not in default_dates:
            self.filter_ = tr("All Matches")
            settings.set_(settings.filter_, self.filter_)
        self.match_history_table.setHorizontalHeaderLabels([tr("Starting Hero"), tr("Ending Hero"), tr("Place"),
                                                            tr("+/- MMR"), tr("Mode"), tr("Luck"), tr("Replay")])
        self.match_history_table.setColumnWidth(0, 140)
        self.match_history_table.setColumnWidth(1, 140)
        self.match_history_table.setColumnWidth(2, 80)
        self.match_history_table.setColumnWidth(3, 85)
        self.match_history_table.setColumnWidth(4, 85)
        self.match_history_table.setColumnWidth(5, 70)
        self.match_history_table.setColumnWidth(6, 95)
        self.match_history_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.match_history_table.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)

        self.match_history_table.setContextMenuPolicy(Qt.CustomContextMenu)

        def history_menu(position):
            menu = QMenu()
            replay_action = menu.addAction(tr("Replay fights"))
            delete_action = menu.addAction(tr("Delete"))
            action = menu.exec(self.match_history_table.mapToGlobal(position))
            item = self.match_history_table.itemAt(position)
            if action == replay_action and item is not None:
                self.replay_row(item.row())
            if action == delete_action and item is not None:
                # an empty row below the last match deletes nothing (it used to delete a match further up)
                self.player_stats.delete_entry(item.row() + (self.page - 1) * stats.stats_per_page, reverse=True)
                # the main window saves and refreshes the hero stats, challenge tables and graph as well
                getattr(self.parent, "stats_edited", self.update_history_table)()

        self.match_history_table.customContextMenuRequested.connect(history_menu)

        paged_table = QWidget()
        self.paged_table = paged_table
        self.luck_column_shown = True
        self.index_timer = QTimer(self)  # runs while the history index is being built (update_luck_column)
        self.index_timer.timeout.connect(self.check_index)
        # room for every column plus the row numbers, frame and margins (a fixed 533 px cut off Mode)
        columns = sum(self.match_history_table.columnWidth(i) for i in range(self.match_history_table.columnCount()))
        paged_table.setFixedWidth(columns + 170)
        # short columns fit their contents and the hero columns share the rest, so nothing is cut off
        header = self.match_history_table.horizontalHeader()
        for column in range(self.match_history_table.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.Stretch if column < 2 else QHeaderView.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.Fixed)  # (the Replay buttons are cell widgets: contents can't size it)
        self.match_history_table.setColumnWidth(6, 100)
        paged_layout = QVBoxLayout(paged_table)

        buttons_widget = QWidget()
        page_buttons = QHBoxLayout(buttons_widget)
        self.prev_button = QPushButton("<")
        self.prev_button.clicked.connect(self.page_down)
        self.prev_button.setMaximumWidth(50)
        self.next_button = QPushButton(">")
        self.next_button.setMaximumWidth(50)
        self.next_button.clicked.connect(self.page_up)

        self.page_indicator = QLabel("1")
        self.page_indicator.setFont(QFont("Roboto", 16))

        page_buttons.addWidget(self.prev_button, alignment=Qt.AlignRight)
        page_buttons.addWidget(self.page_indicator, alignment=Qt.AlignCenter | Qt.AlignVCenter)
        page_buttons.addWidget(self.next_button, alignment=Qt.AlignLeft)
        page_buttons.setSpacing(0)

        paged_layout.addWidget(self.match_history_table)
        paged_layout.addWidget(buttons_widget)
        paged_table.resize(200, paged_table.height())

        stats_widget = QWidget()
        stats_layout = QVBoxLayout(stats_widget)
        self.stats_table = QTableWidget(asset_utils.get_num_heroes() + 1, 6)
        self.stats_table.setHorizontalHeaderLabels([tr(heading) for heading in stats.headings])
        self.stats_table.setColumnWidth(0, 130)
        self.stats_table.setColumnWidth(1, 115)
        self.stats_table.setColumnWidth(2, 115)
        self.stats_table.setColumnWidth(3, 90)
        self.stats_table.setColumnWidth(4, 90)
        self.stats_table.setColumnWidth(5, 110)
        self.stats_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stats_table.setFocusPolicy(Qt.NoFocus)
        self.stats_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.stats_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stats_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.stats_table.setStyleSheet("""
QTabBar::tab:left,
QTabBar::tab:right{
  padding: 1px 0;
  width: 30px;
}""")
        self.stats_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.stats_table.horizontalHeader().sectionClicked.connect(self.sort_stats)

        filter_widget = QWidget()
        self.toggle_hero = FitComboBox()
        hero_types = [tr("Starting Heroes"), tr("Ending Heroes")]
        self.toggle_hero.activated.connect(self.toggle_heroes)
        self.toggle_hero.addItems(hero_types)
        self.filter_combo = FitComboBox()
        self.filter_combo.addItems(default_dates)
        index = self.filter_combo.findText(self.filter_)
        if index != -1:  # -1 for not found
            self.filter_combo.setCurrentIndex(index)
        self.filter_combo.activated.connect(self.filter_stats)
        self.mode_combo = FitComboBox()
        self.mode_combo.addItems(mode_filters)
        self.mode_combo.setCurrentIndex(mode_filters.index(get_mode_filter() or all_modes))
        self.mode_combo.activated.connect(self.filter_mode)
        self.sort_col = 0
        self.sort_asc = False

        filter_layout = QHBoxLayout(filter_widget)
        filter_layout.addWidget(self.toggle_hero)
        filter_layout.addWidget(self.filter_combo)
        filter_layout.addWidget(self.mode_combo)

        stats_layout.addWidget(filter_widget)
        stats_layout.addWidget(self.stats_table)

        tables_layout = QHBoxLayout(self)
        tables_layout.addWidget(paged_table)
        tables_layout.addWidget(stats_widget)

        table_font = QFont("Roboto")
        table_font.setPixelSize(14)

        self.update_history_table()
        self.update_stats_table()

    def show_luck_column(self, shown: bool):
        """The Luck column (docs/specs/luck.md) is there while the luck meter is on."""
        self.luck_column_shown = shown
        table = self.match_history_table
        table.setColumnHidden(5, not shown)
        columns = sum(table.columnWidth(i) for i in range(table.columnCount()) if not table.isColumnHidden(i))
        self.paged_table.setFixedWidth(columns + 170)
        if shown:
            self.update_luck_column()

    def update_luck_column(self):
        """The HP luck of each game on this page, coloured like the overlay line."""
        table = self.match_history_table
        if not self.luck_column_shown:
            return
        index = history_index.default_index()
        if index.syncing and not index.wait_until_current(0):
            self.index_timer.start(1000)  # (rebuilt at start-up, after an update: read again once it's done)
        ids = self.player_stats.get_page_session_ids(self.page)
        try:
            luck_of = index.game_luck([i for i in ids if i])
        except Exception:
            logging.exception("Couldn't read the luck of the games")
            luck_of = {}
        for row, session_id in enumerate(ids):
            hp, fights = luck_of.get(session_id, (None, 0))
            item = QTableWidgetItem(luck.signed_hp(hp) if hp is not None else "")
            item.setTextAlignment(Qt.AlignCenter)
            if hp is not None:
                item.setForeground(QColor(luck.color_for_hp(hp, luck.GAME_FULL_HP)))
                item.setToolTip(tr("HP saved (+) or lost (−) against the simulator's odds, over {0} fights")
                                .format(fights))
            table.setItem(row, 5, item)

    def check_index(self):
        if history_index.default_index().wait_until_current(0):
            self.index_timer.stop()
            self.update_luck_column()

    def page_up(self):
        if self.page < self.player_stats.get_num_pages():
            self.page += 1
        self.update_history_table()

    def page_down(self):
        if self.page > 1:
            self.page -= 1
        self.update_history_table()

    def replay_row(self, row: int):
        """Open the fight replay for the game in a row of the table."""
        if 0 <= row < len(self.page_games):
            getattr(self.parent, "open_replay_game", lambda game: None)(self.page_games[row])

    def update_history_table(self):
        # deleting matches can leave this page past the last one
        self.page = max(1, min(self.page, self.player_stats.get_num_pages()))
        history = self.player_stats.get_page(self.page)
        update_table(self.match_history_table, history)
        self.page_games = self.player_stats.get_page_games(self.page)
        for row in range(stats.stats_per_page):  # (a Replay button for each game; none in the empty rows)
            if row < len(self.page_games):
                button = QPushButton(tr("▶ Replay"))
                button.setFlat(True)
                button.clicked.connect(lambda _=False, row=row: self.replay_row(row))
                self.match_history_table.setCellWidget(row, 6, button)
            else:
                self.match_history_table.removeCellWidget(row, 6)
        self.update_luck_column()
        start_num = (self.page - 1) * stats.stats_per_page + 1
        self.match_history_table.setVerticalHeaderLabels([str(i) for i in range(start_num,
                                                                                start_num + stats.stats_per_page + 1)])
        self.page_indicator.setText(f'Page {self.page} of {max(1, self.player_stats.get_num_pages())}')

    def update_stats_table(self):
        start, end = get_date_range(self.filter_)
        hero_stats = self.player_stats.filter(start, end, self.sort_col, self.sort_asc, get_mode_filter())
        chosen_stats = hero_stats[self.display_starting_hero]
        update_table(self.stats_table, chosen_stats)

    def toggle_heroes(self, index: int):
        self.display_starting_hero = index
        self.update_stats_table()

    def filter_stats(self):
        self.filter_ = self.filter_combo.currentText()
        settings.set_(settings.filter_, self.filter_)
        self.update_stats_table()
        self.filters_changed()

    def filter_mode(self):
        mode = self.mode_combo.currentText()
        settings.set_(settings.mode_filter, mode if mode in stats.filterable_modes else "")
        self.update_stats_table()
        self.parent.stats_graph.update_graph()
        self.filters_changed()

    def filters_changed(self):
        notify = getattr(self.parent, "stats_filters_changed", None)
        if notify:
            notify(self)

    def reload_filters(self):
        """Another tab changed the date or mode filter: show the saved one."""
        self.filter_ = settings.get(settings.filter_)
        if self.filter_ not in default_dates:
            self.filter_ = all_matches
        self.filter_combo.setCurrentIndex(self.filter_combo.findText(self.filter_))
        self.mode_combo.setCurrentIndex(mode_filters.index(get_mode_filter() or all_modes))
        self.update_stats_table()
        self.parent.stats_graph.update_graph()

    def sort_stats(self, index: int):
        # ▼ ▲
        self.sort_asc = (self.sort_col == index) and (not self.sort_asc)
        self.sort_col = index
        headings = [tr(heading) for heading in stats.headings]  # (untranslated, the columns went back to English)
        headings[index] = headings[index] + ("▼" if self.sort_asc else "▲")
        self.stats_table.setHorizontalHeaderLabels(headings)
        self.update_stats_table()

class AroundTheWorld(QWidget):
    def __init__(self, parent, player_stats: stats.PlayerStats):
        super().__init__()

        self.parent = parent
        self.player_stats = player_stats
        
        self.winner_list, self.to_win_list = player_stats.generate_around_the_world_stats()

        self.to_win_table = QTableWidget(len(self.to_win_list), 2)       
        self.to_win_table_headings = [tr("Hero"), tr("Tries")]
        self.to_win_table.setHorizontalHeaderLabels(self.to_win_table_headings)
        self.to_win_table.setColumnWidth(0, 140)
        self.to_win_table.setColumnWidth(1, 100)
        self.to_win_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.to_win_table.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.to_win_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.to_win_table.horizontalHeader().sectionClicked.connect(self.sort_to_win_table)
        self.to_win_table_sort_col = 0
        self.to_win_table_sort_asc = False

        self.winner_table = QTableWidget(len(self.winner_list), 5)
        
        self.winner_table_headings = [tr("Hero"), tr("Plays"), tr("Wins"), tr("First"), tr("Tries")]
        self.winner_table.setHorizontalHeaderLabels(self.winner_table_headings)
        self.winner_table.setColumnWidth(0, 140)
        self.winner_table.setColumnWidth(1, 100)
        self.winner_table.setColumnWidth(2, 100)
        self.winner_table.setColumnWidth(3, 100)
        self.winner_table.setColumnWidth(4, 100)
        
        self.winner_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.winner_table.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.winner_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.winner_table.horizontalHeader().sectionClicked.connect(self.sort_winner_table)
        self.winner_table_sort_col = 0
        self.winner_table_sort_asc = False

        tables_layout = QHBoxLayout(self)

        to_win = QWidget(self)
        to_win_table_layout = QVBoxLayout(to_win)
        to_win_table_layout.addWidget(QLabel("Remaining Heroes"))
        to_win_table_layout.addWidget(self.to_win_table)

        winner = QWidget(self)
        winner_table_layout = QVBoxLayout(winner)
        winner_table_layout.addWidget(QLabel("Completed Heroes"))
        winner_table_layout.addWidget(self.winner_table)
        tables_layout.addWidget(to_win,30)
        tables_layout.addWidget(winner,70)

        table_font = QFont("Roboto")
        table_font.setPixelSize(14)
        self.update_to_win_table()
        self.update_winner_table()
        #import code
        #code.interact(local=locals())

    def update_tables(self):
        self.winner_list, self.to_win_list = self.player_stats.generate_around_the_world_stats()
        self.update_winner_table()
        self.update_to_win_table()

    def update_to_win_table(self):
        self.to_win_table.setRowCount(len(self.to_win_list))
        update_table(self.to_win_table, self.to_win_list)

    def update_winner_table(self):
        self.winner_table.setRowCount(len(self.winner_list))
        update_table(self.winner_table, self.winner_list)

    def sort_winner_table(self, index: int):
        self.winner_list, self.to_win_list = self.player_stats.generate_around_the_world_stats()
        # ▼ ▲
        self.winner_table_sort_asc = (self.winner_table_sort_col == index) and (not self.winner_table_sort_asc)
        self.winner_table_sort_col = index
        headings = self.winner_table_headings.copy()
        headings[index] = headings[index] + ("▼" if self.winner_table_sort_asc else "▲")
        self.winner_table.setHorizontalHeaderLabels(headings)

        self.winner_list.sort(key = lambda x:x[self.winner_table_sort_col], reverse = self.winner_table_sort_asc)

        self.update_winner_table()
    
    def sort_to_win_table(self, index: int):
        # ▼ ▲
        self.to_win_table_sort_asc = (self.to_win_table_sort_col == index) and (not self.to_win_table_sort_asc)
        self.to_win_table_sort_col = index
        headings = self.to_win_table_headings.copy()
        headings[index] = headings[index] + ("▼" if self.to_win_table_sort_asc else "▲")
        self.to_win_table.setHorizontalHeaderLabels(headings)

        self.to_win_list.sort(key = lambda x:x[self.to_win_table_sort_col], reverse = self.to_win_table_sort_asc)

        self.update_to_win_table()


class GraphPlot:
    """One live graph: the tab page it sits on, what draws it, whether it is behind the latest player updates, and
    its canvas and axes, which don't exist until matplotlib has been loaded (see sbbtracker.plotting)."""
    def __init__(self, page, draw):
        self.page = page
        self.draw = draw
        self.stale = False
        self.canvas = self.ax = None


class LiveGraphs(QWidget):
    def __init__(self):
        super().__init__()
        self.layout = QVBoxLayout(self)
        self.user_palette = settings.get(settings.live_palette)
        self.states = None
        self.built = False

        graphs_tabs = QTabWidget(self)
        self.plots = []
        for title, draw in ((tr("Health Graph"), graphs.live_health_graph), (tr("XP Graph"), graphs.xp_graph)):
            page = QWidget()
            QVBoxLayout(page).setContentsMargins(0, 0, 0, 0)
            graphs_tabs.addTab(page, title)
            self.plots.append(GraphPlot(page, draw))
        self.layout.addWidget(graphs_tabs)
        graphs_tabs.currentChanged.connect(self.draw_when_shown)

        # Redrawing is slow, and catching up on a game from the log sends hundreds of updates at once:
        # redraw at most every 300 ms instead of once per update, so the window stays responsive.
        self.redraw_timer = QTimer(self)
        self.redraw_timer.setSingleShot(True)
        self.redraw_timer.setInterval(300)
        self.redraw_timer.timeout.connect(self.redraw)

    def set_color_palette(self, palette):
        self.user_palette = palette
        self.update_graph()

    def build(self):
        """Create the canvases. The main window calls this once matplotlib has loaded in the background; a graph
        that has to be drawn before then calls it itself, and waits for the import."""
        if not self.built:
            for plot in self.plots:
                plot.canvas, plot.ax = plotting.new_canvas(figsize=(13.5, 18))
                plot.page.layout().addWidget(plot.canvas)
            self.built = True

    def update_graph(self, states: graphs.LivePlayerStates = None):
        if states:
            self.states = states
        for plot in self.plots:
            plot.stale = True
        if not self.redraw_timer.isActive():
            self.redraw_timer.start()

    def redraw(self):
        """Draw the graphs that are out of date and on screen. A graph nobody can see (another tab is open, or the
        tracker is minimized, as it usually is during a game) costs nothing until it is looked at: matplotlib
        renders a canvas in full even when it is hidden, about 170 ms for the two of them on every update."""
        if not self.states or self.window().isMinimized():
            return
        for plot in self.plots:
            if not plot.stale or not plot.page.isVisible():
                continue
            self.build()
            try:
                plot.ax.cla()
                plot.draw(self.states, plot.ax, self.user_palette)
                plot.canvas.draw_idle()
                plot.stale = False
            except (IndexError, KeyError, ValueError, RuntimeError) as e:
                # the log thread changed the states mid-draw (a new game starting); the next update redraws
                logging.debug(f"Skipped a graph update: {e!r}")

    def draw_when_shown(self, *_):
        # after this event, once Qt has finished showing the widgets
        QTimer.singleShot(0, self.redraw)

    def showEvent(self, event):
        # the tab was opened, or the window restored from the taskbar
        super().showEvent(event)
        self.draw_when_shown()


class StatsGraph(QWidget):
    def __init__(self, player_stats: stats.PlayerStats):
        super().__init__()
        self.player_stats = player_stats

        self.figure = None
        self.stale = False
        self.canvas = self.ax = None  # made by build(), once matplotlib is loaded

        self.graph_selection = FitComboBox()
        self.graph_selection.setMaximumWidth(200)
        self.graph_selection.addItems(graphs.graph_types)
        self.graph_selection.activated.connect(self.update_graph)

        self.selection = graphs.mmr_change

        self.mmr_range = FitComboBox()
        self.mmr_range.setMaximumWidth(200)
        self.mmr_range.addItems(["25", "50", "100"])
        self.mmr_range.activated.connect(self.update_mmr_range)
        self.range_label = QLabel(tr("# Matches"))

        self.range = 25

        self.layout = QVBoxLayout(self)
        combo_layout = QHBoxLayout(self)
        combo_layout.addWidget(self.graph_selection, alignment=Qt.AlignLeft)
        combo_layout.addWidget(self.range_label, alignment=Qt.AlignRight)
        combo_layout.addWidget(self.mmr_range, alignment=Qt.AlignLeft)
        combo_layout.addStretch()
        self.layout.addLayout(combo_layout)
        self.layout.addStretch()  # under the selectors, where the canvas goes

        self.update_graph()

    @property
    def built(self):
        return self.canvas is not None

    def build(self):
        """Create the canvas (see LiveGraphs.build)."""
        if self.canvas is None:
            self.canvas, self.ax = plotting.new_canvas(figsize=(13.5, 18))
            self.layout.takeAt(self.layout.count() - 1)  # the stretch that held its place
            self.layout.addWidget(self.canvas)

    def update_graph(self):
        self.selection = self.graph_selection.currentText()
        self.mmr_range.setVisible(self.selection in graphs.ranged_graphs)
        self.range_label.setVisible(self.selection in graphs.ranged_graphs)
        if not self.isVisible() or self.window().isMinimized():
            # Nobody can see it (at startup, or a game ending while another tab is open): a full render takes
            # about 150 ms of the UI thread, so leave it until the tab is shown.
            self.stale = True
            return
        self.stale = False
        self.build()
        self.ax.cla()
        df = self.player_stats.select("1970-01-01", date.today().isoformat(), get_mode_filter())
        self.figure = graphs.stats_graph(df, self.selection, self.ax, self.range)
        self.canvas.draw()

    def draw_when_shown(self):
        # after this event, once Qt has finished showing the widgets
        QTimer.singleShot(0, self.draw_if_stale)

    def draw_if_stale(self):
        if self.stale:
            self.update_graph()

    def showEvent(self, event):
        super().showEvent(event)
        self.draw_when_shown()

    def update_mmr_range(self):
        self.range = int(self.mmr_range.currentText())
        self.update_graph()


class HeroSelection(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.heroes = [HeroStatsWidget(self) for _ in range(0, 4)]
        self.hero_ids = []  # the heroes offered last
        layout = QHBoxLayout(self)
        for widget in self.heroes:
            layout.addWidget(widget)

    def show_account(self, player_stats: stats.PlayerStats, overlay_state):
        """Another account was picked: its numbers for the heroes shown here, and on the overlay while they are
        still being picked from (later in the game they must not come back)."""
        self.update_heroes(self.hero_ids, player_stats, overlay_state if overlay_state.hero_rates else None)

    def update_heroes(self, hero_ids, player_stats: stats.PlayerStats, overlay_state):
        self.hero_ids = hero_ids
        for i in range(0, min(4, len(hero_ids))):
            hero_id = hero_ids[i]
            hero_name = asset_utils.get_card_name(hero_id)
            placement, matches, histogram = player_stats.get_stats_for_hero(
                *get_date_range(settings.get(settings.filter_)), hero_name, get_mode_filter())
            # first places among the same games as the other numbers (the All Hero Challenge tab has its own dates)
            wins = int(histogram[0][0])

            self.heroes[i].update_hero(placement, matches, wins, histogram, hero_id)
            if overlay_state is not None:
                overlay_state.update_hero_rates(i, placement, matches)

    def draw_when_shown(self):
        for widget in self.heroes:
            widget.histogram.draw_when_shown()


class HeroStatsWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)

        font = QFont("Roboto", 20)
        self.placement = QLabel("Avg Placement: " + "0.00")
        self.placement.setFont(font)
        self.num_matches = QLabel("Matches: " + "0")
        self.num_matches.setFont(font)
        self.num_wins = QLabel(tr("Wins") + ": 0")
        self.num_wins.setFont(font)
        self.hero_label = QLabel()
        self.hero_label.setFont(font)
        self.hero_name_label = QLabel()
        self.hero_name_label.setFont(font)
        self.histogram = HistogramWidget(self)
        self.histogram.setFixedSize(300, 250)

        layout = QVBoxLayout(self)
        layout.addWidget(self.hero_name_label, alignment=Qt.AlignCenter)
        layout.addWidget(self.hero_label, alignment=Qt.AlignCenter)
        layout.addWidget(self.placement, alignment=Qt.AlignHCenter | Qt.AlignTop)
        layout.addWidget(self.num_matches, alignment=Qt.AlignCenter | Qt.AlignTop)
        layout.addWidget(self.num_wins, alignment=Qt.AlignCenter | Qt.AlignTop)
        layout.addWidget(self.histogram, alignment=Qt.AlignCenter | Qt.AlignTop)
        layout.addStretch()

    def update_hero(self, placement, matches, wins, histogram, hero_id):
        hero_name = asset_utils.get_card_name(hero_id)
        pixmap = QPixmap(asset_utils.get_card_path(hero_id))
        self.hero_label.setPixmap(pixmap)
        self.hero_name_label.setText(hero_name)
        self.placement.setText(tr("Avg Place") + ": " + str(placement))
        self.num_matches.setText(tr("# Matches") + ": " + str(matches))
        self.num_wins.setText(tr("Wins") + ": " + str(wins))
        self.histogram.draw_hist(histogram)


class HistogramWidget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.figure = None
        self.series = None
        self.stale = False
        self.canvas = self.ax = None  # made by build(), once matplotlib is loaded
        QVBoxLayout(self)

    @property
    def built(self):
        return self.canvas is not None

    def build(self):
        """Create the canvas (see LiveGraphs.build)."""
        if self.canvas is None:
            # constrained layout keeps the title and tick labels inside the small widget at any size
            self.canvas, self.ax = plotting.new_canvas(figsize=(3, 2.5), constrained_layout=True)
            self.layout().addWidget(self.canvas)

    def draw_hist(self, series):
        self.series = series
        if not self.isVisible() or self.window().isMinimized():
            # Nobody can see it. Each of the four takes about 40 ms of the UI thread, for every hero pick (and
            # for every game in the log when it is read from the start), so leave it until the tab is shown.
            self.stale = True
            return
        self.stale = False
        self.build()
        self.ax.cla()
        counts = series[0]
        self.ax.bar(np.arange(1,9), counts, width=1)
        self.ax.set_xticks(np.arange(1,9))
        # counts of games: whole numbers from 0, even when this hero has no games yet
        self.ax.set_ylim(0, max(1, max(counts, default=0)))
        self.ax.yaxis.set_major_locator(plotting.load().MaxNLocator(integer=True))
        self.ax.set_title(tr("Placements"))
        self.canvas.draw()

    def draw_when_shown(self):
        # after this event, once Qt has finished showing the widgets
        QTimer.singleShot(0, self.draw_if_stale)

    def draw_if_stale(self):
        if self.stale and self.series is not None:
            self.draw_hist(self.series)

    def showEvent(self, event):
        super().showEvent(event)
        self.draw_when_shown()
