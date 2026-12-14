"""The installed tracker has no console (sys.stderr is None): what libraries write there goes to sbbtracker.log
instead of raising."""
import tests  # noqa: F401  (isolates APPDATA first)

import sys
import unittest
from unittest import mock

from sbbtracker import application


class ConsoleToLogTest(unittest.TestCase):
    def test_a_windowed_build_gets_streams_that_log_whole_lines(self):
        with mock.patch.multiple("sys", stdout=None, stderr=None):
            application.give_windowed_build_a_console()
            with self.assertLogs(level="WARNING") as logs:
                sys.stderr.write("[pygtail] [WARN] log file was rotated")
                sys.stderr.write(" to unknown location. Resetting.\n")
                print("hello")
            self.assertEqual(logs.output, ["WARNING:root:[stderr] [pygtail] [WARN] log file was rotated to unknown "
                                           "location. Resetting.", "WARNING:root:[stdout] hello"])

    def test_a_real_console_is_left_alone(self):
        stderr = sys.stderr
        application.give_windowed_build_a_console()
        self.assertIs(sys.stderr, stderr)

    def test_a_flood_is_capped(self):
        stream = application.ConsoleToLog("stderr")
        with self.assertLogs(level="WARNING") as logs:
            stream.write("again\n" * (stream.MAX_LINES + 50))
        self.assertEqual(len(logs.output), stream.MAX_LINES)


if __name__ == "__main__":
    unittest.main()
