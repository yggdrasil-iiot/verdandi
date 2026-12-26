"""Rebuild experiments/vslice/results/v1-measurement-preflight.json from runs/ in this bundle (and, for the clean runs
it compares against, from ../reconcile-slowdown-20261114/runs/).

python experiments/vslice/evidence/measurement-preflight-20261114/scripts/analyze.py
R3 span = lease grant after the R3 resync to the last reconcile_released (as reconcile-slowdown-20261114/scripts/analyze.py).
"""
import collections
import csv
import json
import re
import statistics as st
from pathlib import Path

B = Path(__file__).resolve().parents[1]
OLD = B.parent / 'reconcile-slowdown-20261114' / 'runs'
OUT = B.parents[1] / 'results' / 'v1-measurement-preflight.json'


def events(d):
    return [json.loads(l) for l in (d / 'reconcile.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]


def r3(L):
    d = [i for i, x in enumerate(L) if x['type'] == 'reconcile_permit_denied']
    g = [i for i, x in enumerate(L) if x['type'] == 'reconcile_permit_granted' and d and i > d[0]]
    start = L[g[0]]['utc']
    rel = [x['utc'] for x in L if x['type'] == 'reconcile_released']
    c = [x for x in L if x['type'] == 'reconcile_chunk' and x['utc'] >= start]
    return {'R3_span_s': round((max(rel) - start) / 1e9, 1), 'R3_chunks': len(c),
            'read_ms_median': st.median(x['read_ms'] for x in c), 'judge_ms_median': st.median(x['judge_ms'] for x in c)}


def cpu(d):
    ct = collections.defaultdict(list)
    for l in (d / 'dstats.txt').read_text(encoding='utf-8', errors='replace').splitlines():
        m = re.match(r'verdandi-(\S+) ([\d.]+)%', l)
        if m:
            ct[m.group(1)].append(float(m.group(2)))
    return {k: round(st.median(v), 1) for k, v in ct.items() if k in ('cdc-mysql', 'cdc-sink', 'prot-oracle')}


def host(d):
    p = d / 'host.csv'
    if not p.exists():
        return None
    v = [float(r[1]) for r in list(csv.reader(p.open()))[2:] if r[1].strip()]
    return {'host_cpu_median_pct': round(st.median(v), 1), 'host_cpu_max_pct': round(max(v), 1), 'samples': len(v)}


def run(d, note):
    s = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    return {'run': d.name, 'note': note, 'source': s['source'], 'passed': s['passed'], 'preflight': s.get('preflight'),
            'R3_s': s['R3']['seconds'], **r3(events(d)), 'container_cpu_median_pct': cpu(d), 'host': host(d)}


R = B / 'runs'
pf = lambda r: json.loads((R / r / 'preflight.json').read_text(encoding='utf-8'))  # noqa: E731
res = {
    'type': 'measurement_preflight_verification',
    'negative_check': {r: {'result': (R / r / 'result.txt').read_text(encoding='utf-8').splitlines(),
                           'loaded_passed': pf(f'{r}/loaded')['passed'], 'loaded_problems': pf(f'{r}/loaded')['problems'],
                           'after_passed': pf(f'{r}/after')['passed']}
                       for r in ('preflight-check-1', 'preflight-check-2', 'preflight-check-3', 'preflight-check-4')},
    'msys_pathconv': {f: (R / 'msys-pathconv' / f).read_text(encoding='utf-8', errors='replace').strip().splitlines()[-3:]
                      for f in ('mssql.out', 'oracle.out', 'mssql-nopathconv.out', 'oracle-nopathconv.out')},
    'mock_failures': (B / 'observations' / 'mock-failures.txt').read_text(encoding='utf-8').splitlines(),
    'refusal': {h: {'exit': (R / h / 'exit.txt').read_text().strip(),
                    'run_log': (R / h / 'run.log').read_text(encoding='utf-8').splitlines(),
                    'files_in_run_directory': (R / h / 'files.txt').read_text().split()}
                for h in ('preflight-refuse-mysql', 'preflight-refuse-v1_reconcile', 'preflight-refuse-v1_reconcile_mysql',
                          'preflight-refuse-v1_reconcile_mssql', 'preflight-refuse-v1_reconcile_oracle')},
    'failed_runs': {r: {'exit': (R / r / 'exit.txt').read_text().strip(),
                        'error': (R / r / 'run.log').read_text(encoding='utf-8', errors='replace').strip().splitlines()[-1][:31],  # the Windows message after it is in the console code page
                        'preflight': pf(r)['passed'], 'oracle_fra': pf(r).get('oracle_fra')}
                    for r in ('oracle-preflight-prE2-3', 'mysql-preflight-prE2-3')},
    'harness_runs': [run(R / 'oracle-preflight-prE2', 'Oracle R2+R3, preflight with RMAN archive cleanup'),
                     run(R / 'mysql-preflight-prE2', 'MySQL R2+R3, preflight'),
                     run(R / 'mysql-preflight-prE2-2', 'MySQL R2+R3, preflight, host counters and process snapshot'),
                     run(R / 'oracle-preflight-prE2-4', 'Oracle R2+R3, revised preflight before the set-up, guarded cleanup'),
                     run(R / 'mysql-preflight-prE2-4', 'MySQL R2+R3, revised preflight before the set-up'),
                     run(R / 'oracle-preflight-prE2-5', 'Oracle R2+R3, cleanup bounded by the kept consumer positions too'),
                     run(R / 'oracle-preflight-prE2-6', 'Oracle R2+R3, each kept position from its own sink at min(restart, commit SCN)')],
    'clean_baseline': [run(OLD / r, 'clean run from reconcile-slowdown-20261114') for r in
                       ('mysql-afterkill-prE2', 'mysql-afterkill-prC', 'oracle-afterfra-prE2', 'oracle-afterfra-prE')],
    'loaded_reference': [run(OLD / r, 'leftover query running, from reconcile-slowdown-20261114') for r in
                         ('mysql-ab-1-prC', 'mysql-ab-2-prE2', 'mysql-ab-3-prE2', 'mysql-ab-4-prC', 'oracle-inject-prE2')],
}
OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for k in ('harness_runs', 'clean_baseline', 'loaded_reference'):
    for x in res[k]:
        print(k[:6], x['run'].ljust(24), x['R3_s'], x['R3_span_s'], x['read_ms_median'], x['judge_ms_median'],
              x['container_cpu_median_pct'], x['host'] and x['host']['host_cpu_median_pct'])
