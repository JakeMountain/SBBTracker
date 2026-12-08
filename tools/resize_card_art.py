"""
Make the tracker's card images (cards/<card id>.png) from the game's full-size card art: masked, bordered and
scaled the way the board view draws them. This is how the original tracker made cards/. The art itself is
Good Luck Games' and isn't in the repo.

    venv/Scripts/python tools/resize_card_art.py "path/to/All SBB ART" cards
Needs opencv-python (pip install opencv-python; the tracker itself doesn't use it). Files are named by card id
(SBB_CHARACTER_MEDUSA.png ...); a "Card art - " prefix is dropped.
"""
import argparse
import os
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1].joinpath("assets")


def resize(source: Path, target: Path):
    import cv2
    target.mkdir(parents=True, exist_ok=True)
    for item in os.listdir(source):
        if not source.joinpath(item).is_file():
            continue
        f, _ = os.path.splitext(source.joinpath(item))
        image = cv2.imread(f + '.png', cv2.IMWRITE_PNG_STRATEGY_RLE)
        if "_HERO_" in item:
            scale = 15
            mask = cv2.imread(str(ASSETS / 'hero_mask.png'), cv2.COLOR_BGR2RGB)
            border = cv2.imread(str(ASSETS / 'hero_portrait.png'), cv2.IMREAD_UNCHANGED)
        elif "_TREASURE_" in item:
            scale = 7.7
            mask = cv2.imread(str(ASSETS / 'treasure_mask.png'), cv2.COLOR_BGR2RGB)
            border = cv2.imread(str(ASSETS / 'treasure_portrait.png'), cv2.IMREAD_UNCHANGED)
        elif "_SPELL_" in item:
            scale = 6
            mask = cv2.imread(str(ASSETS / 'spell_mask.png'), cv2.COLOR_BGR2RGB)
            border = cv2.imread(str(ASSETS / 'spell_border.png'), cv2.IMREAD_UNCHANGED)
        else:
            border = None
            scale = 10
            mask = cv2.imread(str(ASSETS / 'art_mask.png'), cv2.IMWRITE_PNG_STRATEGY_RLE)

        # the art at the mask's size, masked, with a transparent background
        if image.shape != mask.shape:
            image = cv2.resize(image, (int(mask.shape[1]), int(mask.shape[0])), interpolation=cv2.INTER_AREA)
        result = cv2.bitwise_and(image, mask)
        _, alpha = cv2.threshold(cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY), 0, 255, cv2.THRESH_BINARY)
        b, g, r = cv2.split(result)
        result = cv2.merge([b, g, r, alpha], 4)

        if "TREASURE" in item:
            crop_img = result[300:2100, 90:1930]
        elif "_CHARACTER_" not in item:
            crop_img = result[2:2045, 2:2045]
        else:
            crop_img = result[2:2045, 219:1836]

        dim = (int(crop_img.shape[1] * scale / 100), int(crop_img.shape[0] * scale / 100))
        resized = cv2.resize(crop_img, dim, interpolation=cv2.INTER_AREA)

        if "_HERO_" in item:
            resized = cv2.add(border, cv2.copyMakeBorder(resized, 40, 4, 20, 19, cv2.BORDER_CONSTANT))
        elif "_TREASURE_" in item:
            resized = cv2.add(border, cv2.copyMakeBorder(resized, 22, 4, 13, 13, cv2.BORDER_CONSTANT))
        elif "_SPELL_" in item:
            resized = cv2.add(border, cv2.copyMakeBorder(resized, 19, 19, 27, 26, cv2.BORDER_CONSTANT))

        cv2.imwrite(str(target / item.replace("Card art - ", "")), resized)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    resize(args.source, args.target)
