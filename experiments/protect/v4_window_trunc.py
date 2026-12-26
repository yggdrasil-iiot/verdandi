"""How much precision would shorter measurement windows lose? Recompute block write p50/p99 from the
first W seconds of each 600 s window of the PostgreSQL main test, then the registered HL interval.

Selected attempts are the C2 rows marked selected in analysis.json (sets) and, for restart pairs, the
last attempt directory. P11 has two attempts and this picks the wrong one, so C1-C0 at 600 s differs
slightly from the registered value (-0.025 vs -0.019 ms); the set comparisons match exactly.
v4_offline_checks.py reads the registered units through analyze_main.load_units instead.

  python v4_window_trunc.py [RUN_DIR] > results/v4-evidence/window-truncation.txt"""
import csv, glob, gzip, json, math, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyze_main import hl  # noqa: E402

R = sys.argv[1] if len(sys.argv) > 1 else 'D:/Eidos-Reference-Archive/working/runtime/protect/main-v35'
A = json.load(open(f'{HERE}/results/main-v35/analysis.json', encoding='utf-8'))
TIMEOUT = 5_000_000_000
WINDOWS = [600, 300, 180, 120, 60]


def pct(xs, q):
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, math.ceil(q * len(xs)) - 1))]


def block_pcts(d):
    marks = {m['label']: m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl'))}
    a = marks['measure']
    lat = []
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        if r['kind'] != 'w':
            continue
        s = int(r['sched_ns'])
        if s < a or s >= marks['stop']:
            continue
        v = min(int(r['end_ns']) - s, TIMEOUT) if r['outcome'] == 'ok' else TIMEOUT
        lat.append(((s - a) / 1e9, v / 1e6))
    return {w: (pct([v for t, v in lat if t < w], .5), pct([v for t, v in lat if t < w], .99)) for w in WINDOWS}


def unit_dir(unit):
    sel = [c['dir'] for c in A['capture_reconciliation'] if c['selected'] and f'/{unit}-' in c['dir'].replace('\\', '/')]
    if sel:
        return os.path.dirname(sel[0].replace('\\', '/'))
    cands = sorted(glob.glob(f'{R}/{unit}-s*-try*'))
    return cands[-1].replace('\\', '/')  # P units were never re-run in the selected sessions


def blocks(udir):
    return {os.path.basename(p).split('-', 1)[1]: block_pcts(p) for p in sorted(glob.glob(f'{udir}/*-C*')) if os.path.exists(f'{p}/requests.csv.gz')}


conf = {c['comparison']: c for c in A['confirmatory']}
cache = {u: blocks(unit_dir(u)) for c in conf.values() for u in c['units']}
for name, (x, y) in {'C1-C0': ('C1', 'C0'), 'C2-C1': ('C2', 'C1'), 'C3-C1': ('C3', 'C1')}.items():
    reg = conf[name]['write_p50_ms']
    print(f'\n{name} registered p50 HL {reg["hl"]:.3f} {reg["ci95"]}')
    for w in WINDOWS:
        for i, lab in ((0, 'p50'), (1, 'p99')):
            d = [cache[u][x][w][i] - cache[u][y][w][i] for u in conf[name]['units']]
            est, lo, hi = hl(d)[:3] if isinstance(hl(d), tuple) else (None, None, None)
            print(f'  W={w:>3}s {lab}: HL {est:+.3f} [{lo:+.3f}, {hi:+.3f}] width {hi - lo:.3f}')
