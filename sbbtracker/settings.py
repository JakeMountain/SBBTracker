import json
import logging
import os
from tempfile import NamedTemporaryFile

from sbbtracker import paths

settings_file = paths.sbbtracker_folder.joinpath("settings.json")


def load():
    if settings_file.exists():
        try:
            with open(settings_file, "r") as json_file:
                loaded = json.load(json_file)
            if isinstance(loaded, dict):
                return loaded
            logging.error("The settings file doesn't hold settings; using the defaults")
        except Exception as e:
            logging.error("Couldn't load settings file!")
            logging.error(str(e))
    return {}


VERSION = 5
COMPS_SIZE_AT_100 = 0.8  # the board popup at "100%" is what 80% was before settings version 1


class Setting:
    def __init__(self, key, default):
        self.key = key
        self.default = default


def default_threads():
    """Simulator processes: half the logical CPUs, up to 8. Measured on 20: 3 workers took 2.95 s for a late-game
    board, 9 took 1.56 s, and 12 barely more (1.50 s)."""
    return min(8, max(1, (os.cpu_count() or 2) // 2))


def max_threads():
    return max(4, os.cpu_count() or 4)


def migrate(loaded: dict) -> dict:
    """Bring settings saved by an older tracker up to date, once (the version is saved with them)."""
    if loaded and loaded.get("settings-version", 0) < 1:
        # Version 1 made the board popup smaller at each scaling value. Keep the size people had chosen.
        if isinstance(loaded.get("overlay-comps-scaling"), (int, float)):
            loaded["overlay-comps-scaling"] = min(250, max(50, round(loaded["overlay-comps-scaling"] /
                                                                     COMPS_SIZE_AT_100)))
        # The old default was 0 (opaque), and reading a setting stores its default, so nearly every saved 0 is
        # that default rather than a choice. The new default is half transparent.
        if loaded.get("boardcomp-transparency") == 0:
            loaded["boardcomp-transparency"] = 50
    if loaded and loaded.get("settings-version", 0) < 2:
        # Version 2 made the default 30%. 4.18 (version 1) stored its default of 50 for everyone: move that one.
        if loaded.get("boardcomp-transparency") == 50:
            loaded["boardcomp-transparency"] = 30
    if loaded and loaded.get("settings-version", 0) < 3:
        # Version 3 sizes the simulator to the machine. The old default was 3 (the most allowed was 4), and reading
        # a setting stores its default, so a saved 3 is nearly always that default.
        if loaded.get("number-threads") == 3:
            loaded["number-threads"] = default_threads()
    if loaded and loaded.get("settings-version", 0) < 4:
        # Version 4 made the board popup 30% smaller: it covered the game's own panel for the hovered player (hero,
        # win streak, alignment). Move the old defaults: 100, and 125, which version 1 made of the default before it.
        if loaded.get("overlay-comps-scaling") in (100, 125):
            loaded["overlay-comps-scaling"] = overlay_comps_scaling.default
    if loaded and loaded.get("settings-version", 0) < 5:
        # Version 5 came with a simulator that is about a thousand times as fast: 10,000 fights take less time than the
        # old default of 1,000 did, and the odds hold still between two runs. Move that default.
        if loaded.get("number-simulations") == 1000:
            loaded["number-simulations"] = number_simulations.default
    loaded["settings-version"] = VERSION
    return loaded


# hidden
filter_ = Setting("filter", "All Matches")
mode_filter = Setting("mode-filter", "")  # "" for all but practice and group games, else Ranked / Practice / SBB99 / Group
# the Units tab (the date and mode filters are the Match History's, above)
unit_stats_golden = Setting("unit-stats-golden", "merge")  # merge / split / golden-only
unit_stats_min_fights = Setting("unit-stats-min-fights", 20)  # a unit's row needs this many fights, or a quarter of it in games
unit_stats_min_partner_games = Setting("unit-stats-min-partner-games", 5)  # boards with both units, in the "With" view
unit_stats_partners_tier6 = Setting("unit-stats-partners-tier6", False)
unit_stats_include_opponents = Setting("unit-stats-include-opponents", True)
luck_meter = Setting("luck-meter", True)  # the Luck tab, the overlay line and Match History's Luck column
# accounts.py (all replaced, never changed in place: the defaults are shared)
account_filter = Setting("account-filter", "")  # the account the stats are limited to ("" for all)
account_names = Setting("account-names", {})  # account id -> [the name it was last seen with, the day]
account_groups = Setting("account-groups", [])  # lists of the account ids that were combined
accounts_worked_out = Setting("accounts-worked-out", False)  # matches from before accounts were recorded: done once
asked_old_account = Setting("asked-old-account", False)
show_patch_notes = Setting("show-patch-notes", False)
player_id = Setting("player-id", False)
api_key = Setting("api-key", "")
prompt_data_collection = Setting("prompt-data-collection", True)
shown_welcome = Setting("shown-welcome", False)
main_window_geometry = Setting("main-window-geometry", "")
streamer_overlay_size = Setting("streamer-overlay-size", (0, 0))
auto_switch_to_hero_select = Setting('auto-switch-to-hero-select', True)
# general
language = Setting("lang", "en")
live_palette = Setting("live-palette", "paired")
matchmaking_only = Setting("matchmaking-only", False)
track_sbb99 = Setting("track-sbb99", False)
track_practice = Setting("track-practice", False)  # games against bots
save_stats = Setting("save-stats", True)
beta_updates = Setting("beta-updates", False)  # also offer GitHub pre-releases
#data
share_game_logs = Setting("share-game-logs", False)
share_logs_client_id = Setting("share-logs-client-id", "")
asked_share_game_logs = Setting("asked-share-game-logs", False)
# overlay
boardcomp_transparency = Setting("boardcomp-transparency", 30)
simulator_transparency = Setting("simulator-transparency", 0)
monitor = Setting("monitor", 0)
enable_overlay = Setting("enable-overlay", True)
lock_overlay = Setting("lock-overlay", False)
enable_sim = Setting("enable-sim", True)
enable_adv_sim_stats = Setting("enable-adv-sim-stats", False)
enable_comps = Setting("enable-comps", True)
enable_turn_display = Setting("enable-turn-display", True)
enable_hero_stats = Setting("enable-hero-stats", True)
disable_scaling = Setting("disable-scaling", False)
overlay_comps_scaling = Setting("overlay-comps-scaling", 70)
overlay_comps_position = Setting("overlay-comps-position", (0,0))
hide_overlay_in_bg = Setting("hide-overlay-in-bg", False)
show_tracker_button = Setting("show-tracker-button", True)
show_tracker_button_position = Setting("show-tracker-button-position", (0, 0))  # (0, 0): the default spot
simulator_position = Setting("simulator-position", (0, 0))
simulator_scale = Setting("simulator-scale", 100)
simulator_layout = Setting("simulator-layout", "row")  # "row" or "stacked"
odds_during_combat = Setting("odds-during-combat", False)  # rather than once the fight is over
odds_decimals = Setting("odds-decimals", False)  # 45.67% rather than 46%
simulator_adv_position = Setting("simulator-adv-position", (0, 0))
simulator_adv_scale = Setting("simulator-adv-scale", 100)
turn_indicator_position = Setting("turn-indicator-position", (0, 0))
number_simulations = Setting("number-simulations", 10_000)
number_threads = Setting("number-threads", default_threads())
turn_display_font_size = Setting("turn-display-font-size", 25)
turn_display_transparency = Setting("turn_display_transparency", 0)
# streaming
streaming_mode = Setting("streaming-mode", False)
stream_overlay_color = Setting("stream-overlay-color", "#FF00FF")
streamable_score_list = Setting("streamable-score-list", False)
streamable_score_max_len = Setting("streamable-score-max-len", 20)
streamable_scores = Setting("streamable-scores", [])
# advanced
export_comp_button = Setting("export-comp-button", False)
show_ids = Setting("show-ids", False)
show_id_window = Setting("show-id-window", False)
# the fight replay window
reduce_motion = Setting("reduce-motion", False)  # no animation when playing a fight
fight_replay_view = Setting("fight-replay-view", "")  # "" (real for fights that matched, side by side for the rest), "real" or "side"
fight_replay_geometry = Setting("fight-replay-geometry", "")
fight_replay_list_hidden = Setting("fight-replay-list-hidden", False)
fight_replay_sizes = Setting("fight-replay-sizes", [])  # the "what happened" divider
# around the world
atw_strict_mode = Setting("atw-strict-mode", False)
atw_start_date = Setting("atw-start-date", "2020-12-31")

settings_dict = migrate(load())  # (after every setting: migrate may read any of them)


def get(setting: Setting, default=None):
    if default is None:
        default = setting.default
    key = setting.key
    return settings_dict.setdefault(key, default)


def set_(setting: Setting, value):
    settings_dict[setting.key] = value
    return value


def toggle(setting: Setting):
    settings_dict[setting.key] = not settings_dict[setting.key]


def save():
    # next to the settings file, then swapped in atomically (see PlayerStats.save)
    # A copy first: the log and upload threads can add a key while this writes ("dictionary changed size during
    # iteration"). dict() copies in one step, under the interpreter lock.
    snapshot = dict(settings_dict)
    with NamedTemporaryFile(delete=False, mode='w', newline='', dir=str(settings_file.parent),
                            prefix="settings-", suffix=".tmp") as temp_file:
        json.dump(snapshot, temp_file, indent=2)
        temp_name = temp_file.name
    try:
        with open(temp_name) as file:
            json.load(file)
        os.replace(temp_name, settings_file)
    except Exception as e:
        logging.error("Couldn't save settings correctly")
        logging.error(str(e))
    finally:
        if os.path.exists(temp_name):  # not moved into place: don't leave it in the temp folder
            try:
                os.remove(temp_name)
            except OSError:
                pass
