"""
A simulator bug for the fight replay's tests. They need a fight of the fixture log that the simulator gets wrong, and
the one they were written around (fight 21: a Shoulder Faeries out of Wombats in Disguise, 35/14 in the log) replays
cleanly since the simulator got it right. While the bug is planted, a simulated fight is reported as an older simulator
played it: the Faeries are 16/14 (the strongest Evil's Attack in place of all its Attack), at step 8, and once that has
happened the fight goes on for two attacks after the log ends, the case of step lists of different lengths those tests
also cover. Use it as a module fixture:

    def setUpModule(): planted_bug.plant()
    def tearDownModule(): planted_bug.remove()
"""
import sbbfight

FAERIES = 'SBB_CHARACTER_GOODANDEVILSISTERS'
WRONG = (16, 14)
REPORTED = {(20, 14): (17, 14), (35, 14): WRONG}  # as it arrives (without Three of Swords' +3), and what it makes of itself

_watch = sbbfight.watch
_planted = 0


class _Wrong(sbbfight.Watcher):
    """Passes a fight on to the watcher that follows it, with the bug in it."""

    def __init__(self, watcher):
        self.watcher = watcher
        self.happened = False
        self.last = {}  # the board before this event
        self.fell = None  # the last character that died, and its stats before

    def choose(self, kind, by, options):
        return self.watcher.choose(kind, by, options)

    def saw(self, kind, board, *what):
        board = {who: REPORTED.get(stats, stats) if who.id == FAERIES else stats for who, stats in board.items()}
        self.happened = self.happened or any(who.id == FAERIES and stats == WRONG for who, stats in board.items())
        if kind == 'death':
            self.fell = what[0], self.last.get(what[0], (1, 1))
        if kind == 'end' and self.happened:
            (fallen, stats), standing = self.fell, next(who for who in board if who.player != self.fell[0].player)
            board[fallen] = stats  # (it is still there, and they fight on)
            self.watcher.saw('attack', board, standing, fallen, False)
            self.watcher.saw('attack', board, fallen, standing, False)
        self.last = board
        self.watcher.saw(kind, board, *what)


def plant():
    global _planted
    _planted += 1
    sbbfight.watch = lambda boards, watcher, *args, **kwargs: _watch(boards, _Wrong(watcher), *args, **kwargs)


def remove():
    global _planted
    _planted -= 1
    if _planted <= 0:
        _planted = 0
        sbbfight.watch = _watch
