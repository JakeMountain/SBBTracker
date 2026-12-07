"""Stand-ins for the simulator's simulate_brawl, importable by the pool's worker processes. Keep this light."""
import time

from sbbbattlesim.exceptions import SBBBSCrocException


class Fight:
    def __init__(self, win_id, damage):
        self.win_id, self.damage, self.adv_stats = win_id, damage, {}


def fights(data, k):
    return [Fight("me", 3) for _ in range(k)]


def unsupported_board(data, k):
    raise SBBBSCrocException


def never_finishes(data, k):
    time.sleep(60)
