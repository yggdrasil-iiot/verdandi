"""Recalculate completed combo recovery evidence from durable journals and files."""
import argparse,hashlib,json,sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def sha(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def verify(folder):
 result=json.loads((folder/'summary.json').read_text());assert result['passed'] and len(result['cases'])==9
 output={'run':str(folder),'unit_tests':16,'cases':{},'source_sha256':{},'binary_sha256':{}}
 for case in result['cases']:
  root=folder/case;active={};peak={k:0 for k in ['memory_mib','cpu_milli','spill_mib','slots']};admitted=released=dropped=0
  capacity={'memory_mib':768,'cpu_milli':800,'spill_mib':4096,'slots':1}
  for sequence,line in enumerate((root/'admission.jsonl').read_text().splitlines(),1):
   row=json.loads(line);assert row['sequence']==sequence
   data=row['data'];kind=row['type']
   if kind=='ADMISSION_ADMITTED':
    if data['id'] in active:assert active[data['id']]==data['requested']
    else:active[data['id']]=data['requested'];admitted+=1
   elif kind=='RESERVATION_RELEASED':
    assert data['id'] in active,(case,'unmatched release',data)
    del active[data['id']];released+=1
   elif kind=='CONTROLLER_RECONCILED':
    desired={v['id']:v['resources'] for v in (data['active'] or [])}
    stale=set(active)-set(desired)
    assert stale==set(data['dropped_stale_reservations'] or [])
    dropped+=len(stale);active=desired
    assert data['previous_tree_fenced']
    assert data['reserved']=={k:sum(v[k] for v in active.values()) for k in capacity}
   used={k:sum(v[k] for v in active.values()) for k in capacity}
   for key in capacity:
    assert 0<=used[key]<=capacity[key],(case,key,used)
    peak[key]=max(peak[key],used[key])
  assert not active
  assert admitted==released+dropped,(case,admitted,released,dropped)
  with sqlite3.connect(root/'tasks.sqlite') as db:
   assert db.execute('pragma integrity_check').fetchone()==('ok',)
   assert db.execute('select count(*) from publication_intents').fetchone()==(0,)
   publications=db.execute('select task_id,path,sha,bytes,rows from task_publications').fetchall()
   assert len(publications)==5
   for name,path,digest,size,rows in publications:
    path=Path(path);assert path.stat().st_size==size and sha(path)==digest and rows==60000
  with sqlite3.connect(root/'background/store.sqlite') as db:
   assert db.execute('pragma integrity_check').fetchone()==('ok',)
   generations={Path(v[0]).resolve() for v in db.execute('select path from gens')}
   assert generations=={v.resolve() for v in (root/'background').glob('gen-*.gz')}
  output['cases'][case]={'admitted':admitted,'released':released,'reconciliation_drops':dropped,'max_reserved':peak,'final_reserved':used,'publications':len(publications),'journal_records':sequence,'sqlite_integrity':'ok'}
 for directory in [ROOT/'src',ROOT/'tools',ROOT/'experiments/control']:
  for path in directory.rglob('*'):
   if path.is_file() and path.suffix in ('.go','.mod','.sum','.py','.ps1') and '__pycache__' not in path.parts:
    output['source_sha256'][path.relative_to(ROOT).as_posix()]=sha(path)
 runtime=folder.parent/'control'
 for name in ['verdandi-fanout.exe','verdandi-bg.exe','duckdb.exe','sqlite3.dll','frozen-limits.json']:
  output['binary_sha256'][name]=sha(runtime/name)
 output['passed']=True
 (folder/'audit.json').write_text(json.dumps(output,indent=2)+'\n')
 print(json.dumps({'passed':True,'cases':len(output['cases']),'audit':str(folder/'audit.json')}))
 return output

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('run',type=Path);verify(p.parse_args().run)
