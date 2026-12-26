"""Copy the attribution run (run-attr.sh) from the archive into runs/ (LF line endings, local paths and the host name replaced,
host.csv cut at the run's end), then write MANIFEST.json.
A copy of host-run-loaded-20261115/scripts/bundle.py with this bundle's run names; proc.csv / proc-idle.csv reduced by
proc_long() (per-PID long rows, names only of processes that ran, see SHOW_PCT); pids-*.txt (every image name of the
host) are not copied. Earlier note of the copied script: proc.csv and lp.csv are not
recorded here (the harness's host_run in preflight.json holds the summed other-process series without names).

python experiments/vslice/evidence/host-run-attribution-20261115/scripts/bundle.py [--manifest-only | --verify]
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

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # experiments/vslice
import hostrun  # noqa: E402  (RUN_NAMES: names the harness excludes are kept, so analyze.py can exclude them too)

B = Path(__file__).resolve().parents[1]
A = Path('D:/Eidos-Reference-Archive/working/runtime/vslice')
RUNS = sorted(p.name for p in A.glob('oracle-hostrun-attr-prE2-*') if p.is_dir())
KEEP = {'collector.err', 'preflight.json', 'run.log', 'exit.txt', 'summary.json', 'steps.json', 'bin.sha', 'dstats.txt',
        'reconcile.jsonl', 'collector.jsonl', 'catchup.jsonl', 'host.csv', 'lp.csv', 'proc.csv', 'probe-before.json', 'proc-idle.csv', 'roles.txt', 'segments.txt',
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


SHOW_PCT = 0.5  # a process image name is kept if one PID of that name averages this much in proc.csv or proc-idle.csv


def proc_long(d):
    """typeperf `Process(*) % Processor Time` + `ID Process` (wide, every process of the host) -> long rows
    time, pid, name, pct; zero values dropped; the image name kept only for names with a PID averaging >= SHOW_PCT over
    the file or excluded by the harness (hostrun.RUN_NAMES, e.g. Docker), else 'other' (so names of processes that
    hardly ran are not written)."""
    rows = [r for r in csv.reader(io.StringIO(d.decode('utf-8'))) if r]
    head = [re.sub(r'^\\\\[^\\]*', '', h) for h in rows[0]]  # drop the \\<machine> prefix, as hostrun.parse()
    inst = {}
    for i, h in enumerate(head):
        m = re.match(r'^\\Process\((.*)\)\\(% Processor Time|ID Process)$', h)
        if m:
            inst.setdefault(m.group(1), [None, None])[0 if m.group(2) == '% Processor Time' else 1] = i
    body = [r for r in rows[1:] if len(r) == len(head)]
    out, tot = [], {}
    for r in body:
        for name, (tc, pc) in inst.items():
            if tc is None or pc is None:
                continue
            try:
                v, pid = float(r[tc]), int(float(r[pc]))
            except ValueError:
                continue
            base = name.split('#')[0]
            if v > 0:
                out.append((r[0], pid, base, v))
            tot[(base, pid)] = tot.get((base, pid), 0) + v
    n = max(len(body), 1)
    named = {b for (b, _), s in tot.items() if s / n >= SHOW_PCT or hostrun.RUN_NAMES.match(b)}  # review round 1
    o = io.StringIO()
    w = csv.writer(o, lineterminator=chr(10))
    w.writerow(['time', 'pid', 'name', 'pct'])
    for time, pid, base, v in out:
        w.writerow([time, pid, base if base in named else 'other', f'{v:.3f}'])
    return o.getvalue().encode('utf-8')


def run_window(d, end):
    keep = []
    for i, line in enumerate(d.decode('utf-8').splitlines(keepends=True)):
        if i >= 1:
            # first cell: quoted in typeperf CSV, unquoted in proc_long() rows
            t = datetime.datetime.strptime(line.split(',')[0].strip('"'), '%m/%d/%Y %H:%M:%S.%f').timestamp()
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
        if p.name in ('proc.csv', 'proc-idle.csv'):
            d = proc_long(d)
        if p.name in ('host.csv', 'proc.csv') and (p.parent / 'exit.txt').exists():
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
    'bundle': 'experiments/vslice/evidence/host-run-attribution-20261115',
    'line_endings': 'normalized to LF when copied',
    'paths': 'replaced while copying (scrub()): the worktree path by <repo>, the user home by <home> (also in the MSYS form '
             'C:/c/Users/...), any other Users/<name> by Users/<user>, the host name by <host>; archive paths '
             '(D:/Eidos-Reference-Archive/...) are kept',
    'host_csv': 'host.csv and proc.csv cut at the run end (exit.txt modification time)',
    'proc_csv': f'proc.csv / proc-idle.csv: typeperf Process(*) % Processor Time and ID Process reduced to long rows (time, pid, name, pct), zeros dropped, image name kept only for names with a PID averaging >= {SHOW_PCT} over the file or excluded by the harness (hostrun.RUN_NAMES), else other; pids-*.txt not copied',
    'transcoded': {'files': TRANSCODED, 'how': 'not valid UTF-8: decoded as cp949 (undecodable bytes replaced by U+FFFD), written as UTF-8'},
    'full_run_directories': 'D:/Eidos-Reference-Archive/working/runtime/vslice/<run>',
    'files': files}, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files')
