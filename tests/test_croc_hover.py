"""Hovering one of your Captain Crocs in the shop shows what it will summon (windows/croc_hover.py)."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QSize
from PySide6.QtWidgets import QApplication, QLabel, QWidget

app = QApplication.instance() or QApplication([])

from sbbtracker import settings  # noqa: E402
from sbbtracker.windows import croc_hover, overlays  # noqa: E402
from sbbtracker.windows.overlay_state import OverlayState  # noqa: E402

WITCH = {'id': 'WickedWitchoftheEast', 'golden': True, 'attack': 208, 'health': 52, 'own_stats': False, 'held': []}
PUMPKIN = {'id': 'TheGreatPumpkin', 'golden': False, 'attack': 10, 'health': 10, 'own_stats': True, 'held': []}
GAME = QSize(2548, 1311)  # the game the slots were measured on


class SlotPlacesTest(unittest.TestCase):
    """Where the cards are, measured off screenshots of the shop (2026-12-06 and 2026-12-16)."""

    def test_the_measured_card_centers(self):
        # (centers in that game's client area, read off the screenshot: within a few pixels)
        measured = {('Char', 0): (955, 666), ('Char', 1): (1178, 666), ('Char', 4): (1049, 927),
                    ('Char', 5): (1272, 927)}
        for key, (x, y) in measured.items():
            center = croc_hover.slot_rect(GAME, *key).center()
            self.assertLess(abs(center.x() - x), 6, key)
            self.assertLess(abs(center.y() - y), 6, key)

    def test_the_slots_scale_with_the_games_height_around_its_middle(self):
        small, wide = QSize(1274, 655), QSize(3000, 1311)
        for key in [('Char', slot) for slot in range(7)] + [('Hand', slot) for slot in range(4)]:
            big = croc_hover.slot_rect(GAME, *key)
            half = croc_hover.slot_rect(small, *key)
            self.assertLess(abs(half.center().x() * 2 - big.center().x()), 4, key)
            self.assertLess(abs(half.center().y() * 2 - big.center().y()), 4, key)
            # (a wider window only moves the board across, by half the extra width)
            self.assertEqual(croc_hover.slot_rect(wide, *key).center().x() - big.center().x(), (3000 - 2548) // 2)

    def test_no_two_slots_overlap_and_the_hand_is_on_screen(self):
        rects = [croc_hover.slot_rect(GAME, 'Char', slot) for slot in range(7)] + \
                [croc_hover.slot_rect(GAME, 'Hand', slot) for slot in range(4)]
        for i, rect in enumerate(rects):
            for other in rects[i + 1:]:
                self.assertFalse(rect.intersects(other))
        self.assertLessEqual(rects[-1].bottom(), GAME.height())


class PopupTest(unittest.TestCase):
    def test_each_card_in_the_order_it_comes_out(self):
        rows = croc_hover.held_lines([WITCH, PUMPKIN])
        self.assertEqual([(depth, text, note) for depth, _, _, text, note in rows],
                         [(0, 'Golden Wicked Witch of the East 208/52', 'when swallowed'),
                          (0, 'The Great Pumpkin 10/10', '')])

    def test_a_croc_inside_has_what_it_holds_under_it(self):
        inner = {'id': 'CaptainCroc', 'golden': False, 'attack': 10, 'health': 10, 'own_stats': True,
                 'held': [WITCH]}
        rows = croc_hover.held_lines([inner])
        self.assertEqual([(depth, text) for depth, _, _, text, _ in rows],
                         [(0, 'Captain Croc 10/10'), (1, 'Golden Wicked Witch of the East 208/52')])


class HoverTest(unittest.TestCase):
    def setUp(self):
        before = dict(settings.settings_dict)
        self.addCleanup(lambda: (settings.settings_dict.clear(), settings.settings_dict.update(before)))
        patcher = mock.patch.object(overlays, "get_sbb_rect", return_value=(0, 0, 0, 0, 0))  # (no game window)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = OverlayState()
        self.window = overlays.OverlayWindow(QWidget(), self.state)
        self.addCleanup(self.window.close)
        self.hover = self.window.croc_hover
        self.hover.place(GAME, 1)

    def point(self, zone, slot):
        return croc_hover.slot_rect(GAME, zone, slot).center()

    def texts(self):
        return [label.text() for label in self.hover.popup.findChildren(QLabel)]

    def test_hovering_your_croc_shows_what_it_holds_and_leaving_hides_it(self):
        self.state.set_crocs({('Char', 3): [WITCH]})
        self.assertEqual(self.hover.slot_at(self.point('Char', 3)), ('Char', 3))
        self.hover._show(('Char', 3))
        self.assertFalse(self.hover.popup.isHidden())
        self.assertIn('Golden Wicked Witch of the East 208/52', self.texts())
        # (beside the card, not over it)
        self.assertFalse(self.hover.popup.geometry().intersects(croc_hover.slot_rect(GAME, 'Char', 3)))
        self.hover._show(self.hover.slot_at(QPoint(5, 5)))
        self.assertTrue(self.hover.popup.isHidden())

    def test_moving_straight_from_one_croc_to_another_shows_the_second(self):
        # (without leaving in between: the popup used to keep a sliver of a size and show nothing)
        self.window.show()  # (only a popup on screen kept its old size)
        self.hover.timer.stop()  # (the test moves the "mouse" itself)
        self.state.set_crocs({('Char', 0): [WITCH], ('Char', 1): [PUMPKIN, WITCH]})
        self.hover._show(('Char', 0))
        app.processEvents()
        one = self.hover.popup.size()
        self.hover._show(('Char', 1))
        app.processEvents()
        self.assertFalse(self.hover.popup.isHidden())
        self.assertIn('The Great Pumpkin 10/10', self.texts())
        self.assertNotIn('', [label.text() for label in self.hover.popup.findChildren(QLabel)
                              if label.objectName() == 'croc-title'])
        self.assertGreater(self.hover.popup.height(), one.height())  # (two rows now, laid out)
        self.assertFalse(self.hover.popup.geometry().intersects(croc_hover.slot_rect(GAME, 'Char', 1)))

    def test_another_slot_or_a_croc_in_the_hand(self):
        self.state.set_crocs({('Hand', 1): [PUMPKIN]})
        self.assertIsNone(self.hover.slot_at(self.point('Char', 3)))  # (no Croc there)
        self.assertEqual(self.hover.slot_at(self.point('Hand', 1)), ('Hand', 1))

    def test_unknown_contents_say_so(self):
        self.state.set_crocs({('Char', 0): None})
        self.hover._show(('Char', 0))
        self.assertTrue(any('unknown' in text for text in self.texts()))

    def test_watches_the_mouse_only_while_you_have_a_croc(self):
        self.assertFalse(self.hover.timer.isActive())
        self.state.set_crocs({('Char', 0): [WITCH]})
        self.assertTrue(self.hover.timer.isActive())
        self.state.set_crocs({})  # (a fight began: the board is elsewhere)
        self.assertFalse(self.hover.timer.isActive())

    def test_a_fight_starting_under_the_mouse_hides_the_popup(self):
        self.state.set_crocs({('Char', 3): [WITCH]})
        self.hover._show(('Char', 3))
        self.state.set_crocs({})
        self.assertTrue(self.hover.popup.isHidden())

    def test_a_new_game_forgets_the_crocs(self):
        self.state.set_crocs({('Char', 3): [WITCH]})
        self.state.new_game(False)
        self.assertEqual(self.hover.crocs, {})

    def test_the_stream_overlay_has_no_hover(self):
        stream = overlays.StreamerOverlayWindow(QWidget(), self.state)
        self.addCleanup(stream.close)
        self.assertIsNone(stream.croc_hover)
        self.state.set_crocs({('Char', 3): [WITCH]})  # (and isn't troubled by one)


if __name__ == '__main__':
    unittest.main()
