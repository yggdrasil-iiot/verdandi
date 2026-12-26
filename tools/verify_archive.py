"""Verify retained records, deduplicated CSV references, and local minimal inputs."""
import hashlib,json
from pathlib import Path
from layout import ROOT,ARCHIVE,resolve_reference
errors=[];counts={'retained_originals':0,'documented_removals':0,'duplicate_references':0,'source_hashes':0,'canonical_csv_hashes':0,'minimal_inputs':0}
def sha(path):
 with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def rows(path):
 if path.exists():
  for line in path.read_text(encoding='utf-8').splitlines():
   if line:yield json.loads(line)
deleted={r['path']:r for r in rows(ARCHIVE/'cleanup/deleted-files.jsonl')}
duplicates={r['path']:r for r in rows(ARCHIVE/'cleanup/csv-deduplicated.jsonl')}
plan=json.loads((ARCHIVE/'migration/plan.json').read_text(encoding='utf-8-sig'))
mapping={r['source']:Path(r['relative_destination']).relative_to('artifacts') for r in plan}
verified=set()
for entry in json.loads((ARCHIVE/'migration/inventory-before.json').read_text(encoding='utf-8-sig')):
 relative=(mapping[entry['origin']]/entry['relative']).as_posix();path=ARCHIVE/relative
 if relative in deleted:
  counts['documented_removals']+=1
  if path.exists():errors.append('Removed file still exists: '+relative)
 elif relative in duplicates:
  counts['duplicate_references']+=1;record=duplicates[relative];canonical=ARCHIVE/record['canonical']
  if not canonical.is_file() or canonical.stat().st_size!=record['bytes']:errors.append('Missing canonical CSV: '+relative);continue
  if canonical not in verified:
   if sha(canonical)!=record['sha256']:errors.append('Canonical CSV hash: '+relative)
   verified.add(canonical);counts['canonical_csv_hashes']+=1
  if not path.with_name(path.name+'.ref.json').is_file():errors.append('Missing duplicate receipt: '+relative)
 else:
  counts['retained_originals']+=1
  if not path.is_file() or path.stat().st_size!=entry['bytes']:errors.append('Missing/changed retained record: '+relative);continue
  if entry.get('sha256'):
   counts['source_hashes']+=1
   if sha(path)!=entry['sha256']:errors.append('Retained source SHA: '+relative)
for manifest in (ROOT/'artifacts/replay').rglob('capture.json'):
 for value in json.loads(manifest.read_text(encoding='utf-8')).values():
  path=Path(value['Path'])
  if not path.is_file() or sha(path)!=value['SHA']:errors.append('Minimal input SHA: '+str(path))
  counts['minimal_inputs']+=1
report={'passed':not errors,**counts,'errors':errors}
(ARCHIVE/'cleanup/verification.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,indent=2))
raise SystemExit(0 if report['passed'] else 1)
