"""
The Units tab: how your games go with each unit on your board (sbbtracker/unit_stats.py, docs/specs/unit-stats.md),
and, with a tier 6 unit chosen in "With", which other units go best with it.

The numbers are read from the history index on a worker thread, so the window never waits for them. The date and mode
filters are the Match History's and share its saved settings.
"""
import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from PySide6.QtCore import QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from sbbtracker import history_index, settings, stats, unit_stats
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox
from sbbtracker.utils import asset_utils

NO_ANCHOR = "(none)"
ART_HEIGHT = 40
LOAD_WAIT_SECONDS = 120  # for the start-up index build, on a very large history


@dataclass
class StatsFilters:
    """What the tab needs from the main window to share its date and mode filters."""
    dates: list  # the date combo's labels
    modes: list  # the mode combo's labels
    all_modes: str  # the mode label meaning "every mode but practice and group games"
    date_range: Callable  # label -> (start, end)
    current_mode: Callable  # () -> the saved mode, or stats.ALL_MODES
    account_games: Callable = lambda: None  # () -> the game ids of the chosen account, or None for all accounts


@dataclass
class Request:
    mode: Optional[str]
    start: str
    end: str
    session_ids: Optional[list]
    golden: str = unit_stats.GOLDEN_MERGE
    min_fights: int = unit_stats.DEFAULT_MIN_FIGHTS
    anchor: Optional[str] = None  # a tier 6 unit: the partner view
    include_opponents: bool = True
    partners_tier6_only: bool = False
    min_partner_games: int = 5

    @property
    def min_games(self):
        """Endgame games needed for a row: a quarter of the fights (5 for the default 20)."""
        return max(1, round(self.min_fights / 4))


@dataclass
class Loaded:
    request: Request
    counts: dict = field(default_factory=dict)
    units: list = field(default_factory=list)
    partners: list = field(default_factory=list)
    anchor_games: int = 0
    anchor_avp: Optional[float] = None
    error: Optional[str] = None


def load(index, request: Request) -> Loaded:
    """Everything the tab shows for a request (no Qt: tests call it directly)."""
    filters = dict(mode=request.mode, start=request.start, end=request.end, session_ids=request.session_ids)
    loaded = Loaded(request, counts=unit_stats.result_counts(index, **filters))
    if request.anchor:
        loaded.anchor_games, loaded.anchor_avp = unit_stats.anchor_summary(
            index, request.anchor, include_opponents=request.include_opponents, **filters)
        loaded.partners = unit_stats.conditional(
            index, request.anchor, include_opponents=request.include_opponents,
            partners_tier6_only=request.partners_tier6_only, min_games=request.min_partner_games, **filters)
    else:
        loaded.units = unit_stats.compute(index, golden=request.golden, min_fights=request.min_fights,
                                          min_games=request.min_games, **filters)
    return loaded


class UnitStatsThread(QThread):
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
            logging.exception("Couldn't load the unit stats")
            result = Loaded(self.request, error=str(error) or type(error).__name__)
        self.loaded.emit(self.token, result)


def percent(value, signed=False) -> str:
    if value is None:
        return "-"
    return f"{value * 100:+.1f}%" if signed else f"{value * 100:.1f}%"


def places(value, signed=False) -> str:
    if value is None:
        return "-"
    return f"{value:+.2f}" if signed else f"{value:.2f}"


def stage_tooltip(row: unit_stats.UnitRow) -> str:
    """The win rate by stage of a unit (rounds 1-4, 5-8, ...): its overall rate depends on when it is usually on the
    board."""
    lines = [f"<b>{row.unit}</b>", tr("Fight win rate by round")]
    for number, (wins, losses, draws) in enumerate(row.stages):
        total = wins + losses + draws
        rate = percent(wins / (wins + losses)) if wins + losses else "-"
        lines.append(f"{tr('Rounds')} {unit_stats.stage_label(number)}: {rate} ({total} {tr('fights')})")
    return "<br>".join(lines)


class UnitStatsTab(QWidget):
    # (heading, UnitRow field, text of the value, sorts descending first)
    UNIT_COLUMNS = [
        ("Unit", "unit", False),
        ("Fights", "fights", True),
        ("Fight Win %", "fight_win_rate", True),
        ("Draw %", "draw_rate", True),
        ("vs. your average", "vs_average", True),
        ("Endgame Games", "endgame_games", True),
        ("Endgame AVP", "endgame_avp", False),
        ("Endgame Top 4 %", "endgame_top4", True),
        ("Endgame Wins", "endgame_wins", True),
    ]
    PARTNER_COLUMNS = [
        ("Unit", "unit", False),
        ("Games with", "games_with", True),
        ("AVP with", "avp_with", False),
        ("Games without", "games_without", True),
        ("AVP without", "avp_without", False),
        ("Change", "change", True),
        ("Adjusted change", "adjusted_change", True),
        ("Range (90%)", "margin", False),
    ]

    def __init__(self, parent, filters: StatsFilters, session_ids: Callable = lambda: None,
                 index_factory: Callable = history_index.default_index):
        super().__init__()
        self.parent = parent
        self.filters = filters
        self.session_ids = session_ids  # () -> the games of "this session"
        self.index_factory = index_factory
        self.loaded: Optional[Loaded] = None
        self._token = 0
        self._threads = set()
        self._stale = True  # the numbers are older than the history
        self._pixmaps = {}
        self.sort_key = "fight_win_rate"
        self.sort_descending = True

        self.date_combo = FitComboBox()
        self.date_combo.addItems(filters.dates)
        self.mode_combo = FitComboBox()
        self.mode_combo.addItems(filters.modes)
        self.golden_combo = FitComboBox()
        self.golden_options = [(unit_stats.GOLDEN_MERGE, tr("Merge golden")), (unit_stats.GOLDEN_SPLIT, tr("Split golden")),
                               (unit_stats.GOLDEN_ONLY, tr("Golden only"))]
        self.golden_combo.addItems([label for _, label in self.golden_options])
        golden = settings.get(settings.unit_stats_golden)
        self.golden_combo.setCurrentIndex(next((i for i, (key, _) in enumerate(self.golden_options) if key == golden),
                                               0))
        self.with_combo = FitComboBox()
        self.with_combo.addItem(tr(NO_ANCHOR))
        self.with_combo.addItems(unit_stats.tier6_units())
        self.with_combo.setToolTip(tr("Choose a tier 6 unit to see which units go best with it on a final board"))
        self.tier6_check = QCheckBox(tr("Partners: tier 6 only"))
        self.tier6_check.setChecked(bool(settings.get(settings.unit_stats_partners_tier6)))
        self.opponents_check = QCheckBox(tr("Include opponents' boards"))
        self.opponents_check.setChecked(bool(settings.get(settings.unit_stats_include_opponents)))
        self.opponents_check.setToolTip(tr("Also count the final boards of the opponents you fought, placed by when "
                                           "they were knocked out"))
        self.min_label = QLabel()
        self.min_spin = QSpinBox()
        self.min_spin.setRange(1, 1000)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search units"))
        self.search.setClearButtonEnabled(True)

        controls = QHBoxLayout()
        for widget in (self.date_combo, self.mode_combo, self.golden_combo, QLabel(tr("With")), self.with_combo,
                       self.tier6_check, self.opponents_check, self.min_label, self.min_spin, self.search):
            controls.addWidget(widget)
        controls.addStretch()

        self.header = QLabel()
        self.header.setFont(QFont("Roboto", 12))
        self.header.setWordWrap(True)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setFont(QFont("Roboto", 12))
        self.table = QTableWidget(0, len(self.UNIT_COLUMNS))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setIconSize(QSize(ART_HEIGHT, ART_HEIGHT))
        # (the theme's heading padding is wide; nine columns plus the art must fit the smallest window)
        self.table.setStyleSheet("QHeaderView::section { padding-left: 4px; padding-right: 4px; }")
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ART_HEIGHT + 4)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().sectionClicked.connect(self.sort_by)
        self.help = QLabel()
        self.help.setWordWrap(True)
        self.help.setStyleSheet("color: #aab2ba;")

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.header)
        layout.addWidget(self.message)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.help)

        self.reload_filters(refresh=False)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(self.refresh)
        self.date_combo.activated.connect(self._date_or_mode_chosen)
        self.mode_combo.activated.connect(self._date_or_mode_chosen)
        self.golden_combo.activated.connect(self._golden_chosen)
        self.with_combo.activated.connect(self._anchor_chosen)
        self.tier6_check.toggled.connect(self._partner_option_changed)
        self.opponents_check.toggled.connect(self._partner_option_changed)
        self.min_spin.valueChanged.connect(self._min_changed)
        self.search.textChanged.connect(self.show_rows)
        self._update_controls()

    # ----- filters -----

    def reload_filters(self, refresh=True):
        """Take the date and mode from the saved settings (the Match History changed them)."""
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

    def _golden_chosen(self):
        settings.set_(settings.unit_stats_golden, self.golden_options[self.golden_combo.currentIndex()][0])
        self.refresh()

    def _anchor_chosen(self):
        self._update_controls()
        self.refresh()

    def _partner_option_changed(self):
        settings.set_(settings.unit_stats_partners_tier6, self.tier6_check.isChecked())
        settings.set_(settings.unit_stats_include_opponents, self.opponents_check.isChecked())
        self.refresh()

    def _min_changed(self, value):
        setting = settings.unit_stats_min_partner_games if self.anchor() else settings.unit_stats_min_fights
        settings.set_(setting, value)
        self._debounce.start()

    def anchor(self) -> Optional[str]:
        return self.with_combo.currentText() if self.with_combo.currentIndex() > 0 else None

    def _update_controls(self):
        """The controls and columns that belong to the view: units, or the partners of a tier 6 unit."""
        partners = self.anchor() is not None
        self.golden_combo.setVisible(not partners)
        self.tier6_check.setVisible(partners)
        self.opponents_check.setVisible(partners)
        self.min_label.setText(tr("Min. games") if partners else tr("Min. sample"))
        self.min_spin.setToolTip(
            tr("Fewest boards with both units for a partner to be listed") if partners
            else tr("Fewest fights for a unit to be listed (or a quarter of that many endgame games)"))
        self.min_spin.blockSignals(True)
        self.min_spin.setValue(settings.get(settings.unit_stats_min_partner_games if partners
                                            else settings.unit_stats_min_fights))
        self.min_spin.blockSignals(False)
        columns = self.PARTNER_COLUMNS if partners else self.UNIT_COLUMNS
        self.sort_key, self.sort_descending = (("adjusted_change", True) if partners else ("fight_win_rate", True))
        self.table.setColumnCount(len(columns))
        self._set_headings()
        self.help.setText(tr("With a unit chosen, this shows final boards that have it: yours and, if opponents' boards "
                             "are included, the opponents' you fought (placed by when they were knocked out). "
                             "'Change' is the average place without the partner minus with it, so positive is "
                             "better. 'Adjusted change' pulls a partner seen few times toward the unit's own average. "
                             "Grey rows may be noise. This shows association, not cause: units from the same build "
                             "show up together.") if partners else
                          tr("Fight win rate: your fights with the unit on your board (draws left out). 'vs. your "
                             "average' is the unit's rate minus your own rate in the rounds it appeared in. Endgame: "
                             "your games with the unit on your final board. Hover a row for its rate by stage."))

    # ----- loading -----

    def request(self) -> Request:
        label = self.date_combo.currentText()
        start, end = self.filters.date_range(label)
        mode = self.mode_combo.currentText()
        session_ids = None
        if start == stats.THIS_SESSION:
            session_ids = sorted(self.session_ids() or ())
            start = None
        games = self.filters.account_games()
        if games is not None:
            session_ids = sorted(games if session_ids is None else games.intersection(session_ids))
        return Request(mode if mode in stats.filterable_modes else unit_stats.ALL_MODES, start, end, session_ids,
                       golden=self.golden_options[self.golden_combo.currentIndex()][0],
                       min_fights=settings.get(settings.unit_stats_min_fights), anchor=self.anchor(),
                       include_opponents=self.opponents_check.isChecked(),
                       partners_tier6_only=self.tier6_check.isChecked(),
                       min_partner_games=settings.get(settings.unit_stats_min_partner_games))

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
        self.message.setText(tr("Loading unit stats..."))
        self.message.show()
        self._reap()
        thread = UnitStatsThread(self._token, self.request(), self.index_factory, self)
        thread.loaded.connect(self._loaded)
        self._threads.add(thread)
        thread.start()

    def _reap(self):
        """Forget the threads that have finished. Done here, on the UI thread: a QThread must not be deleted while it
        is still winding down, which is where a finished-signal slot would run."""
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
        self.show_rows()

    # ----- showing -----

    def _set_headings(self):
        columns = self.PARTNER_COLUMNS if self.anchor() else self.UNIT_COLUMNS
        headings = []
        for heading, key, _ in columns:
            arrow = ("▼" if self.sort_descending else "▲") if key == self.sort_key else ""
            # (capitals already: the theme's own would be clipped to the width of the lower case text)
            headings.append(tr(heading).upper() + arrow)
        self.table.setHorizontalHeaderLabels(headings)

    def sort_by(self, column: int):
        columns = self.PARTNER_COLUMNS if self.anchor() else self.UNIT_COLUMNS
        if not 0 <= column < len(columns):
            return
        _, key, first_descending = columns[column]
        self.sort_descending = (not self.sort_descending) if key == self.sort_key else first_descending
        self.sort_key = key
        self._set_headings()
        self.show_rows()

    def _pixmap(self, name):
        pixmap = self._pixmaps.get(name)
        if pixmap is None:
            base = name[:-len(" (golden)")] if name.endswith(" (golden)") else name
            pixmap = QPixmap(asset_utils.get_card_path(base.replace(" ", "")))
            if not pixmap.isNull():
                pixmap = pixmap.scaledToHeight(ART_HEIGHT, Qt.SmoothTransformation)
            self._pixmaps[name] = pixmap
        return pixmap

    def _name_item(self, name):
        item = QTableWidgetItem(name)
        pixmap = self._pixmap(name)
        if not pixmap.isNull():
            item.setIcon(QIcon(pixmap))
        return item

    def show_rows(self, *_):
        loaded = self.loaded
        if loaded is None:
            return
        if loaded.error:
            self._empty(tr("The unit stats couldn't be loaded.") + f" ({loaded.error})")
            return
        partners = loaded.request.anchor is not None
        results = loaded.counts.get("recorded", 0) + loaded.counts.get("inferred", 0)
        search = self.search.text().strip().lower()
        if partners:
            rows = [row for row in loaded.partners if search in row.unit.lower()]
            self._partner_header(loaded)
        else:
            rows = [row for row in loaded.units if search in row.unit.lower()]
            self._units_header(loaded, results)
        if not results and not partners:
            self._empty(tr("Unit stats start with games played on a version that records each fight's result "
                           "(4.21 and later). Older games are included where their results can be worked out from "
                           "the health history. Play a game, or pick another date or mode, and units will show up "
                           "here."))
            return
        if not rows:
            self._empty(tr("No board has the unit with any partner seen often enough yet. Lower the minimum games.")
                        if partners else
                        tr("No unit has enough fights yet. Lower the minimum sample, or pick a wider date range."))
            return
        self.message.hide()
        self.table.show()
        if partners:
            key = self.sort_key if self.sort_key in {c[1] for c in self.PARTNER_COLUMNS} else "adjusted_change"
            rows = sorted(rows, key=lambda row: row.unit)
            rows.sort(key=lambda row: getattr(row, key), reverse=self.sort_descending)
            self._fill_partners(rows)
        else:
            key = self.sort_key if self.sort_key in {c[1] for c in self.UNIT_COLUMNS} else "fight_win_rate"
            rows = unit_stats.sort_rows(rows, key, self.sort_descending)
            self._fill_units(rows)
        self._fit_columns()

    def _fit_columns(self):
        """Wide enough for the heading too (the theme spaces the letters of headings out)."""
        self.table.resizeColumnsToContents()
        metrics = self.table.horizontalHeader().fontMetrics()
        for column in range(self.table.columnCount()):
            heading = self.table.horizontalHeaderItem(column).text()
            self.table.setColumnWidth(column, max(self.table.columnWidth(column),
                                                  metrics.horizontalAdvance(heading) + len(heading) + 12))

    def _empty(self, text):
        self.table.setRowCount(0)
        self.table.hide()
        self.message.setText(text)
        self.message.show()

    def _units_header(self, loaded, results):
        counts = loaded.counts
        if not results:
            self.header.setText("")
            return
        text = tr("{0} fights in {1} games").format(results, counts["games"])
        if counts.get("inferred"):
            text += " - " + tr("{0} results recorded, {1} worked out from health changes").format(
                counts["recorded"], counts["inferred"])
        self.header.setText(text)

    def _partner_header(self, loaded):
        anchor = loaded.request.anchor
        if loaded.anchor_games:
            self.header.setText(tr("Final boards with {0}: {1} games, AVP {2}").format(
                anchor, loaded.anchor_games, places(loaded.anchor_avp)))
        else:
            self.header.setText(tr("No final board with {0} yet").format(anchor))

    def _fill_units(self, rows):
        table = self.table
        table.setRowCount(len(rows))
        for number, row in enumerate(rows):
            tip = stage_tooltip(row)
            values = [row.unit, str(row.fights), percent(row.fight_win_rate), percent(row.draw_rate),
                      percent(row.vs_average, signed=True), str(row.endgame_games), places(row.endgame_avp),
                      percent(row.endgame_top4), str(row.endgame_wins)]
            for column, value in enumerate(values):
                item = self._name_item(value) if column == 0 else QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignCenter)
                item.setToolTip(tip)
                table.setItem(number, column, item)

    def _fill_partners(self, rows):
        table = self.table
        table.setRowCount(len(rows))
        for number, row in enumerate(rows):
            values = [row.unit, str(row.games_with), places(row.avp_with), str(row.games_without),
                      places(row.avp_without), places(row.change, signed=True),
                      places(row.adjusted_change, signed=True), f"±{row.margin:.2f}"]
            tip = tr("Grey: the range of the change includes 0, so it may be chance") if row.uncertain else ""
            for column, value in enumerate(values):
                item = self._name_item(value) if column == 0 else QTableWidgetItem(value)
                if column:
                    item.setTextAlignment(Qt.AlignCenter)
                if row.uncertain:
                    # (disabled, so it is greyed: the theme's stylesheet ignores a foreground colour set on an item)
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip(tip)
                table.setItem(number, column, item)
