"""Rebuild experiments/vslice/results/v1-host-calibration.json from committed evidence: every host record of the
calibration series (idle, under 18 busy processes, after them) and the harness run's host_before / host_after, with
the spread of the idle series (the stability within one run window).

python experiments/vslice/evidence/host-calibration-20261115/scripts/analyze.py
"""
import json
import statistics
from pathlib import Path

B = Path(__file__).resolve().parents[1]
V = B.parents[1]  # experiments/vslice
OUT = V / 'results' / 'v1-host-calibration.json'
SERIES = B / 'runs' / 'hostcal-series-1'
HARNESS = [B / 'runs' / f'oracle-hostcal-prE2-{n}' for n in (4, 5, 6)]  # the passed runs
NOTLS = B / 'runs' / 'oracle-hostcal-prE2-3'  # collector refused: no TLS trust store in this worktree; host_after from finally
REFUSED = B / 'runs' / 'oracle-hostcal-prE2-2'  # preflight refused: sink_cursor missing after -1, before the absent rule
FAILED = B / 'runs' / 'oracle-hostcal-prE2-1'  # collector not built in this worktree: preflight.json from before the move into finally
QUIET_PCT = 10  # host % Processor Time median under which an idle record counts as quiet (stated in the doc, chosen after the series)
KERNELS = ('py_lcg', 'sha256_1mib')


def row(h):
    lpc = h.get('lp_efficiency_class', {})
    p, c = h.get('power', {}), h.get('counters', {})
    out = {'label': h['label'], 'utc_s': round(h['utc'] / 1e9, 1), 'scheme': p.get('scheme', {}).get('guid'),
           'overlay': p.get('overlay', {}).get('effective'), 'ac_line': p.get('ac_line'),
           'perf_pct_median': c.get('processor_performance_pct_median'), 'time_pct_median': c.get('processor_time_pct_median'),
           'errors': h.get('errors', [])}
    for k in KERNELS:
        g = h['calibration']['kernels'][k]
        lps = [lp for r in g['runs'] for lp in r['lp']]
        out[k] = {'wall_ms_median': g['wall_ms_median'], 'cpu_ms_median': g['cpu_ms_median'], 'spread_pct': g['spread_pct'],
                  'cpu_per_wall': g['cpu_per_wall'], 'check_ok': g['check_ok'],
                  'lp_on_class1_share': round(sum(lpc.get(str(x)) == 1 for x in lps) / len(lps), 2) if lps else None}
    return out


def spread(rows, k, f):
    v = [r[k][f] for r in rows]
    med = statistics.median(v)
    return {'n': len(v), 'median': med, 'min': min(v), 'max': max(v), 'range_pct_of_median': round(100 * (max(v) - min(v)) / med, 2),
            'cv_pct': round(100 * statistics.stdev(v) / statistics.mean(v), 2) if len(v) > 1 else None}


rows = [row(json.loads(p.read_text(encoding='utf-8'))) for p in sorted(SERIES.glob('*.json'), key=lambda p: json.loads(
    p.read_text(encoding='utf-8'))['utc'])]
idle = [r for r in rows if r['label'].startswith('idle')]
res = {'type': 'host_calibration', 'series': rows,
       'idle_spread': {k: {f: spread(idle, k, f) for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')} for k in KERNELS},
       'idle_window_s': round(idle[-1]['utc_s'] - idle[0]['utc_s'], 1)}
quiet = [r for r in idle if r['time_pct_median'] is not None and r['time_pct_median'] < QUIET_PCT]
res['idle_quiet'] = {'rule': f'host % Processor Time median < {QUIET_PCT}', 'labels': [r['label'] for r in quiet],
                     'window_s': round(quiet[-1]['utc_s'] - quiet[0]['utc_s'], 1),
                     'spread': {k: {f: spread(quiet, k, f) for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')}
                                for k in KERNELS}}
for g in ('load', 'rest'):
    grp = [r for r in rows if r['label'].startswith(g)]
    res[g + '_vs_quiet_median'] = {k: {f: round(statistics.median(r[k][f] for r in grp) / res['idle_quiet']['spread'][k][f]['median'], 3)
                                      for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')} for k in KERNELS}
harness = []
for h in HARNESS:
    if not (h / 'summary.json').exists():
        continue
    pf = json.loads((h / 'preflight.json').read_text(encoding='utf-8'))
    sm = json.loads((h / 'summary.json').read_text(encoding='utf-8'))
    r3, t = sm['R3'], sm['R3']['times']
    b, a = row(pf['host_before']), row(pf['host_after'])
    harness.append({'run': h.name, 'passed': sm['passed'], 'preflight_passed': pf['passed'], 'R3_s': r3['seconds'],
                    'read_ms_sum_s': round(t['read_ms']['sum'] / 1e3, 1), 'judge_ms_sum_s': round(t['judge_ms']['sum'] / 1e3, 1),
                    'wait_ms_sum_s': round(t['wait_ms']['sum'] / 1e3, 1), 'catch_up_s': r3['catch_up_s'],
                    'read_ms_median': t['read_ms']['median'], 'judge_ms_median': t['judge_ms']['median'],
                    'before': b, 'after': a,
                    'after_vs_before': {k: round(a[k]['wall_ms_median'] / b[k]['wall_ms_median'], 3) for k in KERNELS},
                    'summary_has_host': sorted(k for k in sm['preflight'] if k.startswith('host_')),
                    # -5/-6: the exit hook did not match the harness's own after() call (str vs Path, fixed by
                    # out_key()) and wrote host_after again after the summary; the harness's record is in summary.json
                    'after_written_by_exit_hook': bool(pf['host_after'].get('at_exit')),
                    'after_in_summary': {k: sm['preflight']['host_after'][k]['wall_ms_median'] for k in KERNELS},
                    'after_in_summary_utc_s': round(sm['preflight']['host_after']['utc'] / 1e9, 1)})
res['harness_runs'] = harness
if harness:
    # the six records as in preflight.json (-5/-6 after: the exit-hook duplicate) and as the harness took them
    # (-5/-6 after: summary.json preflight.host_after, the record of the harness's own after() call)
    ends = [x[e] for x in harness for e in ('before', 'after')]
    res['harness_records_spread'] = {k: {f: spread(ends, k, f) for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')}
                                     for k in KERNELS}
    own = []
    for x, h in zip(harness, [h for h in HARNESS if (h / 'summary.json').exists()]):
        own.append(x['before'])
        sa = json.loads((h / 'summary.json').read_text(encoding='utf-8'))['preflight']['host_after']
        own.append({k: {f: sa[k][f] for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')} for k in KERNELS})
    res['harness_own_records_spread'] = {k: {f: spread(own, k, f) for f in ('wall_ms_median', 'cpu_ms_median', 'cpu_per_wall')}
                                         for k in KERNELS}
if (FAILED / 'preflight.json').exists():
    pf = json.loads((FAILED / 'preflight.json').read_text(encoding='utf-8'))
    res['failed_run'] = {'run': FAILED.name, 'exit': (FAILED / 'exit.txt').read_text(encoding='utf-8').strip(),
                         'preflight_passed': pf['passed'], 'has_host_before': 'host_before' in pf,
                         'has_host_after': 'host_after' in pf, 'before': row(pf['host_before'])}
if (NOTLS / 'preflight.json').exists():
    pf = json.loads((NOTLS / 'preflight.json').read_text(encoding='utf-8'))
    res['failed_after_finally_run'] = {'run': NOTLS.name, 'exit': (NOTLS / 'exit.txt').read_text(encoding='utf-8').strip(),
                                       'collector_err': (NOTLS / 'collector.err').read_text(encoding='utf-8').strip()[-200:],
                                       'has_host_before': 'host_before' in pf, 'has_host_after': 'host_after' in pf,
                                       'before': row(pf['host_before']), 'after': row(pf['host_after'])}
if (REFUSED / 'preflight.json').exists():
    pf = json.loads((REFUSED / 'preflight.json').read_text(encoding='utf-8'))
    res['refused_run'] = {'run': REFUSED.name, 'exit': (REFUSED / 'exit.txt').read_text(encoding='utf-8').strip(),
                          'preflight_passed': pf['passed'], 'problems': pf['problems'],
                          'cleanup': pf.get('oracle_fra', {}).get('cleanup'), 'before': row(pf['host_before'])}
OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for r in rows:
    print(r['label'].ljust(8), r['perf_pct_median'], r['time_pct_median'], *(f"{r[k]['wall_ms_median']}/{r[k]['cpu_ms_median']}"
                                                                          f"/{r[k]['cpu_per_wall']}/{r[k]['lp_on_class1_share']}" for k in KERNELS))
print(json.dumps({k: res[k] for k in res if k not in ('series', 'harness_runs')}, indent=1))
for x in harness:
    print(json.dumps({k: v for k, v in x.items() if k not in ('before', 'after')}))
    for e in ('before', 'after'):
        print(' ', e, x[e]['perf_pct_median'], x[e]['time_pct_median'], *(f"{x[e][k]['wall_ms_median']}/{x[e][k]['cpu_ms_median']}"
                                                                       f"/{x[e][k]['spread_pct']}" for k in KERNELS))
