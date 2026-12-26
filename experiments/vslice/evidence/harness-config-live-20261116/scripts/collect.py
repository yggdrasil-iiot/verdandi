"""After run-live.sh: for each run, the copy the harness wrote (intake-base.properties, preflight.collector_config) and
the configuration collector-supervise wrote from it (intake.properties, src/schema_check.go intakeRewrite), read by
java.util.Properties.load (scripts/KeysProbe.java of the intake-config-properties-20261116 bundle). Checked:
  1. the copy gives the keys of the original (src/intake-pg/<config>) without columns and approval_version, with
     ssl_truststore the original's trust store resolved against src/intake-pg (empty when it names none);
  2. collector-supervise's file gives the copy's keys plus approval_version and columns, and nothing else changed;
  3. its approval_version is the last version the harness approved and applied (steps / result: the sink's version).
The harness's verdict is the last line of its stdout (passed True / False). Copies into runs/<name>/: the two files
with the repository path replaced by <repo>, the harness's stdout, and, when RUNS/<name>.result.json exists, its result
JSON (the harness writes it into experiments/vslice/results/; run-live.sh copies it to RUNS/<name>.result.json
right after the run and restores the file from git: those files are the evidence of earlier documents).
Prints CONFIG LIVE OK or FAILED.

python experiments/vslice/evidence/harness-config-live-20261116/scripts/collect.py RUNS_DIR
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
B = HERE.parent
VS = B.parents[1]
REPO = VS.parents[1]
PROBE = VS / 'evidence' / 'intake-config-properties-20261116' / 'scripts' / 'KeysProbe.java'
sys.path.insert(0, str(VS))
sys.stdout.reconfigure(encoding='utf-8', newline='\n')
import preflight as pf  # noqa: E402

RUNS = Path(sys.argv[1])
HARNESS = {'v1_supervise_oracle': ('mes-oracle.properties', 'v1-supervise-oracle.json', '2'),
           'v1_resync_approval_mysql': ('mes-mysql.properties', 'v1-resync-approval-mysql.json', '3')}


def hide(s):  # the repository, RUNS and the home directory, as POSIX, Windows and JSON-escaped Windows paths
    for path, mark in ((REPO, '<repo>'), (RUNS.resolve(), '<runs>'), (Path.home(), '<home>')):
        for v in (path.as_posix(), str(path), str(path).replace('\\', '\\\\')):
            s = s.replace(v, mark)
    return s


files = []
for h in HARNESS:
    files += [str(RUNS / h / 'intake-base.properties'), str(RUNS / h / 'intake.properties')]
tmp = Path(tempfile.mkdtemp())
(tmp / 'LIST').write_text(''.join(f + '\n' for f in files), encoding='utf-8', newline='\n')
r = subprocess.run(['java', str(PROBE), '@' + str(tmp / 'LIST')], capture_output=True, text=True, encoding='utf-8')
if r.returncode:
    print(r.stderr)
    sys.exit(2)
out = r.stdout.splitlines()


def keys(line):  # KeysProbe's form, = ; \ escaped inside keys and values
    return dict(kv.split('=', 1) for kv in line.split(' ', 1)[1].split(';') if kv)


def esc(v):  # a value in KeysProbe's form
    return ''.join(c if 0x20 <= ord(c) <= 0x7e and c not in '=;\\' else f'\\u{ord(c):04x}' for c in v)


bad = 0
for i, (h, (config, result, version)) in enumerate(HARNESS.items()):
    base, supervised = keys(out[2 * i]), keys(out[2 * i + 1])
    want = {k: esc(v) for k, v in pf.read_config(VS.parents[1] / 'src' / 'intake-pg' / config).items()
            if k not in ('columns', 'approval_version')}
    want['ssl_truststore'] = esc(pf.original_truststore(REPO / 'src' / 'intake-pg' / config))
    log = (RUNS / f'{h}.log').read_text(encoding='utf-8')
    passed = log.rstrip().splitlines()[-1].strip() == 'passed True'  # the harness's last line (its checks above it)
    rj = RUNS / f'{h}.result.json'
    res = json.loads(rj.read_text(encoding='utf-8')) if rj.exists() else None
    if res is not None and res.get('passed') is not passed:
        passed = None  # the copied JSON and the printed verdict disagree
    c1 = base == want
    rest = {k: v for k, v in supervised.items() if k not in ('columns', 'approval_version')}
    c2 = rest == base and 'columns' in supervised and 'approval_version' in supervised
    c3 = supervised.get('approval_version') == version
    print(hide(f'{h}: copy {out[2 * i].split(" ", 1)[1]}'))
    print(hide(f'{h}: collector-supervise {out[2 * i + 1].split(" ", 1)[1]}'))
    print(f'{h}: copy = original without columns/approval_version, trust store resolved: {c1}; collector-supervise = '
          f'copy + approval_version, columns: {c2}; approval_version {supervised.get("approval_version")} '
          f'(expected {version}): {c3}; harness passed: {passed}')
    bad += not (c1 and c2 and c3 and passed is True)
    d = B / 'runs' / h
    shutil.rmtree(d, ignore_errors=True)  # nothing of an earlier collection is left
    d.mkdir(parents=True)
    for n in ('intake-base.properties', 'intake.properties'):
        (d / n).write_text(hide((RUNS / h / n).read_bytes().decode('utf-8')), encoding='utf-8', newline='\n')
    (d / 'stdout.txt').write_text(hide((RUNS / f'{h}.log').read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    if res is not None:
        (d / result).write_text(hide(json.dumps(res, indent=1)) + '\n', encoding='utf-8', newline='\n')
print('CONFIG LIVE ' + ('OK' if not bad else f'FAILED ({bad})'))
sys.exit(1 if bad else 0)
