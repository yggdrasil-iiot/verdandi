"""Kill only the real controller, keep its outer test Job open, and restart the same run."""
import concurrent.futures, hashlib, json, os, psutil, sqlite3, subprocess, threading, time, urllib.error, urllib.request
from pathlib import Path
from winjob import Child
R=Path(__file__).parent;O=R.parent/('controller-recovery-'+os.environ['VERDANDI_RUN_TAG']);O.mkdir()
raw=json.loads(Path(r'D:\Eidos-Admission-20261019\pg-raw\capture.json').read_text())
env=dict(os.environ,VERDANDI_WORKER_LIMIT='1',GOMAXPROCS='1',GOMEMLIMIT='128MiB',VERDANDI_PACED='1',VERDANDI_TEST_FAULTS='1')
children=[];stop=threading.Event();pressure=threading.Event();feeding=threading.Event();cases={};c=None
pool=concurrent.futures.ThreadPoolExecutor(max_workers=2)

def source_state():
 output=subprocess.check_output(['docker','inspect','--format','{{json .State}}','eidos-mp-a-20261018','eidos-mp-b-20261018'],text=True)
 states=[json.loads(line) for line in output.splitlines()]
 assert len(states)==2 and all(not state['Running'] for state in states),states
 return states
before=source_state()
def api(path,data=None,timeout=5):
 payload=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=payload,headers={'Content-Type':'application/json'}),timeout=timeout) as response:return json.load(response)
def wait(predicate,timeout=120):
 deadline=time.monotonic()+timeout
 while time.monotonic()<deadline:
  try:value=predicate()
  except (urllib.error.URLError,TimeoutError,ConnectionError):value=None
  if value:return value
  if c is not None and c.p.poll() is not None:raise RuntimeError('controller exited: '+''.join(c.err)[-4000:])
  time.sleep(.025)
 raise TimeoutError(str(predicate))
def feed():
 limits=json.loads((R/'frozen-limits.json').read_text())
 while not stop.wait(.2):
  if not feeding.is_set():continue
  stats={k:{'n':180 if k.startswith('linux') else 20,'tps':180 if k.startswith('linux') else 20,'p99':5,'scheduled_p99':5,'errors':[]} for k in limits}
  try:api('/metrics',{'stats':stats,'disk_free_mib':100000,'window_end':time.time()-.1,'data_age_ms':0,'host_cpu':95 if pressure.is_set() else 10,'host_memory':50},1)
  except Exception:pass

def start_controller():
 global c
 c=Child([str(R/'verdandi-fanout.exe'),'control-only',str(O)],env,True,1024,10000);children.append(c)
 ready=c.wait_event('controller_ready',45)
 state=wait(lambda:api('/status'),5)
 assert state['mode']=='PAUSED' and not state['reconciling'],state
 root=next(e for e in c.events if e['type']=='local_root_limits')
 assert root['exclusive_owner'] and root['previous_tree_fenced'] and root['job_name']
 return ready,state

def quiet():wait(lambda:not api('/status')['active'],10)
def healthy():feeding.set();wait(lambda:api('/status')['mode']=='NORMAL',25)
def task(name):return api('/tasks?id='+name)
def complete(name):
 state=task(name)
 return state if state['state'] in ('SUCCEEDED','FAILED') else None

def submit(name,asynchronous=False):
 healthy();time.sleep(.8)
 directory=O/name;directory.mkdir()
 work={'Mode':'ref','Name':'AB','Root':str(directory),'SQL':'SELECT l.id,l.v+r.v AS v,l.pad FROM L l JOIN R r USING(id)','Output':str(directory/'output.csv'),'Fault':'AB','Attempt':1,'Inputs':[raw['A'],raw['B']]}
 file=directory/'work.json';file.write_text(json.dumps(work))
 payload={'request':{'id':name,'role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}},'work_file':str(file)}
 result=pool.submit(api,'/submit',payload,30) if asynchronous else api('/submit',payload)
 if not asynchronous:assert result['outcome']=='ADMITTED',result
 return directory,work,payload,result

def event(kind,name,point=None,attempt=None):
 return next((e for e in c.events if e['type']==kind and e.get('id')==name and (point is None or e.get('point')==point) and (attempt is None or e.get('attempt')==attempt)),None)
def alive(pid,created):
 try:
  process=psutil.Process(pid)
  if process.create_time()!=created:return False
  try:process.wait(timeout=0);return False
  except psutil.TimeoutExpired:return True
 except psutil.NoSuchProcess:return False

def crash_restart(pending,torn=False,delete_work=None):
 feeding.clear();time.sleep(.25)
 identities=[]
 for e in c.events:
  for key in ('worker_pid','engine_pid'):
   if key not in e:continue
   try:
    process=psutil.Process(e[key])
    if Path(process.exe()).parent==R and process.is_running():identities.append((process.pid,process.create_time()))
   except (psutil.NoSuchProcess,psutil.AccessDenied):pass
 # Do not close Child.job: controller-owned Job semantics must clean its descendants.
 old=c;c.p.kill();c.p.wait(10)
 if delete_work is not None:delete_work.unlink()
 if torn:
  with (O/'admission.jsonl').open('ab') as journal:journal.write(b'{"sequence":999999,"type":"ADMISSION_ADMITTED"');journal.flush();os.fsync(journal.fileno())
 ready,state=start_controller()
 assert len(state['active'])==pending and state['reserved']==({'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1} if pending else {'memory_mib':0,'cpu_milli':0,'spill_mib':0,'slots':0}),state
 assert all(not alive(pid,created) for pid,created in identities),identities
 time.sleep(.35)
 assert not any(e['type']=='task_attempt_started' for e in c.events),'old permit replayed before fresh metrics'
 return ready,state

def verify(name,directory,work,payload,attempt):
 feeding.set();state=wait(lambda:complete(name));assert state['state']=='SUCCEEDED' and state['attempt']==attempt,state
 quiet();seen=bytearray(600001);n=0
 with (directory/'output.csv').open('rb') as output:
  for line in output:
   a,b,pad=line.rstrip(b'\r\n').split(b',');key=int(a)
   assert 1<=key<=600000 and not seen[key] and int(b)==2*(key%10000)+1 and pad==f'{key:012d}'.encode()*8
   seen[key]=1;n+=1
 assert n==600000
 (directory/'work.json').write_text(json.dumps(work))
 starts=sum(e['type']=='task_attempt_started' and e['id']==name for e in c.events)
 replies=list(pool.map(lambda _:api('/submit',payload),range(8)))
 assert all(row['reason']=='IDEMPOTENT' for row in replies)
 assert starts==sum(e['type']=='task_attempt_started' and e['id']==name for e in c.events)
 with sqlite3.connect(O/'tasks.sqlite') as db:
  assert db.execute('select count(*),min(rows),min(attempt) from task_publications where task_id=?',(name,)).fetchone()==(1,600000,attempt)
 return {'state':'SUCCEEDED','attempt':attempt,'rows_verified':n,'publications':1,'duplicate_deliveries':8}

try:
 threading.Thread(target=feed,daemon=True).start();start_controller();healthy()
 # A competing owner must fail before it can fence or mutate the active controller.
 contender=Child([str(R/'verdandi-fanout.exe'),'control-only',str(O)],env,True,1024,10000);children.append(contender)
 assert contender.p.wait(10)!=0 and c.p.poll() is None
 wait(lambda:'already owned' in ''.join(contender.err),2)
 cases['exclusive-owner']={'competing_controller_rejected':True}
 # One running worker: lost caller file and torn journal must not lose durable work.
 name='running-controller-crash';directory,work,payload,_=submit(name)
 started=wait(lambda:event('task_attempt_started',name));pressure.set()
 engine=wait(lambda:next((e for e in c.events if e['type']=='engine_started' and e['worker_pid']==started['worker_pid'] and e['attempt']==1),None))
 wait(lambda:any(e['type']=='engine_pause' and e['pid']==engine['engine_pid'] and e['paused'] for e in c.events),5)
 pressure.clear();crash_restart(1,torn=True,delete_work=directory/'work.json')
 assert list(O.glob('admission.jsonl.torn-*'))
 cases[name]=verify(name,directory,work,payload,2);cases[name].update(caller_file_absent_during_recovery=True,torn_tail_preserved=True,old_tree_fenced=True)
 print(json.dumps({'case':name,'passed':True}),flush=True)
 # Admission audit may precede the durable task. No task ACK/worker/publication exists yet.
 name='orphan-admission';api('/test/checkpoint',{'point':'after_admission','id':name})
 directory,work,payload,future=submit(name,True);wait(lambda:event('controller_checkpoint',name,'after_admission'))
 crash_restart(0)
 try:future.result()
 except Exception:pass
 with sqlite3.connect(O/'tasks.sqlite') as db:assert db.execute('select count(*) from task_runs where id=?',(name,)).fetchone()[0]==0
 cases[name]={'unacknowledged_reservation_reclaimed':True,'publications':0}
 print(json.dumps({'case':name,'passed':True}),flush=True)
 # Durable accept before HTTP ACK: resume directly from SQLite, no caller work file.
 name='durable-accept';healthy();api('/test/checkpoint',{'point':'after_accept_persisted','id':name})
 directory,work,payload,future=submit(name,True);wait(lambda:event('controller_checkpoint',name,'after_accept_persisted'))
 crash_restart(1,delete_work=directory/'work.json')
 try:future.result()
 except Exception:pass
 cases[name]=verify(name,directory,work,payload,1)
 print(json.dumps({'case':name,'passed':True}),flush=True)
 # All publication windows. Valid staged/linked output is adopted, not recomputed.
 for point in ['before_publish_intent','after_publish_intent','after_file_link','before_publish_commit','after_publish_commit']:
  name=point;healthy();api('/test/checkpoint',{'point':point,'id':name})
  directory,work,payload,_=submit(name);wait(lambda:event('controller_checkpoint',name,point))
  with sqlite3.connect(O/'tasks.sqlite') as db:
   before_count=db.execute('select count(*) from task_publications where task_id=?',(name,)).fetchone()[0]
  assert before_count==(1 if point=='after_publish_commit' else 0)
  crash_restart(0,delete_work=directory/'work.json')
  assert not [e for e in c.events if e['type']=='task_attempt_started' and e['id']==name]
  cases[name]=verify(name,directory,work,payload,1);cases[name]['recovered_without_worker_rerun']=True
  print(json.dumps({'case':name,'passed':True}),flush=True)
 # Restarting cannot reset max attempts or accumulated retry budget.
 name='persistent-attempt-limit';directory,work,payload,_=submit(name)
 for number in range(1,4):
  feeding.set();started=wait(lambda:event('task_attempt_started',name,attempt=number))
  wait(lambda:next((e for e in c.events if e['type']=='engine_started' and e['worker_pid']==started['worker_pid'] and e['attempt']==number),None))
  crash_restart(1 if number<3 else 0)
 state=task(name);assert state['state']=='FAILED' and state['attempt']==3,state
 assert not any(e['type']=='task_attempt_started' and e['id']==name for e in c.events)
 assert not (directory/'output.csv').exists();quiet()
 cases[name]={'state':'FAILED','persistent_attempts':3,'fourth_attempt':False,'reservation_leak':False}
 after=source_state()
 with sqlite3.connect(O/'tasks.sqlite') as db:
  assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
  pubs=db.execute('select task_id,rows,attempt from task_publications order by task_id').fetchall()
  assert len(pubs)==7 and db.execute('select count(*) from publication_intents').fetchone()[0]==0,pubs
 journal=[json.loads(line) for line in (O/'admission.jsonl').read_text().splitlines()]
 assert [e['sequence'] for e in journal]==list(range(1,len(journal)+1))
 assert not any(e['type']=='CREDIT_GRANTED' and e['data']['kind']=='source' for e in journal)
 assert api('/status')['reserved']=={'memory_mib':0,'cpu_milli':0,'spill_mib':0,'slots':0}
 result={'passed':True,'cases':cases,'controller_generations':len([child for child in children if child is not contender]),'source_before':before,'source_after':after,'publications':pubs,'source_credits_granted':0,'explicit_recovery_resubmissions':0,'final_status':api('/status'),'sqlite_integrity':'ok','inputs':[raw['A']['Path'],raw['B']['Path']],'operating_metrics':'synthetic; process crash recovery, not throughput or machine power-loss qualification'}
 (O/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({'passed':True,'cases':cases,'publications':pubs,'generations':result['controller_generations']}),flush=True)
finally:
 stop.set()
 for generation,child in enumerate(children,1):
  child.close();time.sleep(.05)
  (O/f'generation-{generation}-events.jsonl').write_text('\n'.join(json.dumps(e) for e in child.events))
  (O/f'generation-{generation}-stderr.txt').write_text(''.join(child.err))
 pool.shutdown(wait=True)
