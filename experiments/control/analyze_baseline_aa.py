"""Summarize an A/A baseline run: false-failure rate, failing gate terms, and per-window covariates."""
import json, sys, math
from pathlib import Path


def upper95(k, n):
    # One-sided 95% Clopper-Pearson upper bound for k failures in n windows.
    if n == 0:
        return None
    if k == n:
        return 1.0
    lo, hi = k / n, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        tail = sum(math.comb(n, i) * mid ** i * (1 - mid) ** (n - i) for i in range(k + 1))
        lo, hi = (mid, hi) if tail > .05 else (lo, mid)
    return hi


def main(path):
    r = json.loads(Path(path).read_text())
    ws = r['windows']
    n, k = len(ws), sum(not w['pass'] for w in ws)
    print(f"windows {n}  failed {k}  rate {k / n if n else 0:.1%}  95% upper {upper95(k, n):.1%}")
    terms = {}
    for w in ws:
        for key, g in w['gates'].items():
            for m, ok in g.items():
                if not ok:
                    terms[f'{key}:{m}'] = terms.get(f'{key}:{m}', 0) + 1
    print('failing terms', terms)
    print('win  pass  linRTT  linSCH  winRTT  winSCH  vmHBmax  winHBp99  deadA  top')
    for w in ws:
        st = w['stats']
        lin = [st[x] for x in st if x.startswith('linux')]
        win = [st[x] for x in st if x.startswith('windows')]
        hb = w['heartbeat']
        dead = w['pg_before'].get('db-a', {}).get('operational', {}).get('dead')
        top = ', '.join(f'{p} {c:.0f}' for p, c in list(w['top_processes'].items())[1:5])
        print(f"{w['name']}  {'P' if w['pass'] else 'F'}  "
              f"{max(x['p99'] or 0 for x in lin):6.1f}  {max(x['scheduled_p99'] or 0 for x in lin):6.1f}  "
              f"{max(x['p99'] or 0 for x in win):6.1f}  {max(x['scheduled_p99'] or 0 for x in win):6.1f}  "
              f"{hb['linux']['max'] or 0:7.1f}  {hb['windows']['p99'] or 0:8.1f}  {dead}  {top}")


if __name__ == '__main__':
    main(sys.argv[1])
