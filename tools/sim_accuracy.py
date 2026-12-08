"""
How well the simulator's odds match real fights. Every fight in the given logs is simulated the way the tracker does
it, and compared with its real result (each fight's ActionBrawlComplete line).

    venv/Scripts/python tools/sim_accuracy.py out.json "%USERPROFILE%/AppData/LocalLow/Good Luck Games/Storybook Brawl/Player-prev.log"
    venv/Scripts/python tools/sim_accuracy.py out.json tests/fixtures/logs/ranked-2games.log.gz --fights 200

Prints the Brier score (0 is perfect; always saying 1/3 each scores 0.667), how often the most likely outcome
happened, calibration by predicted win chance, the biggest surprises and the damage error. out.json holds every
fight, for a closer look. Logs stay on your machine: never commit them (anonymize one with make_fixture_log.py).
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.joinpath('simcheck')))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boards import log_fights  # noqa: E402

OUTCOMES = ('win', 'tie', 'loss')


def simulate(data, me, fights, threads):
    from sbbbattlesim.simulate import _process
    results = _process(data, t=threads, k=max(1, fights // threads), timeout=600)
    damage = defaultdict(list)
    for r in results:
        damage[r.win_id].append(r.damage)
    opponent = next(player for player in data if player != me)
    n = len(results)
    return dict(win=len(damage[me]) / n, tie=len(damage[None]) / n, loss=len(damage[opponent]) / n,
                win_dmgs=damage[me], loss_dmgs=damage[opponent])


def report(rows):
    n = len(rows)
    if not n:
        print("no fights")
        return
    correct = sum(max(OUTCOMES, key=lambda k: r[k]) == r['actual'] for r in rows)
    brier = sum(sum((r[k] - (r['actual'] == k)) ** 2 for k in OUTCOMES) for r in rows) / n
    print(f"fights {n}; most likely outcome happened {correct}/{n} = {correct / n:.0%}; Brier {brier:.3f}")
    print("calibration (predicted win chance -> how often it was won):")
    for lo in range(0, 100, 20):
        bucket = [r for r in rows if lo <= r['win'] * 100 < lo + 20 or (lo == 80 and r['win'] == 1)]
        if bucket:
            print(f"  {lo:3}-{lo + 20:3}%: n={len(bucket):3} predicted {sum(r['win'] for r in bucket) / len(bucket):5.0%}"
                  f" actual {sum(r['actual'] == 'win' for r in bucket) / len(bucket):5.0%}")
    print("surprises (what happened was given under 10%):")
    for r in sorted(rows, key=lambda r: r[r['actual']])[:10]:
        if r[r['actual']] < 0.10:
            print(f"  {r['log']} fight {r['fight']} r{r['round']} {r['my_hero'][9:]} vs {r['opp_hero'][9:]}: "
                  f"W{r['win']:.0%} T{r['tie']:.0%} L{r['loss']:.0%}, actual {r['actual']}")
    errors = [abs(sum(ds) / len(ds) - r['actual_dmg'])
              for r in rows if r['actual'] in ('win', 'loss')
              for ds in [r['win_dmgs'] if r['actual'] == 'win' else r['loss_dmgs']] if ds]
    if errors:
        print(f"damage: mean absolute error {sum(errors) / len(errors):.2f} over {len(errors)} fights")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out', type=Path)
    ap.add_argument('logs', nargs='+')
    ap.add_argument('--fights', type=int, default=400, help="simulated fights per real one")
    ap.add_argument('--threads', type=int, default=4)
    a = ap.parse_args()
    rows, skipped = [], Counter()
    for log in a.logs:
        for i, (rnd, me, data, actual, damage) in enumerate(log_fights(log)):
            if actual is None:
                skipped['no result'] += 1
                continue
            if me not in data or len(data) != 2 or any(v['level'] == 0 for v in data.values()):
                skipped['incomplete board'] += 1
                continue
            try:
                odds = simulate(data, me, a.fights, a.threads)
            except Exception as e:
                skipped[f'{type(e).__name__}: {str(e)[:80]}'] += 1
                continue
            opponent = next(p for p in data if p != me)
            rows.append(dict(log=Path(log).name, fight=i, round=rnd, my_hero=data[me]['hero'] or '',
                             opp_hero=data[opponent]['hero'] or '', actual=actual,
                             actual_dmg=damage, **odds, my_board=data[me], opp_board=data[opponent]))
            print(f"{Path(log).name[:16]:16} r{rnd:>2} W{odds['win']:5.0%} T{odds['tie']:5.0%} L{odds['loss']:5.0%}"
                  f"  actual {actual}", flush=True)
    a.out.write_text(json.dumps(dict(rows=rows, skipped=skipped), default=str))
    report(rows)
    print('skipped:', dict(skipped))


if __name__ == '__main__':
    main()
