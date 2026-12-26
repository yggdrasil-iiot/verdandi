"""Rehearsal 8: stage the files to copy into the evidence folder (stage/), with the lab passwords replaced by
<lab-fixture>; secrets.json becomes secrets.redacted.json.
  python collect.py <repo>
"""
import json, re, shutil, sys
from pathlib import Path

here = Path(__file__).resolve().parent
r7 = Path(r'<rehearsal7>')
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / 'experiments' / 'vslice'))
import mes_env as pg  # noqa: E402
import mes_env_mssql as ms  # noqa: E402

sink_pw = re.search(r'://[^:]+:([^@]+)@', json.loads((here / 'pg' / 'secrets.json').read_text(encoding='utf-8-sig'))['sink_dsn']).group(1)
PWS = [p for p in {pg.PW, ms.PW, sink_pw} if p]


def redact(t):
    for p in PWS:
        t = t.replace(p, '<lab-fixture>')
    return t


stage = here / 'stage'
if stage.exists():
    shutil.rmtree(stage)
SKIP = {'secrets.json', 'launcher.lock', 'controller.lock'}
for name, src in (('r8-pg', here / 'pg'), ('r8-sqlserver', here / 'sqlserver')):
    for f in src.rglob('*'):
        rel = f.relative_to(src)
        if not f.is_file() or f.name in SKIP or 'dbz-state' in rel.parts or f.name.startswith('step-') or '.sqlite' in f.name:
            continue
        out = stage / 'runs' / name / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(redact(f.read_text(encoding='utf-8', errors='replace')), encoding='utf-8')
    s = json.loads((src / 'secrets.json').read_text(encoding='utf-8-sig'))
    (stage / 'runs' / name / 'secrets.redacted.json').write_text(redact(json.dumps(s, indent=2)) + '\n', encoding='utf-8')
obs = stage / 'observations'
obs.mkdir(parents=True)
for f in (here / 'pg-privileges.txt', here / 'pg-withdrawal.txt', here / 'mssql-cert.txt', r7 / 'observations' / 'i35-approve.txt',
          here / 'package.log'):
    t = redact(f.read_text(encoding='utf-8-sig', errors='replace'))
    t = re.sub(r'Server [0-9a-f]{12},', 'Server <container>,', t)
    (obs / f.name).write_text(t, encoding='utf-8')
(stage / 'scripts').mkdir()
for f in (here / 'setup.py', here / 'collect.py', here / 'mssql_cert.py', here / 'step.ps1', r7 / 'i35.py'):
    shutil.copyfile(f, stage / 'scripts' / f.name)
left = [str(p) for p in stage.rglob('*') if p.is_file() and any(pw in p.read_text(encoding='utf-8', errors='replace') for pw in PWS)]
print('staged', sum(1 for p in stage.rglob('*') if p.is_file()), 'files; password left in', left)
