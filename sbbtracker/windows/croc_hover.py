"""
Hover one of your Captain Crocs in the shop to see what it will summon.

The log thread follows what each of your Crocs holds and where it is (log_parser.Crocs.shop_view, sent as JOB_CROCS
while the shop is on screen). This watches the mouse over your board and hand slots, and shows the Croc's contents
next to it. The slots' places on screen are measured off the game: like the portraits (utils/portrait_order.py), they
scale with the game's height and sit around the middle of its window.
"""
from PySide6.QtCore import QObject, QPoint, QRect, QSize, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QWidget

from sbbtracker.languages import tr
from sbbtracker.utils import asset_utils
from sbbtracker.windows import theme

CROC = 'CaptainCroc'  # (the log's name)

# Your board and hand in the shop, as fractions of the game's height (measured on a 2548x1311 client area, 2026-12-06,
# and checked against a smaller shop screenshot of 2026-12-16): card centers, from the middle of the window.
SLOT_SPACING = 0.1701  # between the centers of two cards in a row
CARD_SIZE = (0.129, 0.1754)  # a card's frame, stat orbs left out
# zone, first slot -> (center height, the row's middle across, slots in the row). The front row sits a little right
# of the middle, and the back row and the hand on it.
ROWS = {('Char', 0): (0.508, 0.0122, 4), ('Char', 4): (0.7071, 0.0, 3), ('Hand', 0): (0.9115, 0.0, 4)}


def slot_rect(size: QSize, zone: str, slot: int) -> QRect:
    """Where the card in your board (`Char`, slots 0-6) or hand (`Hand`, 0-3) slot is, in a game of `size`."""
    first = 4 if zone == 'Char' and slot >= 4 else 0
    row_y, row_dx, count = ROWS[(zone, first)]
    width, height = size.width(), size.height()
    center_x = width / 2 + (row_dx + (slot - first - (count - 1) / 2) * SLOT_SPACING) * height
    card_w, card_h = CARD_SIZE[0] * height, CARD_SIZE[1] * height
    return QRect(round(center_x - card_w / 2), round(row_y * height - card_h / 2), round(card_w), round(card_h))


def held_lines(held, depth=0) -> list:
    """
    The popup's rows for what a Croc holds (Crocs.shop_view): (depth, log name, golden, text, note). A Croc inside a
    Croc has what it holds under it. The stats are what the shop showed when it was swallowed, or what came out in a
    fight. "When swallowed" says that they had something in them the board lent, so that isn't what the card has by
    itself; the board's auras are worked out again when it comes out (TO-035).
    """
    rows = []
    for card in held:
        name = ("Golden " if card['golden'] else "") + asset_utils.get_card_name(card['id'])
        note = "" if card['own_stats'] else tr("when swallowed")
        rows.append((depth, card['id'], card['golden'], f"{name} {card['attack']}/{card['health']}", note))
        rows += held_lines(card.get('held') or (), depth + 1)
    return rows


class CrocPopup(QFrame):
    """What one Croc holds: a row per card, in the order they come out."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("croc-popup")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)  # (never in the way of a click on the game)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(10, 8, 10, 8)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        self.scale = 1
        self.setVisible(False)
        self.restyle(1)

    def restyle(self, scale):
        self.scale = scale
        self.setStyleSheet(
            f"QFrame#croc-popup {{ background-color: rgba(35, 38, 41, 0.94); border: 1px solid {theme.ACCENT}; "
            f"border-radius: {max(2, round(6 * scale))}px; }} "
            f"QLabel {{ background: transparent; color: {theme.TEXT}; font-size: {max(1, round(16 * scale))}px; }} "
            f"QLabel#croc-title {{ color: {theme.ACCENT}; font-weight: bold; }} "
            f"QLabel#croc-golden {{ color: #ffd54f; }} "
            f"QLabel#croc-note {{ color: {theme.MUTED}; font-size: {max(1, round(13 * scale))}px; }}")

    def show_held(self, held):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        title = QLabel(tr("Captain Croc will summon") if held is not None else tr("Captain Croc"))
        title.setObjectName("croc-title")
        self.grid.addWidget(title, 0, 0, 1, 3)
        if held is None:
            self.grid.addWidget(self._note(tr("Contents unknown: it was made before the tracker was watching")),
                                1, 0, 1, 3)
        elif not held:
            self.grid.addWidget(self._note(tr("Nothing (a plain copy)")), 1, 0, 1, 3)
        for row, (depth, content_id, golden, text, note) in enumerate(held_lines(held or ()), start=1):
            art = QLabel()
            pixmap = _art(content_id)
            if not pixmap.isNull():
                art.setPixmap(pixmap.scaledToHeight(max(8, round(44 * self.scale)), Qt.SmoothTransformation))
            name = QLabel(("    " * (depth - 1) + "\u21b3 " if depth else "") + text)  # (a Croc inside: under it)
            if golden:
                name.setObjectName("croc-golden")
            self.grid.addWidget(art, row, 0)
            self.grid.addWidget(name, row, 1)
            if note:
                self.grid.addWidget(self._note(note), row, 2)
        self.grid.activate()  # (lay the new rows out now: sizing before that kept the last Croc's size, or none)
        self.adjustSize()

    @staticmethod
    def _note(text):
        label = QLabel(text)
        label.setObjectName("croc-note")
        return label


def _art(content_id):
    from sbbtracker.windows.board_comps import cached_pixmap
    return cached_pixmap(asset_utils.get_card_path(content_id))


class CrocHover(QObject):
    """
    Watches the mouse over your board and hand slots that hold a Croc, and shows what it holds beside it. Runs on the
    GUI thread on a timer, only while you have a Croc in the shop. `outline`: draw every slot's area (to check them
    against the game: tools/croc_hover_preview.py).
    """
    INTERVAL_MS = 100

    def __init__(self, parent: QWidget, outline=False):
        super().__init__(parent)
        self.area = parent  # the overlay's widget, which covers the game
        self.popup = CrocPopup(parent)
        self.crocs = {}  # (zone, slot) -> what it holds, or None when unknown
        self.size = QSize(0, 0)
        self.hovered = None
        self.outlines = {}
        if outline:
            for key in [('Char', slot) for slot in range(7)] + [('Hand', slot) for slot in range(4)]:
                frame = QFrame(parent)
                frame.setAttribute(Qt.WA_TransparentForMouseEvents)
                frame.setStyleSheet(f"border: 2px dashed {theme.ACCENT}; background: transparent;")
                self.outlines[key] = frame
        self.timer = QTimer(self)
        self.timer.setInterval(self.INTERVAL_MS)
        self.timer.timeout.connect(self.poll)

    def set_crocs(self, crocs: dict):
        self.crocs = dict(crocs or {})
        if self.hovered is not None:
            self._show(self.hovered if self.hovered in self.crocs else None)
        if self.crocs and not self.timer.isActive():
            self.timer.start()
        elif not self.crocs and self.timer.isActive():
            self.timer.stop()

    def place(self, size: QSize, px_scale: float):
        """The game's size changed (or was first known)."""
        self.size = QSize(size)
        self.popup.restyle(px_scale)
        for (zone, slot), frame in self.outlines.items():
            frame.setGeometry(slot_rect(self.size, zone, slot))
            frame.setVisible(True)
            frame.raise_()
        if self.hovered is not None:
            self._show(self.hovered)

    def slot_at(self, point: QPoint):
        if self.size.height() <= 0:
            return None
        for key in self.crocs:
            if slot_rect(self.size, *key).contains(point):
                return key
        return None

    def poll(self):
        key = self.slot_at(self.area.mapFromGlobal(QCursor.pos()))
        if key != self.hovered:
            self._show(key)

    def _show(self, key):
        self.hovered = key
        if key is None or key not in self.crocs:
            self.hovered = None
            self.popup.setVisible(False)
            return
        # Hidden while its rows are rebuilt: rows added to a shown popup weren't laid out, so moving straight from
        # one Croc to the next showed an empty sliver until the mouse left and came back
        self.popup.setVisible(False)
        self.popup.show_held(self.crocs[key])
        card = slot_rect(self.size, *key)
        popup = self.popup.sizeHint()
        gap = max(4, round(card.width() * 0.08))
        x = card.left() - gap - popup.width()  # (beside the card: left of it, or right where there's no room)
        if x < 0:
            x = card.right() + gap
        y = card.center().y() - popup.height() // 2
        y = max(0, min(y, self.size.height() - popup.height()))
        self.popup.move(x, y)
        self.popup.setVisible(True)
        self.popup.raise_()
