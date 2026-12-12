"""
The Shop tab: the shop's odds by level (sbbtracker/shop_odds.py), as a chart of tier chances for the character and
spell slots, and your shop luck in a game you pick (sbbtracker/shop_luck.py): how often the shop offered copies of the
units on your board and bench, against what the odds expect.

The chart is a grid of labels rather than a table widget: qt_material's table style overrides per-cell colours, and
the tier colours are the point of the chart.
"""
import logging
from typing import Callable, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHeaderView, QLabel, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from sbbtracker import game_logs, shop_luck, shop_odds
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox

CURRENT_GAME = ""  # the picker's entry for the game in Player.log (in progress, or the last one)

TIER_COLORS = {2: "#e6e8f5", 3: "#7fe36a", 4: "#5cc8ff", 5: "#f07ee8", 6: "#ffc93c"}
MUTED = "#aab2ba"
EMPTY = "#5a6269"
HEADER_BG = "#232629"
ROW_BG = ("#3a4147", "#31363b")


def percent(share: float) -> str:
    return "100%" if share >= 0.9995 else f"{100 * share:.1f}%"


class OddsChart(QFrame):
    """One row per level: the XP to reach it, then each tier's chance of filling one slot of this kind."""

    def __init__(self, kind: str, sizes):
        super().__init__()
        self.kind = kind
        self.setObjectName("odds-chart")
        self.setStyleSheet("QFrame#odds-chart { border: 1px solid #454d54; border-radius: 6px; }")
        grid = QGridLayout(self)
        grid.setContentsMargins(1, 1, 1, 1)
        grid.setSpacing(0)
        self.cells = {}  # (row, column) -> QLabel; row 0 is the header

        def cell(row, column, text, style):
            label = QLabel(text)
            label.setAlignment(Qt.AlignCenter)
            background = HEADER_BG if row == 0 else ROW_BG[row % 2]
            label.setStyleSheet(f"background-color: {background}; padding: 6px 8px; {style}")
            grid.addWidget(label, row, column)
            self.cells[(row, column)] = label
            return label

        header = f"color: {MUTED}; font-size: 12px;"
        cell(0, 0, tr("XP"), header)
        cell(0, 1, tr("Level"), header)
        for column, tier in enumerate(shop_odds.TIERS, start=2):
            likely = tr("2/3 as likely") if shop_odds.weight(kind, tier) != 1 else tr("equal odds")
            cell(0, column, tr("Tier {0}\n{1} cards, {2}").format(tier, sizes[kind][tier], likely),
                 f"color: {TIER_COLORS[tier]}; font-size: 12px;")
        for row, level in enumerate(shop_odds.LEVELS, start=1):
            cell(row, 0, f"+{shop_odds.XP_PER_LEVEL}" if level > shop_odds.LEVELS[0] else "", f"color: {MUTED};")
            cell(row, 1, tr("Level {0}").format(level), "font-size: 20px; font-weight: bold;")
            shares = shop_odds.tier_shares(kind, level, sizes)
            for column, tier in enumerate(shop_odds.TIERS, start=2):
                if tier > level:
                    cell(row, column, "—", f"color: {EMPTY}; font-size: 18px;")
                    continue
                label = cell(row, column, percent(shares[tier]),
                             f"color: {TIER_COLORS[tier]}; font-size: 20px; font-weight: bold;")
                label.setToolTip(tr("One particular tier {0} card: {1} a slot").format(
                    tier, f"{100 * shop_odds.card_per_slot(kind, tier, level, sizes):.2f}%"))
        for column in range(2, 2 + len(shop_odds.TIERS)):
            grid.setColumnStretch(column, 1)

    def text(self, row, column) -> str:
        """The text of a cell: row 0 is the header, then one row per level."""
        return self.cells[(row, column)].text()


class ShopTab(QWidget):
    def __init__(self, parent=None, sizes=None, games: Callable[[], List[tuple]] = lambda: [],
                 load_text: Optional[Callable[[str], Optional[str]]] = None):
        """games() lists the games to pick from, newest first, as (game id, title); load_text(game id) is the game's
        log text (CURRENT_GAME: the newest game in Player.log), None if there is none."""
        super().__init__(parent)
        sizes = sizes or shop_odds.pool_sizes()
        self.games = games
        self.load_text = load_text or load_game_text
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)

        def heading(text, size=17):
            label = QLabel(text)
            label.setStyleSheet(f"font-size: {size}px; font-weight: bold; padding-top: 8px;")
            return label

        def note(text):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {MUTED};")
            return label

        layout.addWidget(heading(tr("Shop odds by level"), 22))
        layout.addWidget(note(tr("The chance that one slot of your shop is each tier. Hover a number for the chance of "
                                 "one particular card.")))
        layout.addWidget(heading(tr("Character slots")))
        self.characters = OddsChart(shop_odds.CHARACTER, sizes)
        layout.addWidget(self.characters)
        layout.addWidget(heading(tr("Spell slot")))
        self.spells = OddsChart(shop_odds.SPELL, sizes)
        layout.addWidget(self.spells)
        layout.addWidget(note(tr(
            "Every card up to your level can be offered, and each slot is drawn on its own. Characters are equally "
            "likely, except level 6 characters, which are 2/3 as likely as the rest; spells are all equally likely. "
            "There's no shared pool: copies you or others hold don't make a card rarer.\n"
            "A shop has 3 characters in rounds 1-2, 4 in rounds 3-6 and 5 from round 7, plus 1 spell. Every level costs "
            "{0} XP. Measured from 15,304 shop cards in players' game logs.").format(shop_odds.XP_PER_LEVEL)))

        layout.addWidget(heading(tr("Shop luck"), 22))
        layout.addWidget(note(tr(
            "How often the shop offered copies of the units on your board and bench, against what the odds expect: "
            "whether your pairs and triples came early or late. A unit counts while you hold a copy that isn't golden.")))
        self.picker = FitComboBox()
        self.picker.currentIndexChanged.connect(self.show_luck)
        layout.addWidget(self.picker)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("font-size: 16px;")
        layout.addWidget(self.summary)
        self.detail = note("")
        layout.addWidget(self.detail)
        self.units = QTableWidget(0, 6)
        self.units.setHorizontalHeaderLabels([tr("Unit"), tr("Tier"), tr("Shops held"), tr("Copies offered"),
                                              tr("Expected"), tr("Luckier than")])
        self.units.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.units.setSelectionMode(QAbstractItemView.NoSelection)
        self.units.verticalHeader().hide()
        self.units.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.units.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.units.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.units)
        layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_games()

    def refresh_games(self):
        """List the games again (a game may have ended since), keeping the one picked."""
        picked = self.picker.currentData()
        games = [(CURRENT_GAME, tr("The latest game in Player.log"))] + list(self.games())
        if [self.picker.itemData(i) for i in range(self.picker.count())] == [g for g, _ in games]:
            return
        self.picker.blockSignals(True)
        self.picker.clear()
        for game_id, title in games:
            self.picker.addItem(title, game_id)
        index = self.picker.findData(picked) if picked is not None else -1
        self.picker.setCurrentIndex(index if index >= 0 else 1 if len(games) > 1 else 0)  # (default: the newest game)
        self.picker.blockSignals(False)
        self.show_luck()

    def show_luck(self, *_):
        game_id = self.picker.currentData()
        luck = None
        try:
            text = self.load_text(game_id) if game_id is not None else None
            luck = shop_luck.from_log_text(text) if text else None
        except Exception:
            logging.exception("Couldn't read the shop luck of a game")
        self.units.setRowCount(0)
        if luck is None or not luck.units:
            self.summary.setText(tr("No shop data for this game.") if luck is None else
                                 tr("You held no units the shop could offer in this game."))
            self.detail.setText(tr("Shop luck needs the game's log: the tracker keeps it for games it saw end. Older "
                                   "games, and games played while it wasn't running, don't have one.")
                                if luck is None else "")
            self.units.setFixedHeight(0)
            return
        copies = tr("1 copy") if luck.offered == 1 else tr("{0} copies").format(luck.offered)
        self.summary.setText(tr("The shop offered {0} of your units, against {1:.1f} expected: luckier than {2} of "
                                "games like it ({3}).").format(
            copies, luck.expected, percent_whole(luck.percentile), tr(luck.verdict)))
        left_out = ", ".join(f"{n} ({why})" for why, n in sorted(luck.skipped.items()))
        self.detail.setText(tr("Counted {0} shops.").format(luck.shops)
                            + (" " + tr("Left out, since the odds don't cover them: {0}.").format(left_out)
                               if left_out else ""))
        self.units.setRowCount(len(luck.units))
        for row, unit in enumerate(luck.units):
            values = [unit.name, str(unit.tier), str(unit.shops), str(unit.offered), f"{unit.expected:.1f}",
                      percent_whole(unit.percentile)]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignLeft if column == 0 else Qt.AlignRight))
                self.units.setItem(row, column, item)
        self.units.resizeRowsToContents()
        self.units.setFixedHeight(self.units.horizontalHeader().height() + 4
                                  + sum(self.units.rowHeight(r) for r in range(self.units.rowCount())))


def percent_whole(p: float) -> str:
    return f"{round(100 * p)}%"


def load_game_text(game_id: str) -> Optional[str]:
    return game_logs.latest_game_text() if game_id == CURRENT_GAME else game_logs.find_game_log(game_id)
