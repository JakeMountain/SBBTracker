"""
Reads the order of the hero portraits at the top of the game's window by matching each portrait against the hero
card art, so the overlay's hovers show the right player's board.

The log gives each player's place, but not how the game orders players on the same health. Neither more gold nor
seat order fits every tie seen in screenshots (issue #1, and a 2026-12-07 game with five players on 40), so the
tracker reads the order off the screen instead, and falls back to `order_places` when it can't.

Each hero's portrait is that hero's own crop of the card art (from 0.30 to 0.62 of the art's width, at different
positions), so the art is searched over a grid of crops, built once per hero in the background. Measured on two
screenshots with eight heroes: the right hero scores 0.77-0.98 and the best wrong one at most 0.70. A dead
player's portrait is a silhouette, which matches nothing: it keeps the log's order, which is right for the dead
(no two have the same place).
"""
import logging
import threading
from functools import lru_cache
from itertools import permutations

import numpy as np
from PIL import Image

from sbbtracker.utils import asset_utils

logger = logging.getLogger(__name__)

# Portrait strip geometry, as fractions of the game's client height (measured on a 2554x1317 client area): the
# portraits are 0.0936 * height apart, centered on the window. Only the picture inside each frame is used, which
# leaves out the frame, the highlight round the next opponent and the health bar.
SPACING = 0.0936
HALF_WIDTH = 0.32  # of the spacing
TOP, BOTTOM = 0.0106, 0.0684
STRIP_HEIGHT = 0.08

VEC_W, VEC_H = 16, 15
MIN_SCORE = 0.6  # a portrait matched below this isn't trusted
MIN_MARGIN = 0.1  # nor one whose hero barely beats the next best


def _vec(image):
    a = np.asarray(image.resize((VEC_W, VEC_H), Image.BILINEAR), dtype=np.float32).ravel()
    a -= a.mean()
    return a / (np.linalg.norm(a) + 1e-6)


# card path -> crops of that hero's art (rows of unit vectors). The full set for a hero is about 4 MB (34 MB for a
# game's eight heroes), so once a hero has been read with certainty only its best-matching crops are kept (KEEP_CROPS:
# about 0.2 MB), and a new game starts afresh (forget_art).
_banks = {}
_banks_lock = threading.Lock()
KEEP_CROPS = 64


def forget_art():
    with _banks_lock:
        _banks.clear()


def hero_bank(card_path: str):
    with _banks_lock:
        bank = _banks.get(card_path)
    if bank is None:
        bank = _build_bank(card_path)
        with _banks_lock:
            bank = _banks.setdefault(card_path, bank)
    return bank


def _narrow(card_path: str, portrait):
    """Keep the crops that match this hero's portrait best: the rest only ever matched worse."""
    with _banks_lock:
        bank = _banks.get(card_path)
        if bank is not None and len(bank) > KEEP_CROPS:
            best = np.argsort(bank @ portrait)[-KEEP_CROPS:]
            _banks[card_path] = bank[np.sort(best)]


def _build_bank(card_path: str):
    """Crops of the hero's card art over the range of zooms and positions the game's portraits use."""
    art = Image.open(card_path).convert('RGB')
    art = art.resize((art.width // 2, art.height // 2), Image.BILINEAR)
    aw, ah = art.size
    aspect = (BOTTOM - TOP) / (2 * HALF_WIDTH * SPACING)
    crops = []
    for s in np.arange(0.26, 0.70, 0.04):
        for x in np.arange(0.36, 0.65, 0.03):
            for y in np.arange(0.22, 0.62, 0.03):
                w = s * aw
                h = w * aspect
                box = (x * aw - w / 2, y * ah - h / 2, x * aw + w / 2, y * ah + h / 2)
                if box[0] < 0 or box[1] < 0 or box[2] > aw or box[3] > ah:
                    continue
                crops.append(_vec(art.crop(tuple(int(v) for v in box)).convert('RGB')))
    return np.stack(crops)


def portrait_vectors(strip: Image.Image, client_height: int, count: int = 8):
    width = strip.width
    step = client_height * SPACING
    out = []
    for i in range(count):
        cx = width / 2 + (i - (count - 1) / 2) * step
        box = (int(cx - HALF_WIDTH * step), int(TOP * client_height), int(cx + HALF_WIDTH * step),
               int(BOTTOM * client_height))
        out.append(_vec(strip.crop(box).convert('RGB')))
    return out


def score_matrix(strip, client_height, card_paths: list, count: int = None):
    """scores[slot][hero]: how well each of `count` portraits matches each hero's art."""
    portraits = portrait_vectors(strip, client_height, count or len(card_paths))
    banks = [hero_bank(path) for path in card_paths]
    return np.array([[float((bank @ portrait).max()) for bank in banks] for portrait in portraits])


def match_order(scores, players: list):
    """
    The portrait order (players, left to right) from the score matrix. A slot whose portrait doesn't match its hero
    well, and clearly better than any other hero, is None, unless it is the only one: then it is the player left
    over. None when no slot is certain.
    """
    n = len(players)
    if scores.shape != (n, n):
        return None
    perms = _permutations(n)
    best = perms[int(scores[np.arange(n), perms].sum(axis=1).argmax())]
    order = []
    for slot, hero in enumerate(best):
        row = scores[slot]
        other = max(row[j] for j in range(n) if j != hero)
        sure = row[hero] >= MIN_SCORE and row[hero] - other >= MIN_MARGIN
        order.append(players[hero] if sure else None)
    unsure = order.count(None)
    if unsure == n:
        return None
    if unsure == 1:
        order[order.index(None)] = next(player for player in players if player not in order)
    return order


@lru_cache(maxsize=8)
def _permutations(n):
    return np.array(list(permutations(range(n))))


def load_pywin32():
    """Import the pywin32 modules capture_strip uses. Call it on the GUI thread first (see PortraitReader)."""
    import win32con  # noqa: F401
    import win32gui  # noqa: F401
    import win32ui  # noqa: F401


def capture_strip(left, top, right, bottom):
    """The top of the game's client area, in screen pixels. Copies only that area (grabbing the whole desktop
    took about 150 ms with several monitors)."""
    import win32con
    import win32gui
    import win32ui
    width = right - left
    height = max(1, int((bottom - top) * STRIP_HEIGHT))
    desktop = win32gui.GetDesktopWindow()
    window_dc = win32gui.GetWindowDC(desktop)
    source = win32ui.CreateDCFromHandle(window_dc)
    memory = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, width, height)
        memory.SelectObject(bitmap)
        memory.BitBlt((0, 0), (width, height), source, (left, top), win32con.SRCCOPY)
        bits = bitmap.GetBitmapBits(True)
        return Image.frombuffer('RGB', (width, height), bits, 'raw', 'BGRX', 0, 1)
    finally:
        win32gui.DeleteObject(bitmap.GetHandle())
        memory.DeleteDC()
        source.DeleteDC()
        win32gui.ReleaseDC(desktop, window_dc)


def read_order(rect, heroes: dict):
    """
    `heroes` maps player index -> the hero's name in the log (e.g. WonderWaddle). Returns the player indices in
    portrait order, or None. Players whose hero has no art take no part: with one such player, it gets the slot
    left over.
    """
    left, top, right, bottom = rect
    if right - left <= 0 or bottom - top <= 0 or not heroes:
        return None
    paths = {}
    for index, hero in heroes.items():
        path = asset_utils.get_card_path(hero)
        if path and not path.endswith('Empty.png'):
            paths[index] = path
    unknown = [index for index in heroes if index not in paths]
    if len(unknown) > 1 or len(paths) < 2:
        return None
    strip = capture_strip(left, top, right, bottom)
    players = list(paths)
    count = len(heroes)
    portraits = portrait_vectors(strip, bottom - top, count)
    banks = [hero_bank(paths[index]) for index in players]
    scores = np.array([[float((bank @ portrait).max()) for bank in banks] for portrait in portraits])
    if unknown:
        # the slot nobody matches belongs to the player with no art
        scores = np.hstack([scores, np.full((count, 1), MIN_SCORE + MIN_MARGIN)])
        players.append(unknown[0])
    order = match_order(scores, players)
    if order is not None and None not in order:
        for slot, index in enumerate(order):
            if index in paths:
                _narrow(paths[index], portraits[slot])
    return order


class PortraitReader:
    """Reads the portrait order on a background thread, one read at a time."""

    def __init__(self):
        self.busy = threading.Lock()
        # Load pywin32's DLLs here, on the thread that makes the reader (the GUI thread), never first on the reading
        # thread. win32ui's DLL takes the GIL while Windows holds its loader lock. Loaded first on the reading
        # thread, that deadlocked the tracker: the GUI thread held the GIL in QPainter::drawPixmap, waiting on Qt's
        # drawing threads, and those couldn't start without the loader lock.
        try:
            load_pywin32()
        except ImportError:  # not Windows (tests): capture_strip is never reached
            pass

    def warm_up(self, heroes: dict):
        """Build the heroes' art crops ahead of the first read (about 0.1 s per hero)."""
        def build():
            for hero in heroes.values():
                path = asset_utils.get_card_path(hero)
                if path and not path.endswith('Empty.png'):
                    try:
                        hero_bank(path)
                    except Exception:
                        logger.debug("Couldn't read the art of %s", hero, exc_info=True)
        threading.Thread(target=build, daemon=True).start()

    def request(self, rect, heroes: dict, on_order) -> bool:
        """Start a read; `on_order(order)` is called from the reading thread when it succeeds."""
        if not self.busy.acquire(blocking=False):
            return False
        heroes = dict(heroes)

        def work():
            try:
                order = read_order(rect, heroes)
                if order is not None:
                    on_order(order)
            except Exception:
                logger.debug("Couldn't read the portrait order", exc_info=True)
            finally:
                self.busy.release()
        threading.Thread(target=work, daemon=True).start()
        return True
