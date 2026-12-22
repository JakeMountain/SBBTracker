import operator

from PySide6 import QtGui
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (
    QBoxLayout, QFrame,
    QGridLayout, QHBoxLayout,
    QLabel,
    QLayout, QMainWindow,
    QPushButton, QSizePolicy, QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from sbbtracker import luck as luck_module, settings
from sbbtracker.languages import tr
from sbbtracker.utils.portrait_order import PortraitReader, forget_art
from sbbtracker.utils.sbb_window_utils import get_sbb_rect
from sbbtracker.utils.sbb_logic_utils import round_to_xp
from sbbtracker.windows.board_comps import BoardComp
from sbbtracker.windows.croc_hover import CrocHover
from sbbtracker.windows.constants import default_bg_color_rgb
from sbbtracker.windows.overlay_state import OverlayState, order_places  # noqa: F401  (order_places: re-exported)


def get_hover_size(resolution: (int, int)):
    """
    A portrait's hover area: as wide as the portraits are apart, so the areas meet without overlapping, and as tall
    as the portrait strip. The strip scales with the game's height (measured on a 2272x1209 game: portraits 112px
    apart, 1136 - 447 = 689 the first one's left edge). The width was 100/1920 of the game's width: wider than
    the spacing in any window wider than 16:9, and the areas overlapped into the next portrait.
    """
    spacing = hover_size[1] * resolution[1] / base_size[1]
    return spacing, spacing

# Hero pick screen of the revived client, measured on a 1706x889 window: the four hero cards are
# 0.322 * height apart, and their middle sits 0.037 * height right of the window's center.
HERO_CARD_SPACING = 0.322
HERO_CARDS_CENTER_OFFSET = 0.037


def get_hero_discover_location(resolution: (int, int), location: int):
    """Top-left of the stats box under hero card `location` (0-3), centered on the card."""
    w, h = resolution
    card_center = w / 2 + HERO_CARDS_CENTER_OFFSET * h + (location - 1.5) * HERO_CARD_SPACING * h
    box_w, _ = get_hero_discover_size(resolution)
    y = 0.74 * h  # just below the cards and the gem/cost row some heroes show under theirs
    return int(card_center - box_w / 2), int(y)

def get_hero_discover_size(resolution: (int, int)):
    return int(resolution[1] * 14 / 64), int(resolution[1] * 0.075)

hover_size = (100, 100)
p1_loc = (38, 247)
hover_distance = 38
base_size = (1920, 1080)


# The overlay's own sizes (the odds, the board popup, the stats panels, saved positions) are for a game this many
# pixels tall: the sizes were tuned on a windowed game of 1693x856.
GAME_HEIGHT_AT_100 = 856


def overlay_size_scale(game_height):
    """
    Overlay sizes -> Qt's coordinates, for a game `game_height` tall in Qt's coordinates. The overlay grows and
    shrinks with the game's window, like the game's own pictures and text, so it looks the same on any monitor, at
    any display scaling and any window size. (It used to be a fixed number of screen pixels: on a larger game window
    the odds looked small.)
    """
    return game_height / GAME_HEIGHT_AT_100 if game_height > 0 else 1


def clamp_into(pos: QPoint, game_size: QSize, grab=20) -> QPoint:
    """An overlay part's spot, kept inside a game window of `game_size` with at least `grab` pixels showing so it can
    be dragged back. Checked against the game's size, not the overlay window's: the overlay is still hidden when the
    game first opens, and a hidden window's widgets keep Qt's default 640x480, which used to send every part saved
    beyond it to the top-left corner."""
    return QPoint(max(0, min(pos.x(), game_size.width() - grab)), max(0, min(pos.y(), game_size.height() - grab)))


def screen_to_qt(x, y, dpi):
    """
    A point in screen pixels -> Qt's coordinates. Qt keeps each monitor's top-left corner where Windows has it and
    divides the distance from that corner by the monitor's scale.
    """
    scale = 96 / dpi
    try:
        from win32api import GetMonitorInfo, MonitorFromPoint
        origin_x, origin_y = GetMonitorInfo(MonitorFromPoint((x, y), 2))["Monitor"][:2]  # 2: the nearest monitor
    except Exception:
        origin_x, origin_y = 0, 0
    return round(origin_x + (x - origin_x) * scale), round(origin_y + (y - origin_y) * scale)


class OverlayWindow(QMainWindow):
    simluation_update = Signal(str, str, str, str, str)
    portrait_order_read = Signal(int, list)  # (the standings' generation, player indices left to right)

    def __init__(self, main_window, state: OverlayState = None):
        """`state`: what the overlays show, shared with the other overlay window (the main window owns it). A window
        made without one has a state of its own."""
        super().__init__()
        self.state = state if state is not None else OverlayState()
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.SubWindow)
        self.setWindowTitle("SBBTrackerOverlay")

        main_widget = QWidget()
        main_widget.setObjectName("overlay")
        main_widget.setStyleSheet("QWidget#overlay {background-color: rgba(0, 0, 0, 0);}")

        self.hero_rates = [WinrateWidget(self) for _ in range(0, 4)]
        for widget in self.hero_rates:
            widget.setFixedSize(100, 100)
            widget.setVisible(False)

        self.show_comps = settings.get(settings.enable_comps)
        self.in_brawl = False
        self.main_window = main_window
        self.visible = True  # the game is the window in front (SBBWindowCheckThread)
        self.game_open = True  # the game's window exists and isn't minimized (until the watcher says otherwise)
        self.hidden_by_hotkey = False
        self.scale_factor = 1
        self.num_players = 8
        self.sbb_rect = QRect(0, 0, 1920, 1080)
        self.dpi_scale = 1  # screen pixels -> Qt's coordinates
        self.px_scale = 1  # the overlay's own sizes -> Qt's coordinates: follows the game's size (overlay_size_scale)
        self.hover_regions = [
            HoverRegion(main_widget, *map(operator.mul, hover_size, (self.scale_factor, self.scale_factor))) for _ in
            range(0, 8)]
        self.simulation_stats = SimulatorStats(main_widget)
        self.simulation_stats.setVisible(settings.get(settings.enable_sim))
        self.luck_line = LuckLine(main_widget)
        self.simulation_stats.installEventFilter(self)  # the luck line sits under the odds wherever they are
        self.adv_simulation_stats = AdvSimulatorStats(main_widget)
        self.adv_simulation_stats.setVisible(settings.get(settings.enable_adv_sim_stats))
        self.turn_display = TurnDisplay(main_widget)
        self.turn_display.setVisible(False)

        self.pin_comp = False

        self.show_hide = True

        self.comp_widget = OverlayCompWidget(self)
        # The order read off the game's portrait strip (portrait_order.py) settles ties on place that the log
        # can't. It is read again on the first hover after the standings change, and goes into the shared state.
        self.portrait_read_generation = -1  # the standings the last read was for
        self.hovered_slot = -1
        self.portrait_reader = PortraitReader()
        self.portrait_order_read.connect(self.state.apply_portrait_order)
        self.base_comp_size = QSize(1020, 665)
        self.comp_widget.setVisible(False)
        self.set_transparency()
        self.update_comp_scaling()

        self.show_button = MovableButton(tr("Show Tracker"), main_widget, settings.show_tracker_button_position)
        self.show_button.clicked.connect(self.show_hide_main_window)
        self.show_button.move(40, 40)  # (until the game's window is found: set_rect places it)
        self.show_button.resize(self.show_button.sizeHint().width(), self.show_button.sizeHint().height())
        self.show_button.setVisible(settings.get(settings.show_tracker_button))

        self.init_hover_thread()
        self.croc_hover = self.make_croc_hover(main_widget)

        self.setCentralWidget(main_widget)

        self.disable_hovers()
        self.connect_state()
        self.sync_from_state()

    def connect_state(self):
        """Show what the shared state shows, from now on. (sync_from_state: what it holds already.)"""
        state = self.state
        state.round_changed.connect(self.update_round)
        state.player_updated.connect(self.update_player)
        state.comp_updated.connect(self.update_comp)
        state.hover_changed.connect(self.show_hide_comp)
        state.portrait_order_applied.connect(self.refresh_hovered_comp)
        state.brawl_changed.connect(self.set_brawl)
        state.turn_display_changed.connect(self.turn_display.setVisible)
        state.hero_rates_changed.connect(self.update_hero_rates)
        state.hero_rates_hidden.connect(self.hide_hero_rates)
        state.game_reset.connect(self.comp_widget.reset)
        state.chances_updated.connect(self.update_chances)
        state.chances_reset.connect(self.reset_chances)
        state.chances_shown.connect(self.show_chances)
        state.sim_error.connect(self.show_sim_error)
        state.adv_lines_added.connect(self.add_adv_lines)
        state.luck_changed.connect(self.show_luck)
        state.crocs_changed.connect(self.show_crocs)
        self.attach_portrait_reading()

    def attach_portrait_reading(self):
        """Only the in-game overlay has the game's portraits to read (and warm up the reader for)."""
        self.state.hero_seen.connect(self.warm_up_portraits)
        self.state.game_reset.connect(forget_art)  # the last game's heroes
        for index, hero in self.state.player_heroes.items():
            self.warm_up_portraits(index, hero)

    def warm_up_portraits(self, index, hero):
        self.portrait_reader.warm_up({index: hero})

    def sync_from_state(self):
        """Draw the state as it is now: this window may be made, or shown, after things have happened."""
        state = self.state
        if state.round_num is not None:
            self.update_round(state.round_num)
        for index, entries in state.history.items():
            for health, xp, round_num in entries:
                self.record_player(index, health, xp, round_num)
        for index, (board, round_num) in state.comps.items():
            self.update_comp(index, board, round_num)
        for index, (placement, matches, win_status) in state.hero_rates.items():
            self.update_hero_rates(index, placement, matches, win_status)
        self.turn_display.setVisible(state.turn_display_visible)
        self.set_brawl(state.in_brawl)
        events = {"chances": self.update_chances, "error": self.show_sim_error, "shown": self.show_chances,
                  "lines": self.add_adv_lines}
        for name, args in state.sim_events:
            events[name](*args)
        self.show_luck(state.luck)
        self.show_crocs(state.crocs)

    def make_croc_hover(self, parent):
        """Your Crocs' contents on a hover (croc_hover.py): only the in-game overlay has the mouse over the game."""
        return CrocHover(parent)

    def show_crocs(self, crocs):
        if self.croc_hover is not None:
            self.croc_hover.set_crocs(crocs)

    def show_luck(self, luck):
        """The luck line under the odds: (this fight's, this game's) or None to take it away."""
        self.luck_line.set_luck(luck)
        self.place_luck_line()

    def place_luck_line(self):
        """Under the odds, exactly as wide as they are (on two lines when the text doesn't fit, as in the narrow
        stacked column); above them when there is no room below."""
        odds, line = self.simulation_stats, self.luck_line
        line.fit_width(odds.width())
        parent = line.parentWidget()
        below = odds.y() + odds.height()
        y = below if parent is None or parent.height() <= 0 or below + line.height() <= parent.height() \
            else max(0, odds.y() - line.height())
        line.move(odds.x(), y)
        line.raise_()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "simulation_stats", None) and event.type() in (
                QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            if getattr(self, "luck_line", None) is not None:
                self.place_luck_line()
        return super().eventFilter(obj, event)

    def init_hover_thread(self):
        self.hover_thread = MouseDetectionPoller(self.hover_regions, self)
        self.hover_thread.hover_update.connect(self.state.set_hover)

    def show_hide_main_window(self):
        if self.show_hide:
            self.main_window.setWindowState(Qt.WindowState.WindowActive)
            self.show_button.setText(tr("Hide Tracker"))
        else:
            self.main_window.showMinimized()
            self.show_button.setText(tr("Show Tracker"))
        self.show_hide = not self.show_hide

    def should_show(self) -> bool:
        """Shown when it's turned on, the hotkey hasn't hidden it, the game is open (it used to stay on screen over
        other windows after the game was closed or minimized), and, with "hide when the game isn't in front" on,
        the game is in front."""
        in_bg = settings.get(settings.hide_overlay_in_bg) and not self.visible
        return bool(settings.get(settings.enable_overlay)) and self.game_open and not self.hidden_by_hotkey \
            and not in_bg

    def update_visibility(self):
        self.setVisible(self.should_show())

    def visible_in_bg(self, visible):
        self.visible = visible
        self.update_visibility()

    def set_game_open(self, is_open: bool):
        self.game_open = is_open
        self.update_visibility()

    def toggle_hidden(self):
        """The overlay hotkey: hide the overlay, or bring it back."""
        if not settings.get(settings.enable_overlay):
            return
        self.hidden_by_hotkey = not self.hidden_by_hotkey
        self.update_visibility()

    def set_comps_enabled(self, state: bool):
        self.show_comps = state
        if state:
            self.enable_hovers()
        else:
            self.disable_hovers()
        self.update_hover_polling()

    def set_brawl(self, in_brawl: bool):
        if in_brawl:
            self.enable_hovers()
        else:
            self.disable_hovers()

    def disable_hovers(self):
        self.in_brawl = False
        self.comp_widget.setVisible(False)
        self.update_hover_polling()

    def enable_hovers(self):
        self.in_brawl = True
        self.update_hover_polling()

    def update_hover_polling(self):
        # only watch the mouse while a hover can show something
        poller = getattr(self, "hover_thread", None)
        if poller is not None:
            poller.set_active(self.in_brawl and self.show_comps)

    def show_hide_comp(self, index, show_or_hide: bool):
        # TODO: figure out how to move the comp widget
        # if not QGuiApplication.keyboardModifiers() & Qt.ShiftModifier:
        if self.in_brawl and self.show_comps:
            widget = self.comp_widget
            widget.setVisible(show_or_hide)
            self.hovered_slot = index if show_or_hide else -1
            if show_or_hide:
                self.read_portrait_order()
            true_index = self.state.places[index]
            widget.change_widget(true_index)
            self.update()

    def update_round(self, round_num):
        self.turn_display.update_label(f"Turn {round_num} ({round_to_xp(round_num)})")

    def update_player(self, index, health, xp, round_num):
        self.record_player(index, health, xp, round_num)
        #  fixes bug where hovering over the hero at the end of combat gets the overlay stuck
        self.comp_widget.setVisible(False)

    def record_player(self, index, health, xp, round_num):
        comp = self.comp_widget.get_comp(index)
        comp.current_round = round_num
        comp.update_history(xp, health)

    def read_portrait_order(self):
        """Read the portrait order off the game's window, once per change of the standings, in the background. The
        order read goes into the shared state, so the other overlay window has it too."""
        generation = self.state.portrait_generation
        if generation == self.portrait_read_generation or len(self.state.player_heroes) < 2:
            return
        left, top, right, bottom, _ = get_sbb_rect()
        if right <= left:
            return
        if self.portrait_reader.request((left, top, right, bottom), self.state.player_heroes,
                                        lambda order: self.portrait_order_read.emit(generation, order)):
            self.portrait_read_generation = generation

    def refresh_hovered_comp(self):
        """The portrait order changed: the board shown for the hovered portrait may be another player's now."""
        if self.hovered_slot > -1 and self.comp_widget.isVisible():
            self.comp_widget.change_widget(self.state.places[self.hovered_slot])
            self.update()

    def update_comp(self, index, player, round_number):
        self.comp_widget.update_comp(index, player, round_number)
        self.update()

    def update_chances(self, win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats):
        self.simulation_stats.update_chances(win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats)
        self.adv_simulation_stats.update_chances(win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats)

    def reset_chances(self):
        self.simulation_stats.reset_chances()
        self.adv_simulation_stats.reset_chances()

    def show_chances(self):
        self.simulation_stats.update_labels()
        self.adv_simulation_stats.update_labels()

    def show_sim_error(self, msg, round_num):
        self.simulation_stats.show_error(msg, round_num)

    def add_adv_lines(self, lines):
        self.adv_simulation_stats.add_lines(lines)

    def update_comp_scaling(self):
        scale = settings.get(settings.overlay_comps_scaling) / 100 * settings.COMPS_SIZE_AT_100 * self.px_scale
        self.comp_widget.set_scale(scale)
        self.comp_widget.setFixedSize(self.base_comp_size * scale)
        self.comp_widget.updateGeometry()
        self.place_comp_widget()

    def preview_comp(self):
        """Show the board popup while its size or transparency is being changed in the settings."""
        if not self.comp_widget.isVisible():
            self.comp_widget.change_widget(self.state.places[0])
            self.comp_widget.setVisible(True)
            self.previewing_comp = True

    def end_comp_preview(self):
        if getattr(self, "previewing_comp", False):
            self.comp_widget.setVisible(False)
            self.previewing_comp = False

    def place_comp_widget(self):
        # The board popup sits at the bottom-left of the overlay. It's a child widget, so this is in the overlay's
        # own coordinates: use the game's height, not sbb_rect.bottom(), which is a screen coordinate and pushes
        # the popup out of the window when the game isn't at the top of the primary monitor.
        self.comp_widget.move(0, max(0, self.sbb_rect.height() - self.comp_widget.height()))

    def set_rect(self, left, top, right, bottom, dpi):
        """Cover the game's window: its corners in screen pixels, and the scale (dpi) of the monitor it's on. True if
        the window is on a screen (and was moved onto it)."""
        dpi = dpi if dpi and dpi > 0 else 96  # 0 from a window that just closed
        if settings.get(settings.disable_scaling):
            # Windows 8 scaling is different and I don't want to deal with it
            self.dpi_scale = 1
            left_edge, top_edge = left, top
        else:
            self.dpi_scale = 96 / dpi
            left_edge, top_edge = screen_to_qt(left, top, dpi)

        self.sbb_rect = QRect(left_edge, top_edge, round((right - left) * self.dpi_scale),
                              round((bottom - top) * self.dpi_scale))
        if self.sbb_rect.height() > 0:  # (not while the game is closed: keep the sizes for when it's back)
            px_scale = overlay_size_scale(self.sbb_rect.height())
            if abs(px_scale - self.px_scale) > 1e-3:  # the game's window changed size: so do the overlay's parts
                self.px_scale = px_scale
                self.set_transparency()
                self.update_comp_scaling()
        sbb_is_visible = QGuiApplication.screenAt(self.sbb_rect.topLeft()) is not None or QGuiApplication.screenAt(
            self.sbb_rect.bottomRight()) is not None
        if sbb_is_visible:
            self.setFixedSize(self.sbb_rect.size())
            self.setGeometry(QGuiApplication.screens()[0].geometry())
            self.move(left_edge, top_edge)
            self.scale_factor = self.sbb_rect.size().height() / base_size[1]
            self.update_hovers()
            if self.croc_hover is not None:
                self.croc_hover.place(self.sbb_rect.size(), self.px_scale)

            self.place_comp_widget()

            # Default to the empty bottom-left of the game screen (clear of the gold counter, back
            # button and portraits in both shop and combat). Positions the user drags to are kept.
            def widget_pos(setting, rel_y):
                saved = settings.settings_dict.get(setting.key)
                if saved and tuple(saved) != (0, 0):
                    pos = QPoint(*saved) * self.px_scale  # saved at GAME_HEIGHT_AT_100 (MovableWidget)
                else:
                    pos = QPoint(int(self.sbb_rect.width() * 0.005), int(self.sbb_rect.height() * rel_y))
                return clamp_into(pos, self.sbb_rect.size())

            # (the button used to sit at the top-left, over the game's roll button, and couldn't be moved)
            self.show_button.move(widget_pos(settings.show_tracker_button_position, 0.49))
            self.turn_display.move(widget_pos(settings.turn_indicator_position, 0.55))
            self.simulation_stats.move(widget_pos(settings.simulator_position, 0.62))
            self.adv_simulation_stats.move(widget_pos(settings.simulator_adv_position, 0.70))
            self.turn_display.label.setFont(QFont("Roboto", int(settings.get(settings.turn_display_font_size))))
            self.turn_display.update()


            for i, widget in enumerate(self.hero_rates):
                widget.setFixedSize(*get_hero_discover_size(self.sbb_rect.size().toTuple()))
                widget.move(*get_hero_discover_location(self.sbb_rect.size().toTuple(), i))
        return sbb_is_visible

    def update_hovers(self):
        size = self.sbb_rect.size().toTuple()
        height = round(get_hover_size(size)[1])
        for i in range(len(self.hover_regions)):
            hover = self.hover_regions[i]
            # (in Qt's coordinates throughout: this took the center in screen pixels and the spacing in Qt's, so
            # at 200% the portraits' hover areas were half as far apart as the portraits)
            # each area ends where the next begins: no gaps and no overlap, whatever the rounding
            left = round(self.portrait_location(size, i)[0])
            right = round(self.portrait_location(size, i + 1)[0])
            hover.setGeometry(left, 0, right - left, height)
            hover.background.setFixedSize(right - left, height)
            hover.position = i
        self.update()

    def portrait_location(self, resolution: (int, int), position):
        x, y = resolution
        center = x / 2
        x_offset = (position - self.num_players / 2) * (100 * self.scale_factor)

        new_x = center + x_offset
        new_y = 0
        return new_x, new_y

    def set_transparency(self):
        alpha = self.get_alpha(settings.boardcomp_transparency)
        style = f"background-color: rgba({default_bg_color_rgb}, {alpha});"
        for widget in self.comp_widget.comps:
            widget.setStyleSheet(style)

        sim_alpha = self.get_alpha(settings.simulator_transparency)
        self.simulation_stats.set_stacked(stacked_odds())
        self.simulation_stats.resize(*simulator_size(self.px_scale))
        self.simulation_stats.setStyleSheet(simulator_style(sim_alpha, self.px_scale))
        keep_inside_parent(self.simulation_stats)
        self.luck_line.restyle(sim_alpha, self.px_scale)
        self.place_luck_line()
        self.adv_simulation_stats.apply_style(sim_alpha, self.px_scale)
        keep_inside_parent(self.adv_simulation_stats)

        alpha = self.get_alpha(settings.turn_display_transparency)
        font_size = max(1, round(int(settings.get(settings.turn_display_font_size)) * self.px_scale))  # (was saved as text)
        style = f"background-color: rgba({default_bg_color_rgb}, {alpha}); font-size: {font_size}px"
        self.turn_display.setStyleSheet(style)

    def get_alpha(self, setting):
        return (100 - settings.get(setting, 0)) / 100

    def toggle_transparency(self):
        if settings.get(settings.streaming_mode):
            self.setWindowFlags(self.windowFlags() | Qt.SubWindow)
        else:
            self.setWindowFlags(Qt.SubWindow)

    def update_hero_rates(self, index, placement, matches, win_status=None):
        self.hero_rates[index].update_info(placement, matches, win_status)
        self.hero_rates[index].setVisible(True)

    def hide_hero_rates(self):
        for rate in self.hero_rates:
            rate.setVisible(False)
        self.update()


class StreamerOverlayWindow(OverlayWindow):
    """The copy of the overlay for stream capture: the same state on a solid background, behind the other windows."""
    def __init__(self, main_window, state: OverlayState = None):
        super().__init__(main_window, state)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setWindowFlags(self.windowFlags() &
                            ~Qt.WindowStaysOnTopHint & ~Qt.SubWindow
                            | Qt.WindowStaysOnBottomHint)
        self.apply_background()
        self.show_button.hide()
        self.setFixedSize(*settings.get(settings.streamer_overlay_size))

        # The board popup and the hero stats are children of the window, made before its central widget, which here
        # has a solid background and would cover them: bring them above it (as the in-game overlay's transparent
        # central widget lets them show through underneath).
        self.comp_widget.raise_()
        for widget in self.hero_rates:
            widget.raise_()

    def apply_background(self):
        """The solid color the stream is keyed on (Settings)."""
        color = settings.get(settings.stream_overlay_color)
        self.centralWidget().setStyleSheet(f"QWidget#overlay {{background-color: {color} ;}}")

    def get_alpha(self, setting):
        return 1

    def set_rect(self, left, top, right, bottom, dpi):
        """Follows the game's window too, but only while streaming; the size is saved for the next start."""
        if not settings.get(settings.streaming_mode):
            return False
        covered = super().set_rect(left, top, right, bottom, dpi)
        if covered:
            settings.set_(settings.streamer_overlay_size, self.sbb_rect.size().toTuple())
        return covered

    def update_hovers(self):
        pass

    def init_hover_thread(self):
        pass

    def make_croc_hover(self, parent):
        return None

    def attach_portrait_reading(self):
        pass  # (the in-game overlay reads the portraits and puts the order into the shared state)

    def read_portrait_order(self):
        pass

class OverlayBoardComp(BoardComp):
    scaled_treasures = {}  # pixmap cacheKey -> 90% scaled copy, shared by all overlay boards
    MAX_SCALED_TREASURES = 128
    def __init__(self, parent):
        super().__init__(parent)
        self.xps = []
        self.healths = []

    def update_history(self, xp, health):
        if len(self.xps) == 3:
            self.xps.pop(0)
            self.healths.pop(0)
        if xp == "6.0" or xp not in self.xps:
            self.xps.append(xp)
            self.healths.append(health)

    def get_image_location(self, position: int):
        if 7 <= position <= 9:
            x = (161 * (position - 7)) + 20
            y = 440 + 45
        else:
            x, y = super().get_image_location(position)
        return x, y

    def draw_hero(self, painter: QPainter):
        pass

    def draw_history(self, painter: QPainter):
        border = QRect(18, 40, 265, 397)
        painter.setPen(QPen(QColor("white"), 2))
        painter.drawRoundedRect(border, 25, 25)
        for i in reversed(range(0, len(self.xps))):
            self.draw_xp(painter, (30, 50 + 130 * (len(self.xps) - 1 - i)), self.xps[i])
            self.draw_health(painter, (140, 53 + 130 * (len(self.healths) - 1 - i)), self.healths[i])

    def draw_treasure(self, painter, location, pixmap):
        key = pixmap.cacheKey()
        scaled_pixmap = self.scaled_treasures.get(key)
        if scaled_pixmap is None:
            # The card art cache drops pixmaps it hasn't used lately, and one that is loaded again has a new
            # cacheKey: without a limit, this dict kept a scaled copy for every key it had ever seen.
            if len(self.scaled_treasures) >= self.MAX_SCALED_TREASURES:
                self.scaled_treasures.clear()
            scaled_pixmap = self.scaled_treasures[key] = pixmap.scaled(pixmap.size() * .9)
        super().draw_treasure(painter, location, scaled_pixmap)


    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            # SmoothPixmapTransform as for the board itself: without it the scaled XP orbs and hearts are pixelated
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            painter.scale(self.scale, self.scale)
            self.draw_history(painter)
        except Exception:
            self.log_paint_error("the health and XP history")
        finally:
            painter.end()


class SimStatWidget(QFrame):
    def __init__(self, parent, title: QLabel, value: QLabel):
        super().__init__(parent)
        self.title = title
        self.value = value
        self.setObjectName("SimStatWidget")

        self.box = QVBoxLayout(self)
        self.box.addWidget(title)
        self.box.addWidget(value)
        self.box.setSpacing(2)
        title.setAttribute(Qt.WA_TranslucentBackground)
        title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        value.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background-color: rgba(0,0,0,0%);")
        self.set_stacked(False)

    def set_stacked(self, stacked: bool):
        """Stacked: one stat per row, name on the left and number on the right. Otherwise name above number."""
        if stacked:
            self.box.setDirection(QBoxLayout.LeftToRight)
            self.box.setAlignment(self.title, Qt.AlignLeft | Qt.AlignVCenter)
            self.box.setAlignment(self.value, Qt.AlignRight | Qt.AlignVCenter)
            self.box.setContentsMargins(12, 0, 12, 0)
        else:
            self.box.setDirection(QBoxLayout.TopToBottom)
            self.box.setAlignment(self.title, Qt.AlignHCenter | Qt.AlignBottom)
            self.box.setAlignment(self.value, Qt.AlignHCenter | Qt.AlignTop)
            self.box.setContentsMargins(0, 6, 0, 6)


def stacked_odds():
    return settings.get(settings.simulator_layout) == "stacked"


def percent_text(value):
    """
    A chance as the overlay shows it: a whole percent unless the decimals setting is on. A fight that can go either
    way never shows as 0% or 100%.
    """
    if settings.get(settings.odds_decimals):
        return f"{value}%"
    if 0 < value < 1:
        return "<1%"
    if 99 < value < 100:
        return ">99%"
    return f"{round(value)}%"


def simulator_size(px_scale=1):
    """The odds panel's size at the chosen scale: a row of five, or a column of five. `px_scale`: for the game's
    size (OverlayWindow.px_scale)."""
    scale = settings.get(settings.simulator_scale) / 100 * px_scale
    width, height = (200, 288) if stacked_odds() else (450, 90)
    return round(width * scale), round(height * scale)


def simulator_style(alpha, px_scale=1):
    """The odds panel's style sheet. The font sizes are in it, not set with setFont: the app's theme (qt_material)
    sets a font size for every label, which overrides setFont, so the odds stayed small at any scale. They are in
    pixels, like the panel: point sizes grow with Windows display scaling and the panel doesn't."""
    scale = settings.get(settings.simulator_scale) / 100 * px_scale
    title, value = (15, 28) if stacked_odds() else (13, 20)
    return (f"* {{ background-color: rgba({default_bg_color_rgb}, {alpha}); }} "
            f"QLabel#odds-title {{ font-size: {max(1, round(title * scale))}px; }} "
            f"QLabel#odds-value {{ font-size: {max(1, round(value * scale))}px; font-weight: bold; }}")


class LuckLine(QLabel):
    """Under the win odds, after a fight: "Luck +0.62 · game +0.18", coloured from red through grey to green
    (docs/specs/luck.md). Hidden until a fight has a luck, and again when the next board arrives."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("luck-line")
        self.setAlignment(Qt.AlignCenter)
        self.setTextFormat(Qt.RichText)
        self.setWordWrap(True)  # (only ever breaks at the " · ": each half's spaces are non-breaking)
        self.px_scale = 1
        self.alpha = 1
        self.luck = None
        self.setVisible(False)

    def set_luck(self, luck):
        """`luck`: (this fight's, this game's so far) or None."""
        self.luck = luck
        if luck is None or not settings.get(settings.luck_meter):
            self.setVisible(False)
            return
        fight, game = luck
        self.setText(f"{tr('Luck')}&nbsp;<b><span style='color:{luck_module.color_for(fight)}'>"
                     f"{luck_module.signed(fight)}</span></b> &middot; {tr('game')}&nbsp;<b><span "
                     f"style='color:{luck_module.color_for(game)}'>{luck_module.signed(game)}</span></b>")
        self.restyle()
        self.setVisible(True)

    def restyle(self, alpha=None, px_scale=None):
        self.alpha = self.alpha if alpha is None else alpha
        self.px_scale = self.px_scale if px_scale is None else px_scale
        scale = settings.get(settings.simulator_scale) / 100 * self.px_scale
        self.setStyleSheet(f"QLabel#luck-line {{ background-color: rgba({default_bg_color_rgb}, {self.alpha}); "
                           f"font-size: {max(1, round(17 * scale))}px; padding: 2px 8px; }}")
        if self.width() > 0:
            self.fit_width(self.width())

    def fit_width(self, width: int):
        """Exactly `width` wide (the odds' width), as tall as the text needs at that width. (Its size is always set
        from the odds, never from its own size hint: a QLabel's hint follows a fixed width, so a line once sized to
        the wide row of odds stayed that wide under the narrow stacked column, its text off to one side.)"""
        self.ensurePolished()  # (the style sheet's font, before measuring)
        self.setFixedWidth(max(1, width))
        self.setFixedHeight(self.heightForWidth(self.width()))


def keep_inside_parent(widget):
    """Move `widget` back inside its parent if growing (or turning into a column) pushed it past an edge."""
    parent = widget.parentWidget()
    if parent is None or parent.width() <= 0 or parent.height() <= 0:
        return
    x = max(0, min(widget.x(), parent.width() - widget.width()))
    y = max(0, min(widget.y(), parent.height() - widget.height()))
    if (x, y) != (widget.x(), widget.y()):
        widget.move(x, y)


class MovableWidget(QWidget):
    def __init__(self, parent, setting: settings.Setting):
        super().__init__(parent)
        self.setting = setting

    def set_setting(self, setting):
        self.setting = setting

    def mousePressEvent(self, event):
        self._mousePressed = not settings.get(settings.lock_overlay)
        self._mousePos = event.globalPosition().toPoint()
        self._windowPos = self.pos()

    def mouseMoveEvent(self, event):
        if getattr(self, "_mousePressed", False) and (Qt.LeftButton & event.buttons()):
            self.move(self._windowPos +
                      (event.globalPosition().toPoint() - self._mousePos))

    def mouseReleaseEvent(self, event):
        if self.setting and getattr(self, "_mousePressed", False):
            # at GAME_HEIGHT_AT_100, so the spot in the game holds when its window changes size or monitor
            px_scale = getattr(self.window(), "px_scale", 1) or 1
            settings.set_(self.setting, (round(self.x() / px_scale), round(self.y() / px_scale)))
        self._mousePressed = False


class MovableButton(QPushButton):
    """A button that can also be dragged somewhere else, like the other overlay panels: a press that moves more than
    a few pixels is a drag, not a click. Its spot is kept the same way (MovableWidget)."""
    DRAG_DISTANCE = 6

    def __init__(self, text, parent, setting: settings.Setting):
        super().__init__(text, parent)
        self.setting = setting
        self._press = None  # (where the press was, where the button was), while a drag may start
        self._dragging = False

    def mousePressEvent(self, event):
        self._dragging = False
        locked = settings.get(settings.lock_overlay)
        self._press = (event.globalPosition().toPoint(), self.pos()) \
            if event.button() == Qt.LeftButton and not locked else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None and Qt.LeftButton & event.buttons():
            start, origin = self._press
            offset = event.globalPosition().toPoint() - start
            if self._dragging or offset.manhattanLength() >= self.DRAG_DISTANCE:
                self._dragging = True
                self.setDown(False)
                self.move(origin + offset)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        dragged = self._dragging
        self._press, self._dragging = None, False
        if not dragged:
            super().mouseReleaseEvent(event)
            return
        px_scale = getattr(self.window(), "px_scale", 1) or 1
        settings.set_(self.setting, (round(self.x() / px_scale), round(self.y() / px_scale)))
        # let the button finish its press, but a drag isn't a click
        self.blockSignals(True)
        try:
            super().mouseReleaseEvent(event)
        finally:
            self.blockSignals(False)


class OverlayCompWidget(MovableWidget):
    def __init__(self, parent):
        super().__init__(parent, settings.overlay_comps_position)
        self.frame = QFrame(self)
        self.frame.setAttribute(Qt.WA_TranslucentBackground, True)
        self.comps = [OverlayBoardComp(self.frame) for _ in range(0, 8)]
        for comp in self.comps:
            comp.setVisible(False)
        self.visible_comp = self.comps[0]

    def set_scale(self, scale):
        for comp in self.comps:
            comp.scale = scale

    def update_comp(self, index, player, round_number):
        comp = self.get_comp(index)
        comp.composition = player
        comp.last_seen = round_number

    def change_widget(self, index):
        self.visible_comp.setVisible(False)
        self.visible_comp = self.comps[index]
        self.visible_comp.setVisible(True)

    def reset(self):
        for comp in self.comps:
            comp.composition = None
            comp.player = None
            comp.current_round = 0
            comp.last_seen = None
            comp.xps.clear()
            comp.healths.clear()

    def resizeEvent(self, event:QtGui.QResizeEvent):
        self.frame.setFixedSize(self.size())
        for comp in self.comps:
            comp.setFixedSize(self.size())
        radius = 10
        path = QPainterPath()
        path.addRoundedRect(self.rect(), radius, radius)
        mask = QRegion(path.toFillPolygon().toPolygon())
        self.setMask(mask)

    def get_comp(self, index):
        return self.comps[index]


class SimulatorStats(MovableWidget):
    def __init__(self, parent):
        super().__init__(parent, settings.simulator_position)
        self.parent = parent

        self.layout = QStackedLayout(self)
        background = QFrame(self)
        self.layout.addWidget(background)

        self.win_dmg_label = QLabel("-", background)
        self.win_label = QLabel("-", background)
        self.tie_label = QLabel("-", background)
        self.loss_label = QLabel("-", background)
        self.loss_dmg_label = QLabel("-", background)

        self.win_dmg = "-"
        self.win = "-"
        self.loss = "-"
        self.tie = "-"
        self.loss_dmg = "-"
        self.displayable = False

        label_layout = QGridLayout(background)

        win_dmg_title = QLabel("DMG")
        win_percent_title = QLabel("WIN")
        win_dmg_title.setStyleSheet("QLabel { color : #9FD4A3 }")
        win_percent_title.setStyleSheet("QLabel { color : #9FD4A3 }")

        loss_dmg_title = QLabel("DMG")
        loss_percent_title = QLabel("LOSS")
        loss_dmg_title.setStyleSheet("QLabel { color : #e3365c }")
        loss_percent_title.setStyleSheet("QLabel { color : #e3365c }")

        tie_title = QLabel("TIE")

        self.error_widget = QFrame(self)
        error_layout = QVBoxLayout(self.error_widget)
        self.error_msg = QLabel("Error in simulation!")
        error_layout.addWidget(self.error_msg, alignment=Qt.AlignCenter)
        error_layout.setContentsMargins(0, 0, 0, 0)
        self.error_msg.setStyleSheet(
            "QLabel#sim-error { text-align: center; font-size: 20px; background-color: rgba(0,0,0,0%); }")
        self.error_msg.setObjectName("sim-error")
        self.error_msg.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.stats = [SimStatWidget(background, win_dmg_title, self.win_dmg_label),
                      SimStatWidget(background, win_percent_title, self.win_label),
                      SimStatWidget(background, tie_title, self.tie_label),
                      SimStatWidget(background, loss_percent_title, self.loss_label),
                      SimStatWidget(background, loss_dmg_title, self.loss_dmg_label)]
        self.label_layout = label_layout
        self.stacked = None
        self.set_stacked(stacked_odds())

        self.layout.addWidget(self.error_widget)
        self.error_widget.setMinimumSize(background.minimumSize())

        label_layout.setSpacing(0)
        label_layout.setContentsMargins(0, 0, 0, 0)

        self.background = background
        self.values = [self.tie_label, self.win_label, self.loss_label, self.win_dmg_label, self.loss_dmg_label]
        self.titles = [tie_title, win_dmg_title, win_percent_title, loss_percent_title, loss_dmg_title]
        self.labels = self.values + self.titles
        for label in self.values:
            label.setObjectName("odds-value")
        for label in self.titles:
            label.setObjectName("odds-title")

    def set_stacked(self, stacked: bool):
        """Lay the five stats out in a row, or stacked in a column."""
        if stacked == self.stacked:
            return
        self.stacked = stacked
        for stat in self.stats:
            self.label_layout.removeWidget(stat)
        for i in range(len(self.stats)):
            self.label_layout.setRowStretch(i, 0)
            self.label_layout.setColumnStretch(i, 0)
        for i, stat in enumerate(self.stats):
            stat.set_stacked(stacked)
            if stacked:
                self.label_layout.addWidget(stat, i, 0)
                self.label_layout.setRowStretch(i, 1)
            else:
                self.label_layout.addWidget(stat, 0, i)
                self.label_layout.setColumnStretch(i, 1)

    def reset_chances(self):
        self.win_dmg = "-"
        self.win = "-"
        self.tie = "-"
        self.loss = "-"
        self.loss_dmg = "-"
        self.win_dmg_label.setText(self.win_dmg)
        self.win_label.setText(self.win)
        self.loss_label.setText(self.loss)
        self.tie_label.setText(self.tie)
        self.loss_dmg_label.setText(self.loss_dmg)
        self.displayable = False
        self.layout.setCurrentIndex(0)

    def update_chances(self, win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats):
        self.win_dmg = str(win_dmg)
        self.win = percent_text(win)
        self.loss = percent_text(loss)
        self.tie = percent_text(tie)
        self.loss_dmg = str(loss_dmg)
        if self.displayable:
            self.update_labels()
        self.displayable = False

    def show_error(self, msg: str, round_num):
        self.error_msg.setText(msg)
        self.layout.setCurrentIndex(1)

    def update_labels(self):
        self.win_dmg_label.setText(self.win_dmg)
        self.win_label.setText(self.win)
        self.loss_label.setText(self.loss)
        self.tie_label.setText(self.tie)
        self.loss_dmg_label.setText(self.loss_dmg)
        self.displayable = True

    def resizeEvent(self, event: QtGui.QResizeEvent):
        w = event.size().width()
        h = event.size().height()
        for stat in self.stats:
            if self.stacked:
                stat.setFixedSize(w, h // len(self.stats))
            else:
                stat.setFixedSize(w // len(self.stats), h)


class AdvSimulatorStatWidget(QFrame):
    def __init__(self, parent, title: QLabel, value: QLabel = None):
        super().__init__(parent)
        self.title = title
        self.value = value
        self.setObjectName("AdvSimStatWidget")

        layout = QHBoxLayout(self)

        if not value:
            layout.addWidget(title, alignment=Qt.AlignCenter)
        else:
            layout.addWidget(title, alignment=Qt.AlignLeft)
            layout.addWidget(value, alignment=Qt.AlignRight)
            value.setAttribute(Qt.WA_TranslucentBackground)

        layout.setSpacing(70)
        title.setAttribute(Qt.WA_TranslucentBackground)
        title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background-color: rgba(0,0,0,0%);")


class AdvSimulatorStats(MovableWidget):
    def __init__(self, parent):
        super().__init__(parent, settings.simulator_adv_position)
        self.parent = parent

        self.widgets = {}
        self.adv_stats = {'-': '-'}

        # Create a Vertical Box Layout
        self.background = QFrame(self)
        self.layout = QVBoxLayout(self.background)

        # Setup Title
        title_label = QLabel('Advanced Simulator Stats', self)
        title_label.setAttribute(Qt.WA_TranslucentBackground)
        title_label.setObjectName("adv-title")
        self.layout.addWidget(AdvSimulatorStatWidget(self.background, title_label))
        self.labels = [title_label]

        for i in range(7):
            name_label = QLabel('-')
            stat_label = QLabel('-')
            name_label.setObjectName("adv-name")
            stat_label.setObjectName("adv-value")
            self.labels += [name_label, stat_label]
            widget = AdvSimulatorStatWidget(self.background, name_label, stat_label)
            widget.setVisible(False)
            self.widgets[i] = (widget, name_label, stat_label)
            self.layout.addWidget(widget)

        self.layout.setSpacing(0)
        self.layout.setContentsMargins(0, 0, 0, 0)
        # self.layout.setSizeConstraint(QLayout.SetMinimumSize)
        # self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.background.adjustSize()
        self.adjustSize()
        self.update_labels()

    def apply_style(self, alpha, px_scale=1):
        """Background and font sizes at the panel's size setting. Font sizes in the style sheet, in pixels: the
        theme's 13px for every label overrode anything else, so the panel was small and couldn't be made larger."""
        scale = settings.get(settings.simulator_adv_scale) / 100 * px_scale
        self.background.setObjectName("adv-background")
        self.setStyleSheet(
            f"QFrame#adv-background {{ background-color: rgba({default_bg_color_rgb}, {alpha}); }} "
            f"QLabel#adv-title {{ font-size: {max(1, round(18 * scale))}px; font-weight: bold; }} "
            f"QLabel#adv-name {{ font-size: {max(1, round(17 * scale))}px; }} "
            f"QLabel#adv-value {{ font-size: {max(1, round(17 * scale))}px; font-weight: bold; }}")
        margin = round(8 * scale)
        for widget, _, _ in self.widgets.values():
            widget.layout().setSpacing(round(40 * scale))
            widget.layout().setContentsMargins(margin, round(2 * scale), margin, round(2 * scale))
        for label in self.labels:
            label.ensurePolished()
        self.update_labels()

    def reset_chances(self):
        for widget, _, _ in self.widgets.values():
            widget.setVisible(False)
        self.adv_stats = {'-': '-'}
        self.update_labels()

    def update_chances(self, win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats):
        self.adv_stats = adv_stats or self.adv_stats

    def add_lines(self, lines: dict):
        """Lines added after the odds came in (the re-run after a fight that revealed an opponent's hand)."""
        current = {} if self.adv_stats == {'-': '-'} else dict(self.adv_stats)
        current.update(lines)
        self.adv_stats = current
        self.update_labels()

    def update_labels(self):
        for label in self.labels:
            label.ensurePolished()  # sizes below come from the fonts: apply the style sheet's first
        for i, (name, stat) in enumerate(self.adv_stats.items()):
            if i >= len(self.widgets):  # more stats than rows: the rest are dropped
                break
            widget, name_label, stat_label = self.widgets[i]
            name_label.setText(str(name))
            stat_label.setText(str(stat))
            widget.setVisible(True)
        #     widget.adjustSize()
        self.background.adjustSize()
        self.adjustSize()
        keep_inside_parent(self)  # it grows with its stats' names: it ran off the game's right edge


class TurnDisplay(MovableWidget):
    def __init__(self, parent):
        super().__init__(parent, settings.turn_indicator_position)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background-color: rgba(0,0,0,0%);")
        layout = QHBoxLayout(self)
        frame = QFrame(self)
        frame_layout = QHBoxLayout(frame)
        self.label = QLabel("Turn {0} ({1})".format(0, 0.0), frame)
        self.label.setStyleSheet("background-color: rgba(0,0,0,0%);")
        self.label.setFont(QFont("Roboto", int(settings.get(settings.turn_display_font_size))))
        layout.addWidget(frame)
        frame_layout.addWidget(self.label, Qt.AlignVCenter)

        layout.setContentsMargins(0, 0, 0, 0)

        layout.setSizeConstraint(QLayout.SetMinimumSize)
        frame_layout.setSizeConstraint(QLayout.SetMinimumSize)

    def update_label(self, text):
        self.label.setText(text)


class MouseDetectionPoller(QObject):
    """Watches which portrait the mouse is over. Runs on the GUI thread on a timer (it reads widget geometry, which
    is only safe there) and only while hovers are enabled, instead of a thread polling for the whole session."""
    hover_update = Signal(int, bool)

    def __init__(self, regions, parent=None):
        super().__init__(parent)
        self.regions = regions
        self.visible = False
        self.prev_pos = -1
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.poll)

    def set_active(self, active: bool):
        if active and not self.timer.isActive():
            self.timer.start()
        elif not active and self.timer.isActive():
            self.timer.stop()
            if self.visible:
                self.hover_update.emit(-1, False)
            self.visible = False
            self.prev_pos = -1

    def poll(self):
        mouse_pos = QCursor.pos()
        hero_pos = -1
        for region in self.regions:
            if region.rect().contains(region.mapFromGlobal(mouse_pos)):
                hero_pos = region.position
                break
        if hero_pos > -1 and (not self.visible or hero_pos != self.prev_pos):
            self.hover_update.emit(hero_pos, True)
            self.visible = True
            self.prev_pos = hero_pos
        elif hero_pos == -1 and self.visible:
            self.hover_update.emit(-1, False)
            self.visible = False
            self.prev_pos = -1


class HoverRegion(QWidget):
    def __init__(self, parent, width, height):
        super().__init__(parent)
        self.background = QWidget(self)
        self.background.resize(width, height)
        self.setStyleSheet("background-color: rgba(0, 0, 0, 1);")
        # (not a minimum size: it was 100x100, which kept the areas from shrinking to the portraits on a smaller
        # game or a scaled monitor, and each one then covered part of the next portrait)
        self.resize(width, height)
        self.setVisible(False)
        self.position = 0


class StreamableMatchDisplay(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint)
        self.setWindowTitle("SBBTracker Scores")
        self.scores = settings.get(settings.streamable_scores)
        self.label = QLabel(tr("Scores:"))
        self.label.setStyleSheet("QLabel { font-size: 50px; background-color: #00FFFF;}")
        self.setCentralWidget(self.label)
        self.update_label()

    def add_score(self, score):
        self.scores.append(score)
        settings.set_(settings.streamable_scores, self.scores)
        self.update_label()

    def update_label(self):
        display_text = tr("Scores:") + " "
        max_scores = settings.get(settings.streamable_score_max_len)
        for i in range(0, len(self.scores)):
            score = self.scores[i]
            display_text += f"{score} "
            if (i + 1) % max_scores == 0 and i != 0:
                display_text += '\n               '

        self.label.setText(display_text)

    def reset(self):
        self.scores = []
        settings.set_(settings.streamable_scores, [])
        self.update_label()

    def mousePressEvent(self, event):
        self._mousePressed = True
        self._mousePos = event.globalPosition().toPoint()
        self._windowPos = self.pos()

    def mouseMoveEvent(self, event):
        if self._mousePressed and (Qt.LeftButton & event.buttons()):
            self.move(self._windowPos +
                      (event.globalPosition().toPoint() - self._mousePos))


class WinrateWidget(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.placement_label = QLabel("Avg Placement: 0.0")
        self.matches_label = QLabel("Matches: 0")
        self.win_status_label = QLabel("NOWIN")
        
        self.placement_label.setObjectName("WinLabel")
        self.matches_label.setObjectName("WinLabel")
        self.win_status_label.setObjectName("WinLabel")
        
        layout.addWidget(self.placement_label, alignment=Qt.AlignHCenter)
        layout.addWidget(self.matches_label, alignment=Qt.AlignHCenter)
        layout.addWidget(self.win_status_label, alignment=Qt.AlignHCenter)
        # the All Heroes Challenge count ("N attempts") reads as noise on the overlay; it stays in the app's Hero Selection tab
        self.win_status_label.setVisible(False)

    def resizeEvent(self, event):
        w = event.size().width()
        for  label in [self.matches_label, self.placement_label, self.win_status_label]:
            # pixels (the box is a share of the game's height): points also grew with Windows' display scaling
            label.setStyleSheet(f"QLabel#WinLabel{{font-size:{max(1, round(16 * w / 300))}px }}")

    def update_info(self, placement, matches, win_status = None):
        self.placement_label.setText(tr("Avg Place")+ f": {placement}")
        self.matches_label.setText(tr("# Matches")+ f": {matches}")
        self.win_status_label.setText(tr(f"{win_status}"))
