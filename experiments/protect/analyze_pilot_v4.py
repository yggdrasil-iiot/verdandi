"""Pilot analysis of the v4 fast design (plan v4 draft §5): what the pilot fixes before the freeze.

  python analyze_pilot_v4.py OUT.json PILOT_SCHEDULE.json PILOT_RUN

- Baseline and margins: the median write p50 and p99 of the valid base-condition blocks of the A/A
  pairs; delta = 10% of the p50 baseline and 50% of the p99 baseline (owner decision, 2026-10-27).
- A/A noise: the pair differences (second - first) and their Hodges-Lehmann estimate and interval.
- Warm-up: write p50 and p99 per 30 s bin from load start, relative to the block's window values;
  the 120 s warm-up is kept only if every bin from 120 s on lies within the 10-90% range of the
  window's own 30 s bins.
- Periodic write work: the lag (10 s steps) with the largest autocorrelation of the 10 s write-p99
  series inside the window, over 60-300 s, averaged over blocks; a cycle longer than the window would
  show as no peak.
- Step sizes: per multi-condition set, each condition's p50 and p99 minus the base condition's.
"""
import csv, gzip, json, math, statistics, sys

from analyze_p4 import wilcoxon_ci

M = ('write_p50_ms', 'write_p99_ms')
TIMEOUT = 5_000_000_000


def pct(xs, q):
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, math.ceil(q * len(xs)) - 1))] if xs else None


def blocks_of(state, uid):
    st = state['units'].get(uid) or {}
    a = next((a for a in st.get('attempts', []) if a.get('status') == 'complete' and all(b.get('valid') for b in a['blocks'])
              and not state['invocations'][a['invocation']].get('invalid')), None)
    return None if a is None else [(b['condition'], b['dir']) for b in a['blocks']]


def profile(d):
    marks = {m['label']: m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl'))}
    w0, a, z = marks['warmup'], marks['measure'], marks['stop']
    lat = []
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        if r['kind'] == 'w':
            s = int(r['sched_ns'])
            lat.append((s, (min(int(r['end_ns']) - s, TIMEOUT) if r['outcome'] == 'ok' else TIMEOUT) / 1e6))
    win = [v for s, v in lat if a <= s < z]
    p50, p99 = pct(win, .5), pct(win, .99)
    bins = lambda lo, hi, w: {int((s - lo) // (w * 1e9)): [] for s, _ in lat if lo <= s < hi}
    wb, ib, tb = bins(w0, a, 30), bins(a, z, 30), bins(a, z, 10)
    for s, v in lat:
        if w0 <= s < a:
            wb[int((s - w0) // 30e9)].append(v)
        elif a <= s < z:
            ib[int((s - a) // 30e9)].append(v)
            tb[int((s - a) // 10e9)].append(v)
    warm = {k * 30: (pct(v, .5) / p50, pct(v, .99) / p99) for k, v in wb.items() if len(v) > 100}
    inwin = [(pct(v, .5) / p50, pct(v, .99) / p99) for v in ib.values() if len(v) > 100]
    series = [pct(tb[k], .99) for k in sorted(tb) if len(tb[k]) > 30]
    return warm, inwin, series


def autocorr(x, lag):
    n, mu = len(x), statistics.mean(x)
    den = sum((v - mu) ** 2 for v in x)
    return sum((x[i] - mu) * (x[i + lag] - mu) for i in range(n - lag)) / den if den else 0.0


def main(out, schedule_path, run):
    sched = json.load(open(schedule_path))
    state = json.load(open(f'{run}/state.json'))
    base = sched['base']
    summ = lambda d: json.load(open(f'{d}/summary.json'))
    aa = [blocks_of(state, u['id']) for u in sched['units'] if u['kind'] == 'aa']
    aa = [b for b in aa if b]
    base_vals = [summ(d) for pair in aa for _, d in pair]
    baseline = {m: statistics.median(s[m] for s in base_vals) for m in M} if base_vals else None
    delta = None if baseline is None else {'write_p50_ms': round(0.10 * baseline['write_p50_ms'], 3),
                                           'write_p99_ms': round(0.50 * baseline['write_p99_ms'], 2)}
    diffs = [tuple(summ(p[1][1])[m] - summ(p[0][1])[m] for m in M) for p in aa]
    noise = {m: {'n': len(diffs), 'diffs': [d[i] for d in diffs],
                 'hl_ci95': list(wilcoxon_ci([d[i] for d in diffs])) if len(diffs) >= 6 else None} for i, m in enumerate(M)}
    warm, inwin, lags = {}, [], {}
    dirs = [d for pair in aa for _, d in pair]
    for d in dirs:
        w, iw, series = profile(d)
        for t, v in w.items():
            warm.setdefault(t, []).append(v)
        inwin += iw
        for lag in range(6, min(31, len(series) // 2)):
            lags.setdefault(lag * 10, []).append(autocorr(series, lag))
    q = lambda xs, p: sorted(xs)[int(p * (len(xs) - 1))] if xs else None
    rng = {m: (q([v[i] for v in inwin], .1), q([v[i] for v in inwin], .9)) for i, m in enumerate(('p50', 'p99'))}
    warm_med = {t: {'p50': statistics.median(v[0] for v in vs), 'p99': statistics.median(v[1] for v in vs)} for t, vs in sorted(warm.items())}
    settled = all(rng['p50'][0] <= x['p50'] <= rng['p50'][1] and rng['p99'][0] <= x['p99'] <= rng['p99'][1]
                  for t, x in warm_med.items() if t >= 120) if warm_med and inwin else None
    acf = {lag: statistics.mean(v) for lag, v in sorted(lags.items())}
    steps = []
    for u in sched['units']:
        if u['kind'] == 'set' and (bs := blocks_of(state, u['id'])):
            vals = {c: summ(d) for c, d in bs}
            steps.append({c: {m: vals[c][m] - vals[base][m] for m in M} for c in vals if c != base})
    res = {'engine': sched['engine'], 'rate': sched['units'][0]['rate'], 'aa_pairs_used': len(aa), 'baseline': baseline,
           'delta': delta, 'aa_noise': noise, 'warmup_ratio_by_30s': warm_med, 'window_30s_ratio_10_90': rng,
           'warmup_120s_settled': settled, 'p99_autocorr_by_lag_s': acf,
           'p99_cycle_s': max(acf, key=acf.get) if acf else None, 'set_steps': steps}
    with open(out, 'w') as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: res[k] for k in ('engine', 'rate', 'aa_pairs_used', 'baseline', 'delta', 'warmup_120s_settled',
                                          'p99_cycle_s')}, indent=1))
    return res


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
