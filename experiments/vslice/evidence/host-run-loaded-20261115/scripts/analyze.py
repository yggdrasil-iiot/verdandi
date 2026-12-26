"""Check the harness's own host_run of the induced-load run against a run-wide host.csv analysis, and set it next to
the quiet harness-recorded run of PR #69, from the committed evidence only.

Per run of runs/ (as host-run-sampler-20261115/scripts/analyze.py):
  harness       preflight.json host_run (written by preflight.after()) and summary.json preflight.host_run (the short form)
  recomputed    n / mean / median / p90 again from host_run.samples (hostrun.stats): must equal the record
  host_csv_run_window   host.csv (the external typeperf of run-loaded.sh, same counters) restricted to the samples
                whose time stamp lies in [host_run.start_utc, host_run.end_utc], analysed like PR #68's analyze.py host()
  host_csv_pr68_window  host.csv from the external typeperf's start (before the preflight) to the run end (exit.txt)
and R3 seconds and phases. Then
  quiet_reference   the same fields of host-run-sampler-20261115/runs/oracle-hostrun-prE2-1 (PR #69, no induced load)
  delta             loaded minus quiet for the harness means and R3; the busy process is not a run process, so its
                    about 100 points of one logical processor are expected in other_processes_pct (18 logical
                    processors: about 5.6 points of the host total)
Writes experiments/vslice/results/v1-host-run-loaded.json.

python experiments/vslice/evidence/host-run-loaded-20261115/scripts/analyze.py
"""
import csv
import datetime
import io
import json
import re
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
VS = B.parents[1]
sys.path.insert(0, str(VS))
import hostrun  # noqa: E402  (the harness's own stats(), so recomputed = recorded is a real check)

OUT = VS / 'results' / 'v1-host-run-loaded.json'
QUIET = B.parent / 'host-run-sampler-20261115' / 'runs' / 'oracle-hostrun-prE2-1'
# typeperf writes local time; the host runs at UTC+9 without daylight saving (run-loaded.sh printed its start in UTC,
# observations/run-1.log, and host.csv's first row reads nine hours later).
HOST_TZ = datetime.timezone(datetime.timedelta(hours=9))
TOL_PCT = 0.5  # as PR #69: same-window host.csv mean within 0.5 percentage point of the harness mean


def table(p):
    rows = list(csv.reader(io.StringIO(p.read_text(encoding='utf-8'))))
    return rows[0], rows[1:]


def series(head, rows, pat, t0=None, t1=None):
    cols = [i for i, h in enumerate(head) if re.search(pat, h)]
    v = []
    for r in rows:
        if len(r) <= cols[0]:
            continue
        t = datetime.datetime.strptime(r[0], '%m/%d/%Y %H:%M:%S.%f').replace(tzinfo=HOST_TZ).timestamp()
        if (t0 is not None and t < t0) or (t1 is not None and t > t1):
            continue
        x = hostrun.num(r[cols[0]])
        if x is not None:
            v.append(x)
    return v


PATS = {'processor_time_pct': r'Processor\(_Total\)\\% Processor Time',
        'processor_performance_pct': r'Processor Information\(_Total\)\\% Processor Performance'}
KEYS = ('processor_time_pct', 'processor_performance_pct', 'other_processes_pct')


def r3(sm):
    """R3 seconds and its summed per-chunk read / judge / wait (summary.json R3.times, ms sums)."""
    t = sm['R3']['times']
    return {'seconds': sm['R3']['seconds'], 'chunks': t['chunks'],
            **{k + '_s': round(t[k + '_ms']['sum'] / 1000, 1) for k in ('read', 'judge', 'wait')}}


def run(d):
    pf = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
    sm = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    hr = pf['host_run']
    t0, t1 = hr['start_utc'] / 1e9, hr['end_utc'] / 1e9
    head, rows = table(d / 'host.csv')
    load = (d / 'load.txt').read_text(encoding='utf-8').strip() if (d / 'load.txt').exists() else None
    out = {'run': d.name, 'load': load, 'passed': sm['passed'], 'R3': r3(sm),
           'window_s': round(t1 - t0, 1), 'harness_errors': hr['errors'], 'quiet': hr['quiet'],
           'summary_host_run': sm['preflight']['host_run'], 'series': {}}
    for key in KEYS:
        rec = hr[key]
        again = hostrun.stats([s[key] for s in hr['samples'] if s.get(key) is not None])
        e = {'harness': rec, 'recomputed_from_samples': again, 'recomputed_equal': again == rec}
        if key in PATS:
            e['host_csv_run_window'] = hostrun.stats(series(head, rows, PATS[key], t0, t1))
            e['host_csv_pr68_window'] = hostrun.stats(series(head, rows, PATS[key]))
            e['mean_diff_run_window'] = round(rec['mean'] - e['host_csv_run_window']['mean'], 2)
            e['mean_diff_pr68_window'] = round(rec['mean'] - e['host_csv_pr68_window']['mean'], 2)
        out['series'][key] = e
    s = out['series']['processor_time_pct']
    out['summary_matches_record'] = (sm['preflight']['host_run']['processor_time_pct_mean'] == s['harness']['mean']
                                     and sm['preflight']['host_run']['n'] == s['harness']['n'])
    out['within_tolerance_run_window'] = abs(s['mean_diff_run_window']) <= TOL_PCT
    out['quiet_under_pr68_window'] = hostrun.quiet(True, s['host_csv_pr68_window']['mean'])[0]
    return out


def reference(d):
    pf = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
    sm = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    return {'run': d.name, 'R3': r3(sm), 'quiet': pf['host_run']['quiet'],
            'means': {k: pf['host_run'][k]['mean'] for k in KEYS}}


q = reference(QUIET)
runs = [run(d) for d in sorted((B / 'runs').iterdir())]
for r in runs:
    m = {k: r['series'][k]['harness']['mean'] for k in KEYS}
    r['delta_vs_quiet'] = {**{k: round(m[k] - q['means'][k], 2) for k in KEYS},
                           'R3_seconds': round(r['R3']['seconds'] - q['R3']['seconds'], 1)}
    # logical processors: the entries of preflight.json host_before.lp_efficiency_class (18 on this host)
    lps = len(json.loads((B / 'runs' / r['run'] / 'preflight.json').read_text(encoding='utf-8'))['host_before']['lp_efficiency_class'])
    r['logical_processors'] = lps
    r['other_delta_as_host_points'] = round(r['delta_vs_quiet']['other_processes_pct'] / lps, 2)
res = {'source': 'experiments/vslice/evidence/host-run-loaded-20261115', 'tolerance_pct_point': TOL_PCT,
       'quiet_band_pct': list(hostrun.QUIET_BAND_PCT),
       'quiet_reference': q, 'runs': runs}
OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for r in runs:
    s = r['series']['processor_time_pct']
    print(r['run'], r['load'], 'R3', r['R3'], 'harness', s['harness'], 'run-window host.csv', s['host_csv_run_window'],
          'pr68-window', s['host_csv_pr68_window'], 'equal', all(r['series'][k]['recomputed_equal'] for k in KEYS),
          'quiet', r['quiet'], 'delta', r['delta_vs_quiet'], 'other/lps', r['other_delta_as_host_points'])
