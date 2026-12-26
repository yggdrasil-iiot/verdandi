import pathlib,sys,json,hashlib,os,time,sqlite3
def sha(p):
 with open(p,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def atomic(path,data):
 part=path.with_suffix(path.suffix+'.part')
 with open(part,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
 os.replace(part,path)
def transfer(src,dest,fault=False):
 src=pathlib.Path(src);dest=pathlib.Path(dest);dest.mkdir(parents=True,exist_ok=True);entries=[];actions=[]
 for i in [1,2]:
  name=f'source{i}.sqlite';p=src/name;digest=sha(p);target=dest/name
  if target.exists():
   assert sha(target)==digest;actions.append({'file':name,'action':'already_present'})
  else:
   part=dest/(name+'.part')
   with open(p,'rb') as a,open(part,'wb') as b:
    while chunk:=a.read(1024*1024):
     b.write(chunk)
     if fault:b.flush();os.fsync(b.fileno());print(json.dumps({'type':'transfer_fault_window'}),flush=True);time.sleep(60)
    b.flush();os.fsync(b.fileno())
   assert sha(part)==digest;os.replace(part,target);actions.append({'file':name,'action':'copied'})
  with sqlite3.connect(f'file:{target.as_posix()}?immutable=1',uri=True) as db:
   cursor=db.execute('SELECT position FROM cursor').fetchone()[0];count=db.execute('SELECT sum(n) FROM batches').fetchone()[0];assert count==cursor==2000000
  entries.append({'file':name,'sha256':digest,'bytes':p.stat().st_size,'cursor':cursor,'rows':count})
 payload=json.dumps({'sources':entries,'transform_version':'join-sort-v1'},sort_keys=True).encode();snapshot=hashlib.sha256(payload).hexdigest()
 manifest={'snapshot':snapshot,'sources':entries,'transform_version':'join-sort-v1'}
 atomic(dest/'manifest.json',json.dumps(manifest,sort_keys=True).encode())
 with sqlite3.connect(dest/'receipt-ledger.sqlite') as db:
  db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL');db.execute('CREATE TABLE IF NOT EXISTS receipts(snapshot TEXT PRIMARY KEY,manifest TEXT NOT NULL)')
  changed=db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?)',(snapshot,json.dumps(manifest,sort_keys=True))).rowcount;db.commit()
 return {'snapshot':snapshot,'actions':actions,'new_receipt':changed,'ack_after_fsync_and_receipt_commit':True}
if __name__=='__main__':print(json.dumps(transfer(sys.argv[1],sys.argv[2],'--fault' in sys.argv)),flush=True)

