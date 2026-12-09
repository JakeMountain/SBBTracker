import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from sbbtracker import settings
from sbbtracker.windows.overlays import MovableButton


def send(widget, kind, local: QPoint, buttons):
    point = QPointF(local)
    event = QMouseEvent(kind, point, QPointF(widget.mapToGlobal(local)), Qt.LeftButton, buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


class MovableButtonTest(unittest.TestCase):
    """The overlay's Show/Hide Tracker button can be dragged off the game's roll button, and still clicks."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.lock = settings.get(settings.lock_overlay)
        settings.set_(settings.lock_overlay, False)
        self.parent = QWidget()
        self.parent.resize(600, 400)
        self.button = MovableButton("Show Tracker", self.parent, settings.show_tracker_button_position)
        self.button.move(40, 40)
        self.clicks = 0
        self.button.clicked.connect(self.count)
        self.parent.show()

    def tearDown(self):
        settings.set_(settings.lock_overlay, self.lock)
        self.parent.close()

    def count(self):
        self.clicks += 1

    def press_move_release(self, offset: QPoint):
        start = QPoint(5, 5)
        send(self.button, QEvent.MouseButtonPress, start, Qt.LeftButton)
        if offset != QPoint(0, 0):
            send(self.button, QEvent.MouseMove, start + offset, Qt.LeftButton)
        # (a dragged button has moved with the cursor, so the release is back at `start` in its coordinates)
        send(self.button, QEvent.MouseButtonRelease, start, Qt.NoButton)

    def test_a_click_still_clicks(self):
        self.press_move_release(QPoint(0, 0))
        self.assertEqual(self.clicks, 1)
        self.assertEqual(self.button.pos(), QPoint(40, 40))

    def test_a_drag_moves_it_and_keeps_the_spot_without_clicking(self):
        self.press_move_release(QPoint(100, 150))
        self.assertEqual(self.clicks, 0)
        self.assertEqual(self.button.pos(), QPoint(140, 190))
        self.assertEqual(tuple(settings.get(settings.show_tracker_button_position)), (140, 190))

    def test_a_locked_overlay_doesnt_move(self):
        settings.set_(settings.lock_overlay, True)
        self.press_move_release(QPoint(100, 150))
        self.assertEqual(self.button.pos(), QPoint(40, 40))
