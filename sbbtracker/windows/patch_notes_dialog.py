"""The "what's new" window: the release notes (GitHub markdown) laid out to be read, not dumped in a message box."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from sbbtracker import updater
from sbbtracker.languages import tr
from sbbtracker.utils import asset_utils
from sbbtracker.windows import theme

# (Qt's markdown reader keeps headings and emphasis; this styles them. Only what it understands: no margins on h3.)
NOTES_CSS = f"""
body {{ color: {theme.SOFT_TEXT}; font-size: 14px; }}
h1, h2, h3 {{ color: {theme.ACCENT}; font-size: 15px; font-weight: bold; }}
b, strong {{ color: {theme.TEXT}; }}
code {{ color: {theme.ACCENT}; background-color: {theme.DEEP}; }}
a {{ color: {theme.ACCENT}; }}
"""


def tidy(markdown: str) -> str:
    """The notes as markdown Qt lays out well: bullet lists tight, blank runs collapsed."""
    lines = [line.rstrip() for line in markdown.replace("\r\n", "\n").split("\n")]
    out = []
    for line in lines:
        if not line and (not out or not out[-1]):
            continue  # (no leading blank, no double blanks)
        out.append(line)
    # a bullet list item per paragraph is one list in markdown, not one list per blank line
    tight = []
    for i, line in enumerate(out):
        if not line and 0 < i < len(out) - 1 and out[i - 1].startswith("- ") and out[i + 1].startswith("- "):
            continue
        tight.append(line)
    return "\n".join(tight).strip()


class PatchNotesDialog(QDialog):
    def __init__(self, parent, notes: str):
        super().__init__(parent)
        self.setWindowTitle(tr("Patch Notes"))
        self.setWindowIcon(QIcon(asset_utils.get_asset("icon.png")))
        self.resize(640, 680)
        self.setMinimumSize(420, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame()
        header.setStyleSheet(f"QFrame#notes-header {{ background-color: {theme.DEEP}; "
                             f"border-bottom: 1px solid {theme.LINE}; }}")
        header.setObjectName("notes-header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(24, 18, 24, 16)
        title = QLabel(tr("What's new"))
        title.setStyleSheet(f"font-size: 22px; font-weight: bold; color: {theme.TEXT};")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        root.addWidget(header)

        self.browser = QTextBrowser()
        self.browser.setFrameShape(QFrame.NoFrame)
        self.browser.setOpenExternalLinks(True)
        self.browser.setStyleSheet((f"QTextBrowser {{ background-color: {theme.BASE}; color: {theme.SOFT_TEXT}; border: none; "
                                   "padding: 8px 24px 8px 24px; font-family: 'Segoe UI', Roboto; }"))
        self.browser.document().setDefaultStyleSheet(NOTES_CSS)
        self.browser.document().setDocumentMargin(10)
        self.browser.document().setIndentWidth(18)
        self.browser.setMarkdown(tidy(notes))
        root.addWidget(self.browser, 1)

        footer = QFrame()
        footer.setStyleSheet(f"QFrame#notes-footer {{ background-color: {theme.BASE}; "
                             f"border-top: 1px solid {theme.LINE}; }}")
        footer.setObjectName("notes-footer")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(24, 12, 24, 12)
        releases = QPushButton(tr("All releases"))
        releases.setFlat(True)
        releases.setCursor(Qt.PointingHandCursor)
        releases.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl(f"https://github.com/{updater.GITHUB_REPO}/releases")))
        ok = QPushButton(tr("OK"))
        ok.setDefault(True)
        ok.setMinimumWidth(90)
        ok.clicked.connect(self.accept)
        footer_layout.addWidget(releases)
        footer_layout.addStretch(1)
        footer_layout.addWidget(ok)
        root.addWidget(footer)
