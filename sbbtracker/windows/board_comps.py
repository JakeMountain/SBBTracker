import logging
import math
import operator
from functools import lru_cache

from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from sbbtracker import paths, settings
from sbbtracker.languages import tr
from sbbtracker.utils import asset_utils

art_dim = (165, 220)
att_loc = (26, 201)
health_loc = (137, 201)
# 287 x 384
xp_loc = (-30, 280)
hero_health_loc = (190, 280)
hero_quest_loc = (230, 134)
display_font_family = "Impact" if paths.os_name == "Windows" else "Ubuntu Bold"
# Everything a board draws fits in this, at scale 1 (measured: a full board with seven golden characters, three
# treasures, a spell and a hero with a quest reaches 1280 x 655)
BOARD_SIZE = QSize(1290, 665)
MAX_FIT_SCALE = 2  # past this the card art (165 x 220) gets blurry


# Painting runs on every repaint of 24 board widgets (8 in the main window, 8 per overlay): decode each image
# and build each font once, not per card per paint. GUI thread only (QPixmap).
@lru_cache(maxsize=256)
def cached_pixmap(path: str) -> QPixmap:
    return QPixmap(path)


@lru_cache(maxsize=64)
def cached_scaled_pixmap(path: str, scale: float) -> QPixmap:
    pixmap = cached_pixmap(path)
    return pixmap.scaled(pixmap.size() * scale)


@lru_cache(maxsize=32)
def cached_font(size: int, weight) -> QFont:
    return QFont(display_font_family, size, weight=weight)


@lru_cache(maxsize=32)
def cached_metrics(size: int, weight) -> QFontMetrics:
    return QFontMetrics(cached_font(size, weight))


XP_PER_LEVEL = 3
MAX_LEVEL = 6
# Where each of the three ring segments in xp_orb.png ends, in degrees clockwise from 12 o'clock (the gaps between
# them are at about 0, 116 and 243)
XP_ORB_SEGMENT_ENDS = (116, 243, 360)


@lru_cache(maxsize=None)
def xp_orb_pixmap(lit: int) -> QPixmap:
    """xp_orb.png with its first `lit` ring segments green and the rest darkened, like the game's XP orb."""
    image = QImage(asset_utils.get_asset("xp_orb.png")).convertToFormat(QImage.Format_ARGB32)
    # Find the ring from its clearly green pixels: it isn't exactly centred in the image
    green = [(x, y) for y in range(image.height()) for x in range(image.width())
             if (c := image.pixelColor(x, y)).alpha() > 0 and c.green() > c.red() + 30 and c.green() > c.blue() + 80]
    cx = sum(x for x, _ in green) / len(green)
    cy = sum(y for _, y in green) / len(green)
    radii = [math.hypot(x - cx, y - cy) for x, y in green]
    inner, outer = min(radii) - 1.5, max(radii) + 2.5  # with the segments' dark olive outline
    for y in range(image.height()):
        for x in range(image.width()):
            if not inner <= math.hypot(x - cx, y - cy) <= outer:
                continue  # the silver centre and the frame stay as they are
            angle = math.degrees(math.atan2(x - cx, cy - y)) % 360
            if next(i for i, end in enumerate(XP_ORB_SEGMENT_ENDS) if angle < end) < lit:
                continue
            c = image.pixelColor(x, y)
            if c.alpha() == 0 or c.green() < c.red() - 12:
                continue  # the brown frame showing between the ring's edges
            # Take the tint out in proportion to how green the pixel is, so bright green, its soft edges and the
            # dark olive outline all end up the same neutral dark grey with no fringe
            greenness = min(max((c.green() - c.blue() - 10) / 60, 0), 1)
            v = int((c.red() + c.green() + c.blue()) / 3 * (1 - 0.65 * greenness))
            image.setPixelColor(x, y, QColor(v, v, v, c.alpha()))
    return QPixmap.fromImage(image)


def xp_orb_state(xp) -> tuple:
    """
    "level.experience" (e.g. "2.1") -> (the number to show, how many ring segments to light): the orb shows the
    level and lights a segment per point of experience, like the game's (all of them at the top level, which has
    no more to earn).
    """
    level, _, experience = str(xp).partition('.')
    try:
        lit = XP_PER_LEVEL if int(level) >= MAX_LEVEL else min(max(int(experience), 0), XP_PER_LEVEL)
    except ValueError:
        lit = 0
    return level, lit


def draw_text(painter, location, text, font):
    path = QPainterPath()
    path.addText(QPoint(*location), font, text)
    painter.setPen(QPen(QColor("black"), 2))
    painter.setBrush(QBrush("white"))
    painter.drawPath(path)


class BoardComp(QWidget):
    paint_errors = set()  # what has already been logged: a paint error repeats on every repaint

    @classmethod
    def log_paint_error(cls, what):
        if what not in cls.paint_errors and len(cls.paint_errors) < 50:
            cls.paint_errors.add(what)
            logging.exception(f"Couldn't draw {what}")

    def __init__(self, parent):
        super().__init__(parent)
        self.composition = None

        self.golden_overlay = cached_pixmap(asset_utils.get_asset("golden_overlay.png"))
        self.neutral_border = cached_pixmap(asset_utils.get_asset("neutral_border.png"))
        self.good_border = cached_pixmap(asset_utils.get_asset("good_border.png"))
        self.evil_border = cached_pixmap(asset_utils.get_asset("evil_border.png"))
        self.heart_pixmap = cached_pixmap(asset_utils.get_asset("hero_health.png"))
        self.quest_pixmap = cached_pixmap(asset_utils.get_asset("quest_scroll.png"))
        self.attack_orb_pixmap = cached_pixmap(asset_utils.get_asset("attack_orb.png"))
        self.health_orb_pixmap = cached_pixmap(asset_utils.get_asset("health_orb.png"))

        self.last_seen = None
        self.current_round = 0
        self.player = None
        self.scale = 1
        self.fit_to_size = False  # True: scale the board to fit the widget (the main window's tabs)

        self.number_display_font = cached_font(30, QFont.Black)

    def get_image_location(self, position: int):
        if position < 4:  # slots 1 - 4
            x = (art_dim[0] * position) + 300 + (position * 20)
            y = 0
        elif 4 <= position < 7:  # slots 5 - 7
            x = (art_dim[0] * (position - 4)) + 300 + (161 / 2) + ((position - 4) * 20)
            y = art_dim[1] + 15
        elif 7 <= position < 9:  # treasures 1 + 2
            x = (171 * (position - 7)) + 10
            y = 440 - 175
        elif position == 9:  # treasure 3
            x = (161 / 2) + 20
            y = 440
        elif position == 10:  # spell
            x = 650
            y = 455
        elif position == 11:  # hero
            x = 940
            y = 240
        else:
            x = 0
            y = 0
        return x, y + 20

    def update_card_stats(self, painter: QPainter, slot: int, health: str, attack: str):
        card_location = self.get_image_location(slot)
        att_center = tuple(map(operator.add, att_loc, card_location))
        health_center = tuple(map(operator.add, health_loc, card_location))
        att_circle_center = tuple(map(operator.sub, att_center, (30, 40)))
        health_circle_center = tuple(map(operator.sub, health_center, (30, 40)))

        metrics = cached_metrics(30, QFont.Black)
        att_text_center = tuple(map(operator.sub, att_center, (metrics.horizontalAdvance(attack) / 2 - 2, -7)))
        health_text_center = tuple(map(operator.sub, health_center, (metrics.horizontalAdvance(health) / 2 - 2, -7)))
        if attack:
            if slot < 7:
                painter.drawPixmap(QPoint(*att_circle_center), self.attack_orb_pixmap)
                draw_text(painter, att_text_center, attack, self.number_display_font)
        if health:
            if slot < 7 or slot == 11:
                painter.drawPixmap(QPoint(*health_circle_center), self.health_orb_pixmap)
                draw_text(painter, health_text_center, health, self.number_display_font)

    def update_card(self, painter: QPainter, slot, content_id: str, health: str,
                    attack: str, is_golden, tribes, counter):
        card_loc = self.get_image_location(int(slot))
        actually_is_golden = is_golden if isinstance(is_golden, bool) else is_golden == "True"
        path = asset_utils.get_card_path(content_id)
        pixmap = cached_pixmap(path)
        painter.setPen(QPen(QColor("white"), 1))
        intslot = int(slot)
        if intslot < 7:
            self.draw_character(painter, card_loc, pixmap, tribes, actually_is_golden)
        elif 7 <= intslot <= 9:
            self.draw_treasure(painter, card_loc, pixmap)
        else:
            painter.drawPixmap(*card_loc, pixmap)

        self.update_card_stats(painter, int(slot), str(health), str(attack))
        if counter and int(counter) > 0:
            quest_loc = tuple(map(operator.add, card_loc, (120, -10)))
            self.draw_quest(painter, counter, quest_loc, .20)


    def draw_treasure(self, painter, location, pixmap):
        painter.drawPixmap(*location, pixmap)


    def draw_character(self, painter, location, pixmap, tribes, golden):
        painter.drawPixmap(*location, pixmap)
        if "good" in tribes or "Good" in tribes:
            border = self.good_border
        elif "evil" in tribes or "Evil" in tribes:
            border = self.evil_border
        else:
            border = self.neutral_border
        painter.drawPixmap(location[0], location[1], border)
        if golden:
            painter.drawPixmap(location[0], location[1], self.golden_overlay)

    def draw_xp(self, painter: QPainter, location=None, xp=None):
        if xp is None:
            xp = f"{self.player.level}.{self.player.experience}"
        level, lit = xp_orb_state(xp)
        orb = xp_orb_pixmap(lit)
        card_loc = self.get_image_location(11)
        xp_center = location if location is not None else tuple(map(operator.add, xp_loc, card_loc))
        xp_font = cached_font(35, QFont.ExtraBold)
        metrics = cached_metrics(35, QFont.ExtraBold)
        xp_text_center = tuple(map(operator.sub, xp_center,
                                   (metrics.horizontalAdvance(level) / 2 - orb.width() / 2,
                                    -metrics.boundingRect(level).height() / 3 - orb.height() / 2)))
        painter.drawPixmap(QPoint(*xp_center), orb)
        draw_text(painter, xp_text_center, level, xp_font)

    def draw_health(self, painter: QPainter, location=None, health=None):
        if health is None:
            health = self.player.health
        card_loc = self.get_image_location(11)
        health_center = location if location is not None else tuple(map(operator.add, hero_health_loc, card_loc))
        health_font = cached_font(40, QFont.ExtraBold)
        metrics = cached_metrics(40, QFont.ExtraBold)
        health_text_center = tuple(map(operator.sub, health_center, (metrics.horizontalAdvance(str(health)) / 2 -
                                       self.heart_pixmap.width() / 2,
                                       -metrics.boundingRect(str(health)).height() / 3 - self.heart_pixmap.height() / 2 + 3)))
        painter.drawPixmap(QPoint(*health_center), self.heart_pixmap)
        draw_text(painter, health_text_center, str(health), health_font)

    def draw_quest(self, painter: QPainter, counter, location, scale):
        card_loc = self.get_image_location(11)
        quest_center = location if location is not None else tuple(map(operator.add, xp_loc, card_loc))
        quest_font = cached_font(int(170 * scale), QFont.ExtraBold)
        metrics = cached_metrics(int(170 * scale), QFont.ExtraBold)
        pixmap = cached_scaled_pixmap(asset_utils.get_asset("quest_scroll.png"), scale)
        quest_text_center = tuple(map(operator.sub, quest_center,
                                   (metrics.horizontalAdvance(counter) / 2 - pixmap.width() * 1 / 2,
                                    -metrics.boundingRect(counter).height() / 3 - pixmap.height() / 2)))
        painter.drawPixmap(QPoint(*quest_center), pixmap)
        draw_text(painter, quest_text_center, str(counter), quest_font)

    def draw_hero(self, painter: QPainter):
        if self.player:
            card_loc = self.get_image_location(11)
            path = asset_utils.get_card_path(self.player.heroid)
            pixmap = cached_pixmap(path)
            painter.setPen(QPen(QColor("white"), 1))
            painter.drawText(card_loc[0] + 75, card_loc[1] + 100, str(self.player.heroid))
            if not settings.get(settings.show_ids):
                painter.drawPixmap(card_loc[0], card_loc[1], pixmap)
            self.draw_xp(painter)
            self.draw_health(painter)

    def fit_scale(self):
        """The scale at which the whole board fits the widget."""
        return max(0.01, min(self.width() / BOARD_SIZE.width(), self.height() / BOARD_SIZE.height(), MAX_FIT_SCALE))

    def paintEvent(self, event):
        painter = QPainter(self)
        # ended explicitly: a traceback that is still referenced (one being logged) keeps this frame, and with it
        # the painter, alive after the paint event, and Qt can't finish with a widget that is still being painted
        try:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            if self.fit_to_size:
                painter.eraseRect(self.rect())
                scale = self.fit_scale()
                painter.translate((self.width() - BOARD_SIZE.width() * scale) / 2, 0)  # centered across
                painter.scale(scale, scale)
            else:
                painter.scale(self.scale, self.scale)
                painter.eraseRect(QRect(0, 0, 1350, 820))
            # One card the tracker can't draw (a slot or counter that isn't a number) must not blank the rest of the
            # board: an exception that escapes here stops the paint, and comes back on every repaint.
            try:
                self.draw_hero(painter)
            except Exception:
                self.log_paint_error("the hero")
            for action in self.composition or ():
                try:
                    if action.zone != "Hero" and action.zone != 'NONE' and action.zone != "Hand":
                        #  skip hero because we handle it elsewhere
                        #  spells broke
                        slot = action.slot
                        zone = action.zone
                        position = 10 if zone == 'Spell' else (7 + int(slot)) if zone == "Treasure" else slot
                        subtypes = action.subtypes if action.subtypes is not None else asset_utils.get_subtypes(action.content_id)
                        self.update_card(painter, position, action.content_id, action.cardhealth,
                                         action.cardattack, action.is_golden, subtypes, action.counter)
                    elif action.zone == "Hero" and action.counter and int(action.counter) > 0:
                        hero_loc = self.get_image_location(11)
                        quest_loc = tuple(map(operator.add, hero_loc, hero_quest_loc))
                        self.draw_quest(painter, action.counter, quest_loc, .30)
                except Exception:
                    self.log_paint_error(getattr(action, "content_id", None))
            last_seen_text = ""
            if self.last_seen is not None:
                if self.last_seen == 0:
                    last_seen_text = tr("Last seen just now")
                elif self.last_seen > 0:
                    if self.current_round - self.last_seen == 1:
                        last_seen_text += tr("Last seen 1 turn ago")
                    else:
                        last_seen_text += tr("Last seen {0} turns ago").format(self.current_round - self.last_seen)
            else:
                last_seen_text = tr("Not yet seen")
            painter.setPen(QPen(QColor("white"), 1))
            seen_font = QFont("Roboto")
            seen_font.setPixelSize(20)
            painter.setFont(seen_font)
            painter.drawText(10, 25, last_seen_text)
        finally:
            painter.end()
