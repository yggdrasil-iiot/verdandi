"""Copy the small files of the preflight runs from the archive into runs/ (LF line endings), then write MANIFEST.json.

python experiments/vslice/evidence/measurement-preflight-20261114/scripts/bundle.py [--manifest-only]
(--manifest-only after replacing local user paths, so the manifest hashes the committed bytes)
Full run directories (store/, dbz-state/, control/) stay in D:/Eidos-Reference-Archive/working/runtime/vslice/<run>.
"""
import datetime
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
A = Path('D:/Eidos-Reference-Archive/working/runtime/vslice')
RUNS = ['preflight-check-1', 'preflight-check-2', 'preflight-refuse-mysql', 'oracle-preflight-prE2',
        'mysql-preflight-prE2', 'mysql-preflight-prE2-2',
        # after the first review: asserting negative check, Git Bash path conversion, refusal of all four harnesses,
        # the two harness runs that failed (preflight imported cdc_matrix too early) and their repeat
        'preflight-check-3', 'msys-pathconv', 'preflight-refuse-v1_reconcile', 'preflight-refuse-v1_reconcile_mysql',
        'preflight-refuse-v1_reconcile_mssql', 'preflight-refuse-v1_reconcile_oracle', 'oracle-preflight-prE2-3',
        'mysql-preflight-prE2-3', 'oracle-preflight-prE2-4', 'mysql-preflight-prE2-4',
        # after the second review: tagged-session negative check, Oracle run with the consumer-position bound
        'preflight-check-4', 'oracle-preflight-prE2-5',
        # after the third review: each kept position read from its own sink at min(restart SCN, commit SCN)
        'oracle-preflight-prE2-6']
KEEP = {'preflight.json', 'result.txt', 'run.log', 'exit.txt', 'files.txt', 'summary.json', 'steps.json', 'bin.sha',
        'dstats.txt', 'reconcile.jsonl', 'collector.jsonl', 'catchup.jsonl', 'host.csv', 'procs-start.txt', 'procs-end.txt',
        'verdict.txt', 'launched.txt', 'launch-mysql.err', 'launch-mysql-prepared.err', 'launch-pg.err', 'launch-mssql.err', 'launch-oracle.out',
        'mssql.out', 'oracle.out', 'mssql-nopathconv.out', 'oracle-nopathconv.out'}


def run_window(d, end):
    """host.csv rows up to the run's end (exit.txt written). In run-verify-2.sh and run-verify-3.sh `taskkill //F` ran with
    MSYS_NO_PATHCONV=1, so "//F" reached taskkill unconverted, typeperf was not stopped and went on writing into the
    run's host.csv until a later script's taskkill (run-verify-4.sh) ended it."""
    keep = []
    for i, line in enumerate(d.decode('utf-8').splitlines(keepends=True)):
        if i >= 1:
            t = datetime.datetime.strptime(line.split('","')[0].strip('"'), '%m/%d/%Y %H:%M:%S.%f').timestamp()
            if t > end:
                break
        keep.append(line)
    return ''.join(keep).encode('utf-8')


for r in ([] if '--manifest-only' in sys.argv else RUNS):
    for p in (A / r).rglob('*'):
        if p.is_file() and p.name in KEEP and not {'store', 'dbz-state', 'control'} & set(p.relative_to(A / r).parts):
            q = B / 'runs' / r / p.relative_to(A / r)
            q.parent.mkdir(parents=True, exist_ok=True)
            d = p.read_bytes().replace(b'\r\n', b'\n')
            if p.name == 'host.csv' and (p.parent / 'exit.txt').exists():
                d = run_window(d, (p.parent / 'exit.txt').stat().st_mtime)
            q.write_bytes(d)
files = []
for p in sorted(B.rglob('*')):
    if p.is_file() and p.name != 'MANIFEST.json':
        d = p.read_bytes()
        files.append({'path': p.relative_to(B).as_posix(), 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()})
(B / 'MANIFEST.json').write_text(json.dumps({
    'bundle': 'experiments/vslice/evidence/measurement-preflight-20261114',
    'line_endings': 'normalized to LF when copied',
    'paths': 'local user paths replaced by <home>, <repo>, <work>; the host name in host.csv by <host>',
    'full_run_directories': 'D:/Eidos-Reference-Archive/working/runtime/vslice/<run>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files')
