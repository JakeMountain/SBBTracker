"""
The account selector by the Settings button, the window that combines accounts, and the bar that asks whether an
account from before the shutdown is yours too (sbbtracker/accounts.py). None of it shows with a single account.
"""
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from sbbtracker import accounts
from sbbtracker.languages import tr
from sbbtracker.utils.qt_utils import FitComboBox

COMBINE = "combine"  # the data of the selector's last entry


def month(day: str) -> str:
    try:
        return date.fromisoformat(day).strftime("%b %Y")
    except ValueError:
        return day


def details(group: accounts.Group) -> str:
    """'1 game, Apr 2023'"""
    games = tr("1 game") if group.games == 1 else tr("{0} games").format(group.games)
    first, last = month(group.first), month(group.last)
    return f"{games}, {first}" + (f" – {last}" if last != first else "")


def unmatched_note(df) -> str:
    count = accounts.unmatched(df)
    if not count:
        return ""
    if count == 1:
        return tr("1 older game couldn't be matched to an account. It counts under All accounts.")
    return tr("{0} older games couldn't be matched to an account. They count under All accounts.").format(count)


class AccountPicker(FitComboBox):
    chosen = Signal()
    combine_asked = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedWidth(150)  # (as narrow as it can be: it takes its room from the tabs; the list opens wider)
        self.activated.connect(self._activated)

    def reload(self, df) -> bool:
        """List the accounts in the history. Returns whether there is anything to pick: two accounts or more, combined
        or not (combined ones can be separated again from here)."""
        found = accounts.groups(df)
        ids = accounts.chosen_ids(df)
        self.blockSignals(True)
        self.clear()
        self.addItem(tr("All accounts"), "")
        for group in found:
            self.addItem(group.name, group.key)
            self.setItemData(self.count() - 1, details(group), Qt.ToolTipRole)
            if ids is not None and group.key in ids:
                self.setCurrentIndex(self.count() - 1)
        self.insertSeparator(self.count())
        self.addItem(tr("Combine accounts…"), COMBINE)
        self.blockSignals(False)
        self._shown = self.currentIndex()
        self.setToolTip("\n".join(filter(None, (tr("Whose games the stats show"), unmatched_note(df)))))
        return sum(len(group.ids) for group in found) > 1

    def _activated(self, index):
        if self.itemData(index) == COMBINE:
            self.setCurrentIndex(self._shown)  # (it's an action, not a choice)
            self.combine_asked.emit()
            return
        self._shown = index
        accounts.choose(self.itemData(index))
        self.chosen.emit()


class CombineDialog(QDialog):
    """Tick the accounts that belong together. What is combined can be separated here too."""
    changed = Signal()

    def __init__(self, parent, player_stats):
        super().__init__(parent)
        self.player_stats = player_stats
        self.setWindowTitle(tr("Combine accounts"))
        self.setMinimumWidth(620)  # (two combined names, their games and dates, and Separate, on a row)
        layout = QVBoxLayout(self)
        text = QLabel(tr("Tick the accounts that belong together. Their games then count as one account's. "
                         "You can separate them again at any time."))
        text.setWordWrap(True)
        layout.addWidget(text)
        self.rows_widget = None
        self.rows_layout = QVBoxLayout()
        layout.addLayout(self.rows_layout)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #aab2ba;")
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        self.combine_button = QPushButton(tr("Combine"))
        self.combine_button.clicked.connect(self.combine)
        close_button = QPushButton(tr("Close"))
        close_button.clicked.connect(self.accept)
        buttons.addStretch()
        buttons.addWidget(self.combine_button)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        self.show_accounts()

    def show_accounts(self):
        if self.rows_widget is not None:
            self.rows_widget.hide()
            self.rows_widget.deleteLater()
        self.rows_widget = QWidget()
        grid = QGridLayout(self.rows_widget)
        grid.setContentsMargins(0, 8, 0, 8)
        grid.setColumnStretch(1, 1)
        self.boxes = []  # (checkbox, group)
        self.separate_buttons = []
        found = accounts.groups(self.player_stats.df)
        for row, group in enumerate(found):
            box = QCheckBox(group.name)
            box.setToolTip("\n".join(accounts.name_of(account) for account in group.ids))
            box.toggled.connect(self.update_button)
            grid.addWidget(box, row, 0)
            grid.addWidget(QLabel(details(group)), row, 1)
            self.boxes.append((box, group))
            if len(group.ids) > 1:
                button = QPushButton(tr("Separate"))
                button.clicked.connect(lambda _=False, group=group: self.separate(group))
                grid.addWidget(button, row, 2)
                self.separate_buttons.append(button)
        self.rows_layout.addWidget(self.rows_widget)
        self.note.setText(unmatched_note(self.player_stats.df))
        self.note.setVisible(bool(self.note.text()))
        self.update_button()
        self.adjustSize()

    def ticked(self) -> list:
        return [group for box, group in self.boxes if box.isChecked()]

    def update_button(self):
        self.combine_button.setEnabled(len(self.ticked()) > 1)

    def combine(self):
        accounts.combine(account for group in self.ticked() for account in group.ids)
        self.show_accounts()
        self.changed.emit()

    def separate(self, group):
        accounts.separate(group.ids)
        self.show_accounts()
        self.changed.emit()


class OldAccountBar(QFrame):
    """'Is Mountain0323 (1 game, Apr 2023) also you?', asked once, above the tabs. (Not a tool bar: in a narrow window
    that hides its last buttons, here the answers, behind an arrow.)"""
    answered = Signal(bool)

    def __init__(self, parent, color, text_color):
        super().__init__(parent)
        self.setObjectName("oldAccountBar")
        self.setStyleSheet(f"#oldAccountBar {{ background: {color}; border: none; }}"
                           f"QLabel {{ color: {text_color}; background: transparent; }}"
                           f"QPushButton {{ color: {text_color}; background: transparent; border: 1px solid {text_color}; }}")
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.yes_button = QPushButton(tr("Yes, combine them"))
        self.yes_button.clicked.connect(lambda: self.answered.emit(True))
        self.no_button = QPushButton(tr("No, keep them apart"))
        self.no_button.clicked.connect(lambda: self.answered.emit(False))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.yes_button)
        layout.addWidget(self.no_button)
        self.hide()

    def ask(self, df):
        question = accounts.old_account_question(df)
        if question:
            old, new = question
            self.label.setText(tr("Is {0} ({1}) also you, {2}?").format(old.name, details(old), new.name))
        self.setVisible(question is not None)
