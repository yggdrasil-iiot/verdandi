"""Real Windows Job/worker faults, automatic replay, and single-publication assertions."""
import concurrent.futures, hashlib, json, os, sqlite3, subprocess, threading, time, urllib.error, urllib.request
from pathlib import Path
from winjob import Child
import psutil
R=Path(__file__).parent;D=R.parent
O=D/('automatic-recovery-'+os.environ['VERDANDI_RUN_TAG']);O.mkdir()
raw=json.loads(Path(r'D:\Eidos-Admission-20261019\pg-raw\capture.json').read_text())
source_names=['eidos-mp-a-20261018','eidos-mp-b-20261018']
def source_state():
 p=subprocess.run(['docker','inspect','--format','{{json .State}}',*source_names],capture_output=True,text=True,check=True)
 states=[json.loads(x) for x in p.stdout.splitlines()];assert len(states)==2 and all(not x['Running'] for x in states),states
 return states
before=source_state();stop=threading.Event();pressure=threading.Event();cases={}
def api(path,data=None):
 payload=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=payload,headers={'Content-Type':'application/json'}),timeout=5) as response:return json.load(response)
def wait(predicate,timeout=90):
 deadline=time.monotonic()+timeout
 while time.monotonic()<deadline:
  value=predicate()
  if value:return value
  if c.p.poll() is not None:raise RuntimeError('controller exited: '+''.join(c.err)[-4000:])
  time.sleep(.02)
 raise TimeoutError(str(predicate))
def feed():
 limits=json.loads((R/'frozen-limits.json').read_text())
 while not stop.wait(.2):
  stats={k:{'n':180 if k.startswith('linux') else 20,'tps':180 if k.startswith('linux') else 20,'p99':5,'scheduled_p99':5,'errors':[]} for k in limits}
  try:api('/metrics',{'stats':stats,'disk_free_mib':100000,'window_end':time.time()-.1,'data_age_ms':0,'host_cpu':95 if pressure.is_set() else 10,'host_memory':50})
  except Exception:pass

def task(name):return api('/tasks?id='+name)
def terminal(name):
 value=task(name)
 return value if value['state'] in ('SUCCEEDED','FAILED') else None

def start(name,inputs=None):
 wait(lambda:api('/status')['mode']=='NORMAL')
 time.sleep(.8)
 root=O/name;root.mkdir()
 w={'Mode':'ref','Name':'AB','Root':str(root),'SQL':'SELECT l.id,l.v+r.v AS v,l.pad FROM L l JOIN R r USING(id)','Output':str(root/'output.csv'),'Fault':'AB','Attempt':1,'Inputs':inputs or [raw['A'],raw['B']]}
 path=root/'work.json';path.write_text(json.dumps(w))
 payload={'request':{'id':name,'role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}},'work_file':str(path)}
 decision=api('/submit',payload);assert decision['outcome']=='ADMITTED',decision
 return root,payload,w

def event(kind,name,attempt=1):
 return next((e for e in c.events if e['type']==kind and e.get('id')==name and e.get('attempt')==attempt),None)
def engine_for(start):return next((e for e in c.events if e['type']=='engine_started' and e['worker_pid']==start['worker_pid']),None)
def same_live_process(pid,created):
 try:
  process=psutil.Process(pid)
  if process.create_time()!=created:return False
  try:process.wait(timeout=0);return False
  except psutil.TimeoutExpired:return True
 except psutil.NoSuchProcess:return False
def quiet():wait(lambda:not api('/status')['active'],10)
def verify_success(name,root,payload,attempts):
 state=wait(lambda:terminal(name),120);assert state['state']=='SUCCEEDED' and state['attempt']==attempts,state
 quiet();seen=bytearray(600001);rows=0
 with (root/'output.csv').open('rb') as f:
  for line in f:
   a,b,pad=line.rstrip(b'\r\n').split(b',');key=int(a)
   assert 1<=key<=600000 and not seen[key] and int(b)==2*(key%10000)+1 and pad==f'{key:012d}'.encode()*8
   seen[key]=1;rows+=1
 assert rows==600000
 # A completed request may be delivered repeatedly; no new attempt/publication is allowed.
 starts=len([e for e in c.events if e['type']=='task_attempt_started' and e['id']==name])
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
  replies=list(pool.map(lambda _:api('/submit',payload),range(16)))
 assert all(r['reason']=='IDEMPOTENT' for r in replies),replies
 time.sleep(.3)
 assert len([e for e in c.events if e['type']=='task_attempt_started' and e['id']==name])==starts
 with sqlite3.connect(O/'tasks.sqlite') as db:
  record=db.execute('select count(*),min(rows),min(attempt) from task_publications where task_id=?',(name,)).fetchone()
 assert record==(1,600000,attempts),record
 assert len([e for e in c.events if e['type']=='task_published' and e['id']==name])==1
 return {'attempts':attempts,'rows_verified':rows,'publications':record[0],'duplicate_deliveries':16,'state':state}

env=dict(os.environ,VERDANDI_WORKER_LIMIT='1',GOMAXPROCS='1',GOMEMLIMIT='128MiB',VERDANDI_PACED='1')
c=Child([str(R/'verdandi-fanout.exe'),'control-only',str(O)],env,True,1024,10000)
try:
 c.wait_event('controller_ready',20);threading.Thread(target=feed,daemon=True).start();wait(lambda:api('/status')['mode']=='NORMAL',20)
 # 1. Kill parent worker while its native child is suspended by the Governor.
 name='worker-crash';root,payload,w=start(name)
 first=wait(lambda:event('task_attempt_started',name));engine=wait(lambda:engine_for(first))
 pressure.set();wait(lambda:any(e['type']=='engine_pause' and e['pid']==engine['engine_pid'] and e['paused'] for e in c.events),5)
 spill=Path(first['work_file']).parent/'spill';spill.mkdir(exist_ok=True)
 (spill/'injected-orphan.tmp').write_bytes(b'x'*(1024*1024))
 native_created=psutil.Process(engine['engine_pid']).create_time()
 begin=time.monotonic();psutil.Process(first['worker_pid']).kill()
 wait(lambda:event('task_attempt_cleaned',name),3)
 wait(lambda:not same_live_process(engine['engine_pid'],native_created),3)
 cleanup=time.monotonic()-begin
 wait(lambda:task(name)['state']=='RETRY_WAIT',5);time.sleep(1.5)
 assert not spill.exists(),'old spill quota accumulated across attempts'
 assert not event('task_attempt_started',name,2),'retry ignored Governor'
 assert name in api('/status')['active'],'reservation lost during backoff'
 try:
  probe=os.open(raw['A']['Path'],os.O_WRONLY)
 except OSError:pass
 else:
  os.close(probe);raise AssertionError('raw object allowed writes during retry lease')

 # Mutating the caller's work file must not change frozen SQL/inputs.
 mutated=dict(w,SQL='SELECT 999 AS id,0 AS v,pad FROM L');(root/'work.json').write_text(json.dumps(mutated))
 pressure.clear();state=wait(lambda:terminal(name),120)
 (root/'work.json').write_text(json.dumps(w))
 cases[name]=verify_success(name,root,payload,2);cases[name]['native_cleanup_seconds']=cleanup;cases[name]['governor_blocked_retry']=True;cases[name]['caller_spec_mutation_ignored']=True;cases[name]['raw_write_blocked_during_retry']=True;cases[name]['orphan_spill_removed_before_retry']=True
 probe=os.open(raw['A']['Path'],os.O_WRONLY);os.close(probe)
 # 2. Kill only DuckDB; worker's nonzero exit must trigger automatic retry.
 name='native-crash';root,payload,w=start(name)
 first=wait(lambda:event('task_attempt_started',name));engine=wait(lambda:engine_for(first))
 psutil.Process(engine['engine_pid']).kill()
 cases[name]=verify_success(name,root,payload,2)
 # 3. Output is fsynced but child is not finished: no result may be visible/published.
 name='staging-crash';root,payload,w=start(name)
 first=wait(lambda:event('task_attempt_started',name))
 wait(lambda:any(e['type']=='staging_ready' and e['worker_pid']==first['worker_pid'] for e in c.events))
 assert not (root/'output.csv').exists()
 with sqlite3.connect(O/'tasks.sqlite') as db:assert db.execute('select count(*) from task_publications where task_id=?',(name,)).fetchone()[0]==0
 psutil.Process(first['worker_pid']).kill()
 cases[name]=verify_success(name,root,payload,2)
 # 4. Repeated faults stop at the attempt limit and release the reservation.
 name='retry-exhausted';root,payload,w=start(name)
 for number in range(1,4):
  attempt=wait(lambda:event('task_attempt_started',name,number));wait(lambda:engine_for(attempt));psutil.Process(attempt['worker_pid']).kill()
 state=wait(lambda:terminal(name));assert state['state']=='FAILED' and state['attempt']==3,state
 quiet();time.sleep(1)
 assert not event('task_attempt_started',name,4) and not (root/'output.csv').exists()
 with sqlite3.connect(O/'tasks.sqlite') as db:assert db.execute('select count(*) from task_publications where task_id=?',(name,)).fetchone()[0]==0
 cases[name]={'attempts':3,'state':state,'publications':0,'reservation_released':True}
 # 5. Missing immutable bytes are a terminal data fault, never source recapture.
 name='immutable-unavailable';missing=dict(raw['A'],Path=str(O/'missing-original.csv'))
 root,payload,w=start(name,[missing,raw['B']]);state=wait(lambda:terminal(name));quiet()
 assert state['state']=='FAILED' and state['attempt']==0 and 'immutable input unavailable' in state['error']
 assert not event('task_attempt_started',name) and not (root/'output.csv').exists()
 cases[name]={'attempts':0,'state':state,'no_recapture':True}
 after=source_state()
 with sqlite3.connect(O/'tasks.sqlite') as db:
  publications=db.execute('select task_id,rows,attempt from task_publications order by task_id').fetchall()
 assert len(publications)==3 and all(row[1:]==(600000,2) for row in publications),publications
 admission=[json.loads(line) for line in (O/'admission.jsonl').read_text().splitlines()]
 assert not any(e['type']=='CREDIT_GRANTED' and e['data']['kind']=='source' for e in admission)
 assert api('/status')['reserved']=={'memory_mib':0,'cpu_milli':0,'spill_mib':0,'slots':0}
 result={'passed':True,'cases':cases,'source_before':before,'source_after':after,'publications':publications,'source_credits_granted':0,'explicit_recovery_resubmissions':0,'operating_metrics':'synthetic; not throughput qualification','actual_worker_inputs':[raw['A']['Path'],raw['B']['Path']]}
 (O/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({'passed':True,'cases':{k:{x:v for x,v in value.items() if x!='state'} for k,value in cases.items()},'source_credits_granted':0,'publications':publications}),flush=True)
finally:
 stop.set();c.close();time.sleep(.1)
 (O/'events.jsonl').write_text('\n'.join(json.dumps(e) for e in c.events));(O/'stderr.txt').write_text(''.join(c.err))
