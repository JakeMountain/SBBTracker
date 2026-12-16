"""The overlay reads the hero portraits' order off the game's window, since the log can't settle ties on place."""
import tests  # noqa: F401  (isolates APPDATA first)

import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker.utils import asset_utils, portrait_order as po  # noqa: E402
from sbbtracker.windows.overlays import OverlayWindow  # noqa: E402

FIXTURES = Path(__file__).parent / 'fixtures'
HEROES = {0: 'TheFates', 1: 'PeterPants', 2: 'HoardDragon', 3: 'WonderWaddle', 4: 'PotionMaster',
          5: 'CelestialTiger', 6: 'Mihri,KingLion', 7: 'Skip,theTimeSkipper'}
# Portrait strips from a 2554x1317 game (2026-12-07), cropped to the portraits. In turn 4 five players had been
# tied on 40, and neither the gold rule nor seat order gave this order.
STRIPS = {
    'portraits_turn4.png': [2, 5, 4, 3, 6, 1, 7, 0],
    'portraits_turn6.png': [5, 3, 6, 2, 4, 0, 1, 7],
    'portraits_turn7.png': [3, 5, 2, 6, 4, 0, 7, 1],
}
CLIENT_HEIGHT = 1317
ART = [asset_utils.get_card_path(hero) for hero in HEROES.values()]
HAVE_ART = all(not path.endswith('Empty.png') for path in ART)


@unittest.skipUnless(HAVE_ART, "the hero card art (cards/) isn't on this machine")
class ReadStripTest(unittest.TestCase):
    def test_reads_each_strip(self):
        for name, truth in STRIPS.items():
            with self.subTest(strip=name):
                strip = Image.open(FIXTURES / name).convert('RGB')
                scores = po.score_matrix(strip, CLIENT_HEIGHT, ART, 8)
                self.assertEqual(po.match_order(scores, list(HEROES)), truth)

    def test_dead_players_silhouettes_are_left_open(self):
        # the game shows a dead player as a dark silhouette: those slots keep the log's order
        strip = Image.open(FIXTURES / 'portraits_turn6.png').convert('RGB')
        step = CLIENT_HEIGHT * po.SPACING
        for slot in (6, 7):
            x = int(strip.width / 2 + (slot - 3.5) * step)
            strip.paste((20, 60, 70), (int(x - step * 0.4), 5, int(x + step * 0.4), 90))
        scores = po.score_matrix(strip, CLIENT_HEIGHT, ART, 8)
        self.assertEqual(po.match_order(scores, list(HEROES)), STRIPS['portraits_turn6.png'][:6] + [None, None])

    def test_after_narrowing_the_other_strips_still_read(self):
        # once a hero is read with certainty only its best crops are kept (memory: 34 MB -> about 2 MB a game)
        po.forget_art()
        try:
            strip = Image.open(FIXTURES / 'portraits_turn6.png').convert('RGB')
            portraits = po.portrait_vectors(strip, CLIENT_HEIGHT, 8)
            for slot, index in enumerate(STRIPS['portraits_turn6.png']):
                po.hero_bank(ART[index])  # (built before any read, as in the tracker)
                po._narrow(ART[index], portraits[slot])
            self.assertTrue(all(len(po.hero_bank(path)) == po.KEEP_CROPS for path in ART))
            for name in ('portraits_turn4.png', 'portraits_turn7.png'):
                scores = po.score_matrix(Image.open(FIXTURES / name).convert('RGB'), CLIENT_HEIGHT, ART, 8)
                self.assertEqual(po.match_order(scores, list(HEROES)), STRIPS[name], name)
        finally:
            po.forget_art()

    def test_something_else_on_screen_gives_no_order(self):
        blank = Image.new('RGB', (1080, 100), (90, 70, 50))
        self.assertIsNone(po.match_order(po.score_matrix(blank, CLIENT_HEIGHT, ART, 8), list(HEROES)))


class MatchOrderTest(unittest.TestCase):
    def test_one_unsure_slot_is_the_player_left_over(self):
        scores = np.array([[0.9, 0.85, 0.1], [0.3, 0.9, 0.1], [0.1, 0.1, 0.9]])  # slot 0 barely prefers a
        self.assertEqual(po.match_order(scores, ['a', 'b', 'c']), ['a', 'b', 'c'])

    def test_unsure_slots_are_left_open(self):
        scores = np.array([[0.9, 0.85, 0.1], [0.85, 0.9, 0.1], [0.1, 0.1, 0.9]])
        self.assertEqual(po.match_order(scores, ['a', 'b', 'c']), [None, None, 'c'])

    def test_nothing_sure_gives_no_order(self):
        self.assertIsNone(po.match_order(np.array([[0.5, 0.5], [0.5, 0.5]]), ['a', 'b']))

    def test_clear_match(self):
        self.assertEqual(po.match_order(np.array([[0.2, 0.9], [0.9, 0.1]]), ['a', 'b']), ['b', 'a'])


class OverlayTest(unittest.TestCase):
    def setUp(self):
        self.overlay = OverlayWindow(QWidget())
        for index in range(8):
            self.overlay.state.set_place(index, 1)

    def test_read_order_replaces_the_guess(self):
        self.overlay.state.apply_portrait_order(self.overlay.state.portrait_generation, [3, 1, 2, 0])
        self.assertEqual(self.overlay.state.places[:4], [3, 1, 2, 0])
        self.assertEqual(sorted(self.overlay.state.places), list(range(8)))

    def test_unsure_slots_keep_the_logs_order(self):
        self.overlay.state.apply_portrait_order(self.overlay.state.portrait_generation, [None, None, 7, 6, 5, 4, 3, 2])
        self.assertEqual(self.overlay.state.places, [0, 1, 7, 6, 5, 4, 3, 2])

    def test_stale_read_is_dropped(self):
        before = list(self.overlay.state.places)
        generation = self.overlay.state.portrait_generation
        self.overlay.state.set_place(2, 5)  # the standings changed while the strip was being read
        after = list(self.overlay.state.places)
        self.overlay.state.apply_portrait_order(generation, [7, 6, 5, 4, 3, 2, 1, 0])
        self.assertEqual(self.overlay.state.places, after)
        self.assertNotEqual(after, before)


@unittest.skipUnless(sys.platform == 'win32', 'pywin32 is Windows only')
class ReaderThreadTest(unittest.TestCase):
    def test_the_reader_loads_win32ui_on_the_thread_that_makes_it(self):
        # win32ui's DLL takes the GIL under Windows' loader lock; loaded first on the reading thread, it deadlocked
        # against the GUI thread drawing a pixmap. A fresh interpreter, since another test may have loaded it.
        code = ("import sys; from sbbtracker.utils.portrait_order import PortraitReader; "
                "assert 'win32ui' not in sys.modules; PortraitReader(); assert 'win32ui' in sys.modules")
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
