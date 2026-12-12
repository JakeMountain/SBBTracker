"""
The Shop tab: the shop's odds by level (sbbtracker/shop_odds.py), as a chart of tier chances for the character and
spell slots, and (to come) your shop luck in a game: how often the shop offered copies of the units on your board and
bench, against what the odds expect.

The chart is a grid of labels rather than a table widget: qt_material's table style overrides per-cell colours, and
the tier colours are the point of the chart.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from sbbtracker import shop_odds
from sbbtracker.languages import tr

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
    def __init__(self, parent=None, sizes=None):
        super().__init__(parent)
        sizes = sizes or shop_odds.pool_sizes()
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
        self.luck = QFrame()
        self.luck.setObjectName("shop-luck")
        self.luck.setStyleSheet("QFrame#shop-luck { border: 1px dashed #4a525a; border-radius: 6px; }")
        luck_layout = QVBoxLayout(self.luck)
        luck_layout.addWidget(heading(tr("Coming soon"), 15))
        luck_layout.addWidget(note(tr(
            "Pick a game to see how often the shop offered copies of the units on your board and bench, against what "
            "the odds expect: whether your pairs and triples came early, late, or about on time.")))
        layout.addWidget(self.luck)
        layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
