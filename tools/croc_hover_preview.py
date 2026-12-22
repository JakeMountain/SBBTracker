"""
Check the Captain Croc hover against the game: with Storybook Brawl open in the shop, this outlines every board and
hand slot the overlay watches, and puts a made-up Croc in each, so hovering any card shows the popup. The outlines
should sit on your cards at any window size. Close this window (or Ctrl+C here) to stop.

    venv/Scripts/python tools/croc_hover_preview.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from sbbtracker.utils.sbb_window_utils import get_sbb_rect  # noqa: E402
from sbbtracker.windows.croc_hover import CrocHover  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402
from sbbtracker.windows.overlays import OverlayWindow  # noqa: E402


def card(content_id, attack, health, golden=False, own=True, held=()):
    return {'id': content_id, 'golden': golden, 'attack': attack, 'health': health, 'own_stats': own,
            'held': list(held)}


SAMPLES = [
    [card('WickedWitchoftheEast', 208, 52, golden=True, own=False)],
    [card('TheGreatPumpkin', 10, 10), card('Vain-Pire', 19, 19, golden=True),
     card('CaptainCroc', 10, 10, held=[card('Lancelot', 40, 40, golden=True)])],
    None,  # (made before the tracker was watching)
    [card('ScionoftheStorm', 622, 394, own=False)],
]


def main():
    app = QApplication(sys.argv)
    left, top, right, bottom, dpi = get_sbb_rect()
    if right <= left:
        print("Storybook Brawl isn't open: start it, go to the shop, and run this again.")
        return 1
    state = OverlayState()
    window = OverlayWindow(QWidget(), state)
    window.croc_hover = CrocHover(window.centralWidget(), outline=True)
    state.crocs_changed.connect(window.croc_hover.set_crocs)
    window.set_rect(left, top, right, bottom, dpi)
    slots = [('Char', slot) for slot in range(7)] + [('Hand', slot) for slot in range(4)]
    state.set_crocs({key: SAMPLES[i % len(SAMPLES)] for i, key in enumerate(slots)})
    window.show()

    def follow():  # (move or resize the game: the outlines follow)
        rect = get_sbb_rect()
        if rect[2] > rect[0]:
            window.set_rect(*rect)
    timer = QTimer()
    timer.timeout.connect(follow)
    timer.start(1000)
    print("Outlined the slots over the game. Hover a card to see the popup; close the terminal or Ctrl+C to stop.")
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
