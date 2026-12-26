"""p99 series for the offline breaker replay (verdandi-fanout breaker-replay; src/internal/control/breaker.go).

  python breaker_series.py protect OUT.json        # registered reconciler runs main and B
  python breaker_series.py dose DOSE_DIR OUT.json  # step 4 dose-response run (experiments/vslice/v3_dose_response.py)

protect: for every analysed C1 and C2DR block of the two registered reconciler runs (as analyze_governor_replay.py),
the Governor's sample every 200 ms over the measure..stop window: the scheduled-latency p99 of the writes scheduled
in [t - 2.2 s, t - 1.2 s], missing (null) when the stream is invalid by Governor.Update's rule (under 19 ok writes,
or any failed write). Groups main-C1, main-C2DR, B-C1, B-C2DR.

dose: for every block of the dose-response run, the per-second write p99 that mes-load measured from each request's
scheduled time (load/latency.jsonl), missing when the second had no write or a failed or dropped one. Groups
dose-D0, dose-D1, dose-D3, dose-D10, dose-DU.
"""
import bisect, json, sys
from pathlib import Path

NS = 1_000_000


def protect():
    import analyze_governor_replay as g
    out = []
    for x in g.blocks():
        a, b = g.window(x['dir'])
        ws = g.writes(x['dir'], a, b)
        ts = [w[0] for w in ws]
        p99, t = [], a + int(2.2e9)
        while t <= b:
            i, j = bisect.bisect_left(ts, t - int(2.2e9)), bisect.bisect_left(ts, t - int(1.2e9))
            win = ws[i:j]
            sch = [w[2] for w in win if w[3]]
            p99.append(None if len(sch) < 19 or len(sch) != len(win) else round(g.pct(sch, .99), 3))
            t += int(0.2e9)
        out.append({'name': f"{x['run']}/{x['unit']}", 'group': f"{x['run']}-{x['condition']}", 'step_ms': 200, 'p99': p99})
    return out


def dose(d):
    out = []
    for blk in sorted(p for p in Path(d).iterdir() if p.is_dir() and (p / 'load' / 'latency.jsonl').exists()):
        rows = {}
        for r in map(json.loads, open(blk / 'load' / 'latency.jsonl')):
            if r['kind'] == 'write':
                rows[r['t']] = r
        t0, t1 = min(rows), max(rows)
        p99 = []
        for t in range(t0, t1 + 1):
            r = rows.get(t)
            p99.append(None if not r or not r['n'] or r['failures'] or r['dropped'] else r['p99'])
        out.append({'name': blk.name, 'group': 'dose-' + blk.name.split('-', 1)[1], 'step_ms': 1000, 'p99': p99})
    return out


if __name__ == '__main__':
    ss = protect() if sys.argv[1] == 'protect' else dose(sys.argv[2])
    with open(sys.argv[-1], 'w') as f:
        json.dump({'series': ss}, f)
    print({g: sum(1 for s in ss if s['group'] == g) for g in sorted({s['group'] for s in ss})})
