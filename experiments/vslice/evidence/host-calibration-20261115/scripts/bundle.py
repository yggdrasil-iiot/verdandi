"""Copy the host calibration series and the harness run from the archive into runs/ (LF line endings), then write
MANIFEST.json.

python experiments/vslice/evidence/host-calibration-20261115/scripts/bundle.py [--manifest-only]
(--manifest-only: only rewrite MANIFEST.json over the committed bytes). Local paths and the host name are replaced while
copying (scrub()).
The harness run's store/, dbz-state/ and control/ stay in D:/Eidos-Reference-Archive/working/runtime/vslice/<run>.
"""
import datetime
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
A = Path('D:/Eidos-Reference-Archive/working/runtime/vslice')
RUNS = ['hostcal-series-1', 'oracle-hostcal-prE2-1', 'oracle-hostcal-prE2-2', 'oracle-hostcal-prE2-3', 'oracle-hostcal-prE2-4',
        'oracle-hostcal-prE2-5', 'oracle-hostcal-prE2-6']
KEEP_SUFFIX = ('.json', '.err', '.txt', '.log', '.jsonl', '.csv', '.sha')
SKIP_DIRS = {'store', 'dbz-state', 'control'}
KEEP_HARNESS = {'collector.err', 'preflight.json', 'run.log', 'exit.txt', 'summary.json', 'steps.json', 'bin.sha', 'dstats.txt',
                'reconcile.jsonl', 'collector.jsonl', 'catchup.jsonl', 'host.csv'}


REPO = Path(__file__).resolve().parents[5]
HOME = Path.home()
HOST = __import__('platform').node()


def scrub(d):
    """Local user paths -> <repo>, <home>; the host name -> <host>; plain, forward-slash and JSON-escaped forms."""
    t = d.decode('utf-8')
    for path, tag in ((str(REPO), '<repo>'), (str(HOME), '<home>')):
        for form in (path.replace(chr(92), chr(92) * 2), path, path.replace(chr(92), '/')):  # JSON-escaped first
            t = t.replace(form, tag)
    return t.replace(HOST, '<host>').encode('utf-8')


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
        rel = p.relative_to(A / r)
        if not p.is_file() or SKIP_DIRS & set(rel.parts):
            continue
        if r.startswith('oracle-') and p.name not in KEEP_HARNESS or not p.name.endswith(KEEP_SUFFIX):
            continue
        q = B / 'runs' / r / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        d = p.read_bytes().replace(b'\r\n', b'\n')
        if r == 'hostcal-series-1' and p.suffix == '.json':
            try:
                d.decode('utf-8')
            except UnicodeDecodeError:  # written before the CLI fixed stdout to UTF-8: the ANSI code page (cp949)
                d = d.decode('cp949').encode('utf-8')
        if p.name == 'host.csv' and (p.parent / 'exit.txt').exists():
            d = run_window(d, (p.parent / 'exit.txt').stat().st_mtime)
        q.write_bytes(scrub(d))
files = []
for p in sorted(B.rglob('*')):
    if p.is_file() and p.name != 'MANIFEST.json':
        d = p.read_bytes()
        files.append({'path': p.relative_to(B).as_posix(), 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()})
(B / 'MANIFEST.json').write_text(json.dumps({
    'bundle': 'experiments/vslice/evidence/host-calibration-20261115',
    'line_endings': 'normalized to LF when copied',
    'encoding': 'runs/hostcal-series-1/*.json transcoded from cp949 to UTF-8 when copied (written before preflight.py '
                'fixed its stdout to UTF-8)',
    'paths': 'replaced while copying (scrub()): the worktree path by <repo>, the user home by <home>, the host name by <host>',
    'full_run_directories': 'D:/Eidos-Reference-Archive/working/runtime/vslice/<run>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files')
