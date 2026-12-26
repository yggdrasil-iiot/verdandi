"""Copies the small files of the runs (run.sh / run-regress.sh, RUNS_DIR outside the repository) into runs/<label>/ with
the repository, RUNS_DIR and the home directory replaced by <repo> / <runs> / <home>, and prints the outcome table
(observations/collect.txt). Debezium's own start refusal in a trial is kept as its first exception line
(collector-err-excerpt.txt); the full collector.err stays in RUNS_DIR.

python experiments/vslice/evidence/mssql-gap-window-20261116/scripts/collect.py RUNS_DIR > .../observations/collect.txt
"""
import json
import shutil
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
RUNS = Path(sys.argv[1])
LABELS = ['before', 'before-pause', 'after-pause', 'after']
KEEP = ['result.json', 'steps.json', 'collector.jsonl', 'catchup.jsonl']


def hide(s):  # POSIX, Windows and JSON-escaped Windows forms
    for path, mark in ((REPO, '<repo>'), (RUNS.resolve(), '<runs>'), (Path.home(), '<home>')):
        for v in (path.as_posix(), str(path), str(path).replace('\\', '\\\\')):
            s = s.replace(v, mark)
    return s


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(hide(src.read_text(encoding='utf-8', errors='replace')), encoding='utf-8', newline='\n')


shutil.rmtree(B / 'runs', ignore_errors=True)
for label in LABELS + ['regress']:
    d = RUNS / label
    for n in KEEP:
        if (d / n).exists():
            copy(d / n, B / 'runs' / label / n)
    if (RUNS / f'{label}.log').exists():
        copy(RUNS / f'{label}.log', B / 'runs' / f'{label}.log')
    err = d / 'collector.err'
    if err.exists():
        lines = [l for l in err.read_text(encoding='utf-8', errors='replace').splitlines()
                 if l.startswith('Caused by: io.debezium.DebeziumException')]
        if lines:
            (B / 'runs' / label / 'collector-err-excerpt.txt').write_text(hide('\n'.join(lines)) + '\n', encoding='utf-8',
                                                                          newline='\n')

print('label\ttrial\toutcome\tkill_after_check_s\tchecked\tmin_lsn\tcursor_at_kill\tstate_equal\taudit_txns_not_in_stream'
      '\tequal_after_s\tstart_events')
for label in LABELS:
    r = json.loads((RUNS / label / 'result.json').read_text(encoding='utf-8'))
    for t in r['trials']:
        v = t.get('verify') or {}
        mn = (t.get('min_lsn') or [''])[0].split('=')[-1]
        print('\t'.join(str(x) for x in (label, t['trial'], t.get('outcome'), t.get('kill_after_check_s'), t.get('checked'),
                                          mn, (t.get('cursor_at_kill') or ['', ''])[1], v.get('state_equal'),
                                          v.get('audit_txns_not_in_stream'), t.get('equal_after_s'),
                                          ','.join(t.get('start_events') or []))))
for label in LABELS:
    r = json.loads((RUNS / label / 'result.json').read_text(encoding='utf-8'))
    print(f'outcomes {label} pause_s={r.get("pause_s", 0.0)}: {json.dumps(r["outcomes"])}')
rg = RUNS / 'regress' / 'result.json'
if rg.exists():
    r = json.loads(rg.read_text(encoding='utf-8'))
    print('regress m2_mssql_collector checks:', json.dumps(r['checks']), 'pass:', r['pass'])
