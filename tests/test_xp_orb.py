"""The XP orb shows the level as its number and the experience as lit ring segments, like the game's orb."""
import tests  # noqa: F401  (isolates APPDATA first)

import importlib.util
import math
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from sbbtracker.utils import asset_utils  # noqa: E402
from sbbtracker.windows import board_comps  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_xp_orbs", Path(__file__).resolve().parents[1] / "tools" / "make_xp_orbs.py")
make_xp_orbs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_xp_orbs)


def green_pixels(pixmap):
    image = pixmap.toImage()
    return [(x, y) for y in range(image.height()) for x in range(image.width())
            if (c := image.pixelColor(x, y)).alpha() > 0 and c.green() > c.red() + 15 and c.green() > c.blue() + 30]


def ring_geometry():
    """The ring's centre and radii, from the full orb (a partly lit ring's green pixels aren't centred on it)."""
    full = green_pixels(board_comps.xp_orb_pixmap(board_comps.XP_PER_LEVEL))
    cx = sum(x for x, _ in full) / len(full)
    cy = sum(y for _, y in full) / len(full)
    radii = [math.hypot(x - cx, y - cy) for x, y in full]
    return cx, cy, min(radii), max(radii)


def lit_segments(pixmap):
    """How many green pixels each of the orb's three ring segments has."""
    cx, cy, _, _ = ring_geometry()
    counts = [0, 0, 0]
    for x, y in green_pixels(pixmap):
        angle = math.degrees(math.atan2(x - cx, cy - y)) % 360
        counts[next(i for i, end in enumerate(make_xp_orbs.SEGMENT_ENDS) if angle < end)] += 1
    return counts


class XpOrbStateTest(unittest.TestCase):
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


class XpOrbImagesTest(unittest.TestCase):
    """The shipped assets/xp_orb_<lit>.png files."""

    def test_every_state_ships(self):
        for lit in range(board_comps.XP_PER_LEVEL + 1):
            self.assertFalse(board_comps.xp_orb_pixmap(lit).isNull(), f"xp_orb_{lit}.png is missing")

    def test_segments_light_clockwise_from_the_top(self):
        for lit in range(board_comps.XP_PER_LEVEL + 1):
            counts = lit_segments(board_comps.xp_orb_pixmap(lit))
            for segment, count in enumerate(counts):
                if segment < lit:
                    self.assertGreater(count, 100, f"segment {segment} should be lit with {lit} lit: {counts}")
                else:
                    self.assertEqual(count, 0, f"segment {segment} should be dark with {lit} lit: {counts}")

    def test_no_green_fringe_left_on_dark_segments(self):
        # the segments' soft edges and dark olive outline must go grey too, not just their bright green middle
        cx, cy, inner, outer = ring_geometry()
        image = board_comps.xp_orb_pixmap(0).toImage()
        tinted = [(x, y) for y in range(image.height()) for x in range(image.width())
                  if inner <= math.hypot(x - cx, y - cy) <= outer + 2
                  and (c := image.pixelColor(x, y)).alpha() > 0
                  and c.green() > c.blue() + 20 and c.green() >= c.red() - 12]
        self.assertEqual(tinted, [])

    def test_shipped_files_match_the_generator(self):
        # tools/make_xp_orbs.py made them from xp_orb.png: if either changes, rerun it
        source = QImage(asset_utils.get_asset("xp_orb.png"))
        for lit in range(board_comps.XP_PER_LEVEL + 1):
            # read as an image, not a pixmap: a pixmap premultiplies alpha and rounds the faint edge pixels
            shipped = QImage(asset_utils.get_asset(f"xp_orb_{lit}.png")).convertToFormat(QImage.Format_ARGB32)
            made = make_xp_orbs.make_orb(source, lit)
            self.assertEqual(made.size(), shipped.size())
            # pixels only: QImage's == also compares metadata such as the resolution PNG saving adds
            self.assertEqual(bytes(made.constBits()), bytes(shipped.constBits()),
                             f"xp_orb_{lit}.png is stale: run tools/make_xp_orbs.py")


class XpOrbDrawTest(unittest.TestCase):
    def draw(self, *xps):
        board = board_comps.BoardComp(None)
        image = QImage(300, 300, QImage.Format_ARGB32)
        image.fill(QColor("black"))
        painter = QPainter(image)
        try:
            for xp in xps:
                board.draw_xp(painter, (10, 10), xp)
        finally:
            painter.end()
        return image

    def test_draws_on_a_board(self):
        image = self.draw("2.1", "6.0", "?")
        painted = sum(image.pixelColor(x, y) != QColor("black") for y in range(0, 300, 5) for x in range(0, 300, 5))
        self.assertGreater(painted, 200)  # the 115 x 115 orb covers about 400 of these samples

    def test_a_missing_orb_image_draws_just_the_number(self):
        missing = Path(asset_utils.get_asset("")).joinpath("no_such_dir")
        with mock.patch.object(asset_utils, "get_asset", lambda name: str(missing / name)):
            self.assertTrue(board_comps.xp_orb_pixmap(2).isNull())
            self.draw("2.2", "6.0")  # no exception


if __name__ == "__main__":
    unittest.main()
