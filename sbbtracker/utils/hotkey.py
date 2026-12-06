"""A system-wide hotkey on Windows, delivered as a Qt signal."""
import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QThread, Signal

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# Ctrl+Alt+H hides or shows the overlay
OVERLAY_HOTKEY = (MOD_CONTROL | MOD_ALT, ord("H"))
OVERLAY_HOTKEY_TEXT = "Ctrl+Alt+H"


class HotkeyThread(QThread):
    """RegisterHotKey binds the key to the registering thread's message queue, so this thread registers it and
    pumps its own queue, emitting `pressed` for each press."""
    pressed = Signal()

    def __init__(self, modifiers: int, key: int):
        super().__init__()
        self.modifiers, self.key = modifiers, key
        self.thread_id = None

    def run(self):
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self.thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, self.modifiers | MOD_NOREPEAT, self.key):
            logging.warning("Couldn't register the overlay hotkey; another program may be using it")
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self.pressed.emit()
        finally:
            user32.UnregisterHotKey(None, 1)

    def stop(self):
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
