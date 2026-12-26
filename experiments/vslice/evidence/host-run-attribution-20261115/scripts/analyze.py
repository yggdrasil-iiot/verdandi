"""Attribute the harness's other_processes_pct of the induced-load run to processes, from the committed evidence only.

Inputs per run of runs/ (written by run-attr.sh, copied by bundle.py):
  preflight.json host_run   the harness's own record (window start_utc..end_utc, samples, other_processes_pct)
  proc.csv / proc-idle.csv  reduced by bundle.py to one row per (5 s sample, Windows PID): time, PID, image name or
                            'other', % Processor Time (names kept only for processes listed in NAMED, see bundle.py)
  roles.txt                 PIDs of the harness, the busy processes and the external typeperfs
  segments.txt              idle / hog / run start times (UTC)
Per segment (idle: proc-idle.csv; hog: proc.csv from the hog start to the run start; run: proc.csv inside the harness
window) the mean over the segment's samples of each PID's % Processor Time (a sample without the PID counts 0), grouped
by role (busy, external_typeperf), else image name; excluded_by_name (<name>) are the names the harness drops
(hostrun.RUN_NAMES; _Total and Idle are left out entirely) and the harness itself is dropped by PID, as hostrun.parse()
does; fifths: each group's mean in each fifth of the segment (by sample order). Check: in the run window the reconstructed other
total per sample is paired with the harness's other_processes_pct (signed mean and absolute differences reported).
loaded_minus_quiet_run_segment: run 1 (one busy process) minus run 2 (none, same script and records), run segment.
Writes experiments/vslice/results/v1-host-run-attribution.json.

python experiments/vslice/evidence/host-run-attribution-20261115/scripts/analyze.py
"""
import collections
import csv
import datetime
import io
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
VS = B.parents[1]
sys.path.insert(0, str(VS))
import hostrun  # noqa: E402

OUT = VS / 'results' / 'v1-host-run-attribution.json'
HOST_TZ = datetime.timezone(datetime.timedelta(hours=9))  # typeperf local time; the host runs at UTC+9
QUIET_RUN = B.parent / 'host-run-sampler-20261115' / 'runs' / 'oracle-hostrun-prE2-1'
LOADED_RUN = B.parent / 'host-run-loaded-20261115' / 'runs' / 'oracle-hostrun-load-prE2-1'
PARTS = 5  # the segment cut into fifths by sample order: how a group's mean moves over the segment
PAIR = ('oracle-hostrun-attr-prE2-1', 'oracle-hostrun-attr-prE2-2')  # loaded (busy_processes=1), quiet (0)
SHOW_PCT = 0.5  # groups with a mean below this in every segment are summed into 'rest'


def utc(s):
    return datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).timestamp()


def rows(p):
    """reduced proc csv -> {t: [(pid, name, value)]}"""
    by = collections.defaultdict(list)
    for r in csv.DictReader(io.StringIO(p.read_text(encoding='utf-8'))):
        t = datetime.datetime.strptime(r['time'], '%m/%d/%Y %H:%M:%S.%f').replace(tzinfo=HOST_TZ).timestamp()
        by[round(t, 3)].append((int(r['pid']), r['name'], float(r['pct'])))
    return by


def segment(by, t0, t1, roles, harness):
    ts = sorted(t for t in by if t0 <= t <= t1)
    groups = collections.defaultdict(float)
    other = []
    parts = collections.defaultdict(lambda: [0.0] * PARTS)  # group -> summed value per fifth of the segment
    for i, t in enumerate(ts):
        part = i * PARTS // len(ts)
        tot = 0.0
        for pid, name, v in by[t]:
            if pid == harness:
                g = 'harness (dropped by PID)'
            elif name.lower() in ('_total', 'idle'):
                continue  # totals and the idle pseudo-process: not load
            elif hostrun.RUN_NAMES.match(name):
                g = 'excluded_by_name (' + name + ')'
            else:
                g = roles.get(pid) or name
                tot += v
            groups[g] += v
            parts[g][part] += v
        other.append(round(tot, 3))
    n = len(ts)
    means = {g: round(v / n, 2) for g, v in groups.items()} if n else {}
    sizes = [sum(1 for i in range(n) if i * PARTS // n == k) for k in range(PARTS)] if n else []
    fifths = {g: [round(v / s, 2) if s else None for v, s in zip(parts[g], sizes)] for g in groups}
    return {'n': n, 'other_total': hostrun.stats(other), 'groups': means, 'fifths': fifths,
            'per_sample_other': dict(zip(ts, other))}


def run(d):
    pf = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
    sm = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    hr = pf['host_run']
    roles, harness = {}, None
    for line in (d / 'roles.txt').read_text(encoding='utf-8').split('\n'):
        if line.strip():
            role, pid = line.split()
            if role == 'harness':
                harness = int(pid)
            else:
                roles[int(pid)] = role
    seg = dict(line.split() for line in (d / 'segments.txt').read_text(encoding='utf-8').split('\n') if line.strip())
    proc, idle = rows(d / 'proc.csv'), rows(d / 'proc-idle.csv')
    segs = {'idle': segment(idle, float('-inf'), float('inf'), roles, harness),
            'hog': segment(proc, utc(seg['hog']), utc(seg['run']) - 0.001, roles, harness),
            'run': segment(proc, hr['start_utc'] / 1e9, hr['end_utc'] / 1e9, roles, harness)}
    # reconstruction check against the harness's own samples (same 5 s grid, two typeperfs: nearest sample within 3 s)
    rec = segs['run'].pop('per_sample_other')
    for s in segs.values():
        s.pop('per_sample_other', None)
    diffs = []
    for s in hr['samples']:
        if s.get('other_processes_pct') is None:
            continue
        near = min(rec, key=lambda t: abs(t - s['t']), default=None)
        if near is not None and abs(near - s['t']) <= 3:
            diffs.append(rec[near] - s['other_processes_pct'])
    names = set()
    for s in segs.values():
        names |= {g for g, v in s['groups'].items() if v >= SHOW_PCT}
    for s in segs.values():
        g = s['groups']
        s['groups'] = dict(sorted(((k, v) for k, v in g.items() if k in names), key=lambda kv: -kv[1]))
        s['fifths'] = {k: v for k, v in s['fifths'].items() if k in names}
        s['rest'] = round(sum(v for k, v in g.items() if k not in names and not k.startswith('excluded_by_name')
                              and k != 'harness (dropped by PID)'), 2)
        s['other_minus_busy'] = round(s['other_total']['mean'] - g.get('busy', 0), 2) if s['other_total']['n'] else None
    return {'run': d.name, 'passed': sm['passed'], 'R3_s': sm['R3']['seconds'], 'quiet': hr['quiet'],
            'harness': {k: hr[k] for k in ('processor_time_pct', 'processor_performance_pct', 'other_processes_pct')},
            'reconstruction': {'matched_samples': len(diffs),
                               'pairing': 'each harness sample paired with the nearest reconstructed sample within 3 s',
                               'mean_signed_diff': round(sum(diffs) / len(diffs), 2) if diffs else None,
                               'abs_diff': hostrun.stats([round(abs(x), 3) for x in diffs]),
                               'max_abs_diff': round(max(abs(x) for x in diffs), 2) if diffs else None},
            'roles': {'harness': harness, **{str(k): v for k, v in roles.items()}},
            'segments': segs}


def ref(d):
    pf = json.loads((d / 'preflight.json').read_text(encoding='utf-8'))
    sm = json.loads((d / 'summary.json').read_text(encoding='utf-8'))
    return {'run': d.name, 'R3_s': sm['R3']['seconds'],
            **{k + '_mean': pf['host_run'][k]['mean'] for k in ('processor_time_pct', 'other_processes_pct')}}


runs = [run(d) for d in sorted((B / 'runs').iterdir())]
by = {r['run']: r for r in runs}
res = {'source': 'experiments/vslice/evidence/host-run-attribution-20261115', 'show_pct': SHOW_PCT,
       'references': {'quiet_pr69': ref(QUIET_RUN), 'loaded_pr70': ref(LOADED_RUN)}, 'runs': runs}
if PAIR[0] in by and PAIR[1] in by:
    # same records, same script: the loaded run (1, one busy process) minus the quiet run (2, none), run segment means
    # bundle.py keeps names per file, so a name kept in one run may sit in the other run's 'other' (review):
    # only groups named in both runs are compared; everything else of other_minus_busy is one shared residual
    L, Q = by[PAIR[0]]['segments']['run'], by[PAIR[1]]['segments']['run']
    shared = sorted((set(L['groups']) & set(Q['groups'])) - {'busy', 'other'}, key=lambda g: -(L['groups'][g] - Q['groups'][g]))
    counted = [g for g in shared if not g.startswith('excluded_by_name') and g != 'harness (dropped by PID)']

    def residual(s):
        return round(s['other_minus_busy'] - sum(s['groups'][g] for g in counted), 2)
    res['loaded_minus_quiet_run_segment'] = {
        'loaded': PAIR[0], 'quiet': PAIR[1],
        'other_total': round(L['other_total']['mean'] - Q['other_total']['mean'], 2),
        'busy': L['groups'].get('busy', 0) - Q['groups'].get('busy', 0),
        'other_minus_busy': round(L['other_minus_busy'] - Q['other_minus_busy'], 2),
        'groups_named_in_both': {g: round(L['groups'][g] - Q['groups'][g], 2) for g in shared},
        'residual_not_named_in_both': {'loaded': residual(L), 'quiet': residual(Q), 'diff': round(residual(L) - residual(Q), 2)},
        'named_in_one_run_only': {'loaded': sorted(set(L['groups']) - set(Q['groups']) - {'busy'}),
                                  'quiet': sorted(set(Q['groups']) - set(L['groups']))}}
INTERLEAVED = {'loaded': ['oracle-hostrun-attr-prE2-3', 'oracle-hostrun-attr-prE2-5'],
               'quiet': ['oracle-hostrun-attr-prE2-4', 'oracle-hostrun-attr-prE2-6']}  # run-interleaved.sh, session waiting
PAIRS = [('oracle-hostrun-attr-prE2-1', 'oracle-hostrun-attr-prE2-2'),  # session active during run 1
         ('oracle-hostrun-attr-prE2-3', 'oracle-hostrun-attr-prE2-4'), ('oracle-hostrun-attr-prE2-5', 'oracle-hostrun-attr-prE2-6')]


def row(r):
    s = r['segments']['run']
    return {'R3_s': r['R3_s'], 'host_pct': r['harness']['processor_time_pct']['mean'], 'quiet': r['quiet'],
            'harness_other': r['harness']['other_processes_pct']['mean'], 'other_total': s['other_total']['mean'],
            'busy': s['groups'].get('busy', 0), 'other_minus_busy': s['other_minus_busy'], 'groups': s['groups']}


if all(n in by for v in INTERLEAVED.values() for n in v):
    # groups named in every run of the series (bundle.py keeps names per file): compared one by one; the rest of
    # other_minus_busy is the shared residual, as loaded_minus_quiet_run_segment does for one pair
    names = sorted(set.intersection(*(set(by[n]['segments']['run']['groups']) for p in PAIRS for n in p))
                   - {'busy', 'other'})
    counted = [g for g in names if not g.startswith('excluded_by_name')]
    rows = {n: row(by[n]) for p in PAIRS for n in p}
    for n, w in rows.items():
        w['groups'] = {g: w['groups'][g] for g in names}
        w['residual_not_named_in_all'] = round(w['other_minus_busy'] - sum(w['groups'][g] for g in counted), 2)

    def mean(xs):
        return round(sum(xs) / len(xs), 2)

    keys = ['R3_s', 'host_pct', 'other_total', 'busy', 'other_minus_busy', 'residual_not_named_in_all']
    summ = {}
    for k, ns in INTERLEAVED.items():
        summ[k] = {**{f: mean([rows[n][f] for n in ns]) for f in keys},
                   **{f + '_range': [min(rows[n][f] for n in ns), max(rows[n][f] for n in ns)] for f in keys},
                   'groups': {g: mean([rows[n]['groups'][g] for n in ns]) for g in names}}
    res['interleaved'] = {
        'order': 'run 3 loaded, 4 quiet, 5 loaded, 6 quiet (run-interleaved.sh); runs 1 / 2 kept as a pair, session active in run 1',
        'groups_named_in_all_runs': names, 'runs': rows, 'means_runs_3_to_6': summ,
        'pair_diffs': {f'{a[-1]}-{b[-1]}': {**{f: round(rows[a][f] - rows[b][f], 2) for f in keys},
                                            'groups': {g: round(rows[a]['groups'][g] - rows[b]['groups'][g], 2)
                                                       for g in names}} for a, b in PAIRS},
        'quiet_background_vs_pr69': {'pr69_quiet_other': res['references']['quiet_pr69']['other_processes_pct_mean'],
                                     'quiet_runs_other_minus_busy': [rows[n]['other_minus_busy'] for n in
                                                                     ['oracle-hostrun-attr-prE2-2'] + INTERLEAVED['quiet']]},
        'loaded_vs_pr70': {'pr70_loaded_other': res['references']['loaded_pr70']['other_processes_pct_mean'],
                           'loaded_runs_harness_other': [rows[n]['harness_other'] for n in
                                                         ['oracle-hostrun-attr-prE2-1'] + INTERLEAVED['loaded']]}}
OUT.write_text(json.dumps(res, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
print(json.dumps(res, indent=1, ensure_ascii=False))
