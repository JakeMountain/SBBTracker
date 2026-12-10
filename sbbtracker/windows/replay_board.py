"""
One panel of the fight replay window: both boards of a fight at one step, the opponent on top and you below, drawn
like the game does. It draws the card art, frames and numbers with BoardComp's own methods (windows/board_comps.py),
on a layout of its own, and adds what a replay needs: the attacker lifted with an arrow to the defender, stat
badges, the dead greyed out, summons glowing, and a red outline and a ≠ on every character that differs from the
other panel (amber where it differs only for the moment: the two do a step's effects in another order). Its
title line says what the beat shown is (a Last Breath, a spell...).

It draws from a PanelState and never reads the model. `progress` (0 to 1) is how far the step's changes have
come in: the window animates it when playing, and it is 1 otherwise.
"""
import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import Property, QEvent, QPointF, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip

from sbbtracker import fight_replay as fr
from sbbtracker.languages import tr
from sbbtracker.utils import asset_utils
from sbbtracker.windows.board_comps import BoardComp, art_dim, cached_pixmap

TILE_W, TILE_H = art_dim
GAP = 20
SIDE_W = 262 + 30  # the hero, treasures and spell, left of the characters
ROW_STEP = TILE_H + 15
HEADER_H = 34
BLOCK_H = HEADER_H + 2 * ROW_STEP
BLOCK_GAP = 24
LOGICAL_W = SIDE_W + 4 * TILE_W + 3 * GAP
LOGICAL_H = 2 * BLOCK_H + BLOCK_GAP
TITLE_H = 26  # (in widget pixels: the panel's title, above the scaled boards)

DIFFERENT = QColor("#ff5252")  # (also marked with a ≠, so it doesn't rely on the colour)
FOR_NOW = QColor("#ffb300")  # (a difference within a step that the step's end doesn't keep: the effects' order)
GAIN, LOSS = QColor("#4caf50"), QColor("#ff5252")
ATTACK = QColor("#ffd54f")
SUMMON = QColor("#80deea")


@lru_cache(maxsize=512)
def art_path(card_id: str) -> str:
    """The card art for a simulator id (SBB_CHARACTER_...): the card folder names its files by it."""
    return str(asset_utils.application_path.joinpath("../cards", f"{card_id}.png"))


def art(card_id: str):
    pixmap = cached_pixmap(art_path(card_id))
    return pixmap if not pixmap.isNull() else None


@dataclass
class PanelState:
    title: str = ''
    players: list = field(default_factory=list)  # [PlayerView] from the top: the opponent, then you
    side: Optional[fr.SideStep] = None  # this panel's step
    prev: Optional[fr.SideStep] = None  # the same side's step before it, to show what changed
    differences: dict = field(default_factory=dict)  # character key -> aspects, to outline (side by side only)
    tips: dict = field(default_factory=dict)  # character key -> tooltip text
    message: str = ''  # drawn instead of the boards (a skipped fight, a step the side doesn't have)
    caption: str = ''  # what this beat is (after the title, muted)
    for_now: set = field(default_factory=set)  # keys among the differences that differ only for the moment: amber


def tile_pos(block: int, slot: int) -> tuple:
    """Where a character's tile is, in the panel's own units (the top-left of the art). Block 0 is the opponent, whose
    back row is on top so that the front rows face each other; block 1 is you."""
    y0 = block * (BLOCK_H + BLOCK_GAP) + HEADER_H
    front = slot <= 4
    row = (0 if front else 1) if block == 1 else (1 if front else 0)
    x = SIDE_W + (slot - 1) * (TILE_W + GAP) if front else SIDE_W + 92 + (slot - 5) * (TILE_W + GAP)
    return x, y0 + row * ROW_STEP


class ReplayBoard(BoardComp):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = PanelState()
        self._progress = 1.0
        self._tiles = []  # (QRectF in widget pixels, key) of what was drawn last, for tooltips
        self.setMinimumSize(380, 360)
        self.setMouseTracking(True)
        self.animation = QPropertyAnimation(self, b"progress", self)
        self.animation.setDuration(300)

    def set_state(self, state: PanelState):
        self.state = state
        self.update()

    def get_progress(self):
        return self._progress

    def set_progress(self, value):
        self._progress = value
        self.update()

    progress = Property(float, get_progress, set_progress)

    def play_in(self, animate: bool):
        """Bring the step's changes in over about 300 ms, or at once."""
        self.animation.stop()
        if animate:
            self.animation.setStartValue(0.0)
            self.animation.setEndValue(1.0)
            self.animation.start()
        else:
            self.set_progress(1.0)

    # --- drawing ---

    def board_transform(self):
        width, height = self.width(), self.height() - TITLE_H
        scale = max(0.05, min(width / LOGICAL_W, height / LOGICAL_H))
        return scale, (width - LOGICAL_W * scale) / 2, TITLE_H + (height - LOGICAL_H * scale) / 2

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            painter.fillRect(self.rect(), QColor(self.palette().window().color()))
            self._tiles = []
            font = QFont("Roboto")
            font.setPixelSize(14)
            font.setBold(True)
            painter.setFont(font)
            self.draw_title(painter, font)
            if self.state.message:
                painter.setPen(QColor("white"))
                font.setBold(False)
                font.setPixelSize(16)
                painter.setFont(font)
                painter.drawText(self.rect().adjusted(20, TITLE_H, -20, 0), Qt.AlignCenter | Qt.TextWordWrap,
                                 self.state.message)
                return
            scale, ox, oy = self.board_transform()
            painter.translate(ox, oy)
            painter.scale(scale, scale)
            for block, player in enumerate(self.state.players):
                try:
                    self.draw_block(painter, block, player, scale, ox, oy)
                except Exception:
                    self.log_paint_error(f"a replay board ({player.id.strip()})")
            self.draw_attack(painter)
        finally:
            painter.end()

    def draw_title(self, painter, font):
        """The panel's title, and after it what the beat is."""
        title, caption = self.state.title, self.state.caption
        rect = QRectF(0, 0, self.width(), TITLE_H)
        if not caption:
            painter.setPen(QColor("#b0bec5"))
            painter.drawText(rect, Qt.AlignCenter, title)
            return
        plain = QFont(font)
        plain.setBold(False)
        caption = f"  ·  {caption}"
        width = painter.fontMetrics().horizontalAdvance(title)
        painter.setFont(plain)
        caption = painter.fontMetrics().elidedText(caption, Qt.ElideRight, max(40, int(self.width() - width - 16)))
        total = width + painter.fontMetrics().horizontalAdvance(caption)
        x = max(4.0, (self.width() - total) / 2)
        painter.setPen(QColor("#e0e0e0"))
        painter.drawText(QRectF(x + width, 0, self.width() - x - width, TITLE_H), Qt.AlignLeft | Qt.AlignVCenter, caption)
        painter.setFont(font)
        painter.setPen(QColor("#b0bec5"))
        painter.drawText(QRectF(x, 0, width + 2, TITLE_H), Qt.AlignLeft | Qt.AlignVCenter, title)

    def draw_block(self, painter, block, player, scale, ox, oy):
        y0 = block * (BLOCK_H + BLOCK_GAP)
        side = self.state.side
        font = QFont("Roboto")
        font.setPixelSize(26)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("white"))
        painter.drawText(QRectF(0, y0, LOGICAL_W, HEADER_H), Qt.AlignLeft | Qt.AlignVCenter,
                         f"{player.label} · {player.hero_name}")
        # hero, with its health
        top = y0 + HEADER_H
        self.draw_art(painter, player.hero, QRectF(0, top, TILE_W, TILE_H))
        if player.health is not None:
            self.draw_health(painter, (TILE_W - 60, top + TILE_H - 70), player.health)
        # treasures and the spell, half size
        for i, treasure in enumerate(player.treasures[:3]):
            self.draw_art(painter, treasure, QRectF(i * (TILE_W / 2 + 8), top + ROW_STEP, TILE_W / 2, TILE_H / 2))
        for i, spell in enumerate(player.spells[:3]):
            self.draw_art(painter, spell, QRectF(i * (TILE_W / 2 + 8), top + ROW_STEP + TILE_H / 2 + 12,
                                                 TILE_W / 2, TILE_H / 2))
        if side is None:
            return
        previous = {c.key: c for chars in (self.state.prev.board.values() if self.state.prev else ())
                    for c in chars if c.alive}
        attacker, defender = side.attack if side.attack else (None, None)
        for char in side.board.get(player.id, []):
            died_now = char.key in side.deaths
            if not char.alive and not died_now:
                continue  # (a dead character's slot is empty from the next step)
            x, y = tile_pos(block, char.slot)
            if char.key == attacker:
                y += (-1 if block == 1 else 1) * 22 * self._progress  # lifted towards the opponent
            self.draw_tile(painter, char, x, y, previous.get(char.key), died_now)
            tile = QRectF(x * scale + ox, y * scale + oy, TILE_W * scale, TILE_H * scale)
            self._tiles.append((tile, char.key))

    def draw_art(self, painter, card_id, rect):
        pixmap = art(card_id) if card_id else None
        if pixmap is None:
            painter.setPen(QPen(QColor("#78909c"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 10, 10)
            return
        painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))

    def draw_tile(self, painter, char, x, y, before, died_now):
        pixmap = art(char.id)
        tribes = fr.card_tribes(char.id)
        painter.save()
        if pixmap is not None:
            self.draw_character(painter, (x, y), pixmap, tribes, char.golden)
        else:  # (no card art: the name, so the board still reads)
            painter.setPen(QPen(QColor("#78909c"), 3))
            painter.setBrush(QColor("#263238"))
            painter.drawRoundedRect(QRectF(x, y, TILE_W, TILE_H), 12, 12)
            font = QFont("Roboto")
            font.setPixelSize(22)
            painter.setFont(font)
            painter.setPen(QColor("white"))
            painter.drawText(QRectF(x + 8, y + 8, TILE_W - 16, TILE_H - 60), Qt.AlignCenter | Qt.TextWordWrap,
                             char.name)
            if char.golden:
                painter.setPen(QPen(QColor("#ffd54f"), 6))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(QRectF(x, y, TILE_W, TILE_H), 12, 12)
        # the stat orbs and numbers, placed by BoardComp for slot 0 and moved to this tile
        ax, ay = self.get_image_location(0)
        painter.translate(x - ax, y - ay)
        self.update_card_stats(painter, 0, str(char.health), str(char.attack))
        painter.translate(-(x - ax), -(y - ay))
        rect = QRectF(x, y, TILE_W, TILE_H)
        summoned = self.state.side is not None and char.key in self.state.side.summons
        if summoned:
            painter.setPen(QPen(QColor(SUMMON.red(), SUMMON.green(), SUMMON.blue(), int(255 * self._progress)), 8))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-4, -4, 4, 4), 14, 14)
            self.draw_tag(painter, rect, tr("new"), SUMMON, QColor("#00363a"))
        if died_now:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(60, 60, 60, int(200 * self._progress)))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QPen(QColor(255, 255, 255, int(230 * self._progress)), 10, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x + 45, y + 55), QPointF(x + TILE_W - 45, y + TILE_H - 75))
            painter.drawLine(QPointF(x + TILE_W - 45, y + 55), QPointF(x + 45, y + TILE_H - 75))
        elif before is not None and (before.attack, before.health) != (char.attack, char.health):
            self.draw_badge(painter, rect, char.attack - before.attack, char.health - before.health)
        if char.key in self.state.differences:
            for_now = char.key in self.state.for_now
            color = FOR_NOW if for_now else DIFFERENT
            painter.setPen(QPen(color, 9))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect.adjusted(-5, -5, 5, 5), 14, 14)
            self.draw_tag(painter, QRectF(rect.right() - 62, rect.top() - 4, 62, 0), "≠", color,
                          QColor("#212121") if for_now else QColor("white"), corner=True)
        painter.restore()

    def draw_tag(self, painter, rect, text, background, foreground, corner=False):
        font = QFont("Roboto")
        font.setPixelSize(30)
        font.setBold(True)
        painter.setFont(font)
        width = 62 if corner else 76
        tag = QRectF(rect.left() + (rect.width() - width if corner else 8), rect.top() - 6, width, 40)
        painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(tag, 12, 12)
        painter.setPen(foreground)
        painter.drawText(tag, Qt.AlignCenter, text)

    def draw_badge(self, painter, rect, d_attack, d_health):
        font = QFont("Roboto")
        font.setPixelSize(34)
        font.setBold(True)
        painter.setFont(font)
        color = GAIN if d_attack + d_health > 0 else LOSS
        alpha = int(255 * self._progress)
        badge = QRectF(rect.left() + 10, rect.top() + 70, TILE_W - 20, 48)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color.red(), color.green(), color.blue(), int(235 * self._progress)))
        painter.drawRoundedRect(badge, 14, 14)
        painter.setPen(QColor(255, 255, 255, alpha))
        painter.drawText(badge, Qt.AlignCenter, f"{d_attack:+d}/{d_health:+d}")

    def draw_attack(self, painter):
        side = self.state.side
        if not side or not side.attack or not side.attack[0] or not side.attack[1] or self._progress <= 0:
            return
        centers = []
        for key in side.attack:
            found = next(((block, c) for block, player in enumerate(self.state.players)
                          for c in side.board.get(player.id, []) if c.key == key), None)
            if found is None:
                return
            x, y = tile_pos(found[0], found[1].slot)
            centers.append(QPointF(x + TILE_W / 2, y + TILE_H / 2))
        start, end = centers
        tip = start + (end - start) * self._progress
        painter.setPen(QPen(ATTACK, 12, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(start, tip)
        angle = math.atan2(end.y() - start.y(), end.x() - start.x())
        head = QPolygonF([tip, tip - QPointF(34 * math.cos(angle - 0.5), 34 * math.sin(angle - 0.5)),
                          tip - QPointF(34 * math.cos(angle + 0.5), 34 * math.sin(angle + 0.5))])
        painter.setBrush(QBrush(ATTACK))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(head)

    # --- tooltips ---

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            for rect, key in reversed(self._tiles):
                if rect.contains(QPointF(e.pos())) and self.state.tips.get(key):
                    QToolTip.showText(e.globalPos(), self.state.tips[key], self)
                    return True
            QToolTip.hideText()
            return True
        return super().event(e)

    def tile_at(self, key):
        """(for tests) the rectangle, in widget pixels, a character was last drawn in."""
        return next((rect for rect, k in self._tiles if k == key), None)
