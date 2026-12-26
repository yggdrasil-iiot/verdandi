"""Review of the provisional Oracle R2+R3 quiet band (hostrun.QUIET_MAX_PCT = 8.33 % run-wide % Processor Time mean),
from committed results only (no new run).

Inputs (experiments/vslice/results/):
  v1-calibrated-r3-repeat.json   PR #68: Oracle runs with an external run-wide host.csv mean (the window from the
                                 external typeperf's start, before the preflight, to the run end); the band was chosen
                                 from its eight fast runs after the results were seen (in-sample)
  v1-host-run-sampler.json       PR #69 run, harness host_run mean (recorded after the band was chosen)
  v1-host-run-loaded.json        PR #70 run (induced load)
  v1-host-run-attribution.json   PR #71-#73 runs 1-6 (1, 3, 5 induced load; 2, 4, 6 none)
Checks:
  in_sample / out_of_sample: does quiet (mean <= 8.33) coincide with R3 inside PR #68's fast group (<= 777.6 s)?
  split_790: the same with PR #68's own group boundary (790 s, inside its empty gap 777.6-797.6 s)
  gap: runs whose R3 falls inside PR #68's empty gap 777.6-797.6 s
  fit: least-squares R3 = a + b * mean and Pearson r over the runs without induced load, and over all runs
  window: harness mean minus the PR #68-style host.csv mean where both exist (PR #69, PR #70 runs), the size of the
          difference between the two kinds of mean the band is applied to
Writes experiments/vslice/results/v1-quiet-band-review.json.

python experiments/vslice/evidence/quiet-band-review-20261116/scripts/analyze.py
"""
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
VS = B.parents[1]
RES = VS / 'results'
sys.path.insert(0, str(VS))
import hostrun  # noqa: E402

FAST_MAX_S = 777.6  # PR #68 fast group R3 740.7-777.6 s (docs/CALIBRATED-R3-REPEAT-20261115.md §1, §6)
SPLIT_S = 790  # PR #68's boundary between the fast and slow groups
SLOW_MIN_S = 797.6  # PR #68 slow group R3 797.6-849.8 s


def load(name):
    return json.loads((RES / name).read_text(encoding='utf-8'))


runs = []
for x in load('v1-calibrated-r3-repeat.json')['runs']:
    if x['engine'] == 'oracle':
        runs.append({'run': x['run'], 'source': 'PR #68 host.csv', 'sample': 'in', 'induced_load': bool(x['induced_load']),
                     'host_mean': x['host']['processor_time_pct']['mean'], 'R3_s': x['R3_s']})
s = load('v1-host-run-sampler.json')['runs'][0]
runs.append({'run': s['run'], 'source': 'harness host_run', 'sample': 'out', 'induced_load': False,
             'host_mean': s['series']['processor_time_pct']['harness']['mean'], 'R3_s': s['R3_s']})
w = [{'run': s['run'], 'harness': s['series']['processor_time_pct']['harness']['mean'],
      'host_csv_pr68_window': s['series']['processor_time_pct']['host_csv_pr68_window']['mean']}]
s = load('v1-host-run-loaded.json')['runs'][0]
runs.append({'run': s['run'], 'source': 'harness host_run', 'sample': 'out', 'induced_load': True,
             'host_mean': s['series']['processor_time_pct']['harness']['mean'], 'R3_s': s['R3']['seconds']})
w.append({'run': s['run'], 'harness': s['series']['processor_time_pct']['harness']['mean'],
          'host_csv_pr68_window': s['series']['processor_time_pct']['host_csv_pr68_window']['mean']})
for s in load('v1-host-run-attribution.json')['runs']:
    runs.append({'run': s['run'], 'source': 'harness host_run', 'sample': 'out',
                 'induced_load': s['segments']['run']['groups'].get('busy', 0) > 0,
                 'host_mean': s['harness']['processor_time_pct']['mean'], 'R3_s': s['R3_s']})
for r in runs:
    r['quiet'] = hostrun.quiet(True, r['host_mean'])[0]
    r['fast'] = r['R3_s'] <= FAST_MAX_S
    r['agree'] = r['quiet'] == r['fast']


def table(rs, cut=FAST_MAX_S):
    rs = [{**r, 'fast': r['R3_s'] <= cut} for r in rs]
    rs = [{**r, 'agree': r['quiet'] == r['fast']} for r in rs]
    return {'n': len(rs), 'fast_max_s': cut, 'quiet_and_fast': sum(r['quiet'] and r['fast'] for r in rs),
            'quiet_not_fast': sum(r['quiet'] and not r['fast'] for r in rs),
            'not_quiet_fast': sum(not r['quiet'] and r['fast'] for r in rs),
            'not_quiet_not_fast': sum(not r['quiet'] and not r['fast'] for r in rs),
            'disagree': [r['run'] for r in rs if not r['agree']]}


def fit(rs):
    xs, ys = [r['host_mean'] for r in rs], [r['R3_s'] for r in rs]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx
    a = my - b * mx
    res = [y - (a + b * x) for x, y in zip(xs, ys)]
    return {'n': n, 'slope_s_per_pct': round(b, 2), 'intercept_s': round(a, 1), 'pearson_r': round(sxy / (sxx * syy) ** 0.5, 3),
            'residual_s': {'max_abs': round(max(abs(e) for e in res), 1),
                           'rms': round((sum(e * e for e in res) / n) ** 0.5, 1)},
            'R3_at_band_top_s': round(a + b * hostrun.QUIET_MAX_PCT, 1),
            'host_mean_at_fast_max_pct': round((FAST_MAX_S - a) / b, 2)}


noload = [r for r in runs if not r['induced_load']]
out = {'band_top_pct': hostrun.QUIET_MAX_PCT, 'fast_max_s': FAST_MAX_S, 'runs': runs,
       'in_sample_no_load': table([r for r in noload if r['sample'] == 'in']),
       'out_of_sample_no_load': table([r for r in noload if r['sample'] == 'out']),
       'out_of_sample_all': table([r for r in runs if r['sample'] == 'out']),
       'split_790': {'in_sample_no_load': table([r for r in noload if r['sample'] == 'in'], SPLIT_S),
                     'out_of_sample_no_load': table([r for r in noload if r['sample'] == 'out'], SPLIT_S)},
       'gap_runs': [{'run': r['run'], 'host_mean': r['host_mean'], 'R3_s': r['R3_s']} for r in runs
                    if FAST_MAX_S < r['R3_s'] < SLOW_MIN_S],
       'fit_no_load': fit(noload), 'fit_all': fit(runs),
       'nearest_to_band_top': sorted(({'run': r['run'], 'host_mean': r['host_mean'], 'R3_s': r['R3_s']} for r in noload),
                                     key=lambda r: abs(r['host_mean'] - hostrun.QUIET_MAX_PCT))[:4],
       'window_difference': [{**x, 'diff': round(x['harness'] - x['host_csv_pr68_window'], 2)} for x in w]}
(RES / 'v1-quiet-band-review.json').write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n', encoding='utf-8',
                                               newline='\n')
print(json.dumps({k: v for k, v in out.items() if k != 'runs'}, indent=1, ensure_ascii=False))
