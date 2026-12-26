"""Rehearsal 9: stage the files to copy into the evidence folder (stage/), with the lab passwords replaced by
<lab-fixture>; secrets.json becomes secrets.redacted.json.
  python collect.py <repo>
"""
import json, re, shutil, sys
from pathlib import Path

here = Path(__file__).resolve().parent
repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / 'experiments' / 'vslice'))
import mes_env_oracle as orc  # noqa: E402

sec = json.loads((here / 'oracle' / 'secrets.json').read_text(encoding='utf-8-sig'))
PWS = [p for p in {orc.PW, re.search(r'://[^:]+:([^@]+)@', sec['sink_dsn']).group(1)} if p]


def redact(t):
    for p in PWS:
        t = t.replace(p, '<lab-fixture>')
    return t


stage = here / 'stage'
if stage.exists():
    shutil.rmtree(stage)
SKIP = {'secrets.json', 'launcher.lock', 'controller.lock', 'oracle-truststore.p12'}
src = here / 'oracle'
for f in src.rglob('*'):
    rel = f.relative_to(src)
    if not f.is_file() or f.name in SKIP or 'dbz-state' in rel.parts or f.name.startswith('step-') or '.sqlite' in f.name:
        continue
    out = stage / 'runs' / 'r9-oracle' / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(redact(f.read_text(encoding='utf-8', errors='replace')), encoding='utf-8')
(stage / 'runs' / 'r9-oracle' / 'secrets.redacted.json').write_text(redact(json.dumps(sec, indent=2)) + '\n', encoding='utf-8')
(stage / 'observations').mkdir(parents=True)
for f in (here / 'observations' / 'r9-waits.txt', here / 'observations' / 'r9-equality.txt', here / 'package.log'):
    (stage / 'observations' / f.name).write_text(redact(f.read_text(encoding='utf-8-sig', errors='replace')), encoding='utf-8')
(stage / 'scripts').mkdir()
for f in ('setup.py', 'step.ps1', 'watch.py', 'analyze.py', 'equality.py', 'collect.py'):
    shutil.copyfile(here / f, stage / 'scripts' / f)
left = [str(p) for p in stage.rglob('*') if p.is_file() and any(pw in p.read_text(encoding='utf-8', errors='replace') for pw in PWS)]
print('staged', sum(1 for p in stage.rglob('*') if p.is_file()), 'files; password left in', left)
