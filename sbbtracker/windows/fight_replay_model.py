"""
What the fight replay window shows, kept apart from how it looks (the widgets only draw from this, like the overlays
do from OverlayState): the loaded game's fights, the selected fight, where in it (a step, and a beat of that step:
fight_replay.Beat) and the view mode.

Moving goes beat by beat (next_beat, previous_beat), or attack by attack (next_step, previous_step: a step's first
beat). Side by side every beat of either side is a place to stop; the real view stops only at the game's own.

Loading a log and replaying its fights run on a QThread, so the window never freezes; picking another game cancels
the one being loaded. Every change is a signal.
"""
import logging
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from sbbtracker import fight_replay as fr, settings

VIEW_REAL, VIEW_SIDE = 'real', 'side'

EMPTY, LOADING, READY, FAILED = 'empty', 'loading', 'ready', 'failed'


class _Loader(QThread):
    """Reads a log into fights, then replays them (the selected one first). A cancelled loader stops between fights."""
    fights_read = Signal(int, object)  # generation, [LoggedFight]
    detail_ready = Signal(int, int, object)  # generation, fight index, DetailedReplay
    failed = Signal(int, str)

    def __init__(self, generation, text=None, path=None, fights=None, first=0, parent=None):
        super().__init__(parent)
        self.generation, self.text, self.path, self.fights, self.first = generation, text, path, fights, first

    def run(self):
        try:
            self.work(lambda fights: self.fights_read.emit(self.generation, fights),
                      lambda i, detail: self.detail_ready.emit(self.generation, i, detail), self.isInterruptionRequested)
        except Exception as e:
            logging.exception("Couldn't read the fights from the log")
            self.failed.emit(self.generation, f'{type(e).__name__}: {e}')

    def work(self, on_fights, on_detail, cancelled):
        fights = self.fights
        if fights is None:
            text = self.text if self.text is not None else fr.read_log_text(self.path)
            fights = fr.read_fights_text(text, getattr(self.path, 'name', '') or '')
        on_fights(fights)
        order = [self.first] + [i for i in range(len(fights)) if i != self.first] if fights else []
        for i in order:
            if cancelled():
                return
            on_detail(i, fr.detail_replay(fights[i]))


class FightReplayModel(QObject):
    state_changed = Signal()  # empty / loading / ready / failed
    loaded = Signal()  # the fights of a new game are known
    fight_ready = Signal(int)  # one fight has been replayed (its status is known)
    fight_changed = Signal()  # another fight is selected
    step_changed = Signal()
    view_changed = Signal()

    def __init__(self, background=True, parent=None):
        super().__init__(parent)
        self.background = background  # False: load and replay on the calling thread (tests)
        self.state, self.message = EMPTY, ''
        self.game = {}  # what the title bar says: 'title' and the like (see the window)
        self.shared = None  # the fight_file.SharedFight being shown, if the fights came from a .sbbfight file
        self.fights, self.details = [], {}
        self.fight_index, self.step, self.beat = 0, 0, 0
        self._view = ''
        self._generation = 0
        self._open_first = None  # the fight to open when a log's fights are read
        self._loaders = []  # (a cancelled loader is kept until it stops: a QThread must not be deleted running)
        self.source = None  # how to load it again: ('text', text, name) / ('path', path) / ('shared',)

    # --- loading ---

    def _reset(self, game):
        self._generation += 1
        for loader in self._loaders:
            loader.requestInterruption()
        self.game, self.shared = dict(game or {}), None
        self.fights, self.details, self.fight_index, self.step, self.beat, self._view = [], {}, 0, 0, 0, ''
        return self._generation

    def _start(self, loader):
        self.set_state(LOADING)
        loader.fights_read.connect(self._fights_read)
        loader.detail_ready.connect(self._detail_ready)
        loader.failed.connect(self._failed)
        self._loaders = [l for l in self._loaders if l.isRunning()] + [loader]
        if self.background:
            loader.start()
        else:
            loader.work(lambda fights: self._fights_read(loader.generation, fights),
                        lambda i, detail: self._detail_ready(loader.generation, i, detail), lambda: False)

    def load_text(self, text: str, name: str = '', game=None, first=None):
        """Show the fights of a game's log text. `first` is the fight to open (default: the first)."""
        self.source = ('text', text, name)
        self._open_first = first
        self._start(_Loader(self._reset(game), text=text, first=0))

    def load_file(self, path, game=None):
        """Show the fights of a log file (.log or .log.gz)."""
        self.source = ('path', path)
        self._open_first = None
        self._start(_Loader(self._reset(game), path=path))

    def load_shared(self, shared, rerun=False):
        """Show a shared fight (fight_file.SharedFight). Its own steps are used unless `rerun`: then the fight is
        replayed with this tracker's simulator."""
        generation = self._reset({})
        self.shared, self.source = shared, ('shared',)
        self.game = {'title': shared.title, 'note': shared.note, 'name': shared.name}
        self.fights = [shared.fight]
        if shared.detail is not None and not rerun:
            self.details[0] = shared.detail
            self.set_state(READY)
            self.loaded.emit()
            self.fight_ready.emit(0)
            self.fight_changed.emit()
            return
        self._open_first = None
        self._start(_Loader(generation, fights=self.fights))

    def rerun(self):
        """Replay the shown shared fight with this tracker's simulator."""
        if self.shared is not None:
            self.load_shared(self.shared, rerun=True)

    def set_state(self, state, message=''):
        self.state, self.message = state, message
        self.state_changed.emit()

    def _fights_read(self, generation, fights):
        if generation != self._generation:
            return
        self.fights = list(fights)
        if not self.fights:
            self.set_state(FAILED, 'No fights found in this log.')
            return
        first = self._open_first or 0  # (negative: counted from the last fight)
        self.fight_index = max(0, min(first if first >= 0 else len(self.fights) + first, len(self.fights) - 1))
        self.set_state(READY)
        self.loaded.emit()
        self.fight_changed.emit()

    def _detail_ready(self, generation, index, detail):
        if generation != self._generation:
            return
        self.details[index] = detail
        self.fight_ready.emit(index)
        if index == self.fight_index:
            self.step = min(self.step, self.n_steps - 1)
            self.step, self.beat = self._snap(self.step, self.beat)
            self.view_changed.emit()
            self.step_changed.emit()

    def _failed(self, generation, message):
        if generation == self._generation:
            self.set_state(FAILED, message)

    def cancel(self):
        self._generation += 1
        for loader in self._loaders:
            loader.requestInterruption()

    def wait(self, timeout=10000):
        """Wait for loading to finish (shutting down, and tests that load in the background)."""
        for loader in self._loaders:
            loader.wait(timeout)

    # --- what is shown ---

    @property
    def fight(self) -> Optional[fr.LoggedFight]:
        return self.fights[self.fight_index] if self.fights else None

    @property
    def detail(self) -> Optional[fr.DetailedReplay]:
        return self.details.get(self.fight_index)

    def status(self, index: int) -> str:
        """'pending' (not replayed yet), 'clean', 'diverged' or 'skipped'."""
        detail = self.details.get(index)
        return detail.replay.status if detail else 'pending'

    @property
    def n_steps(self) -> int:
        if self.detail:
            return len(self.detail.steps)
        return len(self.fight.steps) if self.fight else 0

    @property
    def divergence_step(self) -> Optional[int]:
        d = self.detail.replay.divergence if self.detail else None
        return d.step if d else None

    @property
    def view_mode(self) -> str:
        """What the user chose, else side by side for a fight that parted ways and real for the rest (and for every
        shared fight: the viewer needn't know about the simulator)."""
        chosen = self._view or settings.get(settings.fight_replay_view)
        if chosen in (VIEW_REAL, VIEW_SIDE):
            return chosen
        if self.shared is not None and self.details.get(0) is self.shared.detail:
            return VIEW_REAL
        return VIEW_SIDE if self.status(self.fight_index) == 'diverged' else VIEW_REAL

    def set_view(self, mode: str):
        if mode not in (VIEW_REAL, VIEW_SIDE) or mode == self.view_mode:
            return
        self._view = mode
        settings.set_(settings.fight_replay_view, mode)  # (remembered)
        self.step, self.beat = self._snap(self.step, self.beat)  # (a beat only the simulator has isn't in real view)
        self.view_changed.emit()

    # --- where in the fight ---

    def positions(self) -> list:
        """[(step, beat)] of every place to stop, in order: the timeline's marks."""
        detail = self.detail
        if detail is None:
            return [(i, 0) for i in range(self.n_steps)]
        real = self.view_mode == VIEW_REAL
        return [(s, b) for s in range(len(detail.steps)) for b, beat in enumerate(detail.beats(s))
                if not (real and b and (beat.log is None or beat.log.beat is None))]

    def _snap(self, step, beat) -> tuple:
        """The place to stop at or just before (step, beat)."""
        return max((p for p in self.positions() if p <= (step, beat)), default=(0, 0))

    @property
    def position(self) -> int:
        """The index of where we are in positions()."""
        here = (self.step, self.beat)
        return max((i for i, p in enumerate(self.positions()) if p <= here), default=0)

    @property
    def is_big(self) -> bool:
        """Whether we are at a step's start (its attack) rather than an effect after it."""
        return self.beat == 0

    def _go(self, step, beat):
        step, beat = self._snap(step, beat)
        if (step, beat) != (self.step, self.beat):
            self.step, self.beat = step, beat
            self.step_changed.emit()

    def set_position(self, index: int):
        positions = self.positions()
        if positions:
            self._go(*positions[max(0, min(index, len(positions) - 1))])

    # --- moving ---

    def select_fight(self, index: int):
        if not self.fights or not 0 <= index < len(self.fights) or (index == self.fight_index and
                                                                     (self.step, self.beat) == (0, 0)):
            return
        self.fight_index, self.step, self.beat = index, 0, 0
        self.fight_changed.emit()
        self.step_changed.emit()

    def next_fight(self):
        self.select_fight(min(self.fight_index + 1, len(self.fights) - 1))

    def previous_fight(self):
        self.select_fight(max(self.fight_index - 1, 0))

    def set_step(self, step: int):
        """To a step's start (its attack)."""
        self._go(max(0, min(step, self.n_steps - 1)), 0)

    def next_beat(self) -> bool:
        """One beat on; False at the end."""
        index = self.position
        if index >= len(self.positions()) - 1:
            return False
        self.set_position(index + 1)
        return True

    def previous_beat(self):
        self.set_position(self.position - 1)

    def next_step(self) -> bool:
        """To the next attack; False at the last."""
        if self.step >= self.n_steps - 1:
            return False
        self.set_step(self.step + 1)
        return True

    def previous_step(self):
        """To this step's attack, or from there to the one before."""
        self.set_step(self.step if self.beat else self.step - 1)

    def first_step(self):
        self._go(0, 0)

    def last_step(self):
        """To the end of the fight: the last step's last beat."""
        self.set_position(len(self.positions()) - 1)

    def jump_to_divergence(self) -> bool:
        """To where the simulator parts ways: the beat of the differing step where the boards first differ."""
        where = self.detail.divergence_beat() if self.detail else None
        if where is None:
            return False
        self._go(*where)
        return True
