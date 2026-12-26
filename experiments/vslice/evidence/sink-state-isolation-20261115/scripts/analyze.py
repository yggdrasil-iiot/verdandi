"""Rebuild experiments/vslice/results/v1-sink-state-isolation.json from committed evidence: the R3 breakdown of every
Oracle R2+R3 run on prE2/prE from the clean runs of PR #63 to the two runs after the sink restart, in time order.

python experiments/vslice/evidence/sink-state-isolation-20261115/scripts/analyze.py
"""
import json
import statistics
from pathlib import Path

B = Path(__file__).resolve().parents[1]
V = B.parents[1]  # experiments/vslice
EV = V / 'evidence'
OUT = V / 'results' / 'v1-sink-state-isolation.json'
RUNS = [  # (bundle, run, group); the order is the order the runs ended on 2026-11-14 (UTC)
    ('reconcile-slowdown-20261114', 'oracle-afterfra-prE2', 'clean'),
    ('reconcile-slowdown-20261114', 'oracle-afterfra-prE', 'clean'),
    ('reconcile-slowdown-20261114', 'oracle-inject-prE2', 'leftover query injected'),
    ('measurement-preflight-20261114', 'oracle-preflight-prE2', 'preflight'),
    ('measurement-preflight-20261114', 'oracle-preflight-prE2-4', 'preflight'),
    ('measurement-preflight-20261114', 'oracle-preflight-prE2-5', 'preflight'),
    ('measurement-preflight-20261114', 'oracle-preflight-prE2-6', 'preflight'),
    ('sink-state-isolation-20261115', 'oracle-sinkrestart-prE2-1', 'preflight, after sink restart'),
    ('sink-state-isolation-20261115', 'oracle-sinkrestart-prE2-2', 'preflight, after sink restart'),
]


def row(bundle, run, group):
    d = json.loads((EV / bundle / 'runs' / run / 'summary.json').read_text(encoding='utf-8'))
    r3, t = d['R3'], d['R3']['times']
    s = lambda k: r3[k][0]['utc'] / 1e9  # noqa: E731
    return {'run': run, 'bundle': bundle, 'group': group, 'source': d['source'], 'passed': d['passed'],
            'R3_s': r3['seconds'], 'chunks': t['chunks'],
            'read_ms_sum_s': round(t['read_ms']['sum'] / 1e3, 1), 'judge_ms_sum_s': round(t['judge_ms']['sum'] / 1e3, 1),
            'wait_ms_sum_s': round(t['wait_ms']['sum'] / 1e3, 1), 'read_ms_median': t['read_ms']['median'],
            'judge_ms_median': t['judge_ms']['median'], 'catch_up_s': r3['catch_up_s'],
            'requested_to_applied_s': round(s('applied') - s('requested'), 1),
            'consistent_to_last_release_s': round(r3['released'][-1]['utc'] / 1e9 - s('consistent'), 1),
            'cut_s': r3['cut']['seconds']}


rows = [row(*x) for x in RUNS]
clean = [x for x in rows if x['group'] == 'clean']
after = [x for x in rows if x['group'].startswith('preflight')]
keys = ('R3_s', 'read_ms_sum_s', 'judge_ms_sum_s', 'wait_ms_sum_s', 'catch_up_s', 'requested_to_applied_s',
        'consistent_to_last_release_s')
ratio = {k: round(statistics.mean(x[k] for x in after) / statistics.mean(x[k] for x in clean), 3) for k in keys}
res = {
    'type': 'sink_state_isolation',
    'question': 'Is the R3 gap of the preflight runs against the PR #63 clean runs the state of the reused sink verdandi-cdc-sink?',
    'sink_restart': (B / 'observations' / 'restart.txt').read_text(encoding='utf-8').strip().splitlines()[-1],
    'runs': rows,
    'mean_ratio_preflight_to_clean': ratio,
}
OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
for x in rows:
    print(x['run'].ljust(27), *(str(x[k]).rjust(7) for k in keys))
print('ratio'.ljust(27), *(str(ratio[k]).rjust(7) for k in keys))
