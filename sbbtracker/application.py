import logging
import multiprocessing
import os
import sys
import threading
from pathlib import Path

from sbbtracker.branding import APP_TITLE

# Keep module-level imports light: simulator worker processes re-run this module's top level when they
# start, and the heavy UI modules are imported in main() after the splash screen is up.

DEBUG = False


def splash_image_path():
    root = Path(sys._MEIPASS) if getattr(sys, 'frozen', False) else Path(__file__).parent
    return str(root.joinpath("../assets/icon.png"))


WELCOME_TEXT = """<h3>Welcome to SBBTracker: Revival Edition!</h3>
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


MAX_LOGGED_UNCAUGHT = 100
_uncaught = 0


def log_uncaught(exc_type, exc, traceback, where=""):
    """Write an exception nothing caught to sbbtracker.log. The installed tracker has no console, so an error in a Qt
    slot or on a worker thread used to vanish: the feature just stopped working, with nothing to send in a bug
    report. Capped, because an error in something that runs on every update repeats without end."""
    global _uncaught
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, traceback)
        return
    _uncaught += 1
    if _uncaught <= MAX_LOGGED_UNCAUGHT:
        logging.error(f"Uncaught exception{where}", exc_info=(exc_type, exc, traceback))
        if _uncaught == MAX_LOGGED_UNCAUGHT:
            logging.error("Not logging any more uncaught exceptions")


def log_uncaught_in_thread(args):
    name = args.thread.name if args.thread is not None else "a finished thread"
    log_uncaught(args.exc_type, args.exc_value, args.exc_traceback, where=f" on thread {name}")


class ConsoleToLog:
    """Stands in for sys.stdout / sys.stderr in the installed tracker, which has no console: Python sets them to None
    there, and a library that writes a warning to them raises instead (pygtail did, on every game launch, which left
    the tracker deaf until Reattach). What they write goes to sbbtracker.log, capped as it may repeat without end."""
    MAX_LINES = 200

    def __init__(self, name):
        self.name = name
        self.lines = 0
        self.partial = ""

    def write(self, text):
        self.partial += str(text)
        *lines, self.partial = self.partial.split("\n")
        for line in lines:
            if line.strip() and self.lines < self.MAX_LINES:
                self.lines += 1
                logging.warning(f"[{self.name}] {line}")
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


def give_windowed_build_a_console():
    if sys.stdout is None:
        sys.stdout = ConsoleToLog("stdout")
    if sys.stderr is None:
        sys.stderr = ConsoleToLog("stderr")


def focus_running_instance():
    """Bring an already running tracker to the front (like HDT does on a second launch)."""
    try:
        import win32con
        import win32gui
        hwnd = win32gui.FindWindow(None, APP_TITLE)
        if hwnd:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            return True
    except Exception:
        logging.exception("Couldn't focus the running tracker")
    return False


SHARE_LOGS_TEXT = """Would you like to share your game logs with the SBBTracker developer?

After each game, the tracker would send that game's log. It's used to fix bugs, check the battle
simulator's accuracy, and possibly build community hero stats.

* Your game session ticket and account id are removed before anything is sent.
* Logs include the boards and heroes of the players in your lobby. Their names and account ids are
  replaced with stand-ins like "Player3".
* Nothing is made public.

You can change this any time in Settings > Data."""


# By stats.PlayerStats.unreadable
UNREADABLE_STATS_TEXT = {
    "backup": """Your match history file couldn't be read, so the newest readable backup is shown instead. Games played \
since that backup may be missing.

The unreadable file is kept as stats-damaged-<date>.csv in %APPDATA%\\SBBTracker.""",
    "empty": """Your match history file couldn't be read, and neither could any backup, so the history starts empty.

The unreadable file is kept as stats-damaged-<date>.csv in %APPDATA%\\SBBTracker. Settings > Data > Reimport Stats \
can bring back results from the game's own record files."""}


def keep_previous_log(folder: Path):
    """Move the last run's sbbtracker.log aside. Restarting the tracker is the first thing anyone tries when it
    misbehaves, and that used to erase what went wrong."""
    try:
        os.replace(folder.joinpath("sbbtracker.log"), folder.joinpath("sbbtracker-prev.log"))
    except OSError:
        pass  # (the first run, or another program has it open: it is written over, as before)


FAILED_START_TEXT = """SBBTracker couldn't start.

The error is saved in %APPDATA%\\SBBTracker\\sbbtracker.log."""


def recover_from_failed_start():
    """The main window couldn't be built. Offer a newer release if there is one, else the issues page."""
    from PySide6.QtWidgets import QMessageBox
    from sbbtracker import updater
    available, _, reached = updater.check_for_update()
    if available and QMessageBox.question(
            None, APP_TITLE, FAILED_START_TEXT + "\n\nA newer version is available. Install it now?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
        if updater.self_update(lambda *args: None):
            return  # the installer is running, and restarts the tracker when it's done
        QMessageBox.warning(None, APP_TITLE, "The update couldn't be downloaded or didn't pass its integrity check.")
    reply = QMessageBox.critical(None, APP_TITLE, FAILED_START_TEXT + "\n\nOpen the issues page to report it?",
                                 QMessageBox.Yes | QMessageBox.No)
    if reply == QMessageBox.Yes:
        import webbrowser
        webbrowser.open(f"https://github.com/{updater.GITHUB_REPO}/issues")


def main():
    try:
        multiprocessing.freeze_support()  # in a simulator worker this runs the work and exits
    except OSError:
        # a worker that starts after the tracker has closed can't reach it: leave quietly, no error dialog
        os._exit(1)

    from PySide6.QtCore import Qt, QLockFile
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication, QMessageBox, QSplashScreen
    from sbbtracker import paths

    # Follow Windows' display scaling exactly, like other apps. This was RoundPreferFloor, which rounds 150% down
    # to 1x: on a 150% monitor the tracker was two thirds the size of everything else. (The overlay sizes itself
    # to the game instead: see overlays.overlay_size_scale.)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    from sbbtracker.utils.qt_utils import ScreenFollower
    screen_follower = ScreenFollower(app)
    app.installEventFilter(screen_follower)

    instance_lock = QLockFile(str(paths.sbbtracker_folder.joinpath("sbbtracker.lock")))
    instance_lock.setStaleLockTime(0)
    if not instance_lock.tryLock(100):
        from sbbtracker import fight_file
        for argument in sys.argv[1:]:  # (double-clicking a shared fight starts another tracker: hand it over)
            if argument.lower().endswith(fight_file.SUFFIX):
                fight_file.request_open(Path(argument).resolve())
                break
        if not focus_running_instance():
            QMessageBox.information(None, APP_TITLE, "SBBTracker is already running.")
        sys.exit(0)
    splash = QSplashScreen(QPixmap(splash_image_path()))
    splash.show()
    app.processEvents()

    # the slow part of startup, now behind the splash
    keep_previous_log(paths.sbbtracker_folder)
    logging.basicConfig(filename=paths.sbbtracker_folder.joinpath("sbbtracker.log"), filemode="w",
                        format='%(name)s - %(levelname)s - %(message)s', level=logging.WARNING)
    if sys.stderr is not None:
        logging.getLogger().addHandler(logging.StreamHandler())
    give_windowed_build_a_console()
    sys.excepthook = log_uncaught
    threading.excepthook = log_uncaught_in_thread
    try:
        # (matplotlib is not imported here: the main window loads it in the background once it is showing)
        from qt_material import apply_stylesheet
        from sbbtracker import stats, settings, history_index
        from sbbtracker.windows.main_windows import SBBTracker

        apply_stylesheet(app, theme='dark_teal.xml')
        stylesheet = app.styleSheet()
        stylesheet = stylesheet.replace("""QTabBar::tab {
      color: #ffffff;
      border: 0px;
    }""", """QTabBar::tab {
      border: 0px;
    }""") + "QTabBar{ text-transform: none; }"
        app.setStyleSheet(stylesheet)
        from sbbtracker.windows import theme
        theme.apply(app)

        stats.backup_stats()
        history_index.start_background_sync()  # backs up the match files and updates history.db, off this thread
        main_window = SBBTracker()
    except Exception:
        # A release that can't start can't reach its own update check (it runs from the main window), so every user
        # would be stuck on it. Offer the fix from here.
        logging.exception("The tracker couldn't start")
        splash.close()
        recover_from_failed_start()
        logging.shutdown()
        os._exit(1)
    main_window.show()
    splash.finish(main_window)
    for argument in sys.argv[1:]:  # (a shared fight, from double-clicking its file)
        if argument.lower().endswith(".sbbfight"):
            main_window.open_fight_file(argument)
            break
    if main_window.player_stats.unreadable:
        QMessageBox.warning(main_window, APP_TITLE, UNREADABLE_STATS_TEXT[main_window.player_stats.unreadable])
    if not settings.get(settings.shown_welcome):
        QMessageBox.information(main_window, APP_TITLE, WELCOME_TEXT)
        settings.set_(settings.shown_welcome, True)
        settings.save()
    if not settings.get(settings.asked_share_game_logs):
        reply = QMessageBox.question(main_window, "Help improve SBBTracker?", SHARE_LOGS_TEXT,
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        settings.set_(settings.share_game_logs, reply == QMessageBox.Yes)
        settings.set_(settings.asked_share_game_logs, True)
        settings.save()
    if settings.get(settings.show_patch_notes, False):
        main_window.show_patch_notes()
    # If the main window was closed while one of the dialogs above was open, its quit() already ended that
    # dialog's event loop, and a fresh app.exec() would wait forever with no window.
    exit_code = app.exec() if main_window.isVisible() else 0
    # Stats and settings are saved in closeEvent. A simulation cut off mid-run leaves its process pool behind,
    # and the interpreter would wait on it forever at exit, so end the workers and leave right away.
    for child in multiprocessing.active_children():
        child.terminate()
    logging.shutdown()
    os._exit(exit_code)


if __name__ == "__main__":
    main()
