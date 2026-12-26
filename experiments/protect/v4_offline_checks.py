"""Offline checks for a faster source-protection design, on the PostgreSQL main-test data (plan v3.5).

  A. Registered per-unit differences (analyze_main.load_units), checked against analysis.json.
  1. Early stopping in hindsight: intervals at looks 8/12/16(/20) in schedule order, and pass rates of
     random subsets of 8 and 12 units.
  2. Boundary calibration: resample the centred main-test differences, run looks with a constant
     per-look level alpha', and report pass / NOT_PROTECTED probabilities and expected n.
  3. Checkpoint phase: write p50/p99 in 10 s bins against time since the last checkpoint start.
  4. Warm-up: C2/C3 convergence time; write p50 during warm-up and the first window minute relative
     to the window p50.
Writes JSON to argv[1]; RUN_DIR defaults to the archived PostgreSQL main-test run.

  python v4_offline_checks.py results/v4-evidence/offline-checks.json [RUN_DIR]
"""
import csv, gzip, json, math, os, random, statistics, sys
from collections import defaultdict

PROT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROT)
from analyze_main import load_units  # noqa: E402
from analyze_p4 import wilcoxon_ci  # noqa: E402

ROOT = sys.argv[2] if len(sys.argv) > 2 else 'D:/Eidos-Reference-Archive/working/runtime/protect/main-v35'
SCHED = json.load(open(f'{PROT}/schedule-v3.2-PG.json'))
A = json.load(open(f'{PROT}/results/main-v35/analysis.json', encoding='utf-8'))
DELTA = (0.406, 6.33)
M = ('write_p50_ms', 'write_p99_ms')
out = {}

units, rec = load_units([ROOT], SCHED)
order = [u['id'] for u in SCHED['units'] if u['rate'] == 400]


def diffs(a, b, prefix):
    rows = []
    for uid in order:
        if not uid.startswith(prefix) or uid not in units:
            continue
        by = {x['condition']: x for x in units[uid]}
        if a in by and b in by:
            rows.append((uid, tuple(by[b]['summary'][m] - by[a]['summary'][m] for m in M)))
    return rows


D = {'C1-C0': diffs('C0', 'C1', 'P'), 'C2-C1': diffs('C1', 'C2', 'S'), 'C3-C1': diffs('C1', 'C3', 'S')}
reg = {c['comparison']: c for c in A['confirmatory']}
out['A_match'] = {k: [round(wilcoxon_ci([r[1][i] for r in v])[0], 4) for i in (0, 1)] + [reg[k]['write_p50_ms']['hl'], reg[k]['write_p99_ms']['hl']]
                  for k, v in D.items()}


def verdict(rows, conf):
    res = []
    for i in (0, 1):
        hl, lo, hi = wilcoxon_ci([r[i] for r in rows], conf)
        res.append((hl, lo, hi))
    if all(r[2] < DELTA[i] for i, r in enumerate(res)):
        v = 'PASS'
    elif any(r[1] > DELTA[i] for i, r in enumerate(res)):
        v = 'NOT_PROTECTED'
    else:
        v = 'CONTINUE'
    return v, res


# 1. Hindsight trace and random subsets (unadjusted 95%).
LOOKS = {'C1-C0': [8, 12, 16], 'C2-C1': [8, 12, 16, 20], 'C3-C1': [8, 12, 16, 20]}
trace = {}
for k, rows in D.items():
    vals = [r[1] for r in rows]
    trace[k] = {}
    for n in LOOKS[k]:
        v, res = verdict(vals[:n], 0.95)
        trace[k][n] = {'verdict': v, 'p50': [round(x, 3) for x in res[0]], 'p99': [round(x, 3) for x in res[1]]}
    rng = random.Random(7)
    for n in (8, 12):
        ok = sum(verdict(rng.sample(vals, n), 0.95)[0] == 'PASS' for _ in range(2000))
        trace[k][f'random_{n}_pass'] = round(ok / 2000, 3)
out['1_trace'] = trace

# 2. Boundary calibration by resampling centred differences.
SCEN = {'0/0': (0, 0), '0.5/0.5': (0.5, 0.5), 'PG-like': (0.66, 0.36), 'p50 at delta': (1, 0), 'p99 at delta': (0, 1),
        '1.5/1.5': (1.5, 1.5)}
ALPHAS = [0.025, 0.0125, 0.01, 0.00833, 0.00625]
REPS = 2000
sim = {}
for k, rows in D.items():
    vals = [r[1] for r in rows]
    cen = [statistics.median((vals[i][m] + vals[j][m]) / 2 for i in range(len(vals)) for j in range(i, len(vals))) for m in (0, 1)]
    c = [(v[0] - cen[0], v[1] - cen[1]) for v in vals]
    sim[k] = {}
    for a in ALPHAS:
        conf = 1 - 2 * a
        for name, f in SCEN.items():
            rng = random.Random(11)
            tally = defaultdict(int)
            nsum = 0
            for _ in range(REPS):
                full = [(r[0] + f[0] * DELTA[0], r[1] + f[1] * DELTA[1]) for r in (rng.choice(c) for _ in range(LOOKS[k][-1]))]
                v = 'UNKNOWN'
                for n in LOOKS[k]:
                    v, _ = verdict(full[:n], conf)
                    if v != 'CONTINUE':
                        break
                v = 'UNKNOWN' if v == 'CONTINUE' else v
                tally[v] += 1
                nsum += n
            sim[k][f'a={a} {name}'] = {kk: round(vv / REPS, 3) for kk, vv in tally.items()} | {'E[n]': round(nsum / REPS, 1)}
        # Fixed-n reference: one look at the full n, alpha 0.025 (the frozen design).
    for name, f in SCEN.items():
        rng = random.Random(11)
        p = sum(verdict([(r[0] + f[0] * DELTA[0], r[1] + f[1] * DELTA[1]) for r in (rng.choice(c) for _ in range(LOOKS[k][-1]))], 0.95)[0] == 'PASS'
                for _ in range(REPS))
        sim[k][f'fixed n={LOOKS[k][-1]} {name}'] = {'PASS': round(p / REPS, 3)}
out['2_sim'] = sim

# 3/4. Raw blocks of the analysed 400/s confirmatory units.
TIMEOUT = 5_000_000_000


def pct(xs, q):
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, math.ceil(q * len(xs)) - 1))] if xs else None


phase = defaultdict(lambda: defaultdict(list))   # cond -> 30 s phase bucket -> bin p99 / window p99
phase50 = defaultdict(lambda: defaultdict(list))
warm = defaultdict(lambda: defaultdict(list))    # cond -> 30 s bucket from warm-up start -> bin p50 / window p50
first_min = defaultdict(list)
halves = defaultdict(list)
conv = []
ncp = []
for uid in order:
    if uid[0] not in 'PS' or uid not in units:
        continue
    for b in units[uid]:
        d = b['dir']
        cond = b['condition']
        if cond == 'C2s':
            continue
        meta = b['meta'] or {}
        if cond in ('C2', 'C3'):
            conv.append(meta.get('warmup_s'))
        mk = {m['label']: m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl'))}
        w0, a, z = mk['warmup'], mk['measure'], mk['stop']
        cps, prev = [], None
        for s in map(json.loads, gzip.open(f'{d}/samples.jsonl.gz', 'rt')):
            bw = ((s.get('primary') or {}).get('bgwriter') or [None])[0]
            if not bw:
                continue
            n = bw['checkpoints_timed'] + bw['checkpoints_req']
            if prev is not None and n > prev:
                cps.append(s['mono_ns'])
            prev = n
        ncp.append(sum(a <= t < z for t in cps))
        lat = []
        for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
            if r['kind'] != 'w':
                continue
            s = int(r['sched_ns'])
            v = min(int(r['end_ns']) - s, TIMEOUT) if r['outcome'] == 'ok' else TIMEOUT
            lat.append((s, v / 1e6))
        win = [v for s, v in lat if a <= s < z]
        p50w, p99w = pct(win, .5), pct(win, .99)
        bins = defaultdict(list)
        for s, v in lat:
            if a <= s < z:
                bins[(s - a) // 10_000_000_000].append(v)
        for i, vs in bins.items():
            t = a + i * 10_000_000_000
            last = max((c for c in cps if c <= t), default=None)
            if last is None:
                continue
            ph = int((t - last) / 1e9 // 30) * 30
            phase[cond][min(ph, 330)].append(pct(vs, .99) / p99w)
            phase50[cond][min(ph, 330)].append(pct(vs, .5) / p50w)
        h1 = [v for s, v in lat if a <= s < a + 300_000_000_000]
        h2 = [v for s, v in lat if a + 300_000_000_000 <= s < z]
        halves[cond].append((pct(h2, .5) - pct(h1, .5), pct(h2, .99) - pct(h1, .99)))
        first_min[cond].append(pct([v for s, v in lat if a <= s < a + 60_000_000_000], .5) / p50w)
        wb = defaultdict(list)
        for s, v in lat:
            if w0 <= s < a:
                wb[(s - w0) // 30_000_000_000].append(v)
        for i, vs in wb.items():
            warm[cond][int(i) * 30].append(pct(vs, .5) / p50w)

med = lambda xs: round(statistics.median(xs), 3) if xs else None
out['3_checkpoints_per_window'] = {str(k): ncp.count(k) for k in sorted(set(ncp))}
out['3_phase_p99_ratio'] = {c: {ph: [med(v), len(v)] for ph, v in sorted(p.items())} for c, p in phase.items()}
out['3_phase_p50_ratio'] = {c: {ph: [med(v), len(v)] for ph, v in sorted(p.items())} for c, p in phase50.items()}
out['3_half2_minus_half1'] = {c: {'p50_median': med([x[0] for x in v]), 'p99_median': med([x[1] for x in v]),
                                  'p99_sd': round(statistics.stdev([x[1] for x in v]), 3), 'n': len(v)} for c, v in halves.items()}
out['4_warmup_s'] = {'n': len(conv), 'values': sorted(conv)}
out['4_first_minute_p50_ratio'] = {c: med(v) for c, v in first_min.items()}
out['4_warmup_p50_ratio'] = {c: {t: med(v) for t, v in sorted(p.items())} for c, p in warm.items()}
json.dump(out, open(sys.argv[1], 'w'), indent=1, default=str)
print('done')
