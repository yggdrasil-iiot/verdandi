"""Write (or with --verify, check) MANIFEST.json: bytes and sha256 of every file of this bundle and of the code it
checked (the Go reader and intakeConfig, preflight.collector_config and the ten harnesses that copy a collector
configuration with it, as committed with it). --verify writes no file and prints OK or DIFF with the paths.

python experiments/vslice/evidence/intake-config-properties-20261116/scripts/manifest.py [--verify]
"""
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
CODE = ['src/properties.go', 'src/properties_probe_test.go', 'src/schema_check.go', 'src/schema_check_test.go'] + [
    'experiments/vslice/' + n for n in (
        'preflight.py', 'test_preflight.py', 'v1_approval_apply_oracle.py', 'v1_reconcile_mssql.py', 'v1_reconcile_mysql.py',
        'v1_reconcile_oracle.py', 'v1_resync_approval_mysql.py', 'v1_resync_lifecycle_oracle.py', 'v1_supervise_oracle.py',
        'v2_inventory_withdraw_mysql.py', 'v2_inventory_withdraw_oracle.py', 'v2_source_budget.py')]


def entry(p, rel):
    d = p.read_bytes()
    return {'path': rel, 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()}


files = [entry(p, p.relative_to(B).as_posix()) for p in sorted(B.rglob('*')) if p.is_file() and p.name != 'MANIFEST.json'
         and '__pycache__' not in p.parts]
code = [entry(REPO / r, r) for r in CODE]
m = {'bundle': 'experiments/vslice/evidence/intake-config-properties-20261116',
     'note': 'code paths are relative to the repository root', 'files': files, 'code': code}
if '--verify' in sys.argv:
    old = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8'))
    bad = [x['path'] for x in old['files'] + old['code'] if x not in files + code]
    bad += [x['path'] for x in files + code if x not in old['files'] + old['code']]
    print('OK' if not bad else 'DIFF ' + ' '.join(sorted(set(bad))))
    sys.exit(1 if bad else 0)
(B / 'MANIFEST.json').write_text(json.dumps(m, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'bundle files,', len(code), 'code files')
