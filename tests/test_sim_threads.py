"""The simulator uses more of the machine: the default and the limit follow the number of CPUs."""
import tests  # noqa: F401  (isolates APPDATA first)

import unittest
from unittest import mock

from sbbtracker import settings


class ThreadsTest(unittest.TestCase):
    def test_default_is_half_the_cpus_up_to_8(self):
        for cpus, expected in ((None, 1), (1, 1), (4, 2), (8, 4), (20, 8), (64, 8)):
            with mock.patch('os.cpu_count', return_value=cpus):
                self.assertEqual(settings.default_threads(), expected, cpus)

    def test_limit_is_the_cpu_count_but_at_least_4(self):
        for cpus, expected in ((2, 4), (20, 20)):
            with mock.patch('os.cpu_count', return_value=cpus):
                self.assertEqual(settings.max_threads(), expected)

    def test_old_default_moves_to_the_new_one(self):
        migrated = settings.migrate({"settings-version": 2, "number-threads": 3})
        self.assertEqual(migrated["number-threads"], settings.default_threads())

    def test_a_chosen_value_stays(self):
        self.assertEqual(settings.migrate({"settings-version": 2, "number-threads": 2})["number-threads"], 2)
        self.assertEqual(settings.migrate({"settings-version": 3, "number-threads": 3})["number-threads"], 3)


if __name__ == '__main__':
    unittest.main()
