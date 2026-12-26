"""Second round of offline checks for the v4 draft, on the PostgreSQL main-test data.

  B. Joint verdict of all confirmatory comparisons with looks and alpha' = 0.00625:
     four-condition sets (MySQL-like: C1-C0, C2-C1, C3-C1, looks 8/12/16/20) and
     three-condition sets (SQL Server/Oracle-like: C1b-C0, C2-C1b, looks 9/12/15/18).
     Noise: centred registered unit differences; C2-C1 and C3-C1 resampled jointly by set,
     C1-C0 from the restart pairs (no set-based C0 noise exists yet).
  C. Warm-up: write p99 per 30 s bin from load start, relative to the window p99, against the
     same ratio for 30 s bins inside the window.
Writes JSON to argv[1]; RUN_DIR defaults to the archived PostgreSQL main-test run.

  python v4_joint_checks.py results/v4-evidence/joint-checks.json [RUN_DIR]
"""
import csv, gzip, json, math, os, random, statistics, sys
from collections import defaultdict

PROT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROT)
from analyze_main import load_units  # noqa: E402
from analyze_p4 import wilcoxon_ci  # noqa: E402

ROOT = sys.argv[2] if len(sys.argv) > 2 else 'D:/Eidos-Reference-Archive/working/runtime/protect/main-v35'
SCHED = json.load(open(f'{PROT}/schedule-v3.2-PG.json'))
DELTA = (0.406, 6.33)
M = ('write_p50_ms', 'write_p99_ms')
ALPHA = 0.00625
REPS = 2000
out = {}
units, rec = load_units([ROOT], SCHED)
order = [u['id'] for u in SCHED['units'] if u['rate'] == 400]


def by_cond(uid):
    return {x['condition']: x['summary'] for x in units[uid]}


pairs = [tuple(by_cond(u)['C1'][m] - by_cond(u)['C0'][m] for m in M) for u in order if u.startswith('P')]
sets = [(tuple(by_cond(u)['C2'][m] - by_cond(u)['C1'][m] for m in M), tuple(by_cond(u)['C3'][m] - by_cond(u)['C1'][m] for m in M))
        for u in order if u.startswith('S')]


def centre(rows):
    hl = [wilcoxon_ci([r[i] for r in rows])[0] for i in (0, 1)]
    return [(r[0] - hl[0], r[1] - hl[1]) for r in rows]


cp = centre(pairs)
c2 = centre([s[0] for s in sets])
c3 = centre([s[1] for s in sets])
cs = list(zip(c2, c3))


def verdict(rows):
    res = [wilcoxon_ci([r[i] for r in rows], 1 - 2 * ALPHA) for i in (0, 1)]
    if all(r[2] < DELTA[i] for i, r in enumerate(res)):
        return 'PASS'
    if any(r[1] > DELTA[i] for i, r in enumerate(res)):
        return 'NOT_PROTECTED'
    return None


def run(comps, looks, shifts, rng):
    """comps: names; shifts: name -> (f50, f99) in units of delta. Returns (overall, sets used)."""
    n = looks[-1]
    draws = {}
    p = [rng.choice(cp) for _ in range(n)]
    s = [rng.choice(cs) for _ in range(n)]
    src = {'C1-C0': p, 'C2-C1': [x[0] for x in s], 'C3-C1': [x[1] for x in s]}
    for c in comps:
        f = shifts.get(c, (0, 0))
        draws[c] = [(r[0] + f[0] * DELTA[0], r[1] + f[1] * DELTA[1]) for r in src[c]]
    decided = {}
    used = n
    for k in looks:
        for c in comps:
            if c not in decided:
                v = verdict(draws[c][:k])
                if v:
                    decided[c] = v
        if 'NOT_PROTECTED' in decided.values() or len(decided) == len(comps):
            used = k
            break
    if 'NOT_PROTECTED' in decided.values():
        return 'NOT_PROTECTED', used
    if len(decided) == len(comps):
        return 'PROTECTED', used
    return 'UNKNOWN', used


DESIGNS = {
    'four-condition (8/12/16/20)': (['C1-C0', 'C2-C1', 'C3-C1'], [8, 12, 16, 20]),
    'three-condition (9/12/15/18)': (['C1-C0', 'C2-C1'], [9, 12, 15, 18]),
}
SCEN = {
    'all 0': {},
    'all 0.5 delta': {c: (0.5, 0.5) for c in ('C1-C0', 'C2-C1', 'C3-C1')},
    'PG-like (C1-C0 0; C2/C3 p50 0.66, p99 0.36)': {'C2-C1': (0.66, 0.36), 'C3-C1': (0.71, 0.33)},
    'C2 step p50 at delta, rest 0': {'C2-C1': (1, 0)},
    'C2 step p99 at delta, rest 0': {'C2-C1': (0, 1)},
    'C1 step p50 at delta, rest 0': {'C1-C0': (1, 0)},
    'C2 step 1.5 delta': {'C2-C1': (1.5, 1.5)},
    'C1 and C2 steps 1.5 delta': {'C1-C0': (1.5, 1.5), 'C2-C1': (1.5, 1.5)},
}
sim = {}
for dname, (comps, looks) in DESIGNS.items():
    for sname, shifts in SCEN.items():
        rng = random.Random(23)
        tally, nsum = defaultdict(int), 0
        for _ in range(REPS):
            v, k = run(comps, looks, shifts, rng)
            tally[v] += 1
            nsum += k
        sim[f'{dname} | {sname}'] = {k: round(v / REPS, 3) for k, v in tally.items()} | {'E[sets]': round(nsum / REPS, 1)}
out['B_joint'] = sim

# C. Warm-up p99 settling.
TIMEOUT = 5_000_000_000


def pct(xs, q):
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, math.ceil(q * len(xs)) - 1))] if xs else None


warm99 = defaultdict(lambda: defaultdict(list))
win99 = defaultdict(list)
for uid in order:
    if uid[0] not in 'PS':
        continue
    for b in units[uid]:
        cond = b['condition']
        if cond == 'C2s':
            continue
        d = b['dir']
        mk = {m['label']: m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl'))}
        w0, a, z = mk['warmup'], mk['measure'], mk['stop']
        lat = []
        for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
            if r['kind'] != 'w':
                continue
            s = int(r['sched_ns'])
            lat.append((s, min(int(r['end_ns']) - s, TIMEOUT) / 1e6 if r['outcome'] == 'ok' else TIMEOUT / 1e6))
        p99w = pct([v for s, v in lat if a <= s < z], .99)
        wb, ib = defaultdict(list), defaultdict(list)
        for s, v in lat:
            if w0 <= s < a:
                wb[(s - w0) // 30_000_000_000].append(v)
            elif a <= s < z:
                ib[(s - a) // 30_000_000_000].append(v)
        for i, vs in wb.items():
            if len(vs) > 1000:  # skip the partial last bin
                warm99[cond][int(i) * 30].append(pct(vs, .99) / p99w)
        win99[cond] += [pct(vs, .99) / p99w for vs in ib.values() if len(vs) > 1000]
med = lambda xs: round(statistics.median(xs), 3) if xs else None
q = lambda xs, p: round(sorted(xs)[int(p * (len(xs) - 1))], 3)
out['C_warmup_p99_ratio'] = {c: {t: med(v) for t, v in sorted(p.items())} for c, p in warm99.items()}
out['C_window_30s_p99_ratio'] = {c: {'median': med(v), 'p10': q(v, .1), 'p90': q(v, .9)} for c, v in win99.items()}
json.dump(out, open(sys.argv[1], 'w'), indent=1)
print('done')
