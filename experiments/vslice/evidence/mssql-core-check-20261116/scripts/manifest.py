"""Write (or with --verify, check) MANIFEST.json: bytes and sha256 of every file of this bundle and of the code it ran
or changed (as committed with it). --verify writes no file and prints OK or
DIFF with the paths.

python experiments/vslice/evidence/mssql-core-check-20261116/scripts/manifest.py [--verify]
"""
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
CODE = ['src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java', 'src/cdc/cutverify.go', 'src/task_service.go',
        'src/capture_metrics.go', 'src/capture_metrics_mssql.go', 'src/capture_metrics_mssql_test.go',
        'experiments/vslice/vslice.py', 'experiments/vslice/core_check.py', 'experiments/vslice/s2_cut.py',
        'experiments/vslice/s5_recovery.py', 'experiments/vslice/v2_source_budget.py',
        'experiments/vslice/v2_inventory_withdraw_mssql.py', 'experiments/vslice/probe_mssql_connections.py',
        'experiments/vslice/mes_env_mssql.py', 'experiments/cdc/engine_mssqlmes.py']


def entry(p, rel):
    d = p.read_bytes()
    return {'path': rel, 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()}


files = [entry(p, p.relative_to(B).as_posix()) for p in sorted(B.rglob('*')) if p.is_file() and p.name != 'MANIFEST.json'
         and '__pycache__' not in p.parts and '.sqlite-' not in p.name]  # sqlite sidecars (*.sqlite-*) are git-ignored
code = [entry(REPO / r, r) for r in CODE]
m = {'bundle': 'experiments/vslice/evidence/mssql-core-check-20261116',
     'note': 'code paths are relative to the repository root', 'files': files, 'code': code}
if '--verify' in sys.argv:
    old = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8'))
    bad = sorted({x['path'] for x in old['files'] + old['code'] if x not in files + code}
                 | {x['path'] for x in files + code if x not in old['files'] + old['code']})
    print('OK' if not bad else 'DIFF ' + ' '.join(bad))
    sys.exit(1 if bad else 0)
(B / 'MANIFEST.json').write_text(json.dumps(m, indent=1) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'files,', len(code), 'code')
