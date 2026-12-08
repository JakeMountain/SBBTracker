"""
Win/loss/tie rates per board, simulator A vs simulator B, many fights each with independent seeds. For changes that
should move the odds only where intended (a card fix): every other board should differ only by chance.
usage: stat_cmp.py <pkgA> <pkgB> <fights per board> [workers]
(pkgA / pkgB: folders that each hold an sbbbattlesim package, e.g. two checkouts of the simulator)
"""
import concurrent.futures
import math
import os
import random
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))


def run(pkg, name, data, fights, seed):
    sys.path.insert(0, pkg)
    import logging
    logging.basicConfig(level=logging.WARNING)
    from copy import deepcopy
    from sbbbattlesim.combat import fight
    from sbbbattlesim.player import Player
    random.seed(seed)
    me = next(iter(data))
    c = Counter()
    dmg = 0
    try:
        for _ in range(fights):
            r = fight(*(Player(id=k, **d) for k, d in deepcopy(data).items()))
            c['W' if r.win_id == me else ('T' if r.win_id is None else 'L')] += 1
            dmg += r.damage if r.win_id == me else (-r.damage if r.win_id else 0)
    except Exception:
        return name, None
    return name, (c['W'], c['L'], c['T'], dmg)


def main():
    a, b, n = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), int(sys.argv[3])
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else 8
    sys.path.insert(0, HERE)
    from boards import load_boards
    boards = load_boards()
    res = {'A': {}, 'B': {}}
    with concurrent.futures.ProcessPoolExecutor(workers) as ex:
        futs = {}
        for name, data in boards.items():
            futs[ex.submit(run, a, name, data, n, 1000 + hash(name) % 1000)] = 'A'
            futs[ex.submit(run, b, name, data, n, 5000 + hash(name) % 1000)] = 'B'
        for f in concurrent.futures.as_completed(futs):
            name, r = f.result()
            res[futs[f]][name] = r
    worst = []
    for name in boards:
        ra, rb = res['A'].get(name), res['B'].get(name)
        if not ra or not rb:
            continue
        for k, label in ((0, 'W'), (1, 'L'), (2, 'T')):
            pa, pb = ra[k] / n, rb[k] / n
            p = (ra[k] + rb[k]) / (2 * n)
            se = math.sqrt(max(p * (1 - p), 1e-9) * 2 / n)
            worst.append((abs(pa - pb) / se, name, label, pa, pb))
    worst.sort(reverse=True)
    zs = [w[0] for w in worst]
    print(f'{len(zs)} comparisons; |z|>2: {sum(z > 2 for z in zs)} (expect ~{0.046 * len(zs):.0f} by chance), '
          f'|z|>3: {sum(z > 3 for z in zs)}')
    for z, name, label, pa, pb in worst[:8]:
        print(f'  z={z:4.1f} {name:24s} {label} {pa:.3f} -> {pb:.3f}')


if __name__ == '__main__':
    main()
