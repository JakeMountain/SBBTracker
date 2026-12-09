"""The tracker's look: qt_material's dark teal, calmed down.

qt_material makes everything loud: every button an outlined teal slab in capitals, every tab and column header
shouting, heavy rows, a bright green scrollbar. This keeps its colours and fonts and changes the hierarchy:

* buttons are quiet by default; the teal fill is for the one action that matters (a dialog's default button);
  a flat button (the Replay buttons in a table) is teal text only
* sentence case instead of capitals, so column headers and tabs aren't cut off
* one accent colour, used for "where you are" (the selected tab) and "do this" (the default button)
* neutral scrollbars, tighter table rows, subtle separators instead of grid boxes
"""

ACCENT = "#1de9b6"
BASE = "#31363b"       # the window
DEEP = "#232629"       # wells: table headers, inputs
RAISED = "#3a4147"     # buttons
LINE = "#454d54"       # hairlines
MUTED = "#90a4ae"      # secondary text
TEXT = "#eceff1"
SOFT_TEXT = "#cfd8dc"

STYLESHEET = f"""
QToolTip {{
  color: {TEXT}; background-color: {DEEP}; border: 1px solid {LINE}; padding: 4px 6px;
}}

/* tabs */
QTabBar {{ text-transform: none; font-weight: 500; font-size: 14px; }}
QTabBar::tab {{ color: {MUTED}; border: 0px; border-bottom: 2px solid transparent; padding: 0 14px; height: 34px; }}
QTabBar::tab:hover {{ color: {TEXT}; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected, QTabBar::tab:top:selected {{ color: {ACCENT}; border-bottom: 2px solid {ACCENT}; }}

/* buttons: quiet by default, filled teal for a dialog's default button, teal text when flat */
QPushButton {{
  text-transform: none; font-weight: 500; height: 30px; padding: 0 14px;
  color: {TEXT}; background-color: {RAISED}; border: 1px solid {LINE}; border-radius: 6px;
}}
QPushButton:hover {{ background-color: #444c53; border-color: #5b656d; }}
QPushButton:pressed {{ background-color: {DEEP}; color: {TEXT}; }}
QPushButton:focus {{ background-color: {RAISED}; border-color: {ACCENT}; }}
QPushButton:focus:hover {{ background-color: #444c53; }}
QPushButton:checked {{ color: {BASE}; background-color: {ACCENT}; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #6b767d; background-color: transparent; border: 1px solid #3e454b; }}
QPushButton:default {{ color: {BASE}; background-color: {ACCENT}; border-color: {ACCENT}; font-weight: bold; }}
QPushButton:default:hover, QPushButton:default:focus {{ background-color: #4df0c8; border-color: #4df0c8; }}
QPushButton:default:pressed {{ background-color: #17c79b; color: {BASE}; }}
QPushButton:flat {{ color: {ACCENT}; background-color: transparent; border: none; padding: 0 10px; }}
QPushButton:flat:hover {{ background-color: rgba(29, 233, 182, 0.12); }}
QPushButton:flat:pressed {{ background-color: rgba(29, 233, 182, 0.2); color: {ACCENT}; }}
QPushButton:flat:focus {{ background-color: transparent; border: none; }}
QPushButton:flat:disabled {{ color: #6b767d; background-color: transparent; border: none; }}

/* tables: hairlines, compact rows, a header that reads as a label rather than a button */
QTableView {{ background-color: {BASE}; border: 1px solid {LINE}; border-radius: 6px; gridline-color: transparent; }}
QTableView::item {{ padding: 2px 8px; min-height: 26px; border-bottom: 1px solid #3b4249; }}
QTableView::item:selected, QTableView::item:selected:focus {{
  background-color: rgba(29, 233, 182, 0.14); color: {TEXT}; }}
QTableView:focus {{ selection-background-color: rgba(29, 233, 182, 0.14); }}
QHeaderView::section {{
  text-transform: none; font-size: 12px; font-weight: 500; color: {MUTED}; background-color: {DEEP};
  padding: 0 8px; height: 30px; border: none; border-bottom: 1px solid {LINE}; text-align: left;
}}
QHeaderView::section:vertical {{ color: #6b767d; padding: 0 6px; border-bottom: 1px solid #3b4249; }}
QTableCornerButton::section {{ background-color: {DEEP}; border: none; border-bottom: 1px solid {LINE}; }}

/* inputs */
QComboBox, QLineEdit {{
  height: 30px; padding-left: 10px; background-color: {DEEP}; color: {TEXT};
  border: 1px solid {LINE}; border-radius: 6px;
}}
QComboBox:hover, QLineEdit:hover {{ border-color: #5b656d; }}
QComboBox:focus, QLineEdit:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ border: 1px solid {LINE}; border-radius: 4px; }}

/* scrollbars: neutral, slim, only teal on grab */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: rgba(255, 255, 255, 0.16); border-radius: 4px; }}
QScrollBar::handle:vertical {{ min-height: 28px; margin: 2px; }}
QScrollBar::handle:horizontal {{ min-width: 28px; margin: 2px; }}
QScrollBar::handle:hover {{ background: rgba(255, 255, 255, 0.3); }}
QScrollBar::handle:pressed {{ background: {ACCENT}; }}

/* the little text on top of things */
QToolBar {{ border: none; spacing: 4px; }}
QMessageBox {{ background-color: {BASE}; }}
QMessageBox QLabel {{ color: {SOFT_TEXT}; }}
QMessageBox QPushButton, QDialogButtonBox QPushButton {{ min-width: 76px; }}
"""


def apply(app):
    """Add the tracker's adjustments on top of an applied qt_material stylesheet."""
    app.setStyleSheet(app.styleSheet() + STYLESHEET)
