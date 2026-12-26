"""Prune reproducible archive artifacts and retain one verified copy of identical CSVs."""
import hashlib, json, os, shutil, time, argparse
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--apply", action="store_true", required=True)
parser.parse_args()
from pathlib import Path
A=Path(r'D:\Eidos-Reference-Archive').resolve()
if A != Path(r'D:\Eidos-Reference-Archive') or not (A/'cleanup/before.json').is_file():
    raise SystemExit('Expected scoped archive with before.json')
if (A/'cleanup/summary.json').exists(): raise SystemExit('Cleanup already completed; do not overwrite evidence index')
roots=[A/'labs', A/'legacy-temp', A/'runtime']
# Reject reparse points during the full tree walk. Absolute lexical boundaries below are safe after this check.
files=[]
for root in roots:
 for base, dirs, names in os.walk(root,followlinks=False):
  for d in dirs:
   q=Path(base)/d
   if q.is_symlink() or q.is_junction():raise SystemExit(f'Reparse point: {q}')
  files.extend(Path(base)/n for n in names)
receipt=A/'cleanup/deleted-files.jsonl'
previous=[json.loads(line) for line in receipt.read_text(encoding='utf-8').splitlines() if line] if receipt.exists() else []
removed=previous.copy();pending=[];duplicates=[];index={};unique={};csvbytes=0;removedbytes=sum(item["bytes"] for item in previous)
junkdirs={'__pycache__','dotnet','target','obj','bin-cs','bin-go','bin-cs-control','bin-cs-nogc'}
junksuffix={'.exe','.dll','.pdb','.zip','.duckdb','.part','.pyc','.so','.dylib'}
def inside(path):
 resolved=Path(os.path.abspath(path))
 if not resolved.is_relative_to(A) or resolved==A:raise ValueError('Outside cleanup boundary')
 return resolved.relative_to(A).as_posix()
def digest(path):
 with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def delete(path, reason):
 global removedbytes
 relative=inside(path);size=path.stat().st_size
 record={'path':relative,'bytes':size,'sha256':None,'reason':reason,'hash_note':'Rebuildable file; original measured binary hashes remain in experiment records'}
 pending.append((path,record))
for n,f in enumerate(files):
 relative=inside(f)
 if any(part in junkdirs for part in f.relative_to(A).parts) or f.suffix.lower() in junksuffix:
  delete(f,'rebuildable SDK/build/package/temporary query artifact')
 elif f.name in {'source1.sqlite','source2.sqlite'}:
  delete(f,'generated local SQLite source fixture; generator preserved')
 if n and n%1500==0:print(json.dumps({'phase':'prune','scanned':n,'deleted_GiB':round(removedbytes/2**30,3)}),flush=True)
# Plan and sync all remaining removal receipts before deleting any more files.
known={r['path'] for r in previous}
new=[record for path,record in pending if record['path'] not in known]
with receipt.open('a',encoding='utf-8') as log:
 for record in new:log.write(json.dumps(record)+'\n')
 log.flush();os.fsync(log.fileno())
for path,record in pending:
 if path.exists():path.unlink()
 if record['path'] not in known:
  removed.append(record);removedbytes+=record['bytes'];known.add(record['path'])
print(json.dumps({'phase':'prune_complete','deleted_files':len(removed),'deleted_GiB':round(removedbytes/2**30,3)}),flush=True)
# Deduplicate only byte-identical CSV, keep all unique data on D:.
csvs=[f for f in files if f.exists() and f.suffix.lower()=='.csv']
csvs.sort(key=lambda f:(not any(w in str(f).lower() for w in ['pg-raw','raw-60000','/inputs/','\\inputs\\']),str(f)))
for n,f in enumerate(csvs):
 relative=inside(f);size=f.stat().st_size;sha=digest(f);key=(size,sha)
 if key in unique:
  canonical=unique[key]
  record={'path':relative,'canonical':canonical,'bytes':size,'sha256':sha}
  ref=f.with_name(f.name+'.ref.json')
  ref.write_text(json.dumps(record,indent=2),encoding='utf-8')
  with (A/'cleanup/csv-deduplicated.jsonl').open('a',encoding='utf-8') as log:
   log.write(json.dumps(record)+'\n');log.flush();os.fsync(log.fileno())
  f.unlink();duplicates.append(record);index[relative]=canonical;csvbytes+=size
 else:unique[key]=relative
 if n%25==0:print(json.dumps({'phase':'deduplicate_csv','scanned':n,'total':len(csvs),'reclaimed_GiB':round(csvbytes/2**30,3)}),flush=True)
(A/'cleanup/csv-index.json').write_text(json.dumps(index,indent=2),encoding='utf-8')
for root in roots:
 for base,dirs,names in os.walk(root,topdown=False):
  for name in dirs:
   d=Path(base)/name
   if not any(d.iterdir()):d.rmdir()
summary={'deleted_files':len(removed),'deleted_bytes':removedbytes,'duplicate_csv_files':len(duplicates),'duplicate_csv_bytes':csvbytes,'unique_csv_files_retained':len(unique),'sqlite_audit_stores_preserved':True}
(A/'cleanup/summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
print(json.dumps(summary,indent=2),flush=True)
