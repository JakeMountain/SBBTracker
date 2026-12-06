import logging
import multiprocessing
import os
import sys

import matplotlib

from sbbtracker.windows.constants import default_bg_color
from sbbtracker.windows.main_windows import SBBTracker

matplotlib.use('QtAgg')
import matplotlib.pyplot as plt

import seaborn as sns
from PySide6.QtCore import Qt, QLockFile
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QMessageBox, QSplashScreen,
)
from qt_material import apply_stylesheet

from sbbtracker import stats, settings, paths
from sbbtracker.utils import asset_utils

logging.basicConfig(filename=paths.sbbtracker_folder.joinpath("sbbtracker.log"), filemode="w",
                    format='%(name)s - %(levelname)s - %(message)s', level=logging.WARNING)
logging.getLogger().addHandler(logging.StreamHandler())

DEBUG = False

sns.set_style("darkgrid", {"axes.facecolor": default_bg_color})

plt.rcParams.update({'text.color': "white",
                     'xtick.color': 'white',
                     'ytick.color': 'white',
                     'figure.facecolor': default_bg_color,
                     'axes.labelcolor': "white"})


WELCOME_TEXT = """<h3>Welcome to SBBTracker!</h3>
<p>Leave this running and play Storybook Brawl &mdash; ranked, practice or group games.
The tracker follows along automatically by reading the game's log.</p>
<p><b>In game</b> (the overlay):</p>
<ul>
<li>Hover an opponent's portrait at the top of the screen to see their last board.</li>
<li>The win / tie / loss bar simulates your next fight. Drag it anywhere.</li>
<li><i>Show Tracker</i> brings this window back.</li>
</ul>
<p><b>In this window:</b> last-seen boards, live health graphs, hero pick stats and your match history.</p>
<p>The overlay and simulator can be switched off in Settings &rarr; Overlay.
Your stats are stored locally in %APPDATA%\\SBBTracker.</p>"""


def focus_running_instance():
    """Bring an already running tracker to the front (like HDT does on a second launch)."""
    try:
        import win32con
        import win32gui
        hwnd = win32gui.FindWindow(None, "SBBTracker")
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            return True
    except Exception:
        logging.exception("Couldn't focus the running tracker")
    return False


def main():
    multiprocessing.freeze_support()
    app = QApplication(sys.argv)

    instance_lock = QLockFile(str(paths.sbbtracker_folder.joinpath("sbbtracker.lock")))
    instance_lock.setStaleLockTime(0)
    if not instance_lock.tryLock(100):
        if not focus_running_instance():
            QMessageBox.information(None, "SBBTracker", "SBBTracker is already running.")
        sys.exit(0)
    pixmap = QPixmap(asset_utils.get_asset("icon.png"))
    splash = QSplashScreen(pixmap)
    splash.show()

    app.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.RoundPreferFloor)
    apply_stylesheet(app, theme='dark_teal.xml')
    stylesheet = app.styleSheet()
    stylesheet = stylesheet.replace("""QTabBar::tab {
      color: #ffffff;
      border: 0px;
    }""", """QTabBar::tab {
      border: 0px;
    }""") + "QTabBar{ text-transform: none; }"
    app.setStyleSheet(stylesheet)

    stats.backup_stats()

    # TODO: uncomment this when the updater doesn't require input

    #     if settings.silent_updates not in settings:
    #         reply = QMessageBox.question(None, "Enable silent updates?",
    #                                      f"""Would you like to enable silent updates?
    # This will allow the application to update automatically
    # when you open it (if there's an update).
    #
    # You can change this setting at any time at:
    # settings > Updates > Enable silent updates
    # """)
    #         settings.set(settings.silent_updates, reply == QMessageBox.Yes)
    #         settings.save()

    main_window = SBBTracker()
    main_window.show()
    splash.finish(main_window)
    if not settings.get(settings.shown_welcome):
        QMessageBox.information(main_window, "SBBTracker", WELCOME_TEXT)
        settings.set_(settings.shown_welcome, True)
        settings.save()
    if settings.get(settings.show_patch_notes, False):
        main_window.show_patch_notes()
    exit_code = app.exec()
    # Stats and settings are saved in closeEvent. A simulation cut off mid-run leaves its process pool behind,
    # and the interpreter would wait on it forever at exit, so end the workers and leave right away.
    for child in multiprocessing.active_children():
        child.terminate()
    logging.shutdown()
    os._exit(exit_code)


if __name__ == "__main__":
    main()
