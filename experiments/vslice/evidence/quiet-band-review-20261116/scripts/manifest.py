"""Write (or with --verify, check) MANIFEST.json: bytes and sha256 of every file of this bundle and of the committed
result files analyze.py reads and writes. No run, no copy from the archive: the review uses committed results only.

python experiments/vslice/evidence/quiet-band-review-20261116/scripts/manifest.py [--verify]
"""
import hashlib
import json
import sys
from pathlib import Path

B = Path(__file__).resolve().parents[1]
REPO = B.parents[3]
INPUTS = ['experiments/vslice/results/' + n for n in (
    'v1-calibrated-r3-repeat.json', 'v1-host-run-sampler.json', 'v1-host-run-loaded.json',
    'v1-host-run-attribution.json', 'v1-quiet-band-review.json')] + ['experiments/vslice/hostrun.py']


def entry(p, rel):
    d = p.read_bytes()
    return {'path': rel, 'bytes': len(d), 'sha256': hashlib.sha256(d).hexdigest()}


files = [entry(p, p.relative_to(B).as_posix()) for p in sorted(B.rglob('*')) if p.is_file() and p.name != 'MANIFEST.json']
results = [entry(REPO / r, r) for r in INPUTS]
m = {'bundle': 'experiments/vslice/evidence/quiet-band-review-20261116',
     'note': 'no new run; inputs are committed result files (paths relative to the repository root)',
     'files': files, 'results': results}
if '--verify' in sys.argv:
    old = json.loads((B / 'MANIFEST.json').read_text(encoding='utf-8'))
    bad = [x['path'] for x in old['files'] + old['results'] if x not in files + results]
    bad += [x['path'] for x in files + results if x not in old['files'] + old['results']]
    print('OK' if not bad else 'DIFF ' + ' '.join(sorted(set(bad))))
    sys.exit(1 if bad else 0)
(B / 'MANIFEST.json').write_text(json.dumps(m, indent=1, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
print(len(files), 'bundle files,', len(results), 'result files')
