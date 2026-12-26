"""Rehearsal 7: stage the files to copy into the evidence folder (stage/), with the lab passwords replaced by
<lab-fixture>; secrets.json becomes secrets.redacted.json; approvals are dumped from the catalogs.
  python collect.py <repo>
"""
import json, re, shutil, sqlite3, sys
from pathlib import Path

here = Path(__file__).resolve().parent
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / 'experiments' / 'vslice'))
import mes_env_mssql as ms  # noqa: E402
import mes_env_oracle as orc  # noqa: E402

sink_pw = re.search(r'://[^:]+:([^@]+)@', json.loads(Path(r'<rehearsal4>\pg\secrets.json').read_text(encoding='utf-8-sig'))['sink_dsn']).group(1)
PWS = [p for p in {ms.PW, orc.PW, sink_pw} if p]

def redact(t):
    for p in PWS:
        t = t.replace(p, '<lab-fixture>')
    return t

stage = here / 'stage'
if stage.exists():
    shutil.rmtree(stage)
SKIP = {'secrets.json', 'oracle-truststore.p12', 'launcher.lock', 'controller.lock', 'catalog.sqlite', 'catalog-copy.sqlite'}
for name, src in (('r7-sqlserver', here / 'sqlserver'), ('r7-oracle', here / 'oracle'), ('r7-oracle-badhost', here / 'b' / 'oracle')):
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
obs.mkdir(parents=True, exist_ok=True)
lines = []
for name in ('sqlserver', 'oracle'):
    c = sqlite3.connect(here / name / 'state' / 'catalog.sqlite')
    for v, approver, utc, approval, fp in c.execute('SELECT * FROM schema_approvals ORDER BY version'):
        lines.append(f'## {name} version {v} fingerprint {fp}')
        lines.append(json.dumps(json.loads(approval), indent=1, ensure_ascii=False))
(obs / 'r7-approvals.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
for f in ('r7-refusal.txt',):
    (obs / f).write_text(redact((here / 'observations' / f).read_text(encoding='utf-8-sig')), encoding='utf-8')
(stage / 'scripts').mkdir(exist_ok=True)
for f in ('setup.py', 'collect.py', 'refusal.ps1', 'step.ps1'):
    shutil.copyfile(here / f, stage / 'scripts' / f)
for f in ('package.log', 'package2.log'):
    (obs / f).write_text((here / f).read_text(encoding='utf-8-sig', errors='replace'), encoding='utf-8')
left = [str(p) for p in stage.rglob('*') if p.is_file() and any(pw in p.read_text(encoding='utf-8', errors='replace') for pw in PWS)]
print('staged', sum(1 for p in stage.rglob('*') if p.is_file()), 'files; password left in', left)
