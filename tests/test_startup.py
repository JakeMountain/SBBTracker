"""A tracker that can't start offers the update that fixes it."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication.instance() or QApplication([])

from sbbtracker import application, updater  # noqa: E402


class FailedStartTest(unittest.TestCase):
    def recover(self, available, answer, installed=True):
        with mock.patch.object(updater, "check_for_update", return_value=(available, "", True)), \
                mock.patch.object(updater, "self_update", return_value=installed) as self_update, \
                mock.patch.object(QMessageBox, "question", return_value=answer), \
                mock.patch.object(QMessageBox, "warning"), \
                mock.patch.object(QMessageBox, "critical", return_value=QMessageBox.No) as critical:
            application.recover_from_failed_start()
        return self_update.called, critical.called

    def test_an_available_update_is_offered_and_installed(self):
        self.assertEqual(self.recover(True, QMessageBox.Yes), (True, False))

    def test_declining_it_shows_the_error(self):
        self.assertEqual(self.recover(True, QMessageBox.No), (False, True))

    def test_no_update_shows_the_error(self):
        self.assertEqual(self.recover(False, QMessageBox.Yes), (False, True))

    def test_a_failed_install_shows_the_error(self):
        self.assertEqual(self.recover(True, QMessageBox.Yes, installed=False), (True, True))


if __name__ == "__main__":
    unittest.main()
