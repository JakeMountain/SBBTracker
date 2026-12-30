"""
The Fight Replay window: watch a fight again step by step, and beat by beat within a step (an attack, then each
effect after it), and compare the game with the simulator at every step (docs/specs/fight-replay.md). It draws from a FightReplayModel (windows/fight_replay_model.py); the boards are
ReplayBoards (windows/replay_board.py).

Open it from Match History (a game's fights), the Board Comps tab (the game in progress), or Open… (any log file, or a
shared .sbbfight). Report copies a plain-text description of the fight at the current step for a bug report; Share
saves the fight as a .sbbfight file.
"""
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QByteArray, QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSizePolicy, QSplitter, QStackedWidget, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from sbbtracker import fight_file, fight_replay as fr, fight_share, game_logs, paths, settings
from sbbtracker.branding import APP_TITLE
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox, keep_on_screen
from sbbtracker.windows.constants import default_bg_color, primary_color
from sbbtracker.windows.fight_replay_model import (EMPTY, FAILED, LOADING, READY, VIEW_REAL, VIEW_SIDE,
                                                   FightReplayModel)
from sbbtracker.windows.replay_board import DIFFERENT, PanelState, ReplayBoard, art

NO_LOG_TEXT = "This game's fight log is no longer available. Fights are kept from 4.22 on."
SPEEDS = ((0.5, "0.5×"), (1.0, "1×"), (2.0, "2×"), (4.0, "4×"))
MUTED = "#90a4ae"
OTHER_BEAT = Qt.UserRole + 1  # (an event row's data: it belongs to another beat of the step than the one shown)
RESULT_WORDS = {'win': "Won", 'loss': "Lost", 'tie': "Draw"}
STATUS_MARKS = {'clean': ("●", "#9e9e9e"), 'diverged': ("◆", "#ff5252"), 'skipped': ("○", "#9e9e9e"),
                'pending': ("…", "#9e9e9e")}


# --- what the panels show, as plain functions of the replay (so tests don't need the window) -------------------------

def old_rules_note(rules: list) -> str:
    return tr("Played before a game change: {0}. The simulator matches the game under the rules of that time; "
              "odds for new fights use the current ones.").format(fr.old_rules_words(rules))


def _plain(text: str) -> str:
    return re.sub(r'[^a-z0-9]', '', text.lower())


def beat_before(detail: fr.DetailedReplay, step: int, beat: int):
    """The beat before one (the previous step's last, for a step's first), or None at the fight's start."""
    if beat:
        return detail.beats(step)[beat - 1]
    return detail.beats(step - 1)[-1] if step else None


def caption(side, other_side_label: str) -> str:
    """What a side shows at a beat: its own beat's caption, or that it has nothing here."""
    if side is None:
        return ''
    return side.caption if side.beat is not None else tr("nothing here; {0} has this").format(other_side_label)


def panel_states(detail: fr.DetailedReplay, step: int, side_by_side: bool, beat: int = None):
    """(the game's panel, the simulator's panel) for a step, at one of its beats (fight_replay.Beat), or with `beat`
    None the step as a whole. The simulator's is None when only the game is shown."""
    if beat is None:
        current = detail.steps[step]
        before = detail.steps[step - 1] if step else None
        for_now, captions = set(), ('', '')
    else:
        current = detail.beats(step)[beat]
        before = beat_before(detail, step, beat)
        for_now = detail.for_now(step, beat)
        captions = (caption(current.log, tr("the simulator")), caption(current.sim, tr("the game")))
    players = sorted(detail.players.values(), key=lambda p: p.label != fr.LABEL_OPPONENT)  # the opponent on top
    tips = step_tips(detail, step, beat)
    differences = current.differences if side_by_side else {}
    game = PanelState(tr("IN THE GAME"), players, current.log, before.log if before else None, differences, tips,
                      '' if current.log else tr("The game's log has no step {0}.").format(step),
                      captions[0], for_now)
    if not side_by_side:
        return game, None
    if detail.replay.status == 'skipped':
        message = tr("Not compared: {0}").format(detail.replay.reason)
    elif current.sim is None:
        message = tr("The simulator's fight ended before step {0}.").format(step)
    else:
        message = ''
    sim = PanelState(tr("SIMULATOR"), players, current.sim, before.sim if before else None, differences, tips, message,
                     captions[1], for_now)
    return game, sim


def step_tips(detail: fr.DetailedReplay, step: int, beat: int = None) -> dict:
    """The tooltip of each character at a step (or one of its beats): its name, its stats in the game and in the
    simulator, and the events there that mention it."""
    current = detail.steps[step] if beat is None else detail.beats(step)[beat]
    chars = {}
    for side in (current.log, current.sim):
        for board in (side.board.values() if side else ()):
            for char in board:
                chars.setdefault(char.key, {})[side is current.log] = char
    tips = {}
    for key, found in chars.items():
        name = fr.card_name(key[2])
        lines = [f"{name}  ({detail.label(key[0])}, {tr('slot')} {key[1]})"]
        for label, char in ((tr("In the game"), found.get(True)), (tr("Simulator"), found.get(False))):
            if char is not None:
                lines.append(f"{label}: {char.attack}/{char.health}" + ("" if char.alive else f" ({tr('dead')})"))
        mentioned = [fr.sentence(e) for e in (current.log.events if current.log else [])]
        mentioned = [s for s in mentioned if s and _plain(name) in _plain(s)][:4]
        lines += mentioned
        tips[key] = "\n".join(lines)
    return tips


_CARD_UID = re.compile(r'(\S+?)<([0-9a-fA-F]{8})>')
_CARD_SIDE = re.compile(r'(\S+?)<([0-9a-fA-F]{8})> (.{10})<[Ux?]>:')
MARK = chr(0)  # (put after a card's name in a log line to say whose it is, until the line is a sentence)


def uid_sides(fight: fr.LoggedFight) -> dict:
    """{card uid: 'm' (yours) or 'o' (the opponent's)} for the cards of the log up to the fight's end: the log's fight
    lines name cards by uid, which is the only thing that says whose a card is."""
    cached = fight.__dict__.get('_uid_sides')
    if cached is None:
        cached = {}
        for line in fight.lines[:fight.end_line]:
            for match in _CARD_SIDE.finditer(line):
                cached[match.group(2)] = 'm' if match.group(3) == fight.me else 'o'
        fight.__dict__['_uid_sides'] = cached
    return cached


def _game_sentences(fight, step) -> list:
    """The game's events at a step as sentences, each card's name followed by MARK and its side."""
    return [text for text, _ in _game_sentences_at(fight, step)]


def _game_sentences_at(fight, step) -> list:
    """[(sentence, log line number)] of _game_sentences."""
    sides = uid_sides(fight)
    labels = {p: p for p in fight.data}  # (the players' names are replaced below: Me and Opponent)
    out = []
    for number, line in fr.raw_log_lines(fight, step):
        line = _CARD_UID.sub(lambda m: m.group(1) + (MARK + sides[m.group(2)] if m.group(2) in sides else '')
                             + '<' + m.group(2) + '>', line)
        out.append((fr.sentence(fr.log_event_text(line, {p: (fr.LABEL_ME if p == fight.me else fr.LABEL_OPPONENT)
                                                         for p in labels})), number))
    return out


def line_beats(detail: fr.DetailedReplay, step: int) -> dict:
    """{log line number: which of the game's beats of the step it is in}."""
    if len(detail.beats(step)) == 1:  # (a step worked out before beats: one beat)
        return {}
    return {n: beat for beat, (first, end) in enumerate(fr.beat_line_ranges(detail.fight, step))
            for n in range(first, end)}


def happened(detail: fr.DetailedReplay, step: int) -> tuple:
    """([(sentence, differs)] of the game's events at a step, the same for the simulator's), worded alike so that lines
    that match read identically: card names, with (you) or (opponent) added only to a name both players have. A line
    differs if it is about a character that differs between the two."""
    log, sim = happened_beats(detail, step)
    return [row[:2] for row in log], [row[:2] for row in sim]


def happened_beats(detail: fr.DetailedReplay, step: int) -> tuple:
    """happened(), each row with the side's beat it belongs to: [(sentence, differs, beat)]."""
    current = detail.steps[step]
    differing = {_plain(fr.card_name(key[2])) for key in current.differences}
    on_board = {p: {c.name for c in view.start} | {c.name for side in (current.log, current.sim) if side
                                                   for c in side.board.get(p, [])}
                for p, view in detail.players.items()}
    both = set.intersection(*on_board.values()) if len(on_board) == 2 else set()
    names = sorted({c.name for s in detail.steps[:step + 1] for side in (s.log, s.sim) if side
                    for chars in side.board.values() for c in chars} | set().union(*on_board.values()),
                   key=len, reverse=True)

    def finish(line):
        for name in both:
            line = line.replace(f"{name}{MARK}m", f"{name} (you)").replace(f"{name}{MARK}o", f"{name} (opponent)")
        return re.sub(MARK + '[mo]', '', line)

    def sim_short(line):
        for name in names:
            line = re.sub(rf"\b(Me|Opponent) slot \d+ {re.escape(name)}",
                          lambda m: name + (f" ({'you' if m.group(1) == 'Me' else 'opponent'})" if name in both else ''),
                          line)
        return line

    def rows(lines):
        return [(line, any(n and n in _plain(line) for n in differing), beat) for line, beat in lines if line]
    beat_of = line_beats(detail, step)
    lines = [(finish(line), beat_of.get(number, 0)) for line, number in _game_sentences_at(detail.fight, step)] \
        if current.log else []
    if step == 0:  # (the boards being set up are the starting boards, not events)
        setup = {f"{_plain(c.name)} appears in slot {c.slot} ({c.attack}/{c.health})"
                 for view in detail.players.values() for c in view.start}
        squash = lambda t: re.sub(r'[^a-z0-9()/ ]', '', t.lower()).replace(' ', '')
        lines = [(line, beat) for line, beat in lines if squash(line) not in {squash(t) for t in setup}]
    sim_beats = [b.sim for b in detail.beats(step) if b.sim is not None and b.sim.beat is not None]
    if len(sim_beats) > 1:
        sim_lines = [(sim_short(_sim_sentence(e)), side.beat) for side in sim_beats for e in side.events]
    else:
        sim_lines = [(sim_short(_sim_sentence(e)), 0) for e in (current.sim.events if current.sim else [])]
    return rows(lines), rows(sim_lines)


_SIM_SENTENCES = ((re.compile(r'^Death: (.+)$'), r'\1 dies'), (re.compile(r'^Summon: (.+)$'), r'\1 appears'),
                  (re.compile(r'^Damage: (.+?) deals (\d+) to (.+)$'), r'\1 deals \2 damage to \3'),
                  (re.compile(r'^(?:Attack|Transform|Stats): '), ''))


def _sim_sentence(event: str) -> str:
    """The simulator's event lines (fight_replay.sim_event_text) in the same wording as the game's sentences."""
    for pattern, replacement in _SIM_SENTENCES:
        if pattern.match(event):
            return pattern.sub(replacement, event)
    return event


def result_text(fight: fr.LoggedFight) -> str:
    word = RESULT_WORDS.get(fight.result or '', '')
    return f"{word}, {fight.damage} damage" if fight.result in ('win', 'loss') else word


def queue_mode(queue) -> str:
    """A matchmaking queue name from the log (8P_RANKED_Atlantis) as a mode."""
    text = str(queue or '')
    return tr("Ranked") if 'RANKED' in text.upper() else tr("Practice") if 'BOT' in text.upper()         else tr("Group") if text else ''


def place_text(place) -> str:
    try:
        number = int(place)
    except (TypeError, ValueError):
        return ''
    return f"{number}{'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')}"


def game_header(fights: list, game: int) -> str:
    """One game of a log: its number, mode, your starting and ending hero, and your place (what the log knows)."""
    mine = [f for f in fights if f.game == game]
    if not mine:
        return ''

    def hero(fight):
        data = fight.data.get(fight.me) or {}
        return fr.card_name(fr.sim_card_id(data.get('hero') or '')) if data.get('hero') else ''
    start, end = hero(mine[0]), hero(mine[-1])
    parts = [f"{tr('Game')} {game + 1}", queue_mode(mine[0].game_info.get('queue')),
             f"{start} → {end}" if start or end else '', place_text(mine[0].game_info.get('place'))]
    return " · ".join(p for p in parts if p)


def game_title(row: dict) -> str:
    """The title bar's line for a game from a Match History row (mode, date, starting -> ending hero, place)."""
    parts = [row.get('mode') or '', row.get('when') or '', f"{row['start']} → {row['end']}"
             if row.get('start') or row.get('end') else '', row.get('place') or '']
    return " · ".join(str(p) for p in parts if p)




# --- small widgets ------------------------------------------------------------------------------------------------

class FightRow(QWidget):
    """A row of the fight list: the opponent's portrait, round and result, and the status mark on the right."""

    def __init__(self, fight: fr.LoggedFight):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        portrait = QLabel()
        pixmap = art(opponent_hero(fight))
        if pixmap is not None:
            portrait.setPixmap(pixmap.scaled(34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        portrait.setFixedSize(36, 36)
        text = QLabel(f"{fight.round}  {RESULT_WORDS.get(fight.result or '', '?')}")
        self.mark = QLabel()
        self.mark.setFixedWidth(20)
        self.mark.setAlignment(Qt.AlignCenter)
        layout.addWidget(portrait)
        layout.addWidget(text, 1)
        layout.addWidget(self.mark)
        self.set_status('pending', '')

    def set_status(self, status: str, tip: str):
        glyph, color = STATUS_MARKS[status]
        self.mark.setText(glyph)
        self.mark.setStyleSheet(f"color: {color}; font-size: 16px; background: transparent;")
        self.setToolTip(tip)


class EventRows(QStyledItemDelegate):
    """Draws a step's event rows, those of the other beats faded (the theme's stylesheet overrides item colours)."""

    def paint(self, painter, option, index):
        if not index.data(OTHER_BEAT):
            return super().paint(painter, option, index)
        painter.save()
        painter.setOpacity(0.4)
        super().paint(painter, option, index)
        painter.restore()


class ClickableFrame(QFrame):
    clicked = Signal()

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)


@dataclass
class Mark:
    """One place to stop on the timeline."""
    big: bool  # a step's start (an attack, or the fight's start) rather than an effect after it
    title: str  # for the tooltip
    for_now: bool = False  # (side by side, before the simulator parts ways) the two boards differ here for a moment, or
    #                        only one side has this beat: they do the step's effects in another order
    step: int = 0


class TimelineBar(QWidget):
    """The fight as a row of big dots, the fight's start and then each attack, to click or drag along. The selected
    step opens a column of small dots above it, one per effect after its attack (a Last Breath, a slay, a spell...),
    the first nearest; a closed step with effects has a short tick instead. Where the simulator parts ways is a red
    diamond (on its step, and in its column on the beat) and what follows is hollow; an amber dot is a beat where
    the two sides differ only for the moment (Mark.for_now). The last step is a square."""
    step_requested = Signal(int)  # the index of a mark

    MARGIN = 18
    ROW_H = 36  # (the row of big dots)
    PITCH = 15  # (between the dots of a column)
    MAX_ROWS = 6  # (a longer column packs its dots closer)
    OPEN_MS = 180

    def __init__(self):
        super().__init__()
        self.marks, self.current, self.divergence = [], 0, None
        self.steps = []  # [[mark index]] by step: its big mark, then its effects
        self.rows = 0
        self._open, self._open_step = 1.0, None
        self.opening = QVariantAnimation(self)
        self.opening.setDuration(self.OPEN_MS)
        self.opening.setEasingCurve(QEasingCurve.OutCubic)
        self.opening.valueChanged.connect(self._set_open)
        self.setFixedHeight(self.ROW_H)
        self.setMouseTracking(True)

    @property
    def count(self):
        return len(self.marks)

    def _set_open(self, value):
        self._open = float(value)
        self.update()

    def set_data(self, marks, current, divergence):
        self.marks, self.current, self.divergence = list(marks), current, divergence
        self.steps = []
        for i, mark in enumerate(self.marks):
            if mark.big or not self.steps:
                self.steps.append([])
            self.steps[-1].append(i)
        self.rows = min(self.MAX_ROWS, max((len(column) - 1 for column in self.steps), default=0))
        height = self.ROW_H + (self.rows * self.PITCH + 6 if self.rows else 0)
        if self.height() != height:
            self.setFixedHeight(height)  # (once per fight: the column's room is kept while stepping)
        step = self.step_of(current)
        if step != self._open_step:
            self._open_step = step
            self.opening.stop()
            if settings.get(settings.reduce_motion) or not self.isVisible():
                self._set_open(1.0)
            else:
                self.opening.setStartValue(0.0)
                self.opening.setEndValue(1.0)
                self.opening.start()
        self.update()

    def step_of(self, index):
        return next((n for n, column in enumerate(self.steps) if index in column), None)

    # --- where things are ---

    def base_y(self):
        return self.height() - self.ROW_H / 2

    def x_of_step(self, step):
        span = max(1, self.width() - 2 * self.MARGIN)
        return self.MARGIN + (span * step / (len(self.steps) - 1) if len(self.steps) > 1 else span / 2)

    def pitch(self, step):
        effects = len(self.steps[step]) - 1
        return min(self.PITCH, self.rows * self.PITCH / effects) if effects else self.PITCH

    def point_of(self, index):
        """Where a mark is drawn: its step's dot, or its place in the open column (None for a closed column's)."""
        step = self.step_of(index)
        if step is None:
            return None
        row = self.steps[step].index(index)
        if row and step != self._open_step:
            return None
        return QPointF(self.x_of_step(step), self.base_y() - row * self.pitch(step) * self._open)

    def x_of(self, index):
        step = self.step_of(index)
        return self.x_of_step(step) if step is not None else self.MARGIN

    def index_at(self, x, y=None):
        if not self.steps:
            return 0
        step = min(range(len(self.steps)), key=lambda n: abs(self.x_of_step(n) - x))
        column = self.steps[step]
        if y is not None and step == self._open_step and len(column) > 1 and abs(self.x_of_step(step) - x) < 16:
            row = round((self.base_y() - y) / self.pitch(step))
            return column[max(0, min(row, len(column) - 1))]
        return column[0]

    # --- drawing ---

    def paintEvent(self, event):
        if not self.count:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            y = self.base_y()
            grey, amber, line = QColor("#9e9e9e"), QColor("#ffb300"), QColor("#546e7a")
            painter.setPen(QPen(line, 2))
            painter.drawLine(QPointF(self.x_of_step(0), y), QPointF(self.x_of_step(len(self.steps) - 1), y))
            parted = self.step_of(self.divergence) if self.divergence is not None else None
            for step, column in enumerate(self.steps):
                x = self.x_of_step(step)
                big = self.marks[column[0]]
                effects = [self.marks[i] for i in column[1:]]
                after = parted is not None and step > parted
                if effects and step != self._open_step:  # (a closed column: a tick, as long as it has effects)
                    color = DIFFERENT if step == parted else amber if any(m.for_now for m in effects) and not after \
                        else grey
                    painter.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap))
                    painter.drawLine(QPointF(x, y - 8), QPointF(x, y - 9 - 3 * min(len(effects), 4)))
                if step == parted:
                    self._diamond(painter, x, y, 9)
                    continue
                color = amber if big.for_now and not after else grey
                painter.setPen(QPen(color, 2))
                painter.setBrush(Qt.NoBrush if after else color)
                rect = QRectF(x - 5, y - 5, 10, 10)
                if step == len(self.steps) - 1 and step > 0:
                    painter.drawRect(rect)
                else:
                    painter.drawEllipse(rect)
            if self._open_step is not None:
                self._draw_column(painter, self._open_step, parted)
            point = self.point_of(self.current)
            if point is not None:
                big = self.marks[self.current].big
                ring = 9 if big else 6
                painter.setPen(QPen(QColor(primary_color), 3 if big else 2.5))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QRectF(point.x() - ring, point.y() - ring, 2 * ring, 2 * ring))
        finally:
            painter.end()

    def _diamond(self, painter, x, y, d):
        painter.setPen(Qt.NoPen)
        painter.setBrush(DIFFERENT)
        painter.drawPolygon(QPolygonF([QPointF(x, y - d), QPointF(x + d, y), QPointF(x, y + d), QPointF(x - d, y)]))

    def _draw_column(self, painter, step, parted):
        column = self.steps[step]
        if len(column) < 2:
            return
        x, y = self.x_of_step(step), self.base_y()
        top = self.point_of(column[-1]).y()
        painter.setPen(QPen(QColor(84, 110, 122, int(255 * self._open)), 2))
        painter.drawLine(QPointF(x, y - 6), QPointF(x, top))
        grey, amber = QColor("#b0bec5"), QColor("#ffb300")
        for i in column[1:]:
            point, mark = self.point_of(i), self.marks[i]
            after = self.divergence is not None and i > self.divergence
            if i == self.divergence:
                self._diamond(painter, point.x(), point.y(), 6)
                continue
            color = QColor(amber if mark.for_now and not after else grey)
            color.setAlphaF(self._open)
            painter.setPen(QPen(color, 1.5))
            painter.setBrush(Qt.NoBrush if after else color)
            painter.drawEllipse(QRectF(point.x() - 3.5, point.y() - 3.5, 7, 7))
        if not self.marks[self.current].big and self.current in column and self._open > 0.6:
            point = self.point_of(self.current)
            text = self.marks[self.current].title.split(' · ', 1)[-1]
            font = QFont(self.font())
            font.setPixelSize(11)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(text) + 8
            left = point.x() + 12 if point.x() + 12 + width < self.width() else point.x() - 12 - width
            label = QRectF(left, point.y() - 9, width, 18)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(38, 50, 56, 220))
            painter.drawRoundedRect(label, 5, 5)
            painter.setPen(QColor("#eceff1"))
            painter.drawText(label, Qt.AlignCenter, text)

    def mousePressEvent(self, event):
        self.step_requested.emit(self.index_at(event.position().x(), event.position().y()))

    def mouseMoveEvent(self, event):
        index = self.index_at(event.position().x(), event.position().y())
        if event.buttons() & Qt.LeftButton:
            self.step_requested.emit(index)
        if 0 <= index < self.count:
            self.setToolTip(self.marks[index].title)


def timeline_marks(detail: fr.DetailedReplay, positions: list, side_by_side: bool) -> list:
    """A Mark for each of the model's positions ([(step, beat)])."""
    marks = []
    for step, beat in positions:
        current = detail.beats(step)[beat]
        own = [side for side in (current.log, current.sim) if side is not None]
        words = (current.log if current.log is not None and current.log.beat is not None else
                 current.sim if current.sim is not None and current.sim.beat is not None else None)
        text = words.caption if words is not None else fr.step_title(detail, step)
        title = f"{tr('Step')} {step}: {text}" if beat == 0 else f"{tr('Step')} {step} · {text}"
        one_sided = side_by_side and len(own) == 2 and any(side.beat is None for side in own)
        for_now = side_by_side and (bool(detail.for_now(step, beat)) or one_sided)
        if one_sided:
            title += "  (" + (tr("only in the game") if current.sim.beat is None else tr("only in the simulator")) + ")"
        marks.append(Mark(beat == 0, title, for_now, step))
    return marks


def opponent_hero(fight: fr.LoggedFight) -> str:
    """The opponent's hero id (the player that isn't you), for the fight list."""
    return next((fr.sim_card_id(p['hero'] or '') for pid, p in fight.data.items() if pid != fight.me), '')


class ReportDialog(QDialog):
    """Report a simulator problem: a note, the report text as it will be copied, and the buttons that send it on."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setWindowTitle(tr("Report a simulator problem"))
        self.resize(720, 640)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr("What looks wrong?")))
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText(tr("e.g. Statue should get +2, not +3"))
        self.note.setMaximumHeight(80)
        layout.addWidget(self.note)
        layout.addWidget(QLabel(tr("Preview: this is what will be copied. It holds no player names or account ids.")))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(QFont("Consolas", 10))
        layout.addWidget(self.preview, 1)
        buttons = QHBoxLayout()
        self.copy_button = QPushButton(tr("Copy"))
        self.save_button = QPushButton(tr("Save fight for a test"))
        close = QPushButton(tr("Close"))
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.save_button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.copy_button.clicked.connect(self.copy)
        self.save_button.clicked.connect(self.save_fight)
        close.clicked.connect(self.accept)
        self.note.textChanged.connect(self.update_preview)
        self.update_preview()

    def text(self) -> str:
        model = self.window_.model
        if model.detail is None:
            return ""
        return fight_share.report_text(model.detail, model.step, self.note.toPlainText())

    def update_preview(self):
        self.preview.setPlainText(self.text())

    def copy(self):
        QApplication.clipboard().setText(self.text())
        self.copy_button.setText(tr("Copied"))
        QTimer.singleShot(1500, lambda: self.copy_button.setText(tr("Copy")))

    def save_fight(self):
        fight = self.window_.model.fight
        if fight is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Save fight for a test"),
                                              str(Path(paths.start_folder("documents"), f"fight-round-{fight.round}.log.gz")),
                                              "Log (*.log.gz)")
        if not path:
            return
        try:
            fight_share.save_fight_log(fight, path)
        except Exception as e:
            QMessageBox.warning(self, tr("Save fight for a test"), str(e))
            return
        QMessageBox.information(self, tr("Save fight for a test"),
                                tr("Saved. Names, account ids and the server address are removed. Attach the file "
                                   "to a GitHub issue, or add it to tests/fixtures/logs."))


class ShareDialog(QDialog):
    """Share a fight: a title, a note, whether to show your name, and what exactly is shared. Phase 1 saves a file."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        model = window.model
        self.setWindowTitle(tr("Share this fight"))
        self.resize(520, 520)
        layout = QVBoxLayout(self)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        board = ReplayBoard()
        board.resize(420, 300)
        game, _ = panel_states(model.detail, 0, False)
        board.set_state(game)
        self.preview.setPixmap(board.grab())
        layout.addWidget(self.preview)
        names = [p.hero_name for p in sorted(model.detail.players.values(), key=lambda p: p.label != fr.LABEL_ME)]
        layout.addWidget(QLabel(tr("Title")))
        self.title = QPlainTextEdit(f"{tr('Round')} {model.fight.round}: {' vs '.join(names)}")
        self.title.setMaximumHeight(40)
        layout.addWidget(self.title)
        layout.addWidget(QLabel(tr("Note (optional)")))
        self.note = QPlainTextEdit()
        self.note.setMaximumHeight(70)
        layout.addWidget(self.note)
        self.show_name = QCheckBox(tr("Show my name"))
        self.show_name.setEnabled(bool(model.game.get('display_name')))
        layout.addWidget(self.show_name)
        from sbbtracker import log_sharing
        what = QLabel(tr("Shared: this fight's boards and events, with players called Me and Opponent. Never shared: "
                         "names (unless you tick the box), account ids, the server address, your session ticket.")
                      + f' <a href="{log_sharing.PRIVACY_URL}">' + tr("Privacy") + "</a>")
        what.setWordWrap(True)
        what.setOpenExternalLinks(True)
        layout.addWidget(what)
        buttons = QHBoxLayout()
        save = QPushButton(tr("Save as file…"))
        cancel = QPushButton(tr("Cancel"))
        buttons.addStretch()
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        save.clicked.connect(self.save)
        cancel.clicked.connect(self.reject)

    def save(self):
        model = self.window_.model
        title = self.title.toPlainText().strip()
        safe = re.sub(r'[^\w\- ]+', '', title).strip().replace(' ', '-') or 'fight'
        path, _ = QFileDialog.getSaveFileName(self, tr("Save as file…"),
                                              str(Path(paths.start_folder("documents"), f"{safe}{fight_file.SUFFIX}")),
                                              "Shared fight (*.sbbfight)")
        if not path:
            return
        try:
            fight_file.write(model.fight, path, title=title, note=self.note.toPlainText(),
                             name=model.game.get('display_name', '') if self.show_name.isChecked() else '',
                             mode=model.game.get('mode', ''))
        except Exception as e:
            logging.exception("Couldn't save the shared fight")
            QMessageBox.warning(self, tr("Share this fight"), str(e))
            return
        self.accept()


class FightReplayWindow(QMainWindow):
    def __init__(self, parent=None, background=True):
        super().__init__(parent)
        self.setWindowTitle(f"{tr('Fight Replay')} - {APP_TITLE}")
        self.setAcceptDrops(True)
        self.model = FightReplayModel(background=background, parent=self)
        self.rows = {}  # fight index -> FightRow
        self.row_of = {}  # fight index -> its row in the list (which has header rows too)
        self.playing = False
        self._animate_next = False
        self.empty_message = tr("Open a log file or a shared fight to watch it here.")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.resize(1280, 860)
        self.setMinimumSize(900, 600)
        self.build()
        self.connect_model()
        self.add_shortcuts()
        geometry = settings.get(settings.fight_replay_geometry)
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            keep_on_screen(self)
        self.update_page()

    # --- building ---

    def build(self):
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 6, 8, 6)
        title_bar = QHBoxLayout()
        self.list_toggle = QToolButton()
        self.list_toggle.setText("☰")
        self.list_toggle.setToolTip(tr("Show or hide the list of fights"))
        self.list_toggle.setCheckable(True)
        self.list_toggle.setChecked(not settings.get(settings.fight_replay_list_hidden))
        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        title_font = QFont("Roboto")
        title_font.setPixelSize(16)
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        self.open_button = QPushButton(tr("Open…"))
        self.report_button = QPushButton(tr("Report"))
        self.share_button = QPushButton(tr("Share ▾"))
        share_menu = QMenu(self.share_button)
        self.save_file_action = share_menu.addAction(tr("Save as file…"))
        self.share_button.setMenu(share_menu)
        title_bar.addWidget(self.list_toggle)
        title_bar.addWidget(self.title_label, 1)
        for button in (self.open_button, self.report_button, self.share_button):
            title_bar.addWidget(button)
        outer.addLayout(title_bar)

        self.pages = QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self.pages.addWidget(self.build_content())

        message_page = QWidget()
        message_layout = QVBoxLayout(message_page)
        message_layout.addStretch()
        self.message_label = QLabel()
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setWordWrap(True)
        message_font = QFont("Roboto")
        message_font.setPixelSize(18)
        self.message_label.setFont(message_font)
        self.message_open = QPushButton(tr("Open a log file…"))
        self.message_open.setFixedWidth(220)
        message_layout.addWidget(self.message_label)
        message_layout.addWidget(self.message_open, alignment=Qt.AlignCenter)
        message_layout.addStretch()
        self.pages.addWidget(message_page)

        loading_page = QWidget()
        loading_layout = QVBoxLayout(loading_page)
        loading_layout.addStretch()
        self.loading_label = QLabel(tr("Replaying the fights…"))
        self.loading_label.setAlignment(Qt.AlignCenter)
        from PySide6.QtWidgets import QProgressBar
        spinner = QProgressBar()
        spinner.setRange(0, 0)  # (busy)
        spinner.setFixedWidth(260)
        spinner.setTextVisible(False)
        loading_layout.addWidget(self.loading_label)
        loading_layout.addWidget(spinner, alignment=Qt.AlignCenter)
        loading_layout.addStretch()
        self.pages.addWidget(loading_page)

        self.open_button.clicked.connect(self.open_dialog)
        self.message_open.clicked.connect(self.open_dialog)
        self.report_button.clicked.connect(self.show_report)
        self.save_file_action.triggered.connect(self.show_share)
        self.list_toggle.toggled.connect(self.toggle_list)

    def build_content(self):
        content = QWidget()
        row = QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        # the list of fights
        self.list_panel = QWidget()
        list_layout = QVBoxLayout(self.list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(tr("FIGHTS"))
        heading.setStyleSheet(f"color: {MUTED}; font-weight: bold;")
        self.fight_list = QListWidget()
        self.fight_list.setFixedWidth(190)
        self.fight_list.setFocusPolicy(Qt.NoFocus)
        list_layout.addWidget(heading)
        list_layout.addWidget(self.fight_list, 1)
        row.addWidget(self.list_panel)
        self.list_panel.setVisible(self.list_toggle.isChecked())

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.fight_label = QLabel()
        label_font = QFont("Roboto")
        label_font.setPixelSize(15)
        self.fight_label.setFont(label_font)
        self.rerun_button = QPushButton(tr("Re-run with my simulator"))
        self.real_button = QPushButton(tr("Real"))
        self.side_button = QPushButton(tr("Side by side"))
        for button in (self.real_button, self.side_button):
            button.setCheckable(True)
            button.setAutoExclusive(True)
        header.addWidget(self.fight_label, 1)
        header.addWidget(self.rerun_button)
        header.addWidget(QLabel(tr("View:")))
        header.addWidget(self.real_button)
        header.addWidget(self.side_button)
        right_layout.addLayout(header)

        splitter = QSplitter(Qt.Vertical)
        self.splitter = splitter
        upper = QWidget()
        upper_layout = QVBoxLayout(upper)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        panels = QHBoxLayout()
        self.board_game = ReplayBoard()
        self.board_sim = ReplayBoard()
        panels.addWidget(self.board_game, 1)
        panels.addWidget(self.board_sim, 1)
        upper_layout.addLayout(panels, 1)

        self.banner = ClickableFrame()
        self.banner.setStyleSheet("ClickableFrame { background: #3b2326; border-left: 5px solid #ff5252; "
                                  "border-radius: 4px; }")
        banner_layout = QVBoxLayout(self.banner)
        banner_top = QHBoxLayout()
        self.banner_label = QLabel()
        self.banner_label.setWordWrap(True)
        self.why_button = QPushButton(tr("Why? ▾"))
        self.why_button.setCheckable(True)
        self.why_button.setFlat(True)
        banner_top.addWidget(self.banner_label, 1)
        banner_top.addWidget(self.why_button)
        self.why_label = QLabel()
        self.why_label.setWordWrap(True)
        self.why_label.setVisible(False)
        banner_layout.addLayout(banner_top)
        banner_layout.addWidget(self.why_label)
        upper_layout.addWidget(self.banner)
        self.note_label = QLabel()
        self.note_label.setStyleSheet(f"color: {MUTED};")
        self.note_label.setWordWrap(True)
        upper_layout.addWidget(self.note_label)

        self.timeline = TimelineBar()
        upper_layout.addWidget(self.timeline)
        controls = QHBoxLayout()
        self.first_button = QPushButton("⏮")
        self.previous_attack_button = QPushButton("⏪")
        self.previous_button = QPushButton("◀")
        self.play_button = QPushButton(tr("▶ Play"))
        self.next_button = QPushButton("▶")
        self.next_attack_button = QPushButton("⏩")
        self.last_button = QPushButton("⏭")
        tips = {self.first_button: tr("The fight's start (Home)"),
                self.previous_attack_button: tr("The attack before (Ctrl+Left)"),
                self.previous_button: tr("One beat back (Left)"), self.play_button: tr("Play or pause (Space)"),
                self.next_button: tr("One beat on (Right)"),
                self.next_attack_button: tr("The next attack (Ctrl+Right)"),
                self.last_button: tr("The fight's end (End)")}
        for button in (self.first_button, self.previous_attack_button, self.previous_button, self.play_button,
                       self.next_button, self.next_attack_button, self.last_button):
            button.setFocusPolicy(Qt.NoFocus)
            button.setToolTip(tips[button])
            controls.addWidget(button)
        self.step_label = QLabel()
        self.speed = FitComboBox()
        for value, text in SPEEDS:
            self.speed.addItem(text, value)
        self.speed.setCurrentIndex(1)
        self.speed.setFocusPolicy(Qt.NoFocus)
        controls.addWidget(self.step_label, 1)
        controls.addWidget(self.speed)
        upper_layout.addLayout(controls)
        splitter.addWidget(upper)

        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_head = QHBoxLayout()
        what = QLabel(tr("WHAT HAPPENED"))
        what.setStyleSheet(f"color: {MUTED}; font-weight: bold;")
        self.raw_box = QCheckBox(tr("Show raw log lines"))
        lower_head.addWidget(what)
        lower_head.addStretch()
        lower_head.addWidget(self.raw_box)
        lower_layout.addLayout(lower_head)
        columns = QHBoxLayout()
        self.game_events = QListWidget()
        self.sim_events = QListWidget()
        self.sim_column_widgets = []
        for title, widget in ((tr("In the game"), self.game_events), (tr("Simulator"), self.sim_events)):
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 0)
            heading = QLabel(title)
            heading.setStyleSheet("font-weight: bold;")
            column.addWidget(heading)
            column.addWidget(widget, 1)
            columns.addWidget(holder, 1)
            widget.setFocusPolicy(Qt.NoFocus)
            widget.setItemDelegate(EventRows(widget))
            if widget is self.sim_events:
                self.sim_column_widgets.append(holder)
        lower_layout.addLayout(columns, 1)
        splitter.addWidget(lower)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, True)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        sizes = settings.get(settings.fight_replay_sizes)
        splitter.setSizes(sizes if isinstance(sizes, list) and len(sizes) == 2 and all(isinstance(s, int) for s in sizes)
                          else [620, 200])
        right_layout.addWidget(splitter, 1)
        row.addWidget(right, 1)

        self.fight_list.currentRowChanged.connect(self.model_select)
        self.real_button.clicked.connect(lambda: self.model.set_view(VIEW_REAL))
        self.side_button.clicked.connect(lambda: self.model.set_view(VIEW_SIDE))
        self.rerun_button.clicked.connect(self.model.rerun)
        self.banner.clicked.connect(self.model.jump_to_divergence)
        self.why_button.toggled.connect(self.why_label.setVisible)
        self.timeline.step_requested.connect(self.model.set_position)
        self.first_button.clicked.connect(self.model.first_step)
        self.previous_attack_button.clicked.connect(self.model.previous_step)
        self.previous_button.clicked.connect(self.model.previous_beat)
        self.next_button.clicked.connect(self.model.next_beat)
        self.next_attack_button.clicked.connect(self.model.next_step)
        self.last_button.clicked.connect(self.model.last_step)
        self.play_button.clicked.connect(self.toggle_play)
        self.speed.currentIndexChanged.connect(self.speed_changed)
        self.raw_box.toggled.connect(lambda _: self.refresh_events())
        return content

    def connect_model(self):
        m = self.model
        m.state_changed.connect(self.update_page)
        m.loaded.connect(self.fill_list)
        m.fight_ready.connect(self.fight_ready)
        m.fight_changed.connect(self.fight_changed)
        m.step_changed.connect(self.refresh_step)
        m.view_changed.connect(self.refresh_step)

    def add_shortcuts(self):
        def add(keys, slot):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WindowShortcut)
            shortcut.activated.connect(slot)
        add("Left", self.model.previous_beat)
        add("Right", self.model.next_beat)
        add("Ctrl+Left", self.model.previous_step)
        add("Ctrl+Right", self.model.next_step)
        add("Home", self.model.first_step)
        add("End", self.model.last_step)
        add("Space", self.toggle_play)
        add("D", self.model.jump_to_divergence)
        add("Up", self.model.previous_fight)
        add("Down", self.model.next_fight)
        add("Ctrl+C", self.copy_report)

    # --- opening things ---

    def open_text(self, text: str, info=None, first=None):
        self.stop_play()
        self.model.load_text(text, game=info, first=first)

    def open_game(self, game_id: str, info=None, first=None):
        """The fights of a game from Match History: its saved log, else Player.log or Player-prev.log."""
        text = game_logs.find_game_log(game_id)
        if text is None:
            self.show_message(tr(NO_LOG_TEXT))
            return
        self.open_text(text, info, first=first)

    def open_current_game(self):
        """The game in progress (or the last one), cut from Player.log, at its latest fight."""
        text = game_logs.latest_game_text()
        if text is None:
            self.show_message(tr("There is no game in Player.log to replay yet."))
            return
        self.open_text(text, {'title': tr("The game in progress")}, first=-1)

    def open_log_file(self, path):
        self.stop_play()
        self.model.load_file(Path(path), game={'title': Path(path).name})

    def open_shared_file(self, path):
        try:
            shared = fight_file.read(path)
        except fight_file.FightFileError as e:
            self.show_message(str(e))
            return
        self.stop_play()
        self.model.load_shared(shared)

    def open_path(self, path):
        path = Path(path)
        if path.suffix.lower() == fight_file.SUFFIX:
            self.open_shared_file(path)
        else:
            self.open_log_file(path)

    def open_dialog(self):
        # (the game's log folder: Player.log and Player-prev.log are what this is mostly opened for)
        path, _ = QFileDialog.getOpenFileName(self, tr("Open…"), paths.start_folder("logs"),
                                              "Fights and logs (*.sbbfight *.log *.gz);;All files (*)")
        if path:
            self.open_path(path)

    def show_message(self, message: str):
        """An empty or error state with an Open button, instead of the fights."""
        self.empty_message = message
        self.model.fights, self.model.details = [], {}
        self.model.game, self.model.shared = {}, None
        self.model.set_state(EMPTY, message)
        self.update_page()
        self.show()
        self.raise_()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.open_path(url.toLocalFile())
                break

    # --- showing the model ---

    def update_page(self):
        m = self.model
        if m.state == LOADING and not m.fights:
            self.pages.setCurrentIndex(2)
        elif m.state in (EMPTY, FAILED):
            self.message_label.setText(m.message or self.empty_message)
            self.pages.setCurrentIndex(1)
        elif m.detail is None:
            self.pages.setCurrentIndex(2)
        else:
            self.pages.setCurrentIndex(0)
        ready = m.state == READY and m.detail is not None
        for button in (self.report_button, self.share_button):
            button.setEnabled(ready)
        self.title_label.setText(self.title_text())

    def title_text(self) -> str:
        m = self.model
        if m.shared is not None:
            parts = [m.shared.title or tr("Shared fight")]
            if m.shared.note:
                parts.append(m.shared.note)
            if m.shared.name:
                parts.append(tr("shared by") + f" {m.shared.name}")
            return " · ".join(parts)
        if m.fight is not None and len({f.game for f in m.fights}) > 1:
            return game_header(m.fights, m.fight.game)  # (a log of several games: the selected fight's)
        return m.game.get('title', '') or tr("Fight Replay")

    def fill_list(self):
        """The fights, under a header row for each game when the log holds more than one."""
        self.fight_list.blockSignals(True)
        self.fight_list.clear()
        self.rows, self.row_of = {}, {}
        several = len({f.game for f in self.model.fights}) > 1
        shown_game = None
        for index, fight in enumerate(self.model.fights):
            if several and fight.game != shown_game:
                shown_game = fight.game
                header = QListWidgetItem()
                header.setFlags(Qt.NoItemFlags)  # (not selectable)
                header.setData(Qt.UserRole, None)
                label = QLabel(game_header(self.model.fights, fight.game))
                label.setWordWrap(True)
                label.setStyleSheet(f"color: {MUTED}; font-weight: bold; font-size: 11px; padding: 4px 6px; background: transparent;")
                header.setSizeHint(QSize(170, 68))
                self.fight_list.addItem(header)
                self.fight_list.setItemWidget(header, label)
            item = QListWidgetItem()
            item.setSizeHint(QSize(170, 44))
            item.setData(Qt.UserRole, index)
            row = FightRow(fight)
            self.fight_list.addItem(item)
            self.fight_list.setItemWidget(item, row)
            self.rows[index] = row
            self.row_of[index] = self.fight_list.count() - 1
        self.fight_list.setCurrentRow(self.row_of.get(self.model.fight_index, -1))
        self.fight_list.blockSignals(False)
        self.update_page()

    def model_select(self, row):
        item = self.fight_list.item(row) if row >= 0 else None
        index = item.data(Qt.UserRole) if item is not None else None
        if index is not None:
            self.stop_play()
            self.model.select_fight(index)

    def fight_ready(self, index):
        row = self.rows.get(index)
        detail = self.model.details.get(index)
        if row is not None and detail is not None:
            replay = detail.replay
            tip = {'clean': tr("The simulator matched the game."), 'skipped': tr("Not compared: {0}").format(replay.reason),
                   'diverged': (tr("The simulator parted ways at step {0}: {1}").format(
                       replay.divergence.step, fr.divergence_parts(detail)['words']) if replay.divergence else '')}[replay.status]
            if replay.old_rules:
                tip = old_rules_note(replay.old_rules)
            row.set_status(replay.status, tip)
        if index == self.model.fight_index:
            self.update_page()
            self.refresh_step()

    def fight_changed(self):
        row = self.row_of.get(self.model.fight_index, -1)
        if self.fight_list.currentRow() != row:
            self.fight_list.blockSignals(True)
            self.fight_list.setCurrentRow(row)
            self.fight_list.blockSignals(False)
        self.update_page()
        self.refresh_step()

    def refresh_step(self):
        m = self.model
        detail = m.detail
        self.update_page()
        if detail is None or m.fight is None:
            return
        step, beat, side_by_side = m.step, m.beat, m.view_mode == VIEW_SIDE
        animate, self._animate_next = self._animate_next and not settings.get(settings.reduce_motion), False
        game, sim = panel_states(detail, step, side_by_side, beat)
        duration = self.animation_time(attack=beat == 0 and step > 0)
        self.board_game.set_state(game)
        self.board_game.play_in(animate, duration)
        self.board_sim.setVisible(side_by_side)
        if sim is not None:
            self.board_sim.set_state(sim)
            self.board_sim.play_in(animate, duration)
        self.real_button.setChecked(not side_by_side)
        self.side_button.setChecked(side_by_side)
        self.rerun_button.setVisible(m.shared is not None)
        fight = m.fight
        opponent = next((v.hero_name for v in detail.players.values() if v.label == fr.LABEL_OPPONENT), '')
        self.fight_label.setText(f"{tr('Round')} {fight.round} {tr('vs')} {opponent} · {result_text(fight)}")
        self.refresh_banner(detail, step, side_by_side)
        positions = m.positions()
        where = detail.divergence_beat()
        divergence = next((i for i, p in enumerate(positions) if where is not None and p >= where), None)
        self.timeline.set_data(timeline_marks(detail, positions, side_by_side), m.position, divergence)
        text = f"{tr('Step')} {step} {tr('of')} {m.n_steps - 1} · {fr.step_title(detail, step)}"
        if beat:
            effects = sum(1 for s, b in positions if s == step and b)
            current = detail.beats(step)[beat]
            shown = current.log if current.log is not None and current.log.beat is not None else current.sim
            text += f" · {tr('effect')} {sum(1 for s, b in positions if s == step and 0 < b <= beat)}/{effects}" \
                    + (f": {shown.caption}" if shown is not None and shown.caption else "")
        self.step_label.setText(text)
        at_start, at_end = m.position == 0, m.position >= len(positions) - 1
        self.first_button.setEnabled(not at_start)
        self.previous_button.setEnabled(not at_start)
        self.previous_attack_button.setEnabled(not at_start)
        self.next_button.setEnabled(not at_end)
        self.last_button.setEnabled(not at_end)
        self.next_attack_button.setEnabled(step < m.n_steps - 1)
        self.refresh_events()

    def refresh_banner(self, detail, step, side_by_side):
        m = self.model
        parts = fr.divergence_parts(detail)
        divergence = m.divergence_step
        show = parts is not None and side_by_side and divergence is not None and step >= divergence
        self.banner.setVisible(show)
        self.note_label.setVisible(False)
        if detail.replay.old_rules:
            self.note_label.setText(old_rules_note(detail.replay.old_rules))
            self.note_label.setVisible(True)
        if parts is None or not side_by_side:
            return
        if show:
            d = detail.replay.divergence
            where = f"{tr('Step')} {d.step}" if d.aspect != 'result' else tr("At the end")
            self.banner_label.setText(f"⚠ {where}: {tr('the simulator differs from the game on')} {parts['words']}. "
                                      f"{tr('In the game')}: {parts['logged']}. {tr('Simulator')}: {parts['simulated']}.")
            why = [f"{tr('Cards involved')}: {parts['cards']}."] if parts['cards'] else []
            why.append(f"{tr('Possible culprits (cards the log shows acting on them this step)')}: {parts['culprits']}."
                       if parts['culprits'] else tr("The log shows no card acting on them in this step."))
            if parts['also']:
                why.append(f"{tr('Also different in this step')}: {parts['also']}.")
            self.why_label.setText("\n".join(why))
            if step > divergence:
                self.note_label.setText(tr("From here the simulator plays its own fight, so its panel keeps drifting. "
                                           "Later differences aren't new findings."))
                self.note_label.setVisible(True)
        else:
            self.note_label.setText(tr("The simulator parts ways with the game at step {0}. Press D to jump there.")
                                    .format(divergence))
            self.note_label.setVisible(True)

    def refresh_events(self):
        m = self.model
        detail = m.detail
        self.game_events.clear()
        self.sim_events.clear()
        if detail is None or m.fight is None:
            return
        side_by_side = m.view_mode == VIEW_SIDE
        for widget in self.sim_column_widgets:
            widget.setVisible(side_by_side)
        log_rows, sim_rows = happened_beats(detail, m.step)
        current = detail.beats(m.step)[m.beat]
        log_beat = current.log.beat if current.log is not None else None
        sim_beat = current.sim.beat if current.sim is not None else None
        if self.raw_box.isChecked():
            beat_of = line_beats(detail, m.step)
            rows = [(f"{number}: {re.sub(r'^.RECV. @\d+ ', '', line)}", False, beat_of.get(number, 0))
                    for number, line in fr.raw_log_lines(m.fight, m.step)]
            self.fill_events(self.game_events, rows, log_beat, QFont("Consolas", 9))
        else:
            self.fill_events(self.game_events, log_rows, log_beat)
        self.fill_events(self.sim_events, sim_rows if side_by_side else [], sim_beat)

    def fill_events(self, widget, rows, beat=None, font=None):
        """The step's events; those of the beat shown stand out, the rest of the step is muted."""
        first = None
        for text, differs, row_beat in rows or [("—", False, beat)]:
            item = QListWidgetItem(text)
            if font is not None:
                item.setFont(font)
            if differs:
                item.setBackground(QColor(255, 82, 82, 60))
            if row_beat != beat:
                item.setData(OTHER_BEAT, True)
            elif first is None:
                first = item
            widget.addItem(item)
        if first is not None:
            widget.scrollToItem(first, QListWidget.PositionAtTop)

    # --- playing ---

    def speed_changed(self):
        if self.playing:
            self.timer.start(self.interval())

    EFFECT_TIME = 0.5  # (an effect's beat plays in half the time of an attack's)

    def animation_time(self, attack: bool) -> int:
        """How long a beat's animation runs: an attack's lunge and impact take longer than an effect, and both fit in
        the time the speed leaves before the next beat."""
        beat_time = 1000 / self.speed.currentData() * (1 if attack else self.EFFECT_TIME)
        return int(min(650 if attack else 320, 0.8 * beat_time))

    def interval(self) -> int:
        """How long until the next beat: an attack's is the speed's whole second, an effect's half of it."""
        positions = self.model.positions()
        index = self.model.position + 1
        small = index < len(positions) and positions[index][1] > 0
        return int(1000 / self.speed.currentData() * (self.EFFECT_TIME if small else 1))

    def toggle_play(self):
        if self.model.detail is None:
            return
        if self.playing:
            self.stop_play()
            return
        if self.model.position >= len(self.model.positions()) - 1:
            self.model.first_step()  # (play again from the start)
        self.playing = True
        self.play_button.setText(tr("⏸ Pause"))
        self.timer.start(self.interval())

    def stop_play(self):
        self.playing = False
        self.timer.stop()
        self.play_button.setText(tr("▶ Play"))

    def tick(self):
        self._animate_next = True
        if not self.model.next_beat():
            self.stop_play()
        elif self.playing:
            self.timer.start(self.interval())

    # --- the buttons ---

    def toggle_list(self, shown: bool):
        self.list_panel.setVisible(shown)
        settings.set_(settings.fight_replay_list_hidden, not shown)

    def copy_report(self):
        focused = QApplication.focusWidget()
        if hasattr(focused, 'textCursor') and focused.textCursor().hasSelection():
            focused.copy()  # (a selection in the preview is copied as it is)
            return
        if self.model.detail is not None:
            QApplication.clipboard().setText(fight_share.report_text(self.model.detail, self.model.step))

    def show_report(self):
        if self.model.detail is not None:
            ReportDialog(self).exec()

    def show_share(self):
        if self.model.detail is not None:
            ShareDialog(self).exec()

    def closeEvent(self, event):
        self.stop_play()
        self.model.cancel()
        settings.set_(settings.fight_replay_geometry, bytes(self.saveGeometry().toBase64()).decode("ascii"))
        settings.set_(settings.fight_replay_sizes, list(self.splitter.sizes()))
        super().closeEvent(event)
