"""Rebuild experiments/vslice/results/v1-reconcile-slowdown-cause.json from the run logs in this bundle.

python experiments/vslice/evidence/reconcile-slowdown-20261114/scripts/analyze.py
Every number in the result comes from runs/<run>/ (reconcile.jsonl, summary.json, dstats.txt, collector.err, inject.txt);
the observations/ files hold the command outputs that are not run logs (processlist, FRA, RMAN).
"""
import collections
import datetime
import json
import re
import statistics as st
from pathlib import Path

B = Path(__file__).resolve().parents[1]
RUNS = B / 'runs'
OUT = B.parents[1] / 'results' / 'v1-reconcile-slowdown-cause.json'
KST = datetime.timezone(datetime.timedelta(hours=9))


def kst(ns):
    return datetime.datetime.fromtimestamp(ns / 1e9, KST).strftime('%H:%M:%S')


def events(run):
    return [json.loads(l) for l in (RUNS / run / 'reconcile.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]


def attempts(L):
    """Split one log into back-to-back attempts at gaps over 600 s."""
    out, cur = [], []
    for x in L:
        if cur and x['utc'] - cur[-1]['utc'] > 600e9:
            out.append(cur)
            cur = []
        cur.append(x)
    out.append(cur)
    return out


def r3(L):
    """R3 = from the lease grant after the first permit denial (the R3 resync) to the last reconcile_released."""
    d = [i for i, x in enumerate(L) if x['type'] == 'reconcile_permit_denied']
    g = [i for i, x in enumerate(L) if x['type'] == 'reconcile_permit_granted' and d and i > d[0]]
    if not g:
        return None
    start = L[g[0]]['utc']
    rel = [x['utc'] for x in L if x['type'] == 'reconcile_released']
    c = [x for x in L if x['type'] == 'reconcile_chunk' and x['utc'] >= start]
    return {'window_kst': f'{kst(L[0]["utc"])}-{kst(L[-1]["utc"])}', 'R3_span_s': round((max(rel) - start) / 1e9, 1) if rel else None,
            'R3_chunks': len(c), 'read_ms_median': st.median(x['read_ms'] for x in c) if c else None,
            'judge_ms_median': st.median(x['judge_ms'] for x in c) if c else None}


def cpu(run):
    p = RUNS / run / 'dstats.txt'
    if not p.exists():
        return None
    ct = collections.defaultdict(list)
    for l in p.read_text(encoding='utf-8', errors='replace').splitlines():
        m = re.match(r'verdandi-(\S+) ([\d.]+)%', l)
        if m:
            ct[m.group(1)].append(float(m.group(2)))
    return {k: round(st.median(v), 1) for k, v in ct.items() if k in ('cdc-mysql', 'cdc-sink', 'prot-oracle')}


RUNSPEC = [
    ('mysql-reconcile-r3-lease-3', 'prC', 'before the leftover query'),
    ('mysql-reconcile-r3-final-1', 'prE2', 'leftover query running; two back-to-back attempts in one directory, summary.json is the second'),
    ('mysql-ab-1-prC', 'prC', 'leftover query running'),
    ('mysql-ab-2-prE2', 'prE2', 'leftover query running'),
    ('mysql-ab-3-prE2', 'prE2', 'leftover query running'),
    ('mysql-ab-4-prC', 'prC', 'leftover query running'),
    ('mysql-afterkill-prE2', 'prE2', 'after KILL 46'),
    ('mysql-afterkill-prC', 'prC', 'after KILL 46'),
    ('oracle-reconcile-r3-batch-1', 'prE', 'before the leftover query'),
    ('oracle-reconcile-r3-final-1', 'prE2', 'leftover query running; two back-to-back attempts in one directory, summary.json is the second'),
    ('oracle-afterkill-prE2', 'prE2', 'after KILL 46, FRA full; failed'),
    ('oracle-afterfra-prE2', 'prE2', 'after KILL 46 and the FRA cleanup'),
    ('oracle-afterfra-prE', 'prE', 'after KILL 46 and the FRA cleanup'),
    ('oracle-inject-prE2', 'prE2', 'the same query started again on MySQL on purpose, killed after the run'),
]

runs = []
for run, binary, cond in RUNSPEC:
    L = events(run)
    att = [r3(a) for a in attempts(L)]
    s = json.loads((RUNS / run / 'summary.json').read_text(encoding='utf-8')) if (RUNS / run / 'summary.json').exists() else None
    e = {'run': run, 'binary': binary, 'condition': cond, 'container_cpu_median_pct': cpu(run)}
    if s:
        ch = s['checks']
        e.update({'checks': f'{sum(1 for v in ch.values() if v)}/{len(ch)}', 'initial_sync_s': s['initial_sync_s'],
                  'R2_s': s['R2']['seconds'], 'R3_s': s['R3']['seconds'],
                  'R3_wait_ms_sum': s['R3']['times']['wait_ms']['sum'], 'R3_judge_ms_sum': s['R3']['times']['judge_ms']['sum']})
        e.update({k: v for k, v in att[-1].items() if k != 'window_kst'})
    if len(att) > 1:
        e['attempts'] = att
    else:
        e['window_kst'] = att[0]['window_kst'] if att[0] else None
    err = RUNS / run / 'collector.err'
    if err.exists():
        m = re.search(r'LogFileNotFoundException: ([^\n]*)', err.read_text(encoding='utf-8', errors='replace'))
        e['collector_error'] = 'io.debezium.connector.oracle.logminer.LogFileNotFoundException: ' + m.group(1) if m else None
        e['exit'] = (RUNS / run / 'exit.txt').read_text().strip()
    inj = RUNS / run / 'inject.txt'
    if inj.exists():
        e['inject'] = inj.read_text().strip().splitlines()
    runs.append(e)

out = {
    'purpose': 'cause of the slower final reconciler runs of 2026-11-14 (mysql-reconcile-r3-final-1, oracle-reconcile-r3-final-1)',
    'bundle': 'experiments/vslice/evidence/reconcile-slowdown-20261114 (run logs, scripts, command outputs)',
    'method': 'R2+R3 per run, under D:/vs/measure.lock; container CPU = median of docker stats samples about every 5 s; '
              'R3 span = lease grant after the R3 resync to the last reconcile_released; times KST',
    'leftover_query': {'engine': 'verdandi-cdc-mysql (NanoCpus 1e9 = 1 CPU)', 'processlist_id': 46,
                       'text': 'SELECT count(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c',
                       'time_s_when_found': 21991, 'found_kst': '2026-11-14 20:36',
                       'origin': 'temporary live cut check zz_reset_live_test.go (not committed), edited at 05:29Z = 14:29 KST without a '
                                 'MAX_EXECUTION_TIME hint (observations/origin-session-excerpt.json)',
                       'mysql_cpu_after_kill_spot_pct': 0.45, 'source': 'observations/session-observations.txt'},
    'oracle_fra': {'before_cleanup': {'used_mb': 8073.55225, 'limit_mb': 8192, 'reclaimable_mb': 0,
                                      'archived_rows_in_failing_scn_range': 0, 'v$log_seq181': 'ACTIVE'},
                   'cleanup': "RMAN DELETE NOPROMPT ARCHIVELOG ALL COMPLETED BEFORE 'SYSDATE-1/24': Deleted 47 objects",
                   'after_cleanup': {'used_mb': 535.76709, 'seq181_archived_utc': '12:19:51Z'},
                   'before_inject_run_used_mb': 1921.46338, 'source': 'observations/session-observations.txt'},
    'runs': runs,
}
OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for r in runs:
    print(r['run'].ljust(28), r.get('checks'), r.get('R3_s'), r.get('R3_span_s'), r.get('read_ms_median'), r.get('judge_ms_median'),
          [a['R3_span_s'] for a in r.get('attempts', []) if a], r.get('container_cpu_median_pct'), r.get('collector_error', '')[:60] if r.get('collector_error') else '')
