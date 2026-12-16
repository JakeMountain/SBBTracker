"""
What the overlays show: one model that both the in-game overlay and the streamer overlay subscribe to.

The main window updates this; each overlay window connects its own widgets to the signals below when it is built, and
draws the current state once (OverlayWindow.sync_from_state), so a window made or shown later is not behind. A Qt
widget can't be in two windows, so each window has its own widgets: what they share is this, and nothing is forwarded
from one window to the other.

Only what both windows show is here. Where the game's window is, the mouse, and reading the portraits stay with the
game overlay (it writes the order it read into this model, so the streamer overlay gets the same one).
"""
from PySide6.QtCore import QObject, Signal

from sbbtracker import settings


def order_places(places: list, player_places: dict, player_gold: dict = None) -> list:
    """
    Portrait order, left to right, as player indices. `player_places` maps player index -> leaderboard place,
    `player_gold` player index -> gold. The game breaks a tie on place (players on the same health) with more gold
    first, then by seat: the order players first appear in the log, which is how the tracker numbers them. That fits
    every tie seen in screenshots so far (issue #1). Keeping the tracker's own previous order showed the wrong
    board for one of two tied players. Players with no place yet take the remaining slots.
    """
    player_gold = player_gold or {}
    known = sorted(player_places, key=lambda index: (player_places[index], -player_gold.get(index, 0), index))
    rest = [index for index in places if index not in player_places]
    return (known + rest)[:len(places)]


class OverlayState(QObject):
    round_changed = Signal(int)
    player_updated = Signal(int, object, str, int)  # player index, health, "level.xp", round
    hero_seen = Signal(int, str)  # player index, hero (when it changes: the game overlay warms up its portraits)
    comp_updated = Signal(int, object, int)  # player index, board, round
    hover_changed = Signal(int, bool)  # portrait slot, over it or not
    portrait_order_applied = Signal()
    brawl_changed = Signal(bool)  # hovers on: a game is on
    turn_display_changed = Signal(bool)
    hero_rates_changed = Signal(int, object, object, object)  # hero card, avg placement, matches, win status
    hero_rates_hidden = Signal()
    game_reset = Signal()
    # the simulator's odds
    chances_updated = Signal(float, float, float, float, float, int, dict)  # win, tie, loss, win dmg, loss dmg, round, adv
    chances_reset = Signal()
    chances_shown = Signal()  # the fight is over: the odds that were held back can be shown
    sim_error = Signal(str, int)
    adv_lines_added = Signal(dict)
    luck_changed = Signal(object)  # (this fight's luck, this game's average luck so far), or None when cleared
    crocs_changed = Signal(object)  # your Captain Crocs in the shop: {(zone, slot): what it holds} (croc_hover.py)

    def __init__(self, players: int = 8):
        super().__init__()
        self.num_players = players
        self.round_num = None  # None until a round is announced
        self.places = list(range(players))  # player indices, portrait order, left to right
        self.player_places = {}  # player index -> leaderboard place; the one source for self.places
        self.player_gold = {}  # player index -> gold, which breaks ties on place
        self.player_heroes = {}  # player index -> hero name in the log
        self.portrait_generation = 0  # bumped whenever the standings change: a portrait read is for one of them
        self.history = {}  # player index -> [(health, xp, round)] this game, for a window made later
        self.comps = {}  # player index -> (board, round) latest
        self.hero_rates = {}  # hero card -> (placement, matches, win status) while shown
        self.in_brawl = False
        self.turn_display_visible = False
        self.sim_events = []  # what the odds panel was told since the last board, in order
        self.luck = None  # (fight luck, game luck) of the fight just played, until the next board (docs/specs/luck.md)
        self.crocs = {}  # what your Crocs in the shop hold, by where they are (log_parser.Crocs.shop_view)

    def new_game(self, show_turn_display: bool):
        self.player_places.clear()
        self.player_gold.clear()
        self.player_heroes.clear()
        self.portrait_generation += 1
        self.places[:] = list(range(self.num_players))
        self.history.clear()
        self.comps.clear()
        self.hero_rates.clear()
        self.round_num = None
        self.set_crocs({})
        self.game_reset.emit()
        self.hero_rates_hidden.emit()
        self.in_brawl = True
        self.brawl_changed.emit(True)
        self.set_turn_display(show_turn_display)
        self.reset_chances()

    def end_game(self):
        self.hide_hero_rates()
        self.in_brawl = False
        self.brawl_changed.emit(False)
        self.set_turn_display(False)

    def set_turn_display(self, visible: bool):
        self.turn_display_visible = visible
        self.turn_display_changed.emit(visible)

    def set_round(self, round_num):
        self.round_num = round_num
        self.round_changed.emit(round_num)

    def update_player(self, index, health, xp, round_num, place, gold=None, hero=None):
        if hero and self.player_heroes.get(index) != hero:
            self.player_heroes[index] = hero
            self.hero_seen.emit(index, hero)
        self.history.setdefault(index, []).append((health, xp, round_num))
        self.player_updated.emit(index, health, xp, round_num)
        self.set_place(index, place, gold)
        if round_num == 0:
            self.hide_hero_rates()

    def set_place(self, index, place, gold=None):
        try:
            self.player_places[index] = int(place)
        except (TypeError, ValueError):
            return
        if gold is not None:  # (a health update has no gold: the last known stands)
            self.player_gold[index] = int(gold)
        self.places[:] = order_places(self.places, self.player_places, self.player_gold)
        self.portrait_generation += 1

    def apply_portrait_order(self, generation, order):
        """The order read off the game's portrait strip, for the standings of `generation`."""
        if generation != self.portrait_generation:
            return  # the standings changed while reading: the next hover reads again
        # slots the reading wasn't sure of (None) keep the order the log gives, among the players left
        rest = iter([index for index in self.places if index not in order])
        read = [index if index is not None else next(rest, None) for index in order]
        read += [index for index in rest]
        if None in read or sorted(read) != sorted(self.places):
            return
        self.places[:] = read
        self.portrait_order_applied.emit()

    def update_comp(self, index, board, round_num):
        self.comps[index] = (board, round_num)
        self.comp_updated.emit(index, board, round_num)

    def set_crocs(self, crocs: dict):
        self.crocs = crocs
        self.crocs_changed.emit(crocs)

    def set_hover(self, index, over: bool):
        self.hover_changed.emit(index, over)

    def update_hero_rates(self, index, placement, matches, win_status=None):
        if settings.get(settings.enable_hero_stats):
            self.hero_rates[index] = (placement, matches, win_status)
            self.hero_rates_changed.emit(index, placement, matches, win_status)

    def hide_hero_rates(self):
        self.hero_rates.clear()
        self.hero_rates_hidden.emit()

    # The odds: kept as the events the odds panel was told since the last board, so a window made later can be told
    # the same, in order (the list starts again with every board)
    def update_chances(self, win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats):
        self.sim_events.append(("chances", (win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats)))
        self.chances_updated.emit(win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats)

    def show_sim_error(self, msg, round_num):
        self.sim_events.append(("error", (msg, round_num)))
        self.sim_error.emit(msg, round_num)

    def reset_chances(self):
        """A board arrived (or a game began): the odds start again, and last fight's luck goes."""
        self.clear_luck()
        self.sim_events.clear()
        self.chances_reset.emit()

    def show_chances(self):
        self.sim_events.append(("shown", ()))
        self.chances_shown.emit()

    # The luck of the fight just played: shown under the odds through the shop phase, cleared with the next board
    def show_luck(self, fight_luck: float, game_luck: float):
        if not settings.get(settings.luck_meter):
            return
        self.luck = (fight_luck, game_luck)
        self.luck_changed.emit(self.luck)

    def clear_luck(self):
        if self.luck is not None:
            self.luck = None
            self.luck_changed.emit(None)

    def add_adv_lines(self, lines: dict):
        self.sim_events.append(("lines", (lines,)))
        self.adv_lines_added.emit(lines)
