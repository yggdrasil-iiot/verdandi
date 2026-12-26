import os,sys,time,json,threading,subprocess,sqlite3,hashlib,statistics as S,ctypes,psutil,urllib.request,collections
from pathlib import Path
from winjob import Child,k,EXT,W
R=Path(__file__).parent;D=Path(r'D:\Eidos-Admission-20261019');O=Path(r'D:\Eidos-Causal-20261019')/'profile-startup';O.mkdir(exist_ok=True);LIMITS=json.loads((R/'frozen-limits.json').read_text());STOP=threading.Event();VMOFFSET=0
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
 healthy=time.monotonic();lastmode=None;cf=(O/'governor-control.jsonl').open('w')
 while not STOP.wait(.2):
  now=time.time();ss=stats(now-1.5,now-.5,True);bad=any(not st.rows or now-st.rows[-1]['host_received']>2 for st in [linux,windows]);warn=False
  for key,v in ss.items():
   expected=180 if key.startswith('linux') else 20
   if v['n']<expected*.5 or v['p99'] is None or v['errors'] or v['p99']>LIMITS[key]['hard'] or v['scheduled_p99']>LIMITS[key]['scheduled']:bad=True
   elif v['p99']>LIMITS[key]['warn'] or v['scheduled_p99']>.80*LIMITS[key]['scheduled']:warn=True
  checkpoint=False
  with linux.lock:recent_wait=[x for x in linux.rows[-100:] if x.get('type')=='wait' and now-x['host_received']<1]
  if {x.get('db') for x in recent_wait}!={'db-a','db-b'}:bad=True
  for x in recent_wait:
   if any(row[1] in ['CheckpointWriteDelay','DataFileWrite','DataFileSync'] for row in x.get('checkpointer',[])):checkpoint=True
  wal_pressure=False;wal_observed=False
  for dest in ['db-a','db-b']:
   ww=[x for x in recent_wait if x.get('db')==dest][-2:]
   if len(ww)==2 and all(any(row[2] in ['IO','LWLock'] and row[3] in ['WALSync','WALWrite'] for row in x.get('rows',[])) for x in ww):
    wal_observed=True;v=ss['linux/'+dest];lim=LIMITS['linux/'+dest]
    if (v['p99'] is not None and v['p99']>.5*lim['hard']) or (v['scheduled_p99'] is not None and v['scheduled_p99']>.6*lim['scheduled']):wal_pressure=True
  wal_pressure=wal_observed and warn
  if bad:healthy=time.monotonic();m='PAUSED' 
  elif warn:m='DEGRADED'
  elif time.monotonic()-healthy<2:m='PAUSED'
  elif time.monotonic()-healthy<6:m='DEGRADED'
  else:m='NORMAL'
  if time.time()<globals().get('FORCE_PAUSE_UNTIL',0):m='PAUSED';healthy=time.monotonic()
  source_mode='PAUSED' if bad or time.monotonic()-healthy<2 else ('DEGRADED' if time.monotonic()-healthy<6 else 'NORMAL')
  compact_mode='PAUSED' if source_mode=='PAUSED' else ('DEGRADED' if checkpoint or warn or source_mode=='DEGRADED' else 'NORMAL')
  if (m,source_mode,compact_mode)!=lastmode:
   cf.write(json.dumps({'utc':now,'mode':m,'capture_mode':source_mode,'compact_mode':compact_mode,'window_start':now-1.5,'window_end':now-.5,'stats':ss,'checkpoint_busy':checkpoint,'wal_pressure':wal_pressure,'wal_observed':wal_observed})+'\n');cf.flush();lastmode=(m,source_mode,compact_mode)
  try:req('/health',{'Mode':source_mode,'Heavy':m,'Compact':compact_mode})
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
PROFILE_DONE=threading.Event()
PROFILE_BUSY=False
PROFILE_LAST={}
PROFILE_TICK=0
class DiagnosticComplete(Exception):pass
def capture_profile(pid,worker,at):
 import shutil
 pf=O/'startup-profiles'/('source-'+str(58110+worker)+'.cpu.pprof')
 try:
  deadline=time.time()+150
  while not Path(str(pf)+'.done').exists():
   if time.time()>deadline:raise TimeoutError('Startup profile did not finalize')
   time.sleep(.2)
  shutil.copy2(pf,O/'collector.cpu.pprof');(O/'profile-trigger.json').write_text(json.dumps({'pid':pid,'worker':worker,'utc':at,'profile_captured':True,'method':'startup CPU profile'},indent=2));PROFILE_DONE.set()
 except Exception as e:(O/'profile-error.json').write_text(json.dumps({'pid':pid,'utc':at,'error':str(e)}));PROFILE_DONE.set()
def diagnostic_tick(sample,events):
 global PROFILE_BUSY,PROFILE_TICK
 now=sample['utc']
 if now-PROFILE_TICK<1:return
 PROFILE_TICK=now;roles={e['pid']:e['worker'] for e in events if e['type']=='pg_spawn' and e['worker']>0}
 for p in sample['processes']:
  pid=p['pid']
  if pid not in roles:continue
  cpu=p['cpu_times']['user']+p['cpu_times']['system'];old=PROFILE_LAST.get(pid,(now,cpu,0));dt=now-old[0];rate=(cpu-old[1])/dt if dt else 0;streak=old[2]+1 if rate>.6 else 0;PROFILE_LAST[pid]=(now,cpu,streak)
  with (O/'profile-watch.jsonl').open('a') as f:f.write(json.dumps({'utc':now,'pid':pid,'worker':roles[pid],'cpu_cores':rate,'streak':streak})+'\n')
  if streak>=2 and not PROFILE_BUSY:PROFILE_BUSY=True;threading.Thread(target=capture_profile,args=(pid,roles[pid],now),daemon=True).start()

def combo_trial(label,fault=''):
 global FORCE_PAUSE_UNTIL
 FORCE_PAUSE_UNTIL=0;forced_pause=None
 d=O/label;d.mkdir();env=os.environ.copy();env.update(EIDOS_CPU_PROFILE_DIR=str(O/'startup-profiles'),EIDOS_COMPACT_MIB='3',EIDOS_PACED='1',EIDOS_POLICY='bounded',EIDOS_DAG_ROUNDS='3',GOMAXPROCS='2',GOMEMLIMIT='128MiB')
 c=Child([str(R/'eidos-fanout.exe'),'combo',str(d),str(D/'pg-raw'),fault],env,True,1024,1000);c.proc.cpu_affinity([16,17]);c.proc.nice(psutil.NORMAL_PRIORITY_CLASS);from winjob import CPU
 cp=CPU();ex=EXT();assert k.QueryInformationJobObject(c.job,15,ctypes.byref(cp),ctypes.sizeof(cp),None);assert cp.flags==5 and cp.rate==1000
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
   samples.append({'utc':time.time(),'rss':rss,'private':priv,'processes':procs,**acct(c)});diagnostic_tick(samples[-1],c.events)
   if PROFILE_DONE.is_set():raise DiagnosticComplete('Collector CPU stack captured; diagnosis only, not a qualified full run')
   elapsed=time.time()-begin
   if done and elapsed>=93:break
   if c.p.poll() is not None and not done:raise RuntimeError('combo died '+str(c.err[-10:]))
   if elapsed>200:raise DiagnosticComplete('No sustained collector spin detected within 200 seconds')
   time.sleep(.1)
  workend=done['utc']/1e9;tail_start=time.time();time.sleep(30);end=time.time();account=acct(c);time.sleep(1)
  (d/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(d/'stderr.txt').write_text(''.join(c.err));(d/'resources.json').write_text(json.dumps(samples))
  op=stats(begin,end);first=stats(begin,begin+93);active=stats(begin,workend);g=gate(op);fg=gate(first);ag=gate(active)
  os.environ['EIDOS_INPUT']=str(D/'pg-raw'/'B.csv');bgvalid=validate(d/'background',60000,3)
  from cause import validate as dag_validate
  valid={p.name:dag_validate(p) for p in sorted(d.glob('round-*'))};assert len(valid)==3
  reservations=[e['used_mib'] for e in c.events if e['type']=='reservation_total'];assert reservations and max(reservations)<=384
  jobs=[e for e in c.events if e['type']=='job_limit'];assert all(e['suspended_assign'] for e in jobs) and max(e['memory_mib'] for e in jobs)<=384
  if fault:
   assert inj and closed and closed-inj['utc']<3
   rr=json.loads((d/'round-01'/'summary.json').read_text());assert rr['tasks'][fault]['attempts']==2 and all(v['attempts']==1 for n,v in rr['tasks'].items() if n!=fault)
  result={'label':label,'path':str(d),'start':begin,'workend':workend,'end':end,'work_seconds':workend-begin,'window_seconds':end-begin,'cpu_s':account['cpu_s'],'peak_commit_mib':account['peak_job_commit']/2**20,'peak_rss_mib':max(x['rss'] for x in samples)/2**20,'peak_private_mib':max(x['private'] for x in samples)/2**20,'max_reserved_mib':max(reservations),'operational':op,'gates':g,'first93':first,'first93_gates':fg,'active':active,'active_gates':ag,'tail':stats(tail_start,end),'tail_gates':gate(stats(tail_start,end)),'pass_tail':all(all(x.values()) for x in gate(stats(tail_start,end)).values()),'pass_full':all(all(x.values()) for x in g.values()),'pass_first93':all(all(x.values()) for x in fg.values()),'pass_active':all(all(x.values()) for x in ag.values()),'background_validation':bgvalid,'dag_validation':valid,'fault':inj,'orphan_engine_gone_seconds':closed-inj['utc'] if inj else None,'engine_pause_events':sum(e['type']=='engine_pause' and e['paused'] for e in c.events),'forced_pause':forced_pause,'governor_transitions':sum(e['type']=='pg_governor' for e in c.events)}
  (d/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:result[k] for k in ['label','work_seconds','cpu_s','peak_commit_mib','pass_full','pass_first93','pass_active','engine_pause_events','orphan_engine_gone_seconds']}),flush=True);return result
 finally:
  (d/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events));(d/'stderr.txt').write_text(''.join(c.err));(d/'resources.json').write_text(json.dumps(samples));c.close()

def telemetry():
 f=(O/'host-telemetry.jsonl').open('w');psutil.cpu_percent(percpu=True)
 while not STOP.wait(1):
  f.write(json.dumps({'utc':time.time(),'cpu':psutil.cpu_percent(percpu=True),'disk':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()}})+'\n');f.flush()

linux=windows=None;results={'limits':LIMITS,'runs':[]};since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
try:
 linux=Stream(['docker','run','--rm','--name','eidos-candidate-load-20261019','--network','eidos-mp-20261018','--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={R},target=/code,readonly','eidos-governor:20261017','/usr/bin/python3','/code/ops.py'],'linux-ops')
 windows=Stream([sys.executable,str(R/'host_probe.py')],'windows-ops');threading.Thread(target=control,daemon=True).start();threading.Thread(target=telemetry,daemon=True).start();time.sleep(10)
 a=time.time();vm=float(subprocess.check_output(['docker','exec','eidos-candidate-load-20261019','/usr/bin/python3','-c','import time;print(time.time())']));b=time.time();VMOFFSET=vm-(a+b)/2;results['clock']={'offset':VMOFFSET,'uncertainty':(b-a)/2}
 results['baseline_attempts']=[]
 for baseline_attempt in range(1,4):
  begin=time.time();time.sleep(60);results['baseline']=stats(begin,time.time());results['baseline_gate']=gate(results['baseline']);results['baseline_attempts'].append({'attempt':baseline_attempt,'start':begin,'end':time.time(),'stats':results['baseline'],'gates':results['baseline_gate']});print('BASELINE '+json.dumps(results['baseline_gate']),flush=True);(O/'results.json').write_text(json.dumps(results,indent=2))
  if all(all(x.values()) for x in results['baseline_gate'].values()):break
 else:raise RuntimeError('No healthy baseline in three recorded windows; no Eidos workload admitted')
 for label,fault in [('profile','')]:
  results.setdefault('admission_windows',[])
  for attempt in range(1,4):
   a=time.time();time.sleep(15);b=time.time();st=stats(a,b);gg=gate(st);results['admission_windows'].append({'label':label,'attempt':attempt,'start':a,'end':b,'stats':st,'gates':gg});(O/'results.json').write_text(json.dumps(results,indent=2))
   if all(all(x.values()) for x in gg.values()):break
  else:raise RuntimeError('Per-case operating baseline not qualified: '+label)
  results['runs'].append(combo_trial(label,fault));(O/'results.json').write_text(json.dumps(results,indent=2));time.sleep(3)
finally:
 STOP.set()
 if windows:windows.p.kill();windows.p.wait(10)
 if linux:subprocess.run(['docker','stop','eidos-candidate-load-20261019'],stdout=subprocess.DEVNULL);linux.p.wait(20)
 for i,n in enumerate(['eidos-mp-a-20261018','eidos-mp-b-20261018']):
  p=subprocess.run(['docker','logs','--since',since,n],capture_output=True,text=True);(O/f'source-{i}-sql.log').write_text(p.stdout+p.stderr)
 (O/'results.json').write_text(json.dumps(results,indent=2));print('MIXED COMPLETE',flush=True)
