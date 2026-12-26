"""Validate local preserved artifacts against the pre-move inventory (not in Git)."""
import hashlib, json
from pathlib import Path
from layout import ROOT, ARCHIVE

folder = ARCHIVE / 'migration'
if (ARCHIVE / 'cleanup/summary.json').exists():
    raise SystemExit('Archive was intentionally pruned. Use tools/verify_archive.py; original verification remains in archive/migration/.')
plan = json.loads((folder / 'plan.json').read_text(encoding='utf-8-sig'))
entries = json.loads((folder / 'inventory-before.json').read_text(encoding='utf-8-sig'))
mapping = {item['source']: ROOT / item['relative_destination'] for item in plan}
errors = []
checksums = 0
for entry in entries:
    path = mapping[entry['origin']] / entry['relative']
    if not path.is_file() or path.stat().st_size != entry['bytes']:
        errors.append({'path': str(path), 'error': 'missing or size mismatch'})
        continue
    if entry.get('sha256'):
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        checksums += 1
        if digest != entry['sha256']:
            errors.append({'path': str(path), 'error': 'sha256 mismatch'})
for item in plan:
    actual = sum(f.is_file() for f in mapping[item['source']].rglob('*'))
    if actual != item['file_count']:
        errors.append({'path': item['relative_destination'], 'error': 'file count mismatch'})
report = {'passed': not errors, 'files': len(entries), 'bytes': sum(e['bytes'] for e in entries),
          'sha256_verified': checksums, 'source_roots': len(plan), 'errors': errors}
(folder / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
raise SystemExit(0 if report['passed'] else 1)
