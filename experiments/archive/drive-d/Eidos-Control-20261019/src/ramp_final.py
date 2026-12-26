import os,sys,time,json,threading,subprocess,sqlite3,hashlib,statistics as S,ctypes,psutil,urllib.request,collections
from pathlib import Path
from winjob import Child,k,EXT,W
PROFILE=sys.argv[1];PROFILES={'low':(1,6000,1,1),'medium':(2,18000,2,2),'high':(4,60000,3,3),'low-repeat':(1,6000,1,1),'floor':(1,400,1,1),'floor-repeat':(1,400,1,1),'floor-paced':(1,400,1,1),'floor-paced-repeat':(1,400,1,1),'low-paced':(1,6000,1,1),'low-paced-v3':(1,6000,1,1),'low-paced-v3-repeat':(1,6000,1,1),'final-low':(1,6000,1,1)};STAGE,NROWS,NROUNDS,NGENS=PROFILES[PROFILE];R=Path(__file__).parent;D=Path(r'D:\Eidos-Control-20261019') if PROFILE.startswith('floor') else Path(r'D:\Eidos-Admission-20261019');O=Path(r'D:\Eidos-Control-20261019')/('profile-'+PROFILE)
tag=os.environ.get('EIDOS_RUN_TAG','')
if tag and not all(x.isalnum() or x in '-_' for x in tag):raise ValueError('run tag must be alphanumeric, dash or underscore')
if tag:O=O.with_name(O.name+'-'+tag)
O.mkdir();LIMITS=json.loads((R/'frozen-limits.json').read_text());STOP=threading.Event();VMOFFSET=0
k.QueryInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.c_void_p]
k.TerminateJobObject.argtypes=[W.HANDLE,W.UINT]
class ACCOUNT(ctypes.Structure):_fields_=[(n,ctypes.c_longlong) for n in ['user','kernel','pu','pk']]+[(n,W.DWORD) for n in ['faults','total','active','terminated']]
def acct(c):
 a=ACCOUNT();x=EXT();assert k.QueryInformationJobObject(c.job,1,ctypes.byref(a),ctypes.sizeof(a),None);assert k.QueryInformationJobObject(c.job,9,ctypes.byref(x),ctypes.sizeof(x),None)
 return {'cpu_s':(a.user+a.kernel)/1e7,'active_processes':a.active,'total_processes':a.total,'peak_job_commit':x.peakjob}
def req(path,data=None):
 b=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58100'+path,data=b,headers={'Content-Type':'application/json'}),timeout=.4) as res:return json.load(res) if data is None else res.read()
class Stream:
 def __init__(self,args,name):
  self.rows=[];self.lock=threading.Lock();self.f=(O/(name+'.jsonl')).open('w');self.p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=(O/(name+'-stderr.txt')).open('w'),text=True,encoding='utf8');threading.Thread(target=self.read,daemon=True).start()
 def read(self):
  for l in self.p.stdout:
   try:v=json.loads(l);v['host_received']=time.time()
   except ValueError:continue
   self.f.write(json.dumps(v)+'\n');self.f.flush()
   with self.lock:self.rows.append(v)
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else None
def stats(a,b,recent=False):
 out={}
 for cohort,stream,typ in [('linux',linux,'samples'),('windows',windows,'host_samples')]:
  with stream.lock:rr=stream.rows[-500:] if recent else list(stream.rows)
  for i,g in enumerate(['db-a','db-b']):
   dest=g if cohort=='linux' else 58080+i;li,gi=(3,4) if cohort=='linux' else (2,3);off=VMOFFSET if cohort=='linux' else 0
   ss=[x for r in rr if r.get('type')==typ for x in r['samples'] if x[1]==dest and a+off<=x[0]<b+off];es=[x for r in rr if r.get('type')==typ for x in r['errors'] if x[1]==dest and a+off<=x[0]<b+off]
   out[cohort+'/'+g]={'n':len(ss),'tps':len(ss)/(b-a),'p99':pct([x[li] for x in ss],.99),'scheduled_p99':pct([x[li]+x[gi] for x in ss],.99),'max':max([x[li] for x in ss],default=None),'errors':es}
 return out
def gate(s):
 return {key:{'rtt':v['p99'] is not None and v['p99']<=LIMITS[key]['hard'],'scheduled':v['scheduled_p99'] is not None and v['scheduled_p99']<=LIMITS[key]['scheduled'],'rate':v['tps']>=(180 if key.startswith('linux') else 20)*.95,'no_errors':not v['errors']} for key,v in s.items()}
def control():
 cf=(O/'metric-feed.jsonl').open('w');sf=(O/'capacity-status.jsonl').open('w');psutil.cpu_percent()
 while not STOP.wait(.2):
  now=time.time();ss=stats(now-1.5,now-.5,True)
  with linux.lock:waits=[x for x in linux.rows[-100:] if x.get('type')=='wait' and now-x['host_received']<1]
  checkpoint=any(any(row[1] in ['CheckpointWriteDelay','DataFileWrite','DataFileSync'] for row in x.get('checkpointer',[])) for x in waits)
  ages=[now-st.rows[-1]['host_received'] if st.rows else 999 for st in [linux,windows]]
  payload={'stats':ss,'checkpoint':checkpoint,'host_cpu':psutil.cpu_percent(),'host_memory':psutil.virtual_memory().percent,'disk_free_mib':psutil.disk_usage('D:/').free//2**20,'data_age_ms':max(ages)*1000,'window_end':now-.5}
  try:
   request=urllib.request.Request('http://127.0.0.1:58102/metrics',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
   with urllib.request.urlopen(request,timeout=.4) as response:state=json.load(response)
   cf.write(json.dumps({'utc':now,'metrics':payload})+'\n');cf.flush();sf.write(json.dumps({'utc':now,'state':state})+'\n');sf.flush()
  except Exception:pass

def validate(d,nrows,ngens):
 c=sqlite3.connect(d/'store.sqlite');assert c.execute('pragma integrity_check').fetchone()[0]=='ok';count=0;ids=set();streamcounts=collections.Counter()
 for sid,pos,n,payload,sha in c.execute('select stream,position,n,payload,sha from raw'):
  assert hashlib.sha256(payload).hexdigest()==sha;lines=payload.decode().splitlines();assert len(lines)==n
  for line in lines:
   i,st,raw=map(int,line.split(','));g=sid//8;assert (g,i) not in ids;ids.add((g,i));assert st==i%97;assert raw==(i%10000 if g==0 else (i%10000)+1), (g,i,raw)
  assert int(lines[-1].split(',')[0])==pos;streamcounts[sid]+=n;count+=n
 for sid,pos in c.execute('select id,position from cursors'):
  start=(sid%4)*10000+(1000000 if (sid%8)//4 else 0);expected=nrows//2*(1 if (sid%8)//4 else 4)//5//4;assert pos-start==streamcounts[sid];assert streamcounts[sid]==expected
 gens=c.execute('select id,sha,path from gens order by id').fetchall();assert len(gens)==ngens
 import gzip
 expected=hashlib.sha256(Path(os.environ.get('EIDOS_INPUT',r'D:\Eidos-Runtime-Compare-20261018\source-2000000.csv')).read_bytes()).hexdigest()
 for idx,sha,p in gens:
  assert sha==expected
  with gzip.open(p,'rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==sha
 c.close();assert count==nrows
 return {'rows':count,'unique_ids':len(ids),'streams':dict(streamcounts),'generations':len(gens),'source_hash_ok':True,'integrity':'ok'}
def combo_trial(label,fault=''):
 global FORCE_PAUSE_UNTIL
 FORCE_PAUSE_UNTIL=0;forced_pause=None
 d=O/label;d.mkdir();env=os.environ.copy();env.update(EIDOS_ROWS=str(NROWS),EIDOS_COMPACTIONS=str(NGENS),EIDOS_WORKER_LIMIT=str(STAGE),EIDOS_STRICT='1',EIDOS_INJECT_SOURCE_SPIN='1' if label=='fault-source-spin' else '0',EIDOS_COMPACT_MIB='3',EIDOS_PACED='1',EIDOS_POLICY='bounded',EIDOS_DAG_ROUNDS=str(NROUNDS),GOMAXPROCS='1',GOMEMLIMIT='128MiB')
 c=Child([str(R/'eidos-fanout.exe'),'combo',str(d),str(D/'raw-60000') if PROFILE.startswith('floor') else str(D/'pg-raw'),fault],env,True,1024,10000);c.proc.cpu_affinity([16,17]);c.proc.nice(psutil.NORMAL_PRIORITY_CLASS);from winjob import CPU
 cp=CPU();ex=EXT();assert k.QueryInformationJobObject(c.job,15,ctypes.byref(cp),ctypes.sizeof(cp),None);assert cp.flags==5 and cp.rate==10000
 assert k.QueryInformationJobObject(c.job,9,ctypes.byref(ex),ctypes.sizeof(ex),None);assert ex.jobmem==1024*2**20 and not ex.basic.flags&0x20
 (d/'job-config.json').write_text(json.dumps({'cpu_rate':cp.rate,'control_priority':int(c.proc.nice()),'job_priority_limit':ex.basic.priority,'memory':ex.jobmem,'affinity':c.proc.cpu_affinity(),'suspended_assignment':True}))
 begin=time.time();samples=[];inj=None;done=None;seen=0;round_index=0;closed=None
 try:
  while True:
   pending=c.events[seen:];seen+=len(pending)
   for ev in pending:
    if label=='normal-2' and forced_pause is None and ev['type']=='engine_started':
     FORCE_PAUSE_UNTIL=time.time()+5;forced_pause={'start':time.time(),'until':FORCE_PAUSE_UNTIL,'note':'Deterministic PAUSED control-path injection; operational load continues'}
    if ev['type']=='round':round_index=ev['index']
    if fault and not inj and round_index==1 and ev.get('name')==fault and ev.get('attempt')==1 and ev['type']==('engine_started' if fault=='AB' else 'staging_ready'):
     if fault=='AB':time.sleep(.35)
     pid=ev['worker_pid'];victim=psutil.Process(pid);engine=ev.get('engine_pid')
     if engine is None:engine=next(x['engine_pid'] for x in reversed(c.events[:seen]) if x['type']=='engine_started' and x['worker_pid']==pid)
     engine_ct=psutil.Process(engine).create_time() if psutil.pid_exists(engine) else None
     victim.kill();inj={'utc':time.time(),'worker_pid':pid,'engine_pid':engine,'engine_create_time':engine_ct,'kind':ev['type'],'killed_only_worker':True}
    if ev['type']=='done':done=ev
   if inj and closed is None:
    try:alive=psutil.Process(inj['engine_pid']).create_time()==inj['engine_create_time']
    except psutil.NoSuchProcess:alive=False
    if not alive:closed=time.time()
   procs=[];rss=priv=0
   try:pp=[c.proc]+c.proc.children(recursive=True)
   except psutil.NoSuchProcess:pp=[]
   for p in pp:
    try:
     m=p.memory_info();rss+=m.rss;priv+=m.private;procs.append({'pid':p.pid,'name':p.name(),'private':m.private,'rss':m.rss,'priority':int(p.nice()),'affinity':p.cpu_affinity(),'cpu_times':p.cpu_times()._asdict(),'io':p.io_counters()._asdict()})
    except psutil.Error:pass
   samples.append({'utc':time.time(),'rss':rss,'private':priv,'processes':procs,**acct(c)})
   elapsed=time.time()-begin
   if done and elapsed>=93:break
   if c.p.poll() is not None and not done:raise RuntimeError('combo died '+str(c.err[-10:]))
   if elapsed>420:raise TimeoutError('combo')
   time.sleep(.1)
  workend=done['utc']/1e9;tail_start=time.time();time.sleep(30);end=time.time();account=acct(c);time.sleep(1)
  (d/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(d/'stderr.txt').write_text(''.join(c.err));(d/'resources.json').write_text(json.dumps(samples))
  op=stats(begin,end);first=stats(begin,begin+93);active=stats(begin,workend);g=gate(op);fg=gate(first);ag=gate(active)
  os.environ['EIDOS_INPUT']=str((D/'raw-60000' if PROFILE.startswith('floor') else D/'pg-raw')/'B.csv');bgvalid=validate(d/'background',NROWS,NGENS)
  import fast_oracle;fast_oracle.N=60000 if PROFILE.startswith('floor') else 600000
  from fast_oracle import validate as dag_validate
  valid={p.name:dag_validate(p) for p in sorted(d.glob('round-*'))};assert len(valid)==NROUNDS
  reservations=[e['used_mib'] for e in c.events if e['type']=='reservation_total'];assert reservations and max(reservations)<=384
  jobs=[e for e in c.events if e['type']=='job_limit'];assert all(e['suspended_assign'] for e in jobs) and max(e['memory_mib'] for e in jobs)<=384
  if fault:
   assert inj and closed and closed-inj['utc']<3
   rr=json.loads((d/'round-01'/'summary.json').read_text());assert rr['tasks'][fault]['attempts']==2 and all(v['attempts']==1 for n,v in rr['tasks'].items() if n!=fault)
  result={'label':label,'path':str(d),'start':begin,'workend':workend,'end':end,'work_seconds':workend-begin,'window_seconds':end-begin,'cpu_s':account['cpu_s'],'peak_commit_mib':account['peak_job_commit']/2**20,'peak_rss_mib':max(x['rss'] for x in samples)/2**20,'peak_private_mib':max(x['private'] for x in samples)/2**20,'max_reserved_mib':max(reservations),'operational':op,'gates':g,'first93':first,'first93_gates':fg,'active':active,'active_gates':ag,'tail':stats(tail_start,end),'tail_gates':gate(stats(tail_start,end)),'pass_tail':all(all(x.values()) for x in gate(stats(tail_start,end)).values()),'pass_full':all(all(x.values()) for x in g.values()),'pass_first93':all(all(x.values()) for x in fg.values()),'pass_active':all(all(x.values()) for x in ag.values()),'background_validation':bgvalid,'dag_validation':valid,'fault':inj,'orphan_engine_gone_seconds':closed-inj['utc'] if inj else None,'engine_pause_events':sum(e['type']=='engine_pause' and e['paused'] for e in c.events),'forced_pause':forced_pause,'governor_transitions':sum(e['type']=='pg_governor' for e in c.events)}
  actor_limits=[e for e in c.events if e['type']=='pg_actor_limit'];assert actor_limits and all(e['memory_mib']<=128 for e in actor_limits)
  result['actor_limits']=actor_limits;result['adapter_watchdogs']=[e for e in c.events if e['type']=='pg_adapter_watchdog'];result['session_fences']=[e for e in c.events if e['type']=='pg_cancel_confirmed'];result['collectors_retired']=[e for e in c.events if e['type']=='pg_collectors_retired']
  assert result['collectors_retired']
  if label=='fault-source-spin':
   spin=next(e for e in c.events if e['type']=='pg_source_fault_spin');wd=next(e for e in c.events if e['type']=='pg_adapter_watchdog' and e['pid']==spin['pid']);assert (wd['utc']-spin['utc'])/1e9<6;assert result['session_fences'];result['source_spin_fault']={'event':spin,'watchdog':wd,'seconds_to_kill':(wd['utc']-spin['utc'])/1e9}
  (d/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:result[k] for k in ['label','work_seconds','cpu_s','peak_commit_mib','pass_full','pass_first93','pass_active','engine_pause_events','orphan_engine_gone_seconds']}),flush=True);return result
 finally:
  (d/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(d/'stderr.txt').write_text(''.join(c.err));(d/'resources.json').write_text(json.dumps(samples));c.close()

def telemetry():
 f=(O/'host-telemetry.jsonl').open('w');psutil.cpu_percent(percpu=True)
 while not STOP.wait(1):
  f.write(json.dumps({'utc':time.time(),'cpu':psutil.cpu_percent(percpu=True),'disk':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()}})+'\n');f.flush()


def real_rejection():
 root=O/'live-guard';root.mkdir();env=os.environ.copy();env.update(EIDOS_WORKER_LIMIT='1',GOMAXPROCS='1',GOMEMLIMIT='128MiB',EIDOS_PACED='1')
 child=Child([str(R/'eidos-fanout.exe'),'control-only',str(root)],env,True,1024,10000)
 def api(path,data=None):
  b=json.dumps(data).encode() if data is not None else None
  with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=b,headers={'Content-Type':'application/json'}),timeout=2) as response:return json.load(response)
 try:
  child.wait_event('controller_ready',20);deadline=time.time()+25;state=None
  while time.time()<deadline:
   state=api('/status')
   if state['mode']=='PAUSED' and state['reason'] in ['SOURCE_UNHEALTHY','HOST_PRESSURE'] and state['metric_age_ms']<1000:break
   time.sleep(.1)
  else:
   result={'test':'live metric admission guard','status':'NO_CURRENT_BAD_WINDOW','snapshot':state};(root/'result.json').write_text(json.dumps(result,indent=2));return result
  objects=json.loads((D/'pg-raw'/'capture.json').read_text());decisions=[]
  for i in range(20):
   work=root/('request-'+str(i));work.mkdir();file=work/'work.json';file.write_text(json.dumps({'Mode':'ref','Name':'AB','Root':str(work),'SQL':'SELECT l.id,l.v+r.v AS v,l.pad FROM L l JOIN R r USING(id)','Output':str(work/'output.csv'),'Attempt':1,'Inputs':[objects['A'],objects['B']]}))
   decisions.append(api('/submit',{'request':{'id':'live-'+str(i),'role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}},'work_file':str(file)}))
  final=api('/status');assert all(x['outcome']=='REJECTED' for x in decisions),decisions
  assert final['request_color']=='RED' and final['estimated_additional_join']==0
  assert not final['active'] and not any(e['type']=='engine_started' for e in child.events)
  result={'test':'live PostgreSQL/host metrics, no synthetic metrics','status':'PASS','requests':20,'rejected':20,'worker_starts':0,'snapshot':state,'red_status':final,'decisions':decisions}
  (root/'result.json').write_text(json.dumps(result,indent=2));print('LIVE_GUARD '+json.dumps({k:result[k] for k in ['status','requests','rejected','worker_starts']}),flush=True);return result
 finally:
  (root/'events.jsonl').write_text('\n'.join(json.dumps(e) for e in child.events));(root/'stderr.txt').write_text(''.join(child.err));child.close()

linux=windows=None;results={'profile':PROFILE,'workload':{'source_rows':NROWS,'rounds':NROUNDS,'compactions':NGENS,'max_worker_slots':STAGE},'limits':LIMITS,'runs':[]};since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
try:
 linux=Stream(['docker','run','--rm','--name','eidos-candidate-load-20261019','--network','eidos-mp-20261018','--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={R},target=/code,readonly','eidos-governor:20261017','/usr/bin/python3','/code/ops.py'],'linux-ops')
 windows=Stream([sys.executable,str(R/'host_probe.py')],'windows-ops');threading.Thread(target=control,daemon=True).start();threading.Thread(target=telemetry,daemon=True).start();time.sleep(10)
 a=time.time();vm=float(subprocess.check_output(['docker','exec','eidos-candidate-load-20261019','/usr/bin/python3','-c','import time;print(time.time())']));b=time.time();VMOFFSET=vm-(a+b)/2;results['clock']={'offset':VMOFFSET,'uncertainty':(b-a)/2}
 results['baseline_attempts']=[]
 for baseline_attempt in range(1,4):
  begin=time.time();time.sleep(60);results['baseline']=stats(begin,time.time());results['baseline_gate']=gate(results['baseline']);results['baseline_attempts'].append({'attempt':baseline_attempt,'start':begin,'end':time.time(),'stats':results['baseline'],'gates':results['baseline_gate']});print('BASELINE '+json.dumps(results['baseline_gate']),flush=True);(O/'results.json').write_text(json.dumps(results,indent=2))
  if all(all(x.values()) for x in results['baseline_gate'].values()):break
 else:
  results['live_guard']=real_rejection()
  raise RuntimeError('No healthy baseline in three recorded windows; mixed workload not admitted')
 for label,fault in [('normal-1','')]:
  results.setdefault('admission_windows',[])
  for attempt in range(1,4):
   a=time.time();time.sleep(15);b=time.time();st=stats(a,b);gg=gate(st);results['admission_windows'].append({'label':label,'attempt':attempt,'start':a,'end':b,'stats':st,'gates':gg});(O/'results.json').write_text(json.dumps(results,indent=2))
   if all(all(x.values()) for x in gg.values()):break
  else:raise RuntimeError('Per-case operating baseline not qualified: '+label)
  results['runs'].append(combo_trial(label,fault));(O/'results.json').write_text(json.dumps(results,indent=2));time.sleep(3)
except BaseException as exc:
 results['failure']={'type':type(exc).__name__,'message':str(exc)}
 (O/'failure.json').write_text(json.dumps(results['failure'],indent=2));raise
finally:
 STOP.set()
 if windows:windows.p.kill();windows.p.wait(10)
 if linux:subprocess.run(['docker','stop','eidos-candidate-load-20261019'],stdout=subprocess.DEVNULL);linux.p.wait(20)
 for i,n in enumerate(['eidos-mp-a-20261018','eidos-mp-b-20261018']):
  p=subprocess.run(['docker','logs','--since',since,n],capture_output=True,text=True);(O/f'source-{i}-sql.log').write_text(p.stdout+p.stderr)
 (O/'results.json').write_text(json.dumps(results,indent=2));print('MIXED COMPLETE',flush=True)
