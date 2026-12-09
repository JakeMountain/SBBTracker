"""
Check the combat trigger-order rules (docs/combat-trigger-order.md) against game logs: per rule, in how many steps the
situation occurred, how often the rule held, and every counterexample. How it works: sbbtracker/trigger_order.py.

    venv/Scripts/python tools/trigger_order.py tests/fixtures/logs/ranked-2games.log.gz
    venv/Scripts/python tools/trigger_order.py --saved --game-logs              # every log on this machine
    venv/Scripts/python tools/trigger_order.py LOG... --discover [--min 5]      # which sources always come in one order
    venv/Scripts/python tools/trigger_order.py LOG... --update-doc              # refresh the reference's Evidence lines

Real logs hold names: counterexamples print the log's file name, fight, step and line, never the log's text.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sbbtracker import fight_replay as fr  # noqa: E402
from sbbtracker import trigger_order as to  # noqa: E402

DOC = Path(__file__).resolve().parents[1] / 'docs' / 'combat-trigger-order.md'


def local_logs(saved: bool, game: bool) -> list:
    logs = []
    if saved:
        base = Path(os.path.expandvars(r'%APPDATA%\SBBTracker'))
        logs += sorted(base.glob('saved-logs/*.log*')) + sorted(base.glob('matches/*.log.gz'))
    if game:
        folder = Path(os.path.expandvars(r'%USERPROFILE%\AppData\LocalLow\Good Luck Games\Storybook Brawl'))
        logs += [p for p in (folder / 'Player.log', folder / 'Player-prev.log') if p.exists()]
    return logs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('logs', nargs='*')
    ap.add_argument('--saved', action='store_true', help="also the tracker's saved logs and per-game logs")
    ap.add_argument('--game-logs', action='store_true', help="also the game's own Player.log and Player-prev.log")
    ap.add_argument('--discover', action='store_true')
    ap.add_argument('--min', type=int, default=3, help='with --discover: the fewest steps a pair must share')
    ap.add_argument('--update-doc', action='store_true')
    a = ap.parse_args()
    fights = []
    for log in [Path(p) for p in a.logs] + local_logs(a.saved, a.game_logs):
        found = fr.read_fights(log)
        print(f'{log.name[:30]:30} {len(found)} fights')
        fights += found
    if a.discover:
        pairs = to.discover(fights, a.min)
        print(f'\n{len(pairs)} pairs of sources seen together in >= {a.min} steps')
        print('always in one order (candidate rules):')
        for (x, y), (xy, yx) in sorted(pairs.items(), key=lambda kv: -sum(kv[1])):
            if not (xy and yx):
                first, second = (x, y) if xy else (y, x)
                print(f'  {max(xy, yx):4}  {first}  before  {second}')
        print('both orders (the order depends on something else):')
        for (x, y), (xy, yx) in sorted(pairs.items(), key=lambda kv: -sum(kv[1])):
            if xy and yx:
                print(f'  {xy:3}/{yx:<3} {x}  vs  {y}')
        return
    results = to.check_fights(fights)
    print(f'\n{"rule":7} {"steps":>6} {"held":>6} {"broken":>6}  confidence  title')
    for r in results.values():
        print(f'{r.rule.id:7} {r.applicable:6} {r.held:6} {len(r.violations):6}  {to.confidence(r):10}  {r.rule.title}')
    for r in results.values():
        for log, fight, step, line, why in r.violations:
            print(f'  {r.rule.id} {log[:24]} fight {fight} step {step} line {line}: {why}')
    if a.update_doc:
        DOC.write_text(to.update_doc(DOC.read_text(encoding='utf-8'), results), encoding='utf-8')
        print(f'updated {DOC}')


if __name__ == '__main__':
    main()
