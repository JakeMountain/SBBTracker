"""
Make the XP orb images (assets/xp_orb_0.png ... xp_orb_3.png) from assets/xp_orb.png: the first N ring segments
stay green and the rest are darkened, like the game's XP orb with N points of experience. The tracker draws these
ready-made files; rerun this only if xp_orb.png changes.

    venv/Scripts/python tools/make_xp_orbs.py
"""
import math
from pathlib import Path

from PySide6.QtGui import QColor, QGuiApplication, QImage

ASSETS = Path(__file__).resolve().parents[1].joinpath("assets")
SEGMENTS = 3
# Where each of the three ring segments in xp_orb.png ends, in degrees clockwise from 12 o'clock (the gaps between
# them are at about 0, 116 and 243)
SEGMENT_ENDS = (116, 243, 360)


def make_orb(source: QImage, lit: int) -> QImage:
    """`source` with its first `lit` ring segments green and the rest a neutral dark grey."""
    image = source.convertToFormat(QImage.Format_ARGB32)
    # Find the ring from its clearly green pixels: it isn't exactly centred in the image
    green = [(x, y) for y in range(image.height()) for x in range(image.width())
             if (c := image.pixelColor(x, y)).alpha() > 0 and c.green() > c.red() + 30 and c.green() > c.blue() + 80]
    cx = sum(x for x, _ in green) / len(green)
    cy = sum(y for _, y in green) / len(green)
    radii = [math.hypot(x - cx, y - cy) for x, y in green]
    inner, outer = min(radii) - 1.5, max(radii) + 2.5  # with the segments' dark olive outline
    for y in range(image.height()):
        for x in range(image.width()):
            if not inner <= math.hypot(x - cx, y - cy) <= outer:
                continue  # the silver centre and the frame stay as they are
            angle = math.degrees(math.atan2(x - cx, cy - y)) % 360
            if next(i for i, end in enumerate(SEGMENT_ENDS) if angle < end) < lit:
                continue
            c = image.pixelColor(x, y)
            if c.alpha() == 0 or c.green() < c.red() - 12:
                continue  # the brown frame showing between the ring's edges
            # Take the tint out in proportion to how green the pixel is, so bright green, its soft edges and the
            # dark olive outline all end up the same neutral dark grey with no fringe
            greenness = min(max((c.green() - c.blue() - 10) / 60, 0), 1)
            v = int((c.red() + c.green() + c.blue()) / 3 * (1 - 0.65 * greenness))
            image.setPixelColor(x, y, QColor(v, v, v, c.alpha()))
    return image


def main():
    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    source = QImage(str(ASSETS / "xp_orb.png"))
    for lit in range(SEGMENTS + 1):
        target = ASSETS / f"xp_orb_{lit}.png"
        make_orb(source, lit).save(str(target))
        print(target)


if __name__ == "__main__":
    main()
