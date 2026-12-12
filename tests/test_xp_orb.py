"""The XP orb shows the level as its number and the experience as lit ring segments, like the game's orb."""
import tests  # noqa: F401  (isolates APPDATA first)

import math
import unittest

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker.windows import board_comps  # noqa: E402


def green_pixels(pixmap):
    image = pixmap.toImage()
    return [(x, y) for y in range(image.height()) for x in range(image.width())
            if (c := image.pixelColor(x, y)).alpha() > 0 and c.green() > c.red() + 15 and c.green() > c.blue() + 30]


def lit_segments(pixmap):
    """How many green pixels each of the orb's three ring segments has."""
    # the ring's centre, from the full orb (a partly lit ring's green pixels aren't centred on it)
    full = green_pixels(board_comps.xp_orb_pixmap(board_comps.XP_PER_LEVEL))
    cx = sum(x for x, _ in full) / len(full)
    cy = sum(y for _, y in full) / len(full)
    counts = [0, 0, 0]
    for x, y in green_pixels(pixmap):
        angle = math.degrees(math.atan2(x - cx, cy - y)) % 360
        counts[next(i for i, end in enumerate(board_comps.XP_ORB_SEGMENT_ENDS) if angle < end)] += 1
    return counts


class XpOrbTest(unittest.TestCase):
    def test_the_number_is_the_level_and_the_segments_the_experience(self):
        self.assertEqual(board_comps.xp_orb_state("2.0"), ("2", 0))
        self.assertEqual(board_comps.xp_orb_state("2.1"), ("2", 1))
        self.assertEqual(board_comps.xp_orb_state("4.2"), ("4", 2))

    def test_the_top_level_is_full(self):
        self.assertEqual(board_comps.xp_orb_state("6.0"), ("6", 3))

    def test_odd_values_dont_break_it(self):
        self.assertEqual(board_comps.xp_orb_state("3.7"), ("3", 3))
        self.assertEqual(board_comps.xp_orb_state("3.-1"), ("3", 0))
        self.assertEqual(board_comps.xp_orb_state("3"), ("3", 0))
        self.assertEqual(board_comps.xp_orb_state("?"), ("?", 0))

    def test_segments_light_clockwise_from_the_top(self):
        for lit in range(4):
            counts = lit_segments(board_comps.xp_orb_pixmap(lit))
            for segment, count in enumerate(counts):
                if segment < lit:
                    self.assertGreater(count, 100, f"segment {segment} should be lit with {lit} lit: {counts}")
                else:
                    self.assertEqual(count, 0, f"segment {segment} should be dark with {lit} lit: {counts}")

    def test_no_green_fringe_left_on_dark_segments(self):
        # the segments' soft edges and dark olive outline must go grey too, not just their bright green middle
        full = green_pixels(board_comps.xp_orb_pixmap(board_comps.XP_PER_LEVEL))
        cx = sum(x for x, _ in full) / len(full)
        cy = sum(y for _, y in full) / len(full)
        radii = [math.hypot(x - cx, y - cy) for x, y in full]
        image = board_comps.xp_orb_pixmap(0).toImage()
        tinted = [(x, y) for y in range(image.height()) for x in range(image.width())
                  if min(radii) <= math.hypot(x - cx, y - cy) <= max(radii) + 2
                  and (c := image.pixelColor(x, y)).alpha() > 0
                  and c.green() > c.blue() + 20 and c.green() >= c.red() - 12]
        self.assertEqual(tinted, [])

    def test_draws_on_a_board(self):
        board = board_comps.BoardComp(None)
        image = QImage(300, 300, QImage.Format_ARGB32)
        image.fill(QColor("black"))
        painter = QPainter(image)
        for xp in ("2.1", "6.0", "?"):
            board.draw_xp(painter, (10, 10), xp)
        painter.end()


if __name__ == "__main__":
    unittest.main()
