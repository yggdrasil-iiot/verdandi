"""Offline replay of the Governor on the registered reconciler runs (unregistered, descriptive, no verdict).

  python analyze_governor_replay.py OUT.json

Uses the analysed blocks of the two registered reconciler runs (analyze_main.load_units on each run's frozen
schedule): run main (docs/PROTECTION-RECONCILE-RESULT-PG-20261111.md, no budget, the strong positive) and run B
(docs/PROTECTION-RECONCILE-B-RESULT-PG-20261112.md, budget 3,000 rows/s, the weak positive). C1 of run B is the
calibration baseline; C1 of run main is an independent baseline. Inputs are the load generator's writes of each
block's 'measure'..'stop' window (rtt = end - start, scheduled = end - sched, as the Governor's p99 and
scheduled_p99) and the primary's slow samples (pg_stat_io client-backend relation writes, 5 s apart).

1. Current Governor (src/internal/control/control.go Governor.Update): every 200 ms one stream over
   [t - 2.2 s, t - 1.2 s]; warn, 0.85 x hard and hard on the rtt p99, 0.65 / 0.8 / 1.0 x scheduled on the
   scheduled p99, the stream validity rule (n >= 10, tps >= 19, no errors) and the recovery rule (PAUSED under
   2 s of health, DEGRADED under 10 s). Host CPU, memory, disk and metric freshness are not replayed (the
   protection harness has no Governor metric feed). Limit sets: the frozen 2026-10-19 linux/db-a limits and the
   same limits scaled by k. Reported: share of time NORMAL (the only mode in which the reconciler reads).
2. Candidate signal, exceedance rate: share of writes with scheduled latency above T over a rolling 20 s window
   every 1 s, T = the pooled write latency p95 or p99 of the calibration baseline; boundary = the 99th percentile of
   the calibration baseline's window rates. Reported: rate quantiles and the share of windows above the boundary.
3. Candidate signal, client-backend writes: per slow-sample interval, the rate of pg_stat_io client-backend
   relation writes; boundary = the calibration baseline's 99th percentile; same report.
Windows overlap, so shares are descriptive, not false-alarm probabilities.
"""
import bisect, csv, gzip, json, os, sys

import analyze_main as am
import analyze_dbz as ad  # noqa: F401  installs the C2D/C2DR -> C2 validity mapping

RUNTIME = 'D:/Eidos-Reference-Archive/working/runtime/protect'
RUNS = {'main': f'{RUNTIME}/reconcile-main', 'B': f'{RUNTIME}/reconcile-b'}
FROZEN = {'hard': 23.7958090000393, 'warn': 15.09127999957127, 'scheduled': 28.28997988934134}  # config/frozen-limits.json linux/db-a
SCALES = (1, 1.5, 2, 3, 5, 8, 10)
NS = 1_000_000


def pct(a, p):
    return sorted(a)[int((len(a) - 1) * p)] if a else None


def q(a, ps=(.5, .9, .95, .99)):
    a = sorted(a)
    return {f'q{p}': round(a[int((len(a) - 1) * p)], 4) for p in ps} | {'n': len(a)} if a else {'n': 0}


def blocks():
    out = []
    for run, root in RUNS.items():
        sched = json.load(open(f'{root}/schedule.json'))
        units, _ = am.load_units([f'{root}/run'], sched)
        for uid, bl in sorted(units.items()):
            for b in bl:
                if b['condition'] in ('C1', 'C2DR'):
                    out.append({'run': run, 'unit': uid, 'condition': b['condition'], 'dir': b['dir']})
    return out


def window(d):
    m = {x['label']: x for x in map(json.loads, open(f'{d}/markers.jsonl'))}
    return m['measure']['mono_ns'], m['stop']['mono_ns']


def writes(d, a, b):
    """(sched, rtt_ms, scheduled_ms, ok) of every write scheduled in the window."""
    out = []
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        s = int(r['sched_ns'])
        if r['kind'] == 'w' and a <= s < b:
            e = int(r['end_ns'])
            out.append((s, (e - int(r['start_ns'])) / NS, (e - s) / NS, r['outcome'] == 'ok'))
    out.sort()
    return out


def governor(ws, a, b, lim):
    """Share of 200 ms steps in NORMAL under Governor.Update with one stream."""
    ts = [w[0] for w in ws]
    healthy, normal, steps, t = a, 0, 0, a + int(2.2e9)
    while t <= b:
        i, j = bisect.bisect_left(ts, t - int(2.2e9)), bisect.bisect_left(ts, t - int(1.2e9))
        win = ws[i:j]
        rtt = [w[1] for w in win if w[3]]
        sch = [w[2] for w in win if w[3]]
        bad = len(rtt) < 10 or len(rtt) < 19 or len(rtt) != len(win)  # n >= 0.5 x 20, tps >= 0.95 x 20, no errors
        p, s = pct(rtt, .99), pct(sch, .99)
        if not bad and (p > lim['hard'] or s > lim['scheduled']):
            bad = True
        hold = bad or (not bad and (p >= .85 * lim['hard'] or s >= .8 * lim['scheduled'])) or \
            (not bad and (p > lim['warn'] or s > .65 * lim['scheduled']))
        if hold:
            healthy = t
        elif t - healthy >= 10e9:
            normal += 1
        steps += 1
        t += int(0.2e9)
    return normal, steps


def exceedance(ws, a, b, T, span=20e9, step=1e9):
    ts = [w[0] for w in ws]
    out, t = [], a + int(span)
    while t <= b:
        i, j = bisect.bisect_left(ts, t - int(span)), bisect.bisect_left(ts, t)
        win = ws[i:j]
        if win:
            out.append(sum(1 for w in win if not w[3] or w[2] > T) / len(win))
        t += int(step)
    return out


def backend_writes(d, a, b):
    ss = [s for s in map(json.loads, gzip.open(f'{d}/samples.jsonl.gz', 'rt')) if s.get('slow') and a <= s['mono_ns'] <= b]

    def w(s):
        for r in s['primary']['io']:
            if r['backend_type'] == 'client backend' and r['object'] == 'relation' and r['context'] == 'normal':
                return r.get('writes') or 0
        return 0
    return [(w(y) - w(x)) / ((y['mono_ns'] - x['mono_ns']) / 1e9) for x, y in zip(ss, ss[1:])]


def main(out):
    bl = blocks()
    data = {}
    for x in bl:
        a, b = window(x['dir'])
        data[x['dir']] = (x, writes(x['dir'], a, b), a, b, backend_writes(x['dir'], a, b))
    groups = {f"{r}-{c}": [v for v in data.values() if v[0]['run'] == r and v[0]['condition'] == c]
              for r in RUNS for c in ('C1', 'C2DR')}
    calib = groups['B-C1']
    rep = {'mode': 'unregistered offline replay, descriptive, no verdict',
           'blocks': {g: len(v) for g, v in groups.items()}, 'governor_normal_share': {}, 'exceedance': {},
           'backend_writes_per_s': {}}
    for k in SCALES:
        lim = {n: v * k for n, v in FROZEN.items()}
        row = {}
        for g, v in groups.items():
            n = s = 0
            for _, ws, a, b, _ in v:
                x, y = governor(ws, a, b, lim)
                n, s = n + x, s + y
            row[g] = round(n / s, 3)
        rep['governor_normal_share'][f'x{k}'] = {'warn_ms': round(lim['warn'], 2), 'hard_ms': round(lim['hard'], 2),
                                                 'scheduled_ms': round(lim['scheduled'], 2), **row}
    pooled = sorted(w[2] for _, ws, *_ in calib for w in ws if w[3])
    for name, p in (('T_p95', .95), ('T_p99', .99)):
        T = pooled[int((len(pooled) - 1) * p)]
        rates = {g: [r for _, ws, a, b, _ in v for r in exceedance(ws, a, b, T)] for g, v in groups.items()}
        bound = pct(rates['B-C1'], .99)
        rep['exceedance'][name] = {'T_ms': round(T, 3), 'boundary': round(bound, 4),
                                   **{g: q(r) | {'share_above_boundary': round(sum(1 for x in r if x > bound) / len(r), 4)}
                                      for g, r in rates.items()}}
    bw = {g: [r for *_, w in v for r in w] for g, v in groups.items()}
    bound = pct(bw['B-C1'], .99)
    rep['backend_writes_per_s'] = {'boundary': round(bound, 1),
                                   **{g: q(r) | {'share_above_boundary': round(sum(1 for x in r if x > bound) / len(r), 4)}
                                      for g, r in bw.items()}}
    with open(out, 'w') as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep, indent=1))


if __name__ == '__main__':
    main(sys.argv[1])
