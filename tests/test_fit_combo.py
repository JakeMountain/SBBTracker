import unittest

from PySide6.QtWidgets import QApplication

from sbbtracker.utils.qt_utils import FitComboBox


class FitComboBoxTest(unittest.TestCase):
    """The drop-down list is as wide as its longest entry, even when the box itself is narrower (the date filters'
    "Since revival" and "Last 30 days" were cut off)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from qt_material import apply_stylesheet
        apply_stylesheet(cls.app, theme='dark_teal.xml')  # the theme's padding is what made entries overflow

    def test_the_list_fits_the_longest_entry(self):
        combo = FitComboBox()
        combo.addItems(["All Matches", "This session", "Since revival", "Last 30 days", "Last month"])
        combo.setFixedWidth(60)
        combo.show()
        combo.showPopup()
        try:
            view = combo.view()
            # (the delegate's size hint is only the item's margins: the text has to fit on top of it)
            longest = max(view.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            self.assertGreaterEqual(view.width(), view.sizeHintForColumn(0) + longest)
            self.assertGreater(view.width(), combo.width())
        finally:
            combo.hidePopup()
            combo.close()
