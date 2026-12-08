"""
Fingerprint the simulator: run every board (simcheck/boards.py) with fixed seeds and hash the results. Two runs of
the same simulator must match (the simulator is reproducible); a change that shouldn't alter any fight must match
the run before it. Compare two runs with cmp.py.

    venv/Scripts/python tools/simcheck/check.py sbbtracker/SBBBattleSim before.json
    (change the simulator)
    venv/Scripts/python tools/simcheck/check.py sbbtracker/SBBBattleSim after.json
    venv/Scripts/python tools/simcheck/cmp.py before.json after.json

Set PYTHONHASHSEED=0 for runs that will be compared. --perturb N allocates junk between fights, so object addresses
differ: the fingerprint must not change.
"""
import argparse
import hashlib
import json
import os
import random
import sys
from copy import deepcopy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def hash_name(name):
    return int(hashlib.md5(name.encode()).hexdigest()[:8], 16)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pkg', help="the folder holding the sbbbattlesim package (e.g. sbbtracker/SBBBattleSim)")
    ap.add_argument('out')
    ap.add_argument('--perturb', type=int, default=None)
    ap.add_argument('--fights', type=int, default=20)
    ap.add_argument('--only', default=None, help="comma-separated board names")
    ap.add_argument('--no-stats', action='store_true', help="leave the advanced stats out of the fingerprint")
    ap.add_argument('--log', action='append', default=[], help="also every fight in this game log")
    a = ap.parse_args()
    sys.path.insert(0, os.path.abspath(a.pkg))
    import logging
    logging.basicConfig(level=logging.WARNING)
    import sbbbattlesim
    assert os.path.abspath(sbbbattlesim.__file__).startswith(os.path.abspath(a.pkg)), sbbbattlesim.__file__
    from sbbbattlesim.combat import fight
    from sbbbattlesim.player import Player
    from boards import load_boards
    boards = load_boards(a.log)
    junk_rng = random.Random(a.perturb or 0)
    junk = []
    out = {}
    for name, data in boards.items():
        if a.only and name not in a.only.split(','):
            continue
        random.seed(hash_name(name))
        res = []
        try:
            for _ in range(a.fights):
                if a.perturb is not None:
                    junk.append([object() for _ in range(junk_rng.randrange(1, 200))])
                    junk.append('x' * junk_rng.randrange(1, 5000))
                r = fight(*(Player(id=k, **d) for k, d in deepcopy(data).items()))
                res.append((r.win_id, r.damage, r.first_attacker) if a.no_stats else
                           (r.win_id, r.damage, sorted(r.adv_stats.items()), r.first_attacker))
            out[name] = hashlib.md5(repr(res).encode()).hexdigest()[:12]
        except Exception as e:
            out[name] = f'ERR {type(e).__name__}: {str(e)[:60]}'
    with open(a.out, 'w') as f:
        json.dump(out, f, indent=0)
    print(f'{len(out)} boards', sbbbattlesim.__file__)


if __name__ == '__main__':
    main()
