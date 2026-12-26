import pathlib,os,sys,time,json,subprocess,sqlite3,hashlib
import transfer
ROOT=pathlib.Path(__file__).parent;run=pathlib.Path(sys.argv[1]);dest=pathlib.Path('D:/Eidos-Isolation-Bench-20261017')/'handoff'/run.name;dest.mkdir(parents=True,exist_ok=True)
source=ROOT/'inputs';result={}
# Interrupt before any sealed object or ACK is published.
p=subprocess.Popen([sys.executable,str(ROOT/'transfer.py'),str(source),str(dest),'--fault'],stdout=subprocess.PIPE,text=True)
assert json.loads(p.stdout.readline())['type']=='transfer_fault_window';p.kill();p.wait();assert not (dest/'manifest.json').exists();result['transfer_kill_no_ack']=True
for c in ['eidos-join-a-20261017','eidos-join-b-20261017']:subprocess.run(['docker','stop',c],check=True,stdout=subprocess.DEVNULL)
t=time.perf_counter();first=transfer.transfer(source,dest);second=transfer.transfer(source,dest);assert first['new_receipt']==1 and second['new_receipt']==0;assert all(x['action']=='already_present' for x in second['actions'])
result['handoff_source_offline']={'elapsed_s':time.perf_counter()-t,'first':first,'duplicate':second}
with sqlite3.connect(dest/'job-ledger.sqlite') as db:
 db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL');db.execute('CREATE TABLE jobs(id TEXT PRIMARY KEY,attempt INTEGER,state TEXT,result_sha TEXT)');db.execute('INSERT INTO jobs VALUES(?,1,?,NULL)',(first['snapshot'],'running'));db.commit()
def command(out,name):
 return ['docker','run','--name',name,'--network','none','--cpuset-cpus','4,5','--cpus','2','--memory','1536m','--memory-swap','1536m','--mount',f'type=bind,source={dest},target=/inputs,readonly','--mount',f'type=bind,source={out},target=/out','--mount',f'type=bind,source={ROOT/"worker.py"},target=/worker.py,readonly','-e','EIDOS_READ_ONLY=1','-e','JOIN_ROWS=2000000','-e','JOIN_MEMORY=64MB','-e','SORT_MEMORY=128MB','eidos-isolation:20261017','/usr/bin/python3','/worker.py']
killed=dest/'attempt1';killed.mkdir();name='eidos-isolation-replay-killed';log=open(killed/'container.log','w');p=subprocess.Popen(command(killed,name),stdout=log,stderr=subprocess.STDOUT)
deadline=time.monotonic()+120;spill=0
while time.monotonic()<deadline:
 spill=sum(f.stat().st_size for f in (killed/'job/spill').glob('*') if f.is_file())
 if spill>1024*1024:break
 if p.poll() is not None:raise RuntimeError((killed/'container.log').read_text())
 time.sleep(.1)
assert spill>1024*1024;subprocess.run(['docker','kill',name],check=True,stdout=subprocess.DEVNULL);p.wait();log.close();assert not (killed/'job/result.json').exists()
with sqlite3.connect(dest/'job-ledger.sqlite') as db:
 db.execute("UPDATE jobs SET attempt=2,state='running' WHERE id=? AND attempt=1",(first['snapshot'],));db.commit()
out=dest/'attempt2';out.mkdir();log=open(out/'container.log','w');t=time.perf_counter();p=subprocess.Popen(command(out,'eidos-isolation-replay-complete'),stdout=log,stderr=subprocess.STDOUT);p.wait(timeout=180);log.close();assert p.returncode==0
meta=json.loads((out/'job/result.json').read_text());assert meta['sha']=='7d9f388e5c508412bb9f84a6a4036fe2ae0e43684c7b98dd469e3e7dc522abd1'
with sqlite3.connect(dest/'job-ledger.sqlite') as db:
 stale=db.execute("UPDATE jobs SET state='done',result_sha=? WHERE id=? AND attempt=1",(meta['sha'],first['snapshot'])).rowcount
 current=db.execute("UPDATE jobs SET state='done',result_sha=? WHERE id=? AND attempt=2",(meta['sha'],first['snapshot'])).rowcount;db.commit();assert stale==0 and current==1
result['replay']={'source_databases_stopped':True,'compute_network':'none','killed_spill_mib':spill/2**20,'no_result_after_kill':True,'new_attempt_wall_s':time.perf_counter()-t,'sha':meta['sha'],'stale_attempt_publish_accepted':stale,'current_attempt_publish_accepted':current}
(run/'handoff-replay.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)

