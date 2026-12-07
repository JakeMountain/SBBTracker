import logging
import operator

from PySide6 import QtCore, QtGui
from PySide6.QtCore import QObject, QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QBoxLayout, QFrame,
    QGridLayout, QHBoxLayout,
    QLabel,
    QLayout, QMainWindow,
    QPushButton, QSizePolicy, QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from sbbtracker import settings
from sbbtracker.languages import tr
from sbbtracker.utils import asset_utils, sbb_logic_utils
from sbbtracker.utils.qt_utils import open_url
from sbbtracker.utils.sbb_logic_utils import round_to_xp
from sbbtracker.windows.board_comps import BoardComp
from sbbtracker.windows.constants import default_bg_color, default_bg_color_rgb


def get_hover_size(resolution: (int, int)):
    x, y = resolution
    width = hover_size[0] * x / base_size[0]
    height = hover_size[1] * y / base_size[1]
    return width, height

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

def get_data_button_location(resolution: (int, int)):
    fourth_hero = get_hero_discover_location(resolution, 3)
    return fourth_hero[0] + 50, resolution[1] - resolution[1] / 10

hover_size = (100, 100)
p1_loc = (38, 247)
hover_distance = 38
base_size = (1920, 1080)


def order_places(places: list, player_places: dict) -> list:
    """
    Portrait order, left to right, as player indices. `player_places` maps player index -> leaderboard place.
    Players sharing a place (tied on health) keep their current relative order, so a hover doesn't flip between
    two boards depending on which update arrived last; players with no place yet take the remaining slots.
    """
    previous = {index: position for position, index in enumerate(places)}
    known = sorted(player_places, key=lambda index: (player_places[index], previous.get(index, len(places) + index)))
    rest = [index for index in places if index not in player_places]
    return (known + rest)[:len(places)]


def move_point_by_scale(x, y, scale):
    monitor_at_point = QGuiApplication.screenAt(QPoint(x, y))
    primary = QGuiApplication.primaryScreen()
    new_x, new_y = x * scale, y * scale
    if primary != monitor_at_point and primary and monitor_at_point:
        dimensions = monitor_at_point.size()
        if not (0 < x < dimensions.width()):
            if x < 0:
                new_x = x + dimensions.width()
            elif x > dimensions.width():
                new_x = x - dimensions.width()
            scaled_x = new_x * scale
            new_x = x - scaled_x
        if not (0 < y < dimensions.height()):
            if y < 0:
                new_y = y + dimensions.height()
            elif y > dimensions.height():
                new_y = y - dimensions.height()
            scaled_y = new_y * scale
            new_y = y - scaled_y

    return new_x, new_y


class OverlayWindow(QMainWindow):
    simluation_update = Signal(str, str, str, str, str)

    def __init__(self, main_window):
        super().__init__()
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
        self.stream_overlay = None
        self.visible = True
        self.hidden_by_hotkey = False
        self.scale_factor = 1
        self.num_players = 8
        self.sbb_rect = QRect(0, 0, 1920, 1080)
        self.dpi_scale = 1
        self.hover_regions = [
            HoverRegion(main_widget, *map(operator.mul, hover_size, (self.scale_factor, self.scale_factor))) for _ in
            range(0, 8)]
        self.simulation_stats = SimulatorStats(main_widget)
        self.simulation_stats.setVisible(settings.get(settings.enable_sim))
        self.adv_simulation_stats = AdvSimulatorStats(main_widget)
        self.adv_simulation_stats.setVisible(settings.get(settings.enable_adv_sim_stats))
        self.turn_display = TurnDisplay(main_widget)
        self.turn_display.setVisible(False)

        self.pin_comp = False

        self.show_hide = True

        self.data_button = QPushButton(tr("SBBTracker Ratings"), main_widget)
        self.data_button.clicked.connect(self.open_data_page)
        self.data_button.setFont(QFont("Roboto", 14))
        self.data_button.resize(self.data_button.sizeHint().width(), self.data_button.sizeHint().height())
        self.data_button.setVisible(False)
        self.data_url = 'https://sbbtracker.com/data'

        self.comp_widget = OverlayCompWidget(self)
        self.places = list(range(0, 8))
        self.player_places = {}  # player index -> leaderboard place; the one source for self.places
        self.base_comp_size = QSize(1020, 665)
        self.comp_widget.setVisible(False)
        self.set_transparency()
        self.update_comp_scaling()

        self.show_button = QPushButton(tr("Show Tracker"), main_widget)
        self.show_button.clicked.connect(self.show_hide_main_window)
        self.show_button.move(40, 40)
        self.show_button.resize(self.show_button.sizeHint().width(), self.show_button.sizeHint().height())
        self.show_button.setVisible(settings.get(settings.show_tracker_button))

        self.init_hover_thread()

        self.setCentralWidget(main_widget)

        self.disable_hovers()

    def init_hover_thread(self):
        self.hover_thread = MouseDetectionPoller(self.hover_regions, self)
        self.hover_thread.hover_update.connect(self.show_hide_comp)

    def show_hide_main_window(self):
        if self.show_hide:
            self.main_window.setWindowState(Qt.WindowState.WindowActive)
            self.show_button.setText(tr("Hide Tracker"))
        else:
            self.main_window.showMinimized()
            self.show_button.setText(tr("Show Tracker"))
        self.show_hide = not self.show_hide

    def visible_in_bg(self, visible):
        if settings.get(settings.hide_overlay_in_bg) and settings.get(settings.enable_overlay):
            self.visible = visible
            self.setVisible(visible and not self.hidden_by_hotkey)

    def toggle_hidden(self):
        """The overlay hotkey: hide the overlay, or bring it back."""
        if not settings.get(settings.enable_overlay):
            return
        self.hidden_by_hotkey = not self.hidden_by_hotkey
        in_bg = settings.get(settings.hide_overlay_in_bg) and not self.visible
        self.setVisible(not self.hidden_by_hotkey and not in_bg)

    def set_comps_enabled(self, state: bool):
        self.show_comps = state
        if state:
            self.enable_hovers()
        else:
            self.disable_hovers()
        self.update_hover_polling()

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
            true_index = self.places[index]
            widget.change_widget(true_index)
            self.update()
            if self.stream_overlay is not None:
                self.stream_overlay.show_hide_comp(index, show_or_hide)

    def update_round(self, round_num):
        self.turn_display.update_label(f"Turn {round_num} ({round_to_xp(round_num)})")
        if self.stream_overlay:
            self.stream_overlay.update_round(round_num)

    def update_player(self, index, health, xp, round_num, place):
        comp = self.comp_widget.get_comp(index)
        comp.current_round = round_num
        comp.update_history(xp, health)
        self.set_place(index, place, propagate=False)
        #  fixes bug where hovering over the hero at the end of combat gets the overlay stuck
        self.comp_widget.setVisible(False)
        if round_num == 0:
            self.hide_hero_rates()
        if self.stream_overlay:
            self.stream_overlay.update_player(index, health, xp, round_num, place)

    def set_place(self, index, place, propagate=True):
        try:
            self.player_places[index] = int(place)
        except (TypeError, ValueError):
            return
        self.places[:] = order_places(self.places, self.player_places)
        if propagate and self.stream_overlay is not None:
            self.stream_overlay.set_place(index, place)

    def reset_places(self):
        self.player_places.clear()
        self.places[:] = list(range(0, 8))
        if self.stream_overlay is not None:
            self.stream_overlay.reset_places()

    def update_comp(self, index, player, round_number):
        self.comp_widget.update_comp(index, player, round_number)
        self.update()
        if self.stream_overlay is not None:
            self.stream_overlay.update_comp(index, player, round_number)

    def update_comp_scaling(self):
        scale = settings.get(settings.overlay_comps_scaling) / 100 * settings.COMPS_SIZE_AT_100
        self.comp_widget.set_scale(scale)
        self.comp_widget.setFixedSize(self.base_comp_size * scale)
        self.comp_widget.updateGeometry()
        self.place_comp_widget()

    def place_comp_widget(self):
        # The board popup sits at the bottom-left of the overlay. It's a child widget, so this is in the overlay's
        # own coordinates: use the game's height, not sbb_rect.bottom(), which is a screen coordinate and pushes
        # the popup out of the window when the game isn't at the top of the primary monitor.
        self.comp_widget.move(0, max(0, self.sbb_rect.height() - self.comp_widget.height()))

    def set_rect(self, left, top, right, bottom, dpi):
        # round .75 and up to nearest int; never below 1 (a DPI of 0, from a window that just closed, divided by zero)
        self.dpi_scale = 1 / max(1, round(dpi / 96 - .24))
        if settings.get(settings.disable_scaling):
            # Windows 8 scaling is different and I don't want to deal with it
            self.dpi_scale = 1
        left_edge = left
        top_edge = top
        right_edge = right - left
        bottom_edge = bottom - top
        if self.dpi_scale != 1:
            left_edge, top_edge = move_point_by_scale(left, top, self.dpi_scale)
            right_edge *= self.dpi_scale
            bottom_edge *= self.dpi_scale

        self.sbb_rect = QRect(left_edge, top_edge, right_edge, bottom_edge)
        sbb_is_visible = QGuiApplication.screenAt(self.sbb_rect.topLeft()) is not None or QGuiApplication.screenAt(
            self.sbb_rect.bottomRight()) is not None
        if sbb_is_visible:
            self.setFixedSize(self.sbb_rect.size())
            self.setGeometry(QGuiApplication.screens()[0].geometry())
            self.move(left_edge, top_edge)
            self.scale_factor = self.sbb_rect.size().height() / base_size[1]
            self.update_hovers()

            self.place_comp_widget()

            # Default to the empty bottom-left of the game screen (clear of the gold counter, back
            # button and portraits in both shop and combat). Positions the user drags to are kept.
            def widget_pos(setting, rel_y):
                saved = settings.settings_dict.get(setting.key)
                if saved and tuple(saved) != (0, 0):
                    pos = QPoint(*saved)
                else:
                    pos = QPoint(int(self.sbb_rect.width() * 0.005 / self.dpi_scale),
                                 int(self.sbb_rect.height() * rel_y / self.dpi_scale))
                if not self.centralWidget().geometry().contains(pos * self.dpi_scale):
                    pos = QPoint(0, 0)
                return pos * self.dpi_scale

            self.turn_display.move(widget_pos(settings.turn_indicator_position, 0.55))
            self.simulation_stats.move(widget_pos(settings.simulator_position, 0.62))
            self.adv_simulation_stats.move(widget_pos(settings.simulator_adv_position, 0.70))
            self.turn_display.label.setFont(QFont("Roboto", int(settings.get(settings.turn_display_font_size))))
            self.turn_display.update()

            self.data_button.move(*get_data_button_location(self.sbb_rect.size().toTuple()))

            for i, widget in enumerate(self.hero_rates):
                widget.setFixedSize(*get_hero_discover_size(self.sbb_rect.size().toTuple()))
                widget.move(*get_hero_discover_location(self.sbb_rect.size().toTuple(), i))
            if settings.get(settings.streaming_mode) and self.stream_overlay is not None:
                self.stream_overlay.set_rect(left, top, right, bottom, dpi)

    def update_hovers(self):
        for i in range(len(self.hover_regions)):
            hover = self.hover_regions[i]
            calced_loc = self.portrait_location((self.sbb_rect.size() / self.dpi_scale).toTuple(), i)
            loc = QPoint(calced_loc[0] * self.dpi_scale,
                         calced_loc[1] * self.dpi_scale)
            hover.move(loc)
            new_size = QSize(*get_hover_size(self.sbb_rect.size().toTuple()))
            hover.resize(new_size)
            hover.background.setFixedSize(new_size)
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

        self.simulation_stats.set_stacked(stacked_odds())
        self.simulation_stats.resize(*simulator_size())
        self.simulation_stats.setStyleSheet(simulator_style(self.get_alpha(settings.simulator_transparency)))
        keep_inside_parent(self.simulation_stats)

        alpha = self.get_alpha(settings.turn_display_transparency)
        style = f"background-color: rgba({default_bg_color_rgb}, {alpha}); font-size: {settings.get(settings.turn_display_font_size)}px"
        self.turn_display.setStyleSheet(style)

    def get_alpha(self, setting):
        return (100 - settings.get(setting, 0)) / 100

    def toggle_transparency(self):
        if settings.get(settings.streaming_mode):
            self.setWindowFlags(self.windowFlags() | Qt.SubWindow)
        else:
            self.setWindowFlags(Qt.SubWindow)

    def update_hero_rates(self, index, placement, matches, win_status = None):
        if settings.get(settings.enable_hero_stats):
            self.hero_rates[index].update_info(placement, matches, win_status)
            self.hero_rates[index].setVisible(True)
            if self.stream_overlay is not None:
                self.stream_overlay.update_hero_rates(index, placement, matches, win_status)

    def hide_hero_rates(self):
        self.data_button.setVisible(False)
        for rate in self.hero_rates:
            rate.setVisible(False)
        if self.stream_overlay is not None:
            self.stream_overlay.hide_hero_rates()
        self.update()

    def update_data_url(self, hero_names):
        # sbbtracker.com (community hero ratings) is offline, so the ratings button stays hidden.
        if settings.get(settings.enable_hero_stats):
            self.data_url = 'https://www.sbbtracker.com/data?dataset=mythic&heroes=' + ','.join(hero_names)

    def open_data_page(self):
        open_url(self, self.data_url)


class StreamerOverlayWindow(OverlayWindow):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setWindowFlags(self.windowFlags() &
                            ~Qt.WindowStaysOnTopHint & ~Qt.SubWindow
                            | Qt.WindowStaysOnBottomHint)
        self.centralWidget().setStyleSheet(
            f"QWidget#overlay {{background-color: {settings.get(settings.stream_overlay_color)} ;}}")
        self.show_button.hide()
        self.setFixedSize(*settings.get(settings.streamer_overlay_size))
        self.disable_hovers()

        # TODO: understand why is this needed to have board comps work
        self.comp_widget = OverlayCompWidget(self)
        self.hero_rates = []
        for i in range(0, 4):
            widget = WinrateWidget(self)
            widget.setFixedSize(100, 100)
            widget.setVisible(False)
            self.hero_rates.append(widget)

        self.set_transparency()
        self.update_comp_scaling()

    def get_alpha(self, setting):
        return 1

    def set_rect(self, left, top, right, bottom, dpi):
        super().set_rect(left, top, right, bottom, dpi)
        settings.set_(settings.streamer_overlay_size, self.sbb_rect.size().toTuple())

    def update_hovers(self):
        pass

    def init_hover_thread(self):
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
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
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


def simulator_size():
    """The odds panel's size at the chosen scale: a row of five, or a column of five."""
    scale = settings.get(settings.simulator_scale) / 100
    width, height = (200, 288) if stacked_odds() else (450, 90)
    return round(width * scale), round(height * scale)


def simulator_style(alpha):
    """The odds panel's style sheet. The font sizes are in it, not set with setFont: the app's theme (qt_material)
    sets a font size for every label, which overrides setFont, so the odds stayed small at any scale. They are in
    pixels, like the panel: point sizes grow with Windows display scaling and the panel doesn't, so at 150% the
    numbers no longer fit."""
    scale = settings.get(settings.simulator_scale) / 100
    title, value = (15, 28) if stacked_odds() else (13, 20)
    return (f"* {{ background-color: rgba({default_bg_color_rgb}, {alpha}); }} "
            f"QLabel#odds-title {{ font-size: {max(1, round(title * scale))}px; }} "
            f"QLabel#odds-value {{ font-size: {max(1, round(value * scale))}px; font-weight: bold; }}")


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
            settings.set_(self.setting, self.pos().toTuple())
        self._mousePressed = False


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
        self.win = str(win) + "%"
        self.loss = str(loss) + "%"
        self.tie = str(tie) + "%"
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
        self.layout.addWidget(AdvSimulatorStatWidget(self.background, title_label))

        for i in range(7):
            name_label = QLabel('-')
            stat_label = QLabel('-')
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


    def reset_chances(self):
        for widget, _, _ in self.widgets.values():
            widget.setVisible(False)
        self.adv_stats = {'-': '-'}
        self.update_labels()

    def update_chances(self, win, tie, loss, win_dmg, loss_dmg, round_num, adv_stats):
        self.adv_stats = adv_stats or self.adv_stats

    def update_labels(self):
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
        self.background.setMinimumSize(width, height)
        self.setStyleSheet("background-color: rgba(0, 0, 0, 1);")
        self.setMinimumSize(width, height)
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
            label.setStyleSheet(f"QLabel#WinLabel{{font-size:{12 * w / 300}pt }}")

    def update_info(self, placement, matches, win_status = None):
        self.placement_label.setText(tr("Avg Place")+ f": {placement}")
        self.matches_label.setText(tr("# Matches")+ f": {matches}")
        self.win_status_label.setText(tr(f"{win_status}"))
