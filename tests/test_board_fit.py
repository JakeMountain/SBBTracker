"""The main window's boards scale with the window: it can be made smaller, and a larger window shows a larger board."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker.windows import board_comps  # noqa: E402


class BoardFitTest(unittest.TestCase):
    def board(self, width, height):
        board = board_comps.BoardComp(None)
        board.fit_to_size = True
        board.resize(width, height)
        return board

    def test_the_whole_board_fits_any_size(self):
        for size in ((600, 400), (1290, 665), (1000, 900), (2400, 700)):
            board = self.board(*size)
            scale = board.fit_scale()
            self.assertLessEqual(board_comps.BOARD_SIZE.width() * scale, size[0] + 0.5)
            self.assertLessEqual(board_comps.BOARD_SIZE.height() * scale, size[1] + 0.5)

    def test_a_larger_window_shows_a_larger_board(self):
        self.assertLess(self.board(800, 450).fit_scale(), self.board(1600, 900).fit_scale())
        self.assertAlmostEqual(self.board(1290, 665).fit_scale(), 1)

    def test_not_blown_up_past_the_art(self):
        self.assertEqual(self.board(5000, 3000).fit_scale(), board_comps.MAX_FIT_SCALE)

    def test_the_overlay_boards_keep_their_own_scale(self):
        board = board_comps.BoardComp(None)
        self.assertFalse(board.fit_to_size)


if __name__ == "__main__":
    unittest.main()
