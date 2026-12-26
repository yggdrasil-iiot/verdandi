import os,sys,time,json,threading,subprocess,sqlite3,hashlib,statistics as S,ctypes,psutil,urllib.request,collections
from pathlib import Path
from winjob import Child,k,EXT,W
R=Path(__file__).parent;D=Path(r'D:\Eidos-Multiprocess-20261018');STAMP=time.strftime('%Y%m%d-%H%M%S');O=D/STAMP;O.mkdir();LIMITS=json.loads((R/'frozen-limits.json').read_text());STOP=threading.Event();VMOFFSET=0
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
  now=time.time();ss=stats(now-2.2,now-1.2,True);bad=any(not st.rows or now-st.rows[-1]['host_received']>2 for st in [linux,windows]);warn=False
  for key,v in ss.items():
   expected=180 if key.startswith('linux') else 20
   if v['n']<expected*.5 or v['p99'] is None or v['errors'] or v['p99']>LIMITS[key]['hard'] or v['scheduled_p99']>LIMITS[key]['scheduled']:bad=True
   elif v['p99']>LIMITS[key]['warn']:warn=True
  if bad:healthy=time.monotonic();m='PAUSED'
  elif warn:healthy=time.monotonic();m='DEGRADED'
  elif time.monotonic()-healthy<2:m='PAUSED'
  elif time.monotonic()-healthy<6:m='DEGRADED'
  else:m='NORMAL'
  if m!=lastmode:
   cf.write(json.dumps({'utc':now,'mode':m,'window_start':now-2.2,'window_end':now-1.2,'stats':ss})+'\n');cf.flush();lastmode=m
  try:req('/health',{'Mode':m})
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
def trial(n,rep,rows=60000,rounds=3,minimum=93,tail=30,fault=None):
 label=f'p{n}-r{rep}'+('-'+fault if fault else '');d=O/label;d.mkdir();env=os.environ.copy();env.update(EIDOS_OUT=str(d),EIDOS_ROWS=str(rows),EIDOS_COMPACTIONS=str(rounds),EIDOS_INPUT=r'D:\Eidos-Runtime-Compare-20261018\source-2000000.csv',EIDOS_INPUT_SHA=hashlib.sha256(Path(r'D:\Eidos-Runtime-Compare-20261018\source-2000000.csv').read_bytes()).hexdigest(),GOMAXPROCS='2',GOMEMLIMIT='128MiB',EIDOS_LOST_ACK='1' if fault=='ack' else '0');env.pop('GOGC',None)
 c=Child([str(R/'eidos-mp.exe'),str(n)],env,True,1024,1000);c.proc.cpu_affinity([16,17]);c.wait_event('ready',30);begin=time.time();peakrss=peakpriv=0;samples=[];injected=None;done=None;timedout=False;prior_events=[];prior_errors=[];written=0;progress=(d/"events-progress.jsonl").open("w")
 while True:
  now=time.time();new_events=c.events[written:];written=len(c.events);progress.write("".join(json.dumps(e)+"\n" for e in new_events));progress.flush();done=next((e for e in c.events if e.get('type')=='done'),None)
  if fault in ['collector','compact','oom'] and not injected and now-begin>5:
   targetkind='compact' if fault=='compact' else 'capture';active=[e for e in c.events if e.get('type')=='task_begin' and e['task']['Kind']==targetkind];ended={e['task']['ID'] for e in c.events if e.get('type')=='task_end'};active=[e for e in active if e['task']['ID'] not in ended]
   if fault=='compact' and not any(x.stat().st_size>=256*1024 for x in d.glob('*.part')):active=[]
   if active:
    e=active[-1];wid=e['worker'];sp=[x for x in c.events if x.get('type')=='spawn' and x['worker']==wid];pid=sp[-1]['pid'] if sp else c.p.pid;injected={'at':now,'pid':pid,'worker':wid,'task':e['task'],'staging_bytes':sum(x.stat().st_size for x in d.glob('*.part')),'parent_pid':c.p.pid}
    if fault=='oom' and n>1:
     def oom():
      try:
       data=json.dumps({'Kind':'oom'}).encode();urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{58110+wid}/exec',data=data,headers={'Content-Type':'application/json'}),timeout=10).read()
      except Exception:pass
     threading.Thread(target=oom,daemon=True).start()
    else:psutil.Process(pid).kill()
    if n>1:
     try:injected['parent_state_after_fault']=req('/state')
     except Exception as er:injected['parent_state_after_fault_error']=repr(er)
    if n==1:
     c.p.wait(10);confirm_start=time.time();import psycopg
     for source_port in [58080,58081]:
      while True:
       with psycopg.connect(host='127.0.0.1',port=source_port,dbname='eidosbench',user='postgres',password='eidos-bench-only',application_name='eidos-mp-fault-audit',connect_timeout=2,autocommit=True) as auditconn:pending=auditconn.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'eidos-mp-s%'").fetchone()[0]
       if pending==0:break
       assert time.time()-confirm_start<30,'source cancellation unconfirmed: no restart'
       time.sleep(.1)
     injected['source_close_confirmed_seconds']=time.time()-confirm_start;injected['manager_died']=True;injected['pre_restart_account']=acct(c);prior_events.extend(c.events);prior_errors.extend(c.err);k.TerminateJobObject(c.job,1);c.close();c=Child([str(R/'eidos-mp.exe'),str(n)],env,True,1024,1000);c.proc.cpu_affinity([16,17]);c.wait_event('ready',30);written=0
  rss=priv=0;pp=[]
  try:
   for p in [c.proc]+c.proc.children(recursive=True):
    try:m=p.memory_info();rss+=m.rss;priv+=m.private;pp.append(p.pid)
    except psutil.Error:pass
   ac=acct(c);samples.append({'utc':now,**ac,'rss':rss,'private':priv,'pids':pp});peakrss=max(peakrss,rss);peakpriv=max(peakpriv,priv)
  except psutil.Error:pass
  if done and now-begin>=minimum:break
  if now-begin>300:timedout=True;break
  if c.p.poll() is not None:raise RuntimeError('manager failed '+str(c.err[-10:]))
  time.sleep(.1)
 workend=time.time();progress.close();time.sleep(tail);end=time.time();account=acct(c);k.TerminateJobObject(c.job,1);c.p.wait(10);c.close();(d/'events.jsonl').write_text('\n'.join(json.dumps(e) for e in prior_events+c.events));(d/'stderr.txt').write_text(''.join(prior_errors+c.err));(d/'resources.json').write_text(json.dumps(samples));oper=stats(begin,end);first=stats(begin,min(begin+93,end));g=gate(oper);fg=gate(first)
 v=validate(d,rows,rounds) if done else None
 previous=injected.get('pre_restart_account',{}) if injected else {};account['cpu_s']+=previous.get('cpu_s',0);account['peak_job_commit']=max(account['peak_job_commit'],previous.get('peak_job_commit',0))
 result={'processes':n,'rep':rep,'path':str(d),'start':begin,'work_end':workend,'end':end,'work_seconds':workend-begin,'done':done,'timeout':timedout,'total_cpu_s':account['cpu_s'],'job_peak_commit_mib':account['peak_job_commit']/2**20,'peak_sum_rss_mib':peakrss/2**20,'peak_sum_private_mib':peakpriv/2**20,'max_active_processes':max(x['active_processes'] for x in samples),'operational':oper,'gate':g,'first93':first,'first93_gate':fg,'pass_full':all(all(x.values()) for x in g.values()),'pass_first93':all(all(x.values()) for x in fg.values()),'injected':injected,'validation':v,'source_rows_budget':rows,'compaction_rounds_budget':rounds,'cpu_rate':1000,'job_memory_mib':1024}
 (d/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:result[k] for k in ['processes','rep','work_seconds','total_cpu_s','job_peak_commit_mib','peak_sum_rss_mib','pass_first93','pass_full','timeout','validation']}),flush=True);return result
linux=windows=None;results={'run':str(O),'limits':LIMITS,'runs':[]}
try:
 linux=Stream(['docker','run','--rm','--name','eidos-mp-load-20261018','--network','eidos-mp-20261018','--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={R},target=/code,readonly','eidos-governor:20261017','/usr/bin/python3','/code/ops.py'],'linux-ops')
 windows=Stream([sys.executable,str(R/'host_probe.py')],'windows-ops');threading.Thread(target=control,daemon=True).start();time.sleep(10)
 a=time.time();vm=float(subprocess.check_output(['docker','exec','eidos-mp-load-20261018','/usr/bin/python3','-c','import time;print(time.time())']));b=time.time();VMOFFSET=vm-(a+b)/2;results['clock']={'offset':VMOFFSET,'uncertainty':(b-a)/2}
 start=time.time();time.sleep(20 if sys.argv[1] in ['smoke','check'] else 60);results['baseline']=stats(start,time.time());results['baseline_gate']=gate(results['baseline']);print('baseline '+json.dumps(results['baseline_gate']),flush=True)
 if sys.argv[1] in ['smoke','check']:cases=[(4,0)] if sys.argv[1]=='smoke' else [(1,0),(4,0),(8,0)]
 elif sys.argv[1]=='one':cases=[(4,0)]
 elif sys.argv[1]=='fault':cases=[(n,90) for n in [1,4,8]]
 else:cases=[(n,rep) for rep,order in enumerate([[1,4,8],[8,1,4],[4,8,1]],1) for n in order]
 for n,rep in cases:
  if sys.argv[1] in ['smoke','check','one']:r=trial(n,rep,4000,1,15,5)
  elif sys.argv[1]=='fault':
   for fault in ['collector','compact','oom','ack']:
    if n==1 and fault=='oom':continue
    r=trial(n,rep,8000,1,20,5,fault);results['runs'].append(r);(O/'results.json').write_text(json.dumps(results,indent=2))
   continue
  else:r=trial(n,rep)
  results['runs'].append(r);(O/'results.json').write_text(json.dumps(results,indent=2));time.sleep(3)
finally:
 STOP.set()
 if windows:windows.p.kill();windows.p.wait(10)
 if linux:subprocess.run(['docker','stop','eidos-mp-load-20261018'],stdout=subprocess.DEVNULL);linux.p.wait(20)
 (O/'results.json').write_text(json.dumps(results,indent=2));print(str(O),flush=True)
