"""
One panel of the fight replay window: both boards of a fight at one step, the opponent on top and you below, drawn
like the game does. It draws the card art, frames and numbers with BoardComp's own methods (windows/board_comps.py),
on a layout of its own, and adds what a replay needs: the attacker lifted with an arrow to the defender, stat
badges, the dead greyed out, summons glowing, and a red outline and a ≠ on every character that differs from the
other panel (amber where it differs only for the moment: the two do a step's effects in another order). Its
title line says what the beat shown is (a Last Breath, a spell...).

It draws from a PanelState and never reads the model. `progress` (0 to 1) is how far the step's changes have
come in: the window animates it when playing, and it is 1 otherwise.

An attack plays in two halves around the impact (IMPACT): a melee attacker lunges at the defender along a curved,
tapering arrow, a ranged one recoils and its shot flies along a dashed arc; on impact a star and a ring burst where
it lands, the characters hit shake, and each one's damage pops up on it. Deaths and stat badges come in after the
impact. At rest (progress 1) the attacker stays a little forward with its arrow, star and damage, so a still frame
reads the same.
"""
import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import Property, QEvent, QPointF, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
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
HIT, HIT_DARK = QColor("#ef5350"), QColor("#b71c1c")  # (damage: deeper than DIFFERENT, which marks a difference)
IMPACT = 0.45  # (the progress at which an attack lands)


def _phase(p, start, end):
    """How far p is through [start, end], 0 to 1."""
    return max(0.0, min(1.0, (p - start) / (end - start)))


def _ease_out(t):
    return 1 - (1 - t) ** 3


def _ease_in_out(t):
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _back_out(t):
    """Overshoots a little, then settles: a pop."""
    c = 1.9
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2 if t > 0 else 0.0


def _star(center, outer, inner, points):
    return QPolygonF([center + QPointF(math.cos(math.pi * i / points - math.pi / 2) * (outer if i % 2 == 0 else inner),
                                       math.sin(math.pi * i / points - math.pi / 2) * (outer if i % 2 == 0 else inner))
                      for i in range(2 * points)])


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
        self._hits, self._attack, self._drawn = {}, None, {}  # (the step's hits and attack; where each tile was drawn)
        self.setMinimumSize(380, 360)
        self.setMouseTracking(True)
        self.animation = QPropertyAnimation(self, b"progress", self)
        self.animation.setDuration(300)

    def set_state(self, state: PanelState):
        self.state = state
        self._hits = self.hits()
        self._attack = self.attack_geometry()
        self.update()

    def get_progress(self):
        return self._progress

    def set_progress(self, value):
        self._progress = value
        self.update()

    progress = Property(float, get_progress, set_progress)

    def play_in(self, animate: bool, duration: int = 300):
        """Bring the step's changes in over `duration` ms, or at once."""
        self.animation.stop()
        if animate:
            self.animation.setDuration(max(60, duration))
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
            self._drawn = {}  # key -> (x, y) where its tile was drawn, in the panel's units
            for block, player in enumerate(self.state.players):
                try:
                    self.draw_block(painter, block, player, scale, ox, oy)
                except Exception:
                    self.log_paint_error(f"a replay board ({player.id.strip()})")
            self.draw_attack(painter)
            self.draw_hits(painter)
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
            if char.key == attacker and self._attack is not None:
                offset = self.attacker_offset()
                x, y = x + offset.x(), y + offset.y()
                self.draw_glow(painter, QRectF(x, y, TILE_W, TILE_H))
            x += self.shake(char.key)
            self._drawn[char.key] = (x, y)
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
        reveal = self.reveal()
        if died_now:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(60, 60, 60, int(200 * reveal)))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QPen(QColor(255, 255, 255, int(230 * reveal)), 10, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x + 45, y + 55), QPointF(x + TILE_W - 45, y + TILE_H - 75))
            painter.drawLine(QPointF(x + TILE_W - 45, y + 55), QPointF(x + 45, y + TILE_H - 75))
        elif before is not None and (before.attack, before.health) != (char.attack, char.health):
            d_attack, d_health = char.attack - before.attack, char.health - before.health
            if not (d_attack == 0 and d_health == -self._hits.get(char.key, 0)):  # (the damage number says that)
                self.draw_badge(painter, rect, d_attack, d_health, reveal)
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

    def draw_badge(self, painter, rect, d_attack, d_health, reveal=None):
        font = QFont("Roboto")
        font.setPixelSize(34)
        font.setBold(True)
        painter.setFont(font)
        color = GAIN if d_attack + d_health > 0 else LOSS
        reveal = self._progress if reveal is None else reveal
        alpha = int(255 * reveal)
        badge = QRectF(rect.left() + 10, rect.top() + 70, TILE_W - 20, 48)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color.red(), color.green(), color.blue(), int(235 * reveal)))
        painter.drawRoundedRect(badge, 14, 14)
        painter.setPen(QColor(255, 255, 255, alpha))
        painter.drawText(badge, Qt.AlignCenter, f"{d_attack:+d}/{d_health:+d}")

    # --- the attack ---

    def hits(self) -> dict:
        """{key: damage taken} in the step shown."""
        out = {}
        for key, amount in (self.state.side.damage if self.state.side else ()):
            out[key] = out.get(key, 0) + amount
        return out

    def attack_geometry(self):
        """(attacker key, the attacker's resting top-left, the defender's) in the panel's units, or None."""
        side = self.state.side
        if not side or not side.attack or not side.attack[0] or not side.attack[1]:
            return None
        blocks = {player.id: block for block, player in enumerate(self.state.players)}
        if any(key[0] not in blocks for key in side.attack):
            return None
        found = [QPointF(*tile_pos(blocks[key[0]], key[1])) for key in side.attack]  # (by slot: either may be gone)
        return side.attack[0], found[0], found[1]

    def reveal(self) -> float:
        """How far what the step leaves behind (deaths, badges) has come in: after the impact, for an attack."""
        return _phase(self._progress, IMPACT, 1.0) if self._attack is not None else self._progress

    def attacker_offset(self) -> QPointF:
        """How far the attacker is moved towards the defender: a lunge and back for melee, a recoil for a shot; at rest
        it stays a little forward."""
        _, start, end = self._attack
        v = end - start
        length = max(1.0, math.hypot(v.x(), v.y()))
        u = v / length
        p = self._progress
        if self.state.side.ranged:
            rest = min(16.0, 0.05 * length)
            return u * (rest - 26 * math.sin(math.pi * _phase(p, 0, 0.3)))
        rest, peak = min(36.0, 0.1 * length), min(140.0, 0.36 * length)
        if p < IMPACT:
            return u * (peak * _ease_in_out(p / IMPACT))
        return u * (peak + (rest - peak) * _ease_out(_phase(p, IMPACT, 1.0)))

    def shake(self, key) -> float:
        if key not in self._hits or self._attack is None:
            return 0.0
        q = _phase(self._progress, IMPACT, IMPACT + 0.3)
        return 10 * math.sin(q * math.pi * 5) * (1 - q) if 0 < q < 1 else 0.0

    def draw_glow(self, painter, rect):
        """A soft gold halo behind the attacker."""
        painter.save()
        painter.setBrush(Qt.NoBrush)
        for i in range(6):
            painter.setPen(QPen(QColor(ATTACK.red(), ATTACK.green(), ATTACK.blue(), 70 - 11 * i), 6))
            painter.drawRoundedRect(rect.adjusted(-4 - 5 * i, -4 - 5 * i, 4 + 5 * i, 4 + 5 * i), 16 + 4 * i, 16 + 4 * i)
        painter.restore()

    def arc(self):
        """The attack's path from the attacker's edge to the defender's, as (bezier function, its derivative)."""
        attacker, start, end = self._attack
        a = start + self.attacker_offset() + QPointF(TILE_W / 2, TILE_H / 2)
        d = end + QPointF(TILE_W / 2, TILE_H / 2)
        v = d - a
        length = max(1.0, math.hypot(v.x(), v.y()))
        u = v / length
        p0, p2 = a + u * (TILE_H * 0.36), d - u * (TILE_H * 0.42)
        bow = 0.16 * math.hypot((p2 - p0).x(), (p2 - p0).y())
        c = (p0 + p2) / 2 + QPointF(-u.y(), u.x()) * bow

        def at(t):
            return p0 * (1 - t) ** 2 + c * (2 * (1 - t) * t) + p2 * t ** 2

        def slope(t):
            return (c - p0) * (2 * (1 - t)) + (p2 - c) * (2 * t)
        return at, slope

    def draw_attack(self, painter):
        if self._attack is None or self._progress <= 0:
            return
        at, slope = self.arc()
        p, ranged = self._progress, self.state.side.ranged
        tip = 1.0 if ranged else _ease_out(_phase(p, 0, IMPACT))
        steps = 36
        points = [at(tip * i / steps) for i in range(steps + 1)]
        painter.save()
        # the arrow: a soft glow, then a body that widens and brightens towards the head (dashed for a shot)
        fade_in = _phase(p, 0, 0.25) if ranged else 1.0
        glow = QColor(ATTACK.red(), ATTACK.green(), ATTACK.blue(), int(55 * fade_in))
        painter.setPen(QPen(glow, 30, Qt.SolidLine, Qt.RoundCap))
        for a, b in zip(points, points[1:]):
            painter.drawLine(a, b)
        for i, (a, b) in enumerate(zip(points, points[1:])):
            if ranged and (i // 3) % 2:
                continue
            k = i / steps
            color = QColor(ATTACK.red(), ATTACK.green(), ATTACK.blue(), int((70 + 185 * k) * fade_in))
            painter.setPen(QPen(color, 4 + 11 * k, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(a, b)
        painter.setPen(QPen(QColor(255, 255, 255, int(150 * fade_in)), 3, Qt.SolidLine, Qt.RoundCap))
        for i in range(steps // 2, steps):
            if not (ranged and (i // 3) % 2):
                painter.drawLine(points[i], points[i + 1])
        # the head
        head, direction = points[-1], slope(tip)
        angle = math.atan2(direction.y(), direction.x())
        arrow = QPolygonF([head + QPointF(math.cos(angle) * 22, math.sin(angle) * 22),
                           head + QPointF(math.cos(angle + 2.5) * 30, math.sin(angle + 2.5) * 30),
                           head + QPointF(math.cos(angle) * -6, math.sin(angle) * -6),
                           head + QPointF(math.cos(angle - 2.5) * 30, math.sin(angle - 2.5) * 30)])
        painter.setPen(QPen(QColor(62, 39, 35, int(230 * fade_in)), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(QColor(ATTACK.red(), ATTACK.green(), ATTACK.blue(), int(255 * fade_in)))
        painter.drawPolygon(arrow)
        if ranged and p < IMPACT:  # the shot, with a fading trail
            t = _ease_in_out(_phase(p, 0.08, IMPACT))
            for n in range(8, -1, -1):
                where = at(max(0.0, t - n * 0.025))
                radius = 16 - n * 1.4
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(255, 236, 179, int(255 * (1 - n / 9))))
                painter.drawEllipse(where, radius, radius)
        if p >= IMPACT:
            self.draw_impact(painter, points[-1], p)
        painter.restore()

    def draw_impact(self, painter, center, p):
        """Where the attack lands: a star that pops and stays, and a ring and rays that burst out and fade."""
        q = _phase(p, IMPACT, 0.92)
        if q < 1:
            alpha = int(230 * (1 - q))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, alpha), 2 + 8 * (1 - q)))
            painter.drawEllipse(center, 24 + 90 * q, 24 + 90 * q)
            painter.setPen(QPen(QColor(ATTACK.red(), ATTACK.green(), ATTACK.blue(), alpha), 6, Qt.SolidLine,
                                Qt.RoundCap))
            for i in range(10):
                angle = i * math.pi / 5 + 0.3
                direction = QPointF(math.cos(angle), math.sin(angle))
                painter.drawLine(center + direction * (30 + 50 * q), center + direction * (52 + 80 * q))
        size = _back_out(_phase(p, IMPACT, IMPACT + 0.2))
        if size <= 0:
            return
        gradient = QRadialGradient(center, 34 * size)
        gradient.setColorAt(0, QColor("white"))
        gradient.setColorAt(0.45, QColor("#fff8e1"))
        gradient.setColorAt(1, ATTACK)
        painter.setPen(QPen(QColor(62, 39, 35, 220), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(QBrush(gradient))
        painter.drawPolygon(_star(center, 34 * size, 14 * size, 8))

    def draw_hits(self, painter):
        """Each character's damage this step, popping up on its tile after the impact."""
        if not self._hits:
            return
        p = self._progress
        t = _phase(p, IMPACT, IMPACT + 0.22) if self._attack is not None else _phase(p, 0, 0.3)
        size = _back_out(t)
        if size <= 0:
            return
        rise = 8 * _ease_out(_phase(p, IMPACT if self._attack is not None else 0, 1.0))
        font = QFont("Roboto")
        font.setPixelSize(36)
        font.setBold(True)
        for key, amount in self._hits.items():
            if key not in self._drawn or amount <= 0:
                continue
            x, y = self._drawn[key]
            center = QPointF(x + TILE_W - 30, y + 38 - rise)  # (a splat on the corner: the death cross shows)
            painter.save()
            painter.translate(center)
            painter.scale(size, size)
            gradient = QRadialGradient(QPointF(0, -8), 56)
            gradient.setColorAt(0, HIT)
            gradient.setColorAt(1, HIT_DARK)
            painter.setPen(QPen(QColor("#3e0f0f"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(QBrush(gradient))
            painter.drawPolygon(_star(QPointF(0, 0), 50, 37, 11))
            text = QPainterPath()
            label = f"-{amount}"
            width = QFontMetricsF(font).horizontalAdvance(label)
            text.addText(QPointF(-width / 2, 13), font, label)
            painter.setPen(QPen(QColor("#3e0f0f"), 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(text)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("white"))
            painter.drawPath(text)
            painter.restore()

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
