"""
What the simulator makes of every board (simcheck/boards.py), with fixed seeds. Two runs of the same simulator give the
same file; a change that shouldn't alter any fight must match the run before it, and one that should must alter only the
boards it is about. Compare two runs with cmp.py.

    venv/Scripts/python tools/simcheck/check.py sbbtracker/SBBBattleSim before.json
    (change the simulator, and build it: tools/build_engine.py)
    venv/Scripts/python tools/simcheck/check.py sbbtracker/SBBBattleSim after.json
    venv/Scripts/python tools/simcheck/cmp.py before.json after.json
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('simulator', type=Path, help="a checkout of SBBBattleSim, built (tools/build_engine.py)")
    ap.add_argument('out')
    ap.add_argument('--fights', type=int, default=4000, help="per board")
    ap.add_argument('--only', default=None, help="comma-separated board names")
    ap.add_argument('--log', action='append', default=[], help="also every fight in this game log")
    a = ap.parse_args()
    package = a.simulator.resolve() / 'rust' / 'python' / 'python'
    sys.path.insert(0, str(package))
    import sbbfight
    assert Path(sbbfight.__file__).resolve().is_relative_to(package), sbbfight.__file__
    from boards import load_boards
    out = {}
    for name, data in load_boards(a.log).items():
        if a.only and name not in a.only.split(','):
            continue
        try:
            odds = sbbfight.simulate(data, a.fights, seed=int(hashlib.md5(name.encode()).hexdigest()[:8], 16))
        except Exception as e:
            out[name] = {'error': f'{type(e).__name__}: {str(e)[:60]}'}
            continue
        me = next(iter(data))
        margins = [(0 if r.win_id is None else r.damage if r.win_id == me else -r.damage, r.count) for r in odds.results]
        out[name] = {'fights': a.fights, 'margins': sorted(margins), 'counts': odds.counts}
    with open(a.out, 'w') as f:
        json.dump(out, f)
    print(f'{len(out)} boards', sbbfight.__file__)


if __name__ == '__main__':
    main()
