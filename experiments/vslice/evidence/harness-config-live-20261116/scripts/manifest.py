"""Write (or with --verify, check) MANIFEST.json: bytes and sha256 of every file of this bundle and of the code it
ran or changed (the two harnesses run, m2_oracle_tls.py, preflight.py, test_preflight.py, as committed with it).
--verify writes no file and prints OK or DIFF with the paths.

python experiments/vslice/evidence/harness-config-live-20261116/scripts/manifest.py [--verify]
"""
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
CODE = ['experiments/vslice/' + n for n in ('preflight.py', 'test_preflight.py', 'm2_oracle_tls.py',
                                            'v1_supervise_oracle.py', 'v1_resync_approval_mysql.py')]


def entry(p, rel):
    d = p.read_bytes()
    return {'path': rel, 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()}


files = [entry(p, p.relative_to(B).as_posix()) for p in sorted(B.rglob('*')) if p.is_file() and p.name != 'MANIFEST.json'
         and '__pycache__' not in p.parts]
code = [entry(REPO / r, r) for r in CODE]
m = {'bundle': 'experiments/vslice/evidence/harness-config-live-20261116',
     'note': 'code paths are relative to the repository root', 'files': files, 'code': code}
if '--verify' in sys.argv:
    old = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8'))
    bad = [x['path'] for x in old['files'] + old['code'] if x not in files + code]
    bad += [x['path'] for x in files + code if x not in old['files'] + old['code']]
    print('OK' if not bad else 'DIFF ' + ' '.join(sorted(set(bad))))
    sys.exit(1 if bad else 0)
(B / 'MANIFEST.json').write_text(json.dumps(m, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'bundle files,', len(code), 'code files')
