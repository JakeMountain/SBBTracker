import logging
import time

from PySide6.QtCore import QThread, Signal

try:
    from win32gui import GetForegroundWindow, GetClientRect, FindWindow, ClientToScreen, IsIconic
    from win32api import MonitorFromPoint
    from ctypes import windll
except:
    pass
from sbbtracker.branding import APP_TITLE
from sbbtracker.paths import os_name


def get_sbb_window():
    return FindWindow("UnityWndClass", "Storybook Brawl")


def get_overlay_window():
    return FindWindow(None, "SBBTrackerOverlay")


def get_tracker_window():
    return FindWindow(None, APP_TITLE)


def get_settings_window():
    return FindWindow(None, "SBBTracker Settings")


def sbb_is_visible():
    current_window = GetForegroundWindow()
    sbb_window = get_sbb_window()
    # (with no game running and no foreground window, both are 0: that is not "the game is in front")
    return sbb_window != 0 and current_window in (sbb_window, get_overlay_window())


def sbb_is_open():
    """The game's window exists and isn't minimized: the overlay has something to sit on."""
    window = get_sbb_window()
    return window != 0 and not IsIconic(window)


NO_WINDOW = (-1, -1, -1, -1, 96)


def get_sbb_rect():
    window = get_sbb_window()
    if window != 0:
        try:
            scale = get_sbb_scale() or 96  # 0 when the window closed in the meantime
            rect = GetClientRect(window)
            (left, top) = ClientToScreen(window, (rect[0], rect[1]))
            (right, bottom) = ClientToScreen(window, (rect[2], rect[3]))
            return left, top, right, bottom, scale
        except Exception:
            # The game closed between finding its window and measuring it. This used to return None, and
            # unpacking that ended the watcher thread: the overlay then stopped following the game for good.
            pass
    return NO_WINDOW


def get_sbb_scale():
    """The display scale (dpi) of the monitor the game is on: Qt scales the overlay by the monitor's. (The game
    window's own dpi is 96 wherever it is if the game doesn't declare itself DPI aware.)"""
    window = get_sbb_window()
    if window == 0:
        return 96
    try:
        from ctypes import byref, c_uint, c_void_p
        windll.user32.MonitorFromWindow.restype = c_void_p  # a handle: as the default int it could be cut short
        monitor = c_void_p(windll.user32.MonitorFromWindow(c_void_p(window), 2))  # 2: the nearest monitor
        dpi_x, dpi_y = c_uint(), c_uint()
        if windll.shcore.GetDpiForMonitor(monitor, 0, byref(dpi_x), byref(dpi_y)) == 0:  # 0: effective dpi
            return dpi_x.value
    except Exception:
        pass
    user32 = windll.user32
    return user32.GetDpiForWindow(window) if hasattr(user32, 'GetDpiForWindow') else 96


class SBBWindowCheckThread(QThread):
    changed_foreground = Signal(bool)
    changed_rect = Signal(int, int, int, int, int)
    changed_open = Signal(bool)  # the game's window opened, or closed / was minimized

    def __init__(self):
        super(SBBWindowCheckThread, self).__init__()

    def run(self):
        if "Windows" == os_name:
            prev_visible = None  # so the first pass says whether to show the overlay or not
            prev_rect = None
            prev_open = None
            failures = 0
            while True:
                # Nothing in here may end this thread: the overlay follows the game's window only through it.
                try:
                    visible = sbb_is_visible()
                    current_rect = get_sbb_rect()
                    is_open = sbb_is_open()

                    if is_open != prev_open:
                        self.changed_open.emit(is_open)
                        prev_open = is_open
                    if visible != prev_visible:
                        self.changed_foreground.emit(visible)

                    if current_rect != prev_rect and (current_rect != NO_WINDOW or prev_rect is None):
                        self.changed_rect.emit(*current_rect)
                    prev_visible = visible
                    prev_rect = current_rect
                except Exception:
                    failures += 1
                    if failures <= 5:
                        logging.exception("Couldn't check the game's window")
                time.sleep(0.5)

