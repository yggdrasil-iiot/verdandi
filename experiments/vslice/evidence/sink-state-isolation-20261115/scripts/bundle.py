"""Copy the small files of the sink isolation runs from the archive into runs/ (LF line endings), then write MANIFEST.json.

python experiments/vslice/evidence/sink-state-isolation-20261115/scripts/bundle.py [--manifest-only]
(--manifest-only after replacing local user paths and the host name, so the manifest hashes the committed bytes)
Full run directories (store/, dbz-state/, control/) stay in D:/Eidos-Reference-Archive/working/runtime/vslice/<run>.
"""
import datetime
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
A = Path('D:/Eidos-Reference-Archive/working/runtime/vslice')
RUNS = ['oracle-sinkrestart-prE2-1', 'oracle-sinkrestart-prE2-2']
KEEP = {'preflight.json', 'run.log', 'exit.txt', 'summary.json', 'steps.json', 'bin.sha', 'dstats.txt', 'reconcile.jsonl',
        'collector.jsonl', 'catchup.jsonl', 'host.csv'}


def run_window(d, end):
    """host.csv rows up to the run's end (exit.txt written)."""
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
    'bundle': 'experiments/vslice/evidence/sink-state-isolation-20261115',
    'line_endings': 'normalized to LF when copied',
    'paths': 'local user paths replaced by <home>, <repo>, <work>; the host name in host.csv by <host>',
    'full_run_directories': 'D:/Eidos-Reference-Archive/working/runtime/vslice/<run>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files')
