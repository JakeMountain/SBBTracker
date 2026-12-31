"""
The Luck tab (docs/specs/luck.md): how lucky your fights were against the simulator's odds, for this game, this session
and your whole history, with a graph over time, your luckiest and unluckiest fights, and a check that the simulator is
fair to you.

The numbers are read from the history index on a worker thread (like the Units tab), and the date and mode filters are
the Match History's. The live game (not in the history yet) is passed in by the main window.
"""
import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QThread, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPolygon
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from sbbtracker import game_logs, history_index, luck, plotting, settings, stats
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox
from sbbtracker.windows.unit_stats_tab import StatsFilters

LOAD_WAIT_SECONDS = 120  # for the start-up index build, on a very large history
ROLLING_GAMES = 20
EXTREME_FIGHTS = 5
HISTOGRAM_BINS = 10


@dataclass
class Request:
    mode: Optional[str]
    start: str
    end: str
    session_ids: list  # the games of "this session"
    last_game: Optional[str] = None  # the newest game in the history: "this game" when none is being played
    only_session: bool = False  # the date filter is "This session": the lifetime card is those games
    games: Optional[list] = None  # the games of the chosen account; None for every account


@dataclass
class Loaded:
    request: Request
    game: list = field(default_factory=list)  # the fights (index rows) of the last game
    session: list = field(default_factory=list)
    lifetime: list = field(default_factory=list)
    error: Optional[str] = None


def load(index, request: Request) -> Loaded:
    """The fights each card is made of (no Qt: tests call it directly). "This game" ignores the filters and "this
    session" the date; the rest follow both."""
    loaded = Loaded(request)
    loaded.lifetime = index.luck_fights(mode=request.mode, start=request.start, end=request.end,
                                        session_ids=request.session_ids if request.only_session else request.games)
    loaded.session = (loaded.lifetime if request.only_session else
                      index.luck_fights(mode=request.mode, session_ids=request.session_ids)
                      if request.session_ids else [])
    if request.last_game:
        loaded.game = [fight for fight in index.luck_fights(session_ids=[request.last_game], any_mode=True)]
    return loaded


def fight_of(row: dict) -> luck.FightLuck:
    """An index row as `luck.aggregate` reads it."""
    return luck.FightLuck(row["luck"], row["luck_basis"], row["health_luck"], row["hp_luck"], row["expected_taken"],
                          row["hp_var"] or 0.0, row["result"], (row["win_pct"] or 0) / 100, (row["loss_pct"] or 0) / 100)


def aggregate_rows(rows: list) -> luck.Aggregate:
    return luck.aggregate(fight_of(row) for row in rows)


def games_series(rows: list) -> list:
    """(session id, date, HP luck, fights) of each game, oldest first."""
    games = {}
    for row in rows:
        game = games.setdefault(row["session_id"], [row["timestamp"], 0.0, 0])
        game[1] += row["hp_luck"] or 0.0
        game[2] += 1
    return [(session, date, total, count) for session, (date, total, count) in games.items()]


def rolling(values: list, window: int = ROLLING_GAMES) -> list:
    """The average of each value and the `window - 1` before it."""
    out = []
    for number in range(len(values)):
        part = values[max(0, number - window + 1):number + 1]
        out.append(sum(part) / len(part))
    return out


def extremes(rows: list, count: int = EXTREME_FIGHTS) -> tuple:
    """(your `count` unlikeliest wins, your unlikeliest losses), by the simulator's chance of that result. Not by HP luck:
    the damage at stake grows with the rounds, so that would list late fights. Only results with a chance below 50%;
    equal chances go by the HP at stake."""
    def unlikeliest(result, chance):
        upsets = [row for row in rows if row["result"] == result and row[chance] is not None and row[chance] < 50]
        return sorted(upsets, key=lambda row: (row[chance], -abs(row["hp_luck"] or 0)))[:count]
    return unlikeliest("win", "win_pct"), unlikeliest("loss", "loss_pct")


def odds_text(percent: Optional[float]) -> str:
    """A chance for the tables: whole percents, "<1" for a small one that would read 0, ">99" for one that would read
    100."""
    if percent is None:
        return "-"
    return "<1" if 0 < percent < 1 else ">99" if 99 < percent < 100 else f"{percent:.0f}"


class LuckThread(QThread):
    loaded = Signal(int, object)  # the token of the request, a Loaded

    def __init__(self, token: int, request: Request, index_factory, parent=None):
        super().__init__(parent)
        self.token = token
        self.request = request
        self.index_factory = index_factory

    def run(self):
        try:
            index = self.index_factory()
            index.wait_until_current(LOAD_WAIT_SECONDS)  # (it is being built at start-up: don't show half of it)
            result = load(index, self.request)
        except Exception as error:
            logging.exception("Couldn't load the luck")
            result = Loaded(self.request, error=str(error) or type(error).__name__)
        self.loaded.emit(self.token, result)


class Gauge(QWidget):
    """A -1...+1 bar, red on the left through grey to green on the right, with a marker at `value`."""
    def __init__(self):
        super().__init__()
        self.value = None
        self.setFixedHeight(22)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value):
        self.value = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, top, bar = self.width(), 8, 8
        gradient = QLinearGradient(0, 0, width, 0)
        for stop, value in ((0, -1), (0.5, 0), (1, 1)):
            gradient.setColorAt(stop, QColor(luck.color_for(value)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(0, top, width, bar, 4, 4)
        if self.value is not None:
            x = round((max(-1, min(1, self.value)) + 1) / 2 * (width - 1))
            painter.setBrush(QColor("white"))
            painter.setPen(QPen(QColor("#202428"), 1))
            painter.drawPolygon(QPolygon([QPoint(x - 5, 0), QPoint(x + 5, 0), QPoint(x, 8)]))
            painter.drawRect(x - 1, top - 1, 3, bar + 2)


class Card(QFrame):
    """One of the three cards: the HP luck, a gauge of how unusual it is, the verdict, the damage taken and fights won
    against what the odds expected, raw luck and the fight count."""
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("luck-card")
        self.setStyleSheet("QFrame#luck-card { border: 1px solid #4a525a; border-radius: 6px; }")
        self.title = QLabel(title)
        self.title.setStyleSheet("color: #aab2ba;")
        self.number = QLabel("-")
        self.number.setObjectName("luck-number")
        self._number_style("")
        self.gauge = Gauge()
        self.verdict = QLabel()
        self.verdict.setFont(QFont("Roboto", 13))
        self.percentile = QLabel()
        self.percentile.setWordWrap(True)
        self.taken = QLabel()
        self.wins = QLabel()
        self.upsets = QLabel()
        self.raw = QLabel()
        self.raw.setToolTip(tr("Where each fight's result ranked among the simulator's, on average, from -1 (the worst) to "
                               "+1 (the best). Damage dealt counts as much as damage taken."))
        self.fights = QLabel()
        for label in (self.taken, self.wins, self.upsets, self.fights):
            label.setWordWrap(True)
        for label in (self.raw, self.fights):
            label.setStyleSheet("color: #aab2ba;")
        layout = QVBoxLayout(self)
        for widget in (self.title, self.number, self.gauge, self.verdict, self.percentile, self.taken, self.wins,
                       self.upsets, self.raw, self.fights):
            layout.addWidget(widget)

    def _number_style(self, color: str):
        # (in the style sheet: the app's theme sets a font size on every label, which overrides setFont)
        self.number.setStyleSheet(f"QLabel#luck-number {{ font-size: 40px; font-weight: bold; {color} }}")

    def show_aggregate(self, aggregate: luck.Aggregate, title: Optional[str] = None, games: Optional[int] = None):
        """`games`: show the average per game over that many games, not the total."""
        if title:
            self.title.setText(title)
        if not aggregate.n:
            self.number.setText("-")
            self._number_style("")
            self.gauge.set_value(None)
            self.verdict.setText(tr("No fights yet"))
            self.percentile.setText("")
            for label in (self.taken, self.wins, self.upsets, self.raw):
                label.setText("")
            self.fights.setText(tr("{0} fights").format(0))
            return
        hp = aggregate.hp / games if games else aggregate.hp
        self.number.setText(f"{luck.signed_hp(hp)} HP")
        self._number_style(f"color: {luck.color_for_hp(hp, luck.GAME_FULL_HP)};")
        self.gauge.set_value(aggregate.score)
        self.verdict.setText(tr(aggregate.label).capitalize())
        self.percentile.setText(percentile_line(aggregate))
        self.taken.setText(tr("Took {0} damage, expected {1}").format(f"{aggregate.taken:.0f}",
                                                                      f"{aggregate.expected_taken:.1f}"))
        self.wins.setText(tr("Won {0}, expected {1}").format(aggregate.wins, f"{aggregate.expected_wins:.1f}"))
        self.upsets.setText(tr("Won as the underdog: {0}, lost as the favorite: {1}").format(
            aggregate.underdog_wins, aggregate.favorite_losses))
        self.raw.setText(tr("Raw luck {0}").format(luck.signed(aggregate.raw)))
        fights = tr("{0} fights").format(aggregate.n) if aggregate.n != 1 else tr("1 fight")
        if games:
            fights += " - " + tr("{0} HP in all").format(luck.signed_hp(aggregate.hp))
        self.fights.setText(fights)


def percentile_line(aggregate: luck.Aggregate) -> str:
    kind, percent = luck.percentile_parts(aggregate)
    if kind is None:
        return ""
    if percent > luck.PERCENT_CAP:  # never "100%": nothing is certain
        return (tr("More than {0}% of runs like this are less lucky") if kind == "luckier"
                else tr("More than {0}% of runs like this are luckier")).format(luck.PERCENT_CAP)
    if kind == "luckier":
        return tr("Luckier than {0}% of runs like this").format(luck.percent_str(percent))
    return tr("Less lucky than {0}% of runs like this").format(luck.percent_str(percent))


def hero_name(hero) -> str:
    """A hero's display name from an SBB_ id or the log's name (Match History's names already are display names)."""
    name = history_index.display_name(hero) if hero else ""
    if name.startswith("SBB_HERO_"):  # a hero the card data doesn't know
        name = name[len("SBB_HERO_"):].replace("_", " ").title()
    return name


def has_saved_log(session_id) -> bool:
    """Whether a game's log was kept (game_logs), so its fights can be replayed: every game since the tracker began
    keeping them, for as long as the match is in the history."""
    return game_logs.log_path(session_id).exists()


class FightTable(QTableWidget):
    """Five fights: date, round, your hero against theirs, the odds, the result, HP luck and raw luck, and a button
    that replays the fight (double-clicking a row does too)."""
    HEADINGS = ["Date", "Round", "Fight", "Win / Tie / Loss %", "Result", "Luck (HP)", "Raw luck", "Replay"]
    REPLAY = 7
    fight_activated = Signal(str, int)  # game id, fight number

    def __init__(self, replayable: Callable[[str], bool] = has_saved_log):
        super().__init__(0, len(self.HEADINGS))
        self.replayable = replayable
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.verticalHeader().setVisible(False)
        self.setStyleSheet("QHeaderView::section { padding-left: 4px; padding-right: 4px; }")
        self.setHorizontalHeaderLabels([tr(heading).upper() for heading in self.HEADINGS])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        # (the Replay buttons are cell widgets, which ResizeToContents doesn't measure: the column is sized to fit one)
        self.horizontalHeader().setSectionResizeMode(self.REPLAY, QHeaderView.Fixed)
        self.setColumnWidth(self.REPLAY, max(self.horizontalHeader().sectionSizeHint(self.REPLAY),
                                             QPushButton(tr("▶ Replay")).sizeHint().width()) + 12)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cellDoubleClicked.connect(self._double_clicked)
        self.rows = []

    def show_rows(self, rows: list):
        self.rows = rows
        self.setRowCount(len(rows))
        for number, row in enumerate(rows):
            odds = " / ".join(odds_text(row[key]) for key in ("win_pct", "tie_pct", "loss_pct"))
            values = [row["timestamp"], str(row["round"] if row["round"] is not None else "-"),
                      f"{hero_name(row['hero']) or '?'} {tr('vs')} {hero_name(row['opponent_hero']) or '?'}", odds, result_text(row),
                      luck.signed_hp(row["hp_luck"]), luck.signed(row["luck"])]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column != 2:
                    item.setTextAlignment(Qt.AlignCenter)
                if column == 5:
                    item.setForeground(QColor(luck.color_for_hp(row["hp_luck"], luck.FIGHT_FULL_HP)))
                if row["result_source"] == "inferred":
                    item.setToolTip(tr("This result was worked out from the health changes"))
                self.setItem(number, column, item)
            self.setCellWidget(number, self.REPLAY, self._replay_button(number))
        self.setFixedHeight(self.horizontalHeader().height() + 2 + max(1, len(rows)) * self.verticalHeader().defaultSectionSize())

    def _replay_button(self, number: int) -> QPushButton:
        button = QPushButton(tr("▶ Replay"))
        button.setFlat(True)
        if self.replayable(self.rows[number]["session_id"]):
            button.setToolTip(tr("Watch this fight again, step by step"))
            button.clicked.connect(lambda _=False, number=number: self._double_clicked(number, self.REPLAY))
        else:
            button.setEnabled(False)
            button.setToolTip(tr("This game's log wasn't kept, so its fights can't be replayed (it was played before "
                                 "the tracker started keeping game logs)"))
        return button

    def _double_clicked(self, row, _column):
        if 0 <= row < len(self.rows) and self.replayable(self.rows[row]["session_id"]):
            self.fight_activated.emit(self.rows[row]["session_id"], self.rows[row]["fight_no"])


def result_text(row: dict) -> str:
    result, damage = row["result"], row["damage"]
    if result == "draw":
        return tr("Draw")
    word = tr("Win") if result == "win" else tr("Loss")
    return f"{word} {damage}" if damage is not None else word


class LuckTab(QWidget):
    fight_activated = Signal(str, int)  # a row of the fight tables was double-clicked: game id, fight number

    def __init__(self, parent, filters: StatsFilters, session_ids: Callable = lambda: None,
                 last_game: Callable = lambda: None, live_fights: Callable = lambda: [],
                 index_factory: Callable = history_index.default_index):
        super().__init__()
        self.parent = parent
        self.filters = filters
        self.session_ids = session_ids  # () -> the games of "this session"
        self.last_game = last_game  # () -> the id of the newest game in the history
        self.live_fights = live_fights  # () -> the luck of each fight of the game in progress (FightLuck), if any
        self.index_factory = index_factory
        self.loaded: Optional[Loaded] = None
        self._token = 0
        self._threads = set()
        self._stale = True
        self.bar_canvas = self.bar_ax = self.hist_canvas = self.hist_ax = None  # made when there is something to draw

        self.date_combo = FitComboBox()
        self.date_combo.addItems(filters.dates)
        self.mode_combo = FitComboBox()
        self.mode_combo.addItems(filters.modes)
        controls = QHBoxLayout()
        controls.addWidget(self.date_combo)
        controls.addWidget(self.mode_combo)
        controls.addStretch()

        self.header = QLabel()
        self.header.setWordWrap(True)
        self.header.setFont(QFont("Roboto", 12))
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setFont(QFont("Roboto", 12))

        self.game_card = Card(tr("This game"))
        self.session_card = Card(tr("This session"))
        self.lifetime_card = Card(tr("Lifetime, average per game"))
        cards = QHBoxLayout()
        for card in (self.game_card, self.session_card, self.lifetime_card):
            cards.addWidget(card)

        self.over_time_title = QLabel(tr("Luck over time"))
        self.over_time_title.setFont(QFont("Roboto", 13))
        self.bar_holder = QVBoxLayout()
        self.best_title = QLabel(tr("Luckiest wins"))
        self.best_title.setFont(QFont("Roboto", 13))
        self.best_table = FightTable()
        self.worst_title = QLabel(tr("Unluckiest losses"))
        self.worst_title.setFont(QFont("Roboto", 13))
        self.worst_table = FightTable()
        for table in (self.best_table, self.worst_table):
            table.fight_activated.connect(self.fight_activated)
        self.fair_title = QLabel(tr("Is the simulator fair to you?"))
        self.fair_title.setFont(QFont("Roboto", 13))
        self.fair_note = QLabel()
        self.fair_note.setWordWrap(True)
        self.fair_note.setStyleSheet("color: #aab2ba;")
        self.hist_holder = QVBoxLayout()

        tables = QVBoxLayout()
        for widget in (self.best_title, self.best_table, self.worst_title, self.worst_table):
            tables.addWidget(widget)
        tables.addStretch()
        fair = QVBoxLayout()
        fair.addWidget(self.fair_title)
        fair.addLayout(self.hist_holder)
        fair.addWidget(self.fair_note)
        fair.addStretch()
        lower = QHBoxLayout()
        lower.addLayout(tables, 3)
        lower.addLayout(fair, 2)

        self.help = QLabel(tr(
            "Luck is the HP a fight saved or cost you: the damage the simulator expected you to take, on average, minus "
            "the damage you took. A win you were sure of is 0 however much damage it dealt; losing a fight you should have won "
            "is bad luck, and winning one you should have lost is good luck. Raw luck counts the damage you dealt "
            "too: it is where the result ranked among the simulator's, from -1 (the worst) to +1 (the best). The odds are "
            "corrected when the fight showed something they got wrong (such as a card in an opponent's hand). Both "
            "are measured against the simulator: when it gets a card wrong, that shows up as luck, and so does what "
            "it never got to see (a hand the fight didn't show, a secret). A lifetime number far from 0 is worth a "
            "look in the Fight Replay."))
        self.help.setWordWrap(True)
        self.help.setStyleSheet("color: #aab2ba;")

        self.content = QWidget()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addLayout(cards)
        content_layout.addWidget(self.over_time_title)
        content_layout.addLayout(self.bar_holder)
        content_layout.addLayout(lower)
        content_layout.addWidget(self.help)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.content)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.header)
        layout.addWidget(self.message)
        layout.addWidget(scroll, 1)
        self.scroll = scroll

        self.reload_filters(refresh=False)
        self.date_combo.activated.connect(self._date_or_mode_chosen)
        self.mode_combo.activated.connect(self._date_or_mode_chosen)
        self._show_empty(tr("Loading luck..."))

    # ----- filters (shared with Hero Stats and the Units tab) -----

    def reload_filters(self, refresh=True):
        label = settings.get(settings.filter_)
        if label not in self.filters.dates:
            label = self.filters.dates[0]
        self.date_combo.setCurrentIndex(self.filters.dates.index(label))
        mode = self.filters.current_mode() or self.filters.all_modes
        self.mode_combo.setCurrentIndex(self.filters.modes.index(mode) if mode in self.filters.modes else 0)
        if refresh:
            self.mark_stale()

    def _date_or_mode_chosen(self):
        settings.set_(settings.filter_, self.date_combo.currentText())
        mode = self.mode_combo.currentText()
        settings.set_(settings.mode_filter, mode if mode in stats.filterable_modes else "")
        notify = getattr(self.parent, "stats_filters_changed", None)
        if notify:
            notify(self)
        self.refresh()

    # ----- loading -----

    def request(self) -> Request:
        start, end = self.filters.date_range(self.date_combo.currentText())
        mode = self.mode_combo.currentText()
        mode = mode if mode in stats.filterable_modes else None
        session_ids = sorted(self.session_ids() or ())
        games = self.filters.account_games()
        if games is not None:
            session_ids = [game for game in session_ids if game in games]
            games = sorted(games)
        if start == stats.THIS_SESSION:
            # "this session" as the date filter: the lifetime numbers are those games
            return Request(mode, None, end, session_ids, self.last_game(), only_session=True)
        return Request(mode, start, end, session_ids, self.last_game(), games=games)

    def mark_stale(self):
        """The history changed: reload now if this tab is showing, else when it is next shown."""
        self._stale = True
        if self.isVisible():
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if self._stale:
            self.refresh()

    def refresh(self):
        """Read the numbers on a worker thread; the latest request wins."""
        self._stale = False
        self._token += 1
        self._reap()
        request = self.request()
        thread = LuckThread(self._token, request, self.index_factory, self)
        thread.loaded.connect(self._loaded)
        self._threads.add(thread)
        thread.start()

    def _reap(self):
        for thread in [t for t in self._threads if t.isFinished()]:
            self._threads.discard(thread)
            thread.setParent(None)
            thread.deleteLater()

    def wait_for_loads(self, timeout_ms=60000):
        """Block until the running loads are done and shown (for tests and screenshots)."""
        from PySide6.QtWidgets import QApplication
        for thread in list(self._threads):
            thread.wait(timeout_ms)
        QApplication.processEvents()

    def _loaded(self, token, loaded: Loaded):
        self._reap()
        if token != self._token:
            return  # an older request that finished late
        self.loaded = loaded
        self.show_loaded()

    def live_updated(self):
        """A fight of the game in progress was ranked: its card changes now (the history changes when the game ends)."""
        if self.loaded is not None:
            self._show_cards(self.loaded)

    # ----- showing -----

    def _show_empty(self, text):
        self.scroll.hide()
        self.header.setText("")
        self.message.setText(text)
        self.message.show()

    def _show_cards(self, loaded: Loaded):
        live = list(self.live_fights() or ())
        if live:
            self.game_card.show_aggregate(luck.aggregate(live), tr("This game") + " (" + tr("in progress") + ")")
        else:
            self.game_card.show_aggregate(aggregate_rows(loaded.game), tr("This game"))
        self.session_card.show_aggregate(aggregate_rows(loaded.session))
        self.lifetime_card.show_aggregate(aggregate_rows(loaded.lifetime),
                                          games=len({row["session_id"] for row in loaded.lifetime}))

    def show_loaded(self):
        loaded = self.loaded
        if loaded.error:
            self._show_empty(tr("The luck couldn't be loaded.") + f" ({loaded.error})")
            return
        if not loaded.lifetime and not loaded.game and not loaded.session and not self.live_fights():
            self._show_empty(tr("Luck is measured against the simulator's odds for each fight, so it starts with "
                                "games played with the simulator on, on version 4.21 or later. Play a game, or pick "
                                "another date or mode, and your luck will show up here."))
            return
        self.message.hide()
        self.scroll.show()
        self._show_cards(loaded)
        rows = loaded.lifetime
        margin = sum(row["luck_basis"] == luck.BASIS_MARGIN for row in rows)
        inferred = sum(row["result_source"] == "inferred" for row in rows)
        games = len({row["session_id"] for row in rows})
        text = tr("{0} fights in {1} games").format(len(rows), games)
        if rows:
            text += " - " + tr("{0} with every simulated result, {1} with averages only (older games)").format(
                margin, len(rows) - margin)
        if inferred:
            text += " - " + tr("{0} results worked out from health changes").format(inferred)
        self.header.setText(text)
        best, worst = extremes(rows)
        self.best_table.show_rows(best)
        self.worst_table.show_rows(worst)
        self._draw_over_time(rows)
        self._draw_histogram(rows)

    def _canvas(self, holder, name):
        """Make a graph's canvas the first time it is needed (matplotlib is loaded in the background at start-up)."""
        # (constrained layout is redone on every resize: tight_layout kept the margins of the first, smaller size, which
        # cut the y axis label off)
        canvas, ax = plotting.new_canvas(figsize=(8, 3), layout="constrained")
        canvas.setMinimumHeight(220)
        holder.addWidget(canvas)
        setattr(self, f"{name}_canvas", canvas)
        setattr(self, f"{name}_ax", ax)
        return canvas, ax

    def _draw_over_time(self, rows):
        if self.bar_canvas is None:
            self._canvas(self.bar_holder, "bar")
        ax = self.bar_ax
        ax.cla()
        games = games_series(rows)
        if games:
            totals = [game[2] for game in games]
            ax.bar(range(1, len(games) + 1), totals, width=0.8, linewidth=0,
                   color=[luck.color_for_hp(hp, luck.GAME_FULL_HP) for hp in totals])
            if len(games) > 1:
                ax.plot(range(1, len(games) + 1), rolling(totals), color="white", linewidth=1.8,
                        label=tr("{0}-game average").format(ROLLING_GAMES))
                ax.legend(loc="upper left", fontsize=8)
        ax.axhline(0, color="#aab2ba", linewidth=0.8)
        limit = 1.1 * max([luck.GAME_FULL_HP] + [abs(game[2]) for game in games])
        ax.set_ylim(-limit, limit)
        ax.set_xlabel(tr("Game (oldest first)"))
        ax.set_ylabel(tr("Luck (HP)"))
        self.bar_canvas.draw()

    def _draw_histogram(self, rows):
        if self.hist_canvas is None:
            self._canvas(self.hist_holder, "hist")
            self.hist_canvas.setMinimumHeight(200)
        ax = self.hist_ax
        ax.cla()
        counts, even = luck.histogram_with_even((row["luck"] for row in rows), HISTOGRAM_BINS)
        # One slot per bar: the negative slices, then a bar for exactly 0, then the positive slices. Ticks go on the
        # slice edges (and the 0 bar), so the axis still reads -1 ... +1.
        half, width = HISTOGRAM_BINS // 2, 2 / HISTOGRAM_BINS
        slots = list(range(half)) + list(range(half + 1, HISTOGRAM_BINS + 1))
        centers = [-1 + width * (number + 0.5) for number in range(HISTOGRAM_BINS)]
        ax.bar(slots + [half], counts + [even], width=0.9,
               color=[luck.color_for(center) for center in centers] + [luck.color_for(0)], linewidth=0)
        if rows:
            fair = (len(rows) - even) / HISTOGRAM_BINS  # the exact-0 fights aren't spread over the slices
            ax.hlines(fair, -0.5, half - 0.5, color="white", linestyle="--", linewidth=1.2,
                      label=tr("A fair simulator"))
            ax.hlines(fair, half + 0.5, HISTOGRAM_BINS + 0.5, color="white", linestyle="--", linewidth=1.2)
            ax.legend(loc="upper center", fontsize=8)
        edges = [(slot - 0.5, -1 + width * slot) for slot in range(half)] + [(half, 0.0)] + \
            [(slot + 0.5, -1 + width * slot) for slot in range(half + 1, HISTOGRAM_BINS + 1)]
        ax.set_xticks([x for x, _ in edges], [f"{value:.2f}" for _, value in edges])
        ax.set_xlim(-0.5, HISTOGRAM_BINS + 0.5)
        ax.set_xlabel(tr("Raw luck of a fight"))
        ax.set_ylabel(tr("Fights"))
        self.hist_canvas.draw()
        self.fair_note.setText(tr("If the simulator is right about you, the bars are as high as the dashed line. A "
                                  "lump at one end means luck, or a simulator that's off. The middle bar is fights "
                                  "with raw luck of exactly 0, mostly ones the simulator was sure of, like a certain draw."))
