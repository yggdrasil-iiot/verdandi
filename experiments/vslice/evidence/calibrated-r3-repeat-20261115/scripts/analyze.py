"""Rebuild experiments/vslice/results/v1-calibrated-r3-repeat.json from committed evidence.

Runs (all R2+R3 on prE2, the same binary):
  this bundle    oracle-calrep-prE2-1..3, mysql-calrep-prE2-1..3 (run-repeat.sh, alternating, host calibration)
                 oracle-calrep-diag-prE2-1..6 (run-diag.sh: per logical processor and per process counters, probe.py;
                 -4/-5 with one busy Python process from before the preflight to after the run, load.txt)
  PR #67         oracle-hostcal-prE2-4..6 (host calibration; evidence/host-calibration-20261115)
  PR #64, #66    oracle-preflight-prE2-4..6, mysql-preflight-prE2-2..4, oracle-sinkrestart-prE2-1..2 (continuous host.csv,
                 no calibration; evidence/measurement-preflight-20261114, evidence/sink-state-isolation-20261115)
Per run: R3 and its parts, the continuous host record over the run (host.csv: % Processor Time mean / median / p90,
% Processor Performance mean where recorded), the host calibration before / after, and for the diagnostic runs where the
busy time sat (efficiency class 1 / 0), Docker VM and other processes' CPU, and the VM / Oracle probes.

python experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/analyze.py [--no-write]
"""
import csv
import datetime
import io
import json
import re
import statistics
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
V = B.parents[1]  # experiments/vslice
E = V / 'evidence'
OUT = V / 'results' / 'v1-calibrated-r3-repeat.json'
KERNELS = ('py_lcg', 'sha256_1mib')
OTHER = [E / 'host-calibration-20261115' / 'runs' / f'oracle-hostcal-prE2-{n}' for n in (4, 5, 6)] + \
        [E / 'measurement-preflight-20261114' / 'runs' / f'oracle-preflight-prE2-{n}' for n in (4, 5, 6)] + \
        [E / 'measurement-preflight-20261114' / 'runs' / f'mysql-preflight-prE2-{n}' for n in (2, 3, 4)] + \
        [E / 'sink-state-isolation-20261115' / 'runs' / f'oracle-sinkrestart-prE2-{n}' for n in (1, 2)]
# Runs without any host record, for scale only (R3 seconds as committed: docs/SINK-STATE-ISOLATION-20261115.md §3,
# docs/MEASUREMENT-PREFLIGHT-20261114.md)
REFERENCE = {'oracle': {'clean_pr63': [741.6, 752.6]}, 'mysql': {'clean_pr63': [411.9, 421.9]}}
# Oracle R3 split used only to describe the two groups (chosen after looking at the runs: no run fell in 778-797 s)
ORACLE_SPLIT_S = 790


def num(x):
    try:
        return float(x)
    except ValueError:
        return None


def series(rows, header, pat):
    cols = [i for i, h in enumerate(header) if re.search(pat, h)]
    if not cols:
        return None
    v = [num(r[cols[0]]) for r in rows if len(r) > cols[0]]
    return [x for x in v if x is not None]


def stats(v):
    if not v:
        return None
    s = sorted(v)
    return {'n': len(v), 'mean': round(statistics.mean(v), 2), 'median': round(statistics.median(v), 2),
            'p90': round(s[int(0.9 * (len(s) - 1))], 2)}


def table(p):
    rows = list(csv.reader(io.StringIO(p.read_text(encoding='utf-8'))))
    return rows[0], rows[1:]


def host(d):
    p = d / 'host.csv'
    if not p.exists():
        return None
    h, rows = table(p)
    return {'processor_time_pct': stats(series(rows, h, r'Processor\(_Total\)\\% Processor Time')),
            'processor_performance_pct': stats(series(rows, h, r'Processor Information\(_Total\)\\% Processor Performance'))}


def lp(d, cls):
    p = d / 'lp.csv'
    if not p.exists() or not cls:
        return None
    h, rows = table(p)
    t, f = {}, {}
    for i, c in enumerate(h):
        m = re.search(r'Processor Information\(0,(\d+)\)\\(.*)$', c)
        if m:
            (t if m.group(2) == '% Processor Time' else f)[m.group(1)] = i
    good = [r for r in rows if all(len(r) > i and num(r[i]) is not None for i in list(t.values()) + list(f.values()))]
    busy = {k: statistics.mean(float(r[i]) for r in good) for k, i in t.items()}
    perf = {k: statistics.mean(float(r[i]) for r in good) for k, i in f.items()}
    out = {'samples': len(good)}
    for c in (1, 0):
        ks = [k for k in busy if cls.get(k) == c]
        out[f'class{c}'] = {'lps': sorted(ks, key=int), 'busy_pct_mean': round(statistics.mean(busy[k] for k in ks), 2),
                            'performance_pct_mean': round(statistics.mean(perf[k] for k in ks), 1)}
    out['busy_share_class1'] = round(sum(busy[k] for k in busy if cls.get(k) == 1) / sum(busy.values()), 3)
    return out


def procs(d):
    p = d / 'proc.csv'
    if not p.exists():
        return None
    h, rows = table(p)
    out = {}
    for name, pat in (('vmmem', r'Process\(vmmem'), ('other_processes', r'other processes')):
        out[name] = stats(series(rows, h, pat))
    return out


def probe(d, e):
    p = d / f'probe-{e}.json'
    if not p.exists() or not p.read_text(encoding='utf-8').strip():
        return None
    r = json.loads(p.read_text(encoding='utf-8'))
    g = lambda x: x['median'] if x else None  # noqa: E731
    return {'vm_sha256_ms': g(r['vm_sha256_ms']), 'oracle_cpu_ms': g(r['oracle_cpu_ms']),
            'oracle_scan_ms': {t: g(v) for t, v in r['oracle_scan_ms'].items()}, 'errors': len(r['errors'])}


def chunks(d, n):
    """R3's chunks (the last n reconcile_chunk records): read/judge medians per table and per fifth of R3."""
    p = d / 'reconcile.jsonl'
    if not p.exists():
        return None
    ch = [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if '"reconcile_chunk"' in x][-n:]
    med = lambda g, k: statistics.median(c[k] for c in g)  # noqa: E731
    tb = {}
    for c in ch:
        tb.setdefault(c['table'].split('.')[-1], []).append(c)
    return {'by_table': {t: {'chunks': len(g), 'read_ms_median': med(g, 'read_ms'), 'judge_ms_median': med(g, 'judge_ms')}
                         for t, g in tb.items()},
            'by_fifth': [{'read_ms_median': med(g, 'read_ms'), 'judge_ms_median': med(g, 'judge_ms')}
                         for g in (ch[i * len(ch) // 5:(i + 1) * len(ch) // 5] for i in range(5))]}


def run(d):
    sm = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    r3, t = sm['R3'], sm['R3']['times']
    pfp = d / 'preflight.json'
    pf = json.loads(pfp.read_text(encoding='utf-8')) if pfp.exists() else {}
    hb, ha = sm.get('preflight', {}).get('host_before'), sm.get('preflight', {}).get('host_after')
    out = {'run': d.name, 'bundle': d.parents[1].name, 'engine': 'oracle' if d.name.startswith('oracle') else 'mysql',
           'passed': sm['passed'],
           'induced_load': (d / 'load.txt').read_text(encoding='utf-8').strip() if (d / 'load.txt').exists() else None,
           'R3_s': r3['seconds'], 'read_s': round(t['read_ms']['sum'] / 1e3, 1), 'judge_s': round(t['judge_ms']['sum'] / 1e3, 1),
           'wait_s': round(t['wait_ms']['sum'] / 1e3, 1), 'catch_up_s': r3['catch_up_s'], 'chunks': t['chunks'],
           'host': host(d), 'calibrated': bool(hb)}
    for e, h in (('before', hb), ('after', ha)):
        if h:
            out[f'cal_{e}'] = {'time_pct_median': h.get('processor_time_pct_median'),
                               'perf_pct_median': h.get('processor_performance_pct_median'),
                               **{k: h[k]['wall_ms_median'] for k in KERNELS if k in h}}
    if hb:
        out['start_utc_s'] = round(hb['utc'] / 1e9, 1)
    cls = (pf.get('host_before') or {}).get('lp_efficiency_class')
    out['r3_chunks'] = chunks(d, t['chunks'])
    out['lp'] = lp(d, cls)
    out['procs'] = procs(d)
    out['probe_before'], out['probe_after'] = probe(d, 'before'), probe(d, 'after')
    return out


def pearson(x, y):
    if len(x) < 3 or statistics.pstdev(x) == 0 or statistics.pstdev(y) == 0:
        return None
    return round(statistics.correlation(x, y), 3)


def rng(v):
    return [min(v), max(v)] if v else None


dirs = [d for d in OTHER if (d / 'summary.json').exists()] + sorted(
    d for d in (B / 'runs').glob('*-calrep-*prE2-*') if (d / 'summary.json').exists())
runs = [run(d) for d in dirs]
not_completed = [{'run': d.name, 'exit': (d / 'exit.txt').read_text(encoding='utf-8').strip()}
                 for d in sorted((B / 'runs').glob('*-calrep-*prE2-*')) if not (d / 'summary.json').exists()]
res = {'type': 'calibrated_r3_repeat', 'runs': runs, 'not_completed': not_completed,
       'reference_without_host_record_R3_s': REFERENCE, 'oracle_split_s': ORACLE_SPLIT_S, 'by_engine': {}}
ht = lambda r: r['host']['processor_time_pct']['mean'] if r['host'] and r['host']['processor_time_pct'] else None  # noqa: E731
for eng in ('oracle', 'mysql'):
    nat = [r for r in runs if r['engine'] == eng and r['passed'] and not r['induced_load']]
    if not nat:
        continue
    e = {'natural_runs': len(nat), 'R3_s': rng([r['R3_s'] for r in nat])}
    hx = [r for r in nat if ht(r) is not None]
    e['pearson_R3_vs_host_time_mean'] = pearson([ht(r) for r in hx], [r['R3_s'] for r in hx])
    e['pearson_read_judge_vs_host_time_mean'] = pearson([ht(r) for r in hx], [r['read_s'] + r['judge_s'] for r in hx])
    cal = [r for r in nat if r['calibrated']]
    for k in KERNELS:
        x = [statistics.mean(r[f'cal_{s}'][k] for s in ('before', 'after') if f'cal_{s}' in r) for r in cal]
        e[f'pearson_R3_vs_cal_{k}'] = pearson(x, [r['R3_s'] for r in cal])
    if eng == 'oracle':
        for g, sel in (('fast', lambda r: r['R3_s'] < ORACLE_SPLIT_S), ('slow', lambda r: r['R3_s'] >= ORACLE_SPLIT_S)):
            grp = [r for r in nat if sel(r)]
            hg = [r for r in grp if ht(r) is not None]
            cg = [r for r in grp if r['calibrated']]
            pf = [r['host']['processor_performance_pct']['mean'] for r in hg if r['host']['processor_performance_pct']]
            e[g] = {'runs': [r['run'] for r in grp], 'R3_s': rng([r['R3_s'] for r in grp]),
                    'read_s': rng([r['read_s'] for r in grp]), 'judge_s': rng([r['judge_s'] for r in grp]),
                    'wait_s': rng([r['wait_s'] for r in grp]),
                    'host_time_mean_pct': rng([ht(r) for r in hg]), 'host_time_mean_n': len(hg),
                    'host_performance_mean_pct': rng(pf), 'host_performance_mean_n': len(pf),
                    'cal_sha256_1mib_ms': rng([r[f'cal_{s}']['sha256_1mib'] for r in cg for s in ('before', 'after') if f'cal_{s}' in r]),
                    'cal_n_runs': len(cg)}
    e['induced_load_runs'] = [{k: r[k] for k in ('run', 'induced_load', 'R3_s', 'read_s', 'judge_s', 'wait_s')} |
                              {'host_time_mean_pct': ht(r), 'cal_before': r.get('cal_before'), 'cal_after': r.get('cal_after'),
                               'probe_before': r['probe_before'], 'lp': r['lp'], 'procs': r['procs']}
                              for r in runs if r['engine'] == eng and r['induced_load']]
    res['by_engine'][eng] = e
if '--no-write' not in sys.argv:
    OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for r in runs:
    h = r['host'] or {}
    print(r['run'].ljust(27), r['induced_load'] or '-', r['R3_s'], r['read_s'], r['judge_s'], r['wait_s'],
          'host', (h.get('processor_time_pct') or {}).get('mean'), (h.get('processor_performance_pct') or {}).get('mean'),
          'cal', (r.get('cal_before') or {}).get('sha256_1mib'), (r.get('cal_after') or {}).get('sha256_1mib'),
          'lp1share', (r['lp'] or {}).get('busy_share_class1'),
          'vm', (r['probe_before'] or {}).get('vm_sha256_ms'), (r['probe_after'] or {}).get('vm_sha256_ms'),
          'ora', (r['probe_before'] or {}).get('oracle_cpu_ms'), (r['probe_after'] or {}).get('oracle_cpu_ms'),
          'other', ((r['procs'] or {}).get('other_processes') or {}).get('mean'))
print(json.dumps({k: v for k, v in res['by_engine'].items()}, indent=1, ensure_ascii=False)[:6000])
