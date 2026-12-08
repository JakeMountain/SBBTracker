"""Compare two check.py fingerprints: which boards' fights changed, and any errors.
usage: cmp.py before.json after.json"""
import json
import sys

a, b = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
diff = [k for k in a if a[k] != b.get(k)]
errs = sorted({v for v in list(a.values()) + list(b.values()) if v.startswith('ERR')})
print(f'{len(a)} boards, {len(diff)} differ: {diff[:40]}')
for e in errs:
    print('  ', e)
sys.exit(1 if diff else 0)
