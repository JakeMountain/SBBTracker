"""
Compare two check.py runs: which boards' fights changed, by how much their odds did, and any errors.
usage: cmp.py before.json after.json

A change to how the simulator draws its random numbers alters fights but not odds: then the changed boards' |z| are those
of chance (about 1 in 20 over 2, 1 in 370 over 3). A change of a rule shows as large ones.
"""
import json
import math
import sys


def odds(board):
    """(win chance, loss chance, mean margin, its variance) from the first player's side."""
    n, margins = board['fights'], board['margins']
    mean = sum(m * c for m, c in margins) / n
    return (sum(c for m, c in margins if m > 0) / n, sum(c for m, c in margins if m < 0) / n, mean,
            sum((m - mean) ** 2 * c for m, c in margins) / n)


def z(a, b, variance_a, variance_b, n, m):
    return abs(a - b) / math.sqrt(max(variance_a / n + variance_b / m, 1e-9))


a, b = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
diff = [name for name in a if a[name] != b.get(name)]
print(f'{len(a)} boards, {len(diff)} differ')
rows = []
for name in diff:
    if name not in b or 'error' in a[name] or 'error' in b[name]:
        print(f"  {name}: {a[name].get('error', 'played')} -> {b.get(name, {}).get('error', 'played' if name in b else 'gone')}")
        continue
    (win, loss, margin, spread), (win2, loss2, margin2, spread2) = odds(a[name]), odds(b[name])
    n, m = a[name]['fights'], b[name]['fights']
    worst = max(z(win, win2, win * (1 - win), win2 * (1 - win2), n, m),
                z(loss, loss2, loss * (1 - loss), loss2 * (1 - loss2), n, m), z(margin, margin2, spread, spread2, n, m))
    rows.append((worst, f'  |z| {worst:5.1f}  {name:32} win {win:6.1%} -> {win2:6.1%}  loss {loss:6.1%} -> {loss2:6.1%}  '
                        f'damage {margin:+.1f} -> {margin2:+.1f}'))
rows.sort(reverse=True)
print(*(text for _, text in rows[:15]), sep='\n')
if len(rows) > 15:
    print(f'  ... and {len(rows) - 15} more, {sum(worst > 3 for worst, _ in rows[15:])} of them over 3')
sys.exit(1 if diff else 0)
