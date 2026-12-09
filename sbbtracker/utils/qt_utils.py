from PySide6.QtCore import QEvent, QObject, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QComboBox, QMessageBox, QStyle, QWidget

from sbbtracker.languages import tr


class FitComboBox(QComboBox):
    """A combo box whose drop-down list is as wide as its longest entry. Qt makes the list only as wide as the box,
    and with the theme's padding, entries longer than the box ("Since revival", "Last 30 days") were cut off."""

    def showPopup(self):
        view = self.view()
        view.ensurePolished()
        # The popup's item delegate measures only the item's margins and check-mark column, not its text (with the
        # theme, 44 px for any entry), so add the widest text to it. If Qt ever counts the text too, the list is just
        # a little wider than needed.
        metrics = view.fontMetrics()
        text = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        scroll_bar = self.style().pixelMetric(QStyle.PM_ScrollBarExtent) if self.count() > self.maxVisibleItems() else 0
        view.setMinimumWidth(view.sizeHintForColumn(0) + text + 2 * view.frameWidth() + scroll_bar + 8)
        super().showPopup()


def open_url(parent, url_string: str):
    url = QUrl(url_string)
    if not QDesktopServices.openUrl(url):
        QMessageBox.warning(parent, tr('Open Url'), tr('Could not open url'))

class ScreenFollower(QObject):
    """
    Works around a bug in Qt 6.2 on Windows: a window moved to a monitor with another display scaling by Windows
    itself (Win+Shift+Arrow, for one) stays drawn at the old monitor's scale. Moved from a 150% monitor to a 100%
    one, the tracker was half again too large and couldn't be made smaller. After each move of a window, this
    checks which monitor it is really on and tells Qt. Install it on the application.
    """

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Move and isinstance(watched, QWidget) and watched.isWindow():
            QTimer.singleShot(0, lambda: follow_screen(watched))
        return False


def follow_screen(widget):
    try:
        import win32api
        import win32gui
        handle = widget.windowHandle()
        if handle is None or not widget.isVisible():
            return
        left, top, right, bottom = win32gui.GetWindowRect(int(widget.winId()))
        monitor = win32api.MonitorFromPoint(((left + right) // 2, (top + bottom) // 2), 2)  # 2: the nearest
        origin = win32api.GetMonitorInfo(monitor)["Monitor"][:2]
    except Exception:
        return  # not on Windows, or the window is gone
    # Qt keeps each monitor's top-left corner where Windows has it
    screen = next((s for s in QGuiApplication.screens() if s.geometry().topLeft().toTuple() == tuple(origin)), None)
    if screen is None or screen == handle.screen():
        return
    size = widget.size()
    handle.setScreen(screen)
    # Qt now has the right scale but the window still has the old monitor's size on screen: resize to apply it
    widget.resize(size.width() + 1, size.height())
    widget.resize(size)


def keep_on_screen(widget):
    """Fit a window whose saved place is off every monitor, or too large for its monitor, back on it."""
    screen = QGuiApplication.screenAt(widget.frameGeometry().center()) or QGuiApplication.primaryScreen()
    if screen is None:
        return
    available = screen.availableGeometry()
    frame = widget.frameGeometry()
    extra_w, extra_h = frame.width() - widget.width(), frame.height() - widget.height()
    width = max(widget.minimumWidth(), min(widget.width(), available.width() - extra_w))
    height = max(widget.minimumHeight(), min(widget.height(), available.height() - extra_h))
    if (width, height) != (widget.width(), widget.height()):
        widget.resize(width, height)
    x = max(available.left(), min(widget.x(), available.right() + 1 - width - extra_w))
    y = max(available.top(), min(widget.y(), available.bottom() + 1 - height - extra_h))
    if (x, y) != (widget.x(), widget.y()):
        widget.move(x, y)
