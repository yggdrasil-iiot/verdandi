"""Copy the calibrated repeat runs from the archive into runs/ (LF line endings, local paths and the host name replaced,
host.csv cut at the run's end), then write MANIFEST.json.

python experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/bundle.py [--manifest-only | --verify]
  no flag: copy from the archive and rewrite MANIFEST.json; --manifest-only: rewrite MANIFEST.json over the committed
  bytes; --verify: compare the committed files with MANIFEST.json, write nothing, exit 1 on any difference.
The runs' store/, dbz-state/ and control/ stay in D:/Eidos-Reference-Archive/working/runtime/vslice/<run>.
"""
import csv
import datetime
import io
import re
import hashlib
import json
import platform
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
A = Path('D:/Eidos-Reference-Archive/working/runtime/vslice')
RUNS = sorted(p.name for p in A.glob('*-calrep-*prE2-*') if p.is_dir())
KEEP = {'collector.err', 'preflight.json', 'run.log', 'exit.txt', 'summary.json', 'steps.json', 'bin.sha', 'dstats.txt',
        'reconcile.jsonl', 'collector.jsonl', 'catchup.jsonl', 'host.csv', 'lp.csv', 'proc.csv', 'probe-before.json',
        'probe-after.json', 'probe-before.err', 'probe-after.err', 'load.txt'}
SKIP_DIRS = {'store', 'dbz-state', 'control'}
REPO = Path(__file__).resolve().parents[5]
HOME = Path.home()
HOST = platform.node()


TRANSCODED = []


def scrub(d, name=''):
    try:
        t = d.decode('utf-8')
    except UnicodeDecodeError:  # Java log lines in the ANSI code page (cp949) next to UTF-8 ones: undecodable bytes replaced
        t = d.decode('cp949', errors='replace')
        TRANSCODED.append(name)
    for path, tag in ((str(REPO), '<repo>'), (str(HOME), '<home>')):
        # also the MSYS-misresolved form C:\c\Users\... (run-diag.sh's first copy, oracle-calrep-diag-prE2-1)
        for p in (path, path[:2] + chr(92) + path[0].lower() + path[2:]):
            for form in (p.replace(chr(92), chr(92) * 2), p, p.replace(chr(92), '/')):
                t = t.replace(form, tag)
    t = re.sub(r'(?i)(Users[\\/]+)' + re.escape(HOME.name), r'\1<user>', t)  # any other path through the user's home
    return t.replace(HOST, '<host>').encode('utf-8')


PROC_KEEP = re.compile(r'\\Process\((verdandi[^)]*|java[^)]*|vmmem[^)]*|python[^)]*|_Total|Idle|com\.docker[^)]*|docker[^)]*)\)', re.I)


def proc_columns(d):
    """proc.csv lists every process of the host: keep the time column and the run's own processes and totals only."""
    rows = list(csv.reader(io.StringIO(d.decode('utf-8'))))
    keep = [0] + [i for i, h in enumerate(rows[0]) if i and PROC_KEEP.search(h)]
    other = [i for i in range(1, len(rows[0])) if i not in keep]  # summed into one column, names not kept
    o = io.StringIO()
    w = csv.writer(o, quoting=csv.QUOTE_ALL, lineterminator=chr(10))
    w.writerow([rows[0][i] for i in keep] + ['other processes (sum of % Processor Time, names not kept)'])
    for r in rows[1:]:
        v = [r[i] for i in other if i < len(r) and r[i].strip()]
        try:
            tot = f'{sum(float(x) for x in v):.3f}'
        except ValueError:
            tot = ''
        w.writerow([r[i] if i < len(r) else '' for i in keep] + [tot])
    return o.getvalue().encode('utf-8')


def run_window(d, end):
    keep = []
    for i, line in enumerate(d.decode('utf-8').splitlines(keepends=True)):
        if i >= 1:
            t = datetime.datetime.strptime(line.split('","')[0].strip('"'), '%m/%d/%Y %H:%M:%S.%f').timestamp()
            if t > end:
                break
        keep.append(line)
    return ''.join(keep).encode('utf-8')


if '--verify' in sys.argv:
    m = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8'))
    want = {f['path']: (f['bytes'], f['sha256']) for f in m['files']}
    have = {}
    for p in B.rglob('*'):
        if p.is_file() and p.name != 'MANIFEST.json':
            d = p.read_bytes()
            have[p.relative_to(B).as_posix()] = (len(d), hashlib.sha256(d).hexdigest())
    bad = sorted(k for k in want.keys() | have.keys() if want.get(k) != have.get(k))
    print(f'{len(want)} manifest entries, {len(have)} files, {len(bad)} differ', *bad[:20], sep=chr(10))
    sys.exit(1 if bad else 0)
for r in ([] if '--manifest-only' in sys.argv else RUNS):
    for p in (A / r).rglob('*'):
        rel = p.relative_to(A / r)
        if not p.is_file() or SKIP_DIRS & set(rel.parts) or p.name not in KEEP:
            continue
        q = B / 'runs' / r / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        d = p.read_bytes().replace(b'\r\n', b'\n')
        if p.name == 'proc.csv':
            d = proc_columns(d)
        if p.name in ('host.csv', 'lp.csv', 'proc.csv') and (p.parent / 'exit.txt').exists():
            d = run_window(d, (p.parent / 'exit.txt').stat().st_mtime)
        q.write_bytes(scrub(d, f'{r}/{rel.as_posix()}'))
if '--manifest-only' in sys.argv and (B / 'MANIFEST.json').exists():  # keep the record of the copy step
    TRANSCODED = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8')).get('transcoded', {}).get('files', [])
files = []
for p in sorted(B.rglob('*')):
    if p.is_file() and p.name != 'MANIFEST.json':
        d = p.read_bytes()
        files.append({'path': p.relative_to(B).as_posix(), 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()})
(B / 'MANIFEST.json').write_text(json.dumps({
    'bundle': 'experiments/vslice/evidence/calibrated-r3-repeat-20261115',
    'line_endings': 'normalized to LF when copied',
    'paths': 'replaced while copying (scrub()): the worktree path by <repo>, the user home by <home> (also in the MSYS form '
             'C:/c/Users/...), any other Users/<name> by Users/<user>, the host name by <host>; archive paths '
             '(D:/Eidos-Reference-Archive/...) are kept',
    'host_csv': 'host.csv, lp.csv, proc.csv cut at the run end (exit.txt modification time)',
    'proc_csv': 'columns kept by a process-name allowlist (verdandi*, java*, python*, vmmem*, docker*, com.docker*, _Total, '
                'Idle; unrelated processes with those names would be kept too); '
                'every other process summed into one column without its name',
    'transcoded': {'files': TRANSCODED, 'how': 'not valid UTF-8: decoded as cp949 (undecodable bytes replaced by U+FFFD), written as UTF-8'},
    'full_run_directories': 'D:/Eidos-Reference-Archive/working/runtime/vslice/<run>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files')
