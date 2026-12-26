import os,sys,time,json,threading,subprocess,pathlib,statistics,hashlib,sqlite3,random,shutil
import psycopg
ROOT=pathlib.Path(__file__).parent;STAMP=os.getenv('EIDOS_RUN_STAMP',time.strftime('%Y%m%d-%H%M%S'));RUN=ROOT/'runs'/STAMP;RUN.mkdir(exist_ok=True);OTHER=pathlib.Path('D:/Eidos-Isolation-Bench-20261017')
IMAGE='eidos-isolation:20261017';NET='eidos-isolation-20261017';WINDOW=45;BASELINE=15;CLOCK_OFFSET=0
SOURCES=['eidos-join-a-20261017','eidos-join-b-20261017']
def call(args,**kw):return subprocess.check_output(args,text=True,encoding='utf8',**kw).strip()
class Stream:
 def __init__(self,args,filename):
  self.rows=[];self.lock=threading.Lock();self.err=[];self.file=open(filename,'a',encoding='utf8');self.p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
  self.t=threading.Thread(target=self.read,daemon=True);self.t.start();threading.Thread(target=lambda:self.err.extend(self.p.stderr.readlines()),daemon=True).start()
 def read(self):
  for line in self.p.stdout:
   self.file.write(line);self.file.flush()
   try:r=json.loads(line);r['received_host_utc']=time.time()
   except Exception:continue
   with self.lock:self.rows.append(r)
 def close(self):
  self.t.join(10);self.file.close()
def snapshot():
 out={}
 for idx,port in enumerate([55440,55441]):
  with psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',autocommit=True,application_name='isolation-snapshot') as c:
   def one(q):return c.execute(q).fetchone()[0]
   out[str(port)]={'db':one("SELECT row_to_json(d) FROM pg_stat_database d WHERE datname=current_database()"),'wal':one("SELECT row_to_json(d) FROM pg_stat_wal d"),'bg':one("SELECT row_to_json(d) FROM pg_stat_bgwriter d"),'table':one("SELECT row_to_json(d) FROM pg_stat_user_tables d WHERE relname='operational'"),'queries':c.execute("SELECT queryid::text,calls,total_exec_time,rows,shared_blks_hit,shared_blks_read FROM pg_stat_statements WHERE query ILIKE 'SELECT id,station_id,raw_value FROM %'").fetchall()}
  stat=call(['docker','exec',SOURCES[idx],'cat','/sys/fs/cgroup/cpu/cpu.stat'])
  out[str(port)]['throttle']={a:int(b) for a,b in (line.split() for line in stat.splitlines())}
 return out
def pct(a,p):return sorted(a)[min(len(a)-1,int((len(a)-1)*p))] if a else None
def summaries(ops,host,start,end):
 with ops.lock:rs=list(ops.rows)
 with host.lock:hr=list(host.rows)
 result={}
 for db,port in [('db-a',55440),('db-b',55441)]:
  a=[s for r in rs if r.get('type')=='samples' for s in r['samples'] if s[1]==db and start<=s[0]<end]
  b=[s for r in hr if r.get('type')=='host_samples' for s in r['samples'] if s[1]==port and start-CLOCK_OFFSET<=s[0]<end-CLOCK_OFFSET]
  e=[x for r in rs if r.get('type')=='samples' for x in r['errors'] if x[1]==db and start<=x[0]<end]
  he=[x for r in hr if r.get('type')=='host_samples' for x in r['errors'] if x[1]==port and start-CLOCK_OFFSET<=x[0]<end-CLOCK_OFFSET]
  def stats(a,latidx,lagidx):
   lat=[s[latidx] for s in a];lag=[s[lagidx] for s in a]
   return {'n':len(a),'tps':len(a)/(end-start),'p50_ms':pct(lat,.5),'p95_ms':pct(lat,.95),'p99_ms':pct(lat,.99),'max_ms':max(lat) if lat else None,'schedule_lag_p99_ms':pct(lag,.99),'scheduled_response_p99_ms':pct([s[latidx]+s[lagidx] for s in a],.99)}
  server=[s[5] for s in a if s[5] is not None]
  result[str(port)]={'linux':stats(a,3,4),'windows':stats(b,2,3),'explain_execution_p99_ms':pct(server,.99),'linux_errors':e,'windows_errors':he}
 return result
def delta(before,after):
 out={}
 for port,a in after.items():
  b=before[port];fields={}
  for table,keys in [('db',['xact_commit','xact_rollback','blks_read','blks_hit','blk_read_time','blk_write_time']),('wal',['wal_records','wal_bytes','wal_write','wal_sync','wal_write_time','wal_sync_time']),('bg',['checkpoints_timed','checkpoints_req','checkpoint_write_time','checkpoint_sync_time']),('table',['autovacuum_count','autoanalyze_count','n_tup_upd','n_tup_hot_upd'])]:
   for k in keys:fields[table+'.'+k]=float(a[table][k] or 0)-float(b[table][k] or 0)
  for k in a['throttle']:fields['cpu.'+k]=a['throttle'][k]-b['throttle'][k]
  old={r[0]:r for r in b['queries']};q={'calls':0,'exec_ms':0,'rows':0,'shared_blks_hit':0,'shared_blks_read':0}
  for r in a['queries']:
   prev=old.get(r[0],[r[0],0,0,0,0,0])
   for i,k in enumerate(q,1):q[k]+=r[i]-prev[i]
  fields['capture_queries']=q
  fields['wal_mean_sync_ms']=fields['wal.wal_sync_time']/fields['wal.wal_sync'] if fields['wal.wal_sync'] else None
  out[port]=fields
 return out
def cleanup_heavy(directory):
 p=directory.resolve()
 # Only generated scratch beneath the two dedicated experiment roots.
 roots=[(ROOT/'runs').resolve(),(OTHER/'runs').resolve()]
 if not any(p.is_relative_to(r) for r in roots):raise RuntimeError('unsafe cleanup root')
 for f in p.rglob('*'):
  if f.is_file() and (f.suffix in ['.csv','.duckdb','.part','.gz'] or 'spill' in f.parts):f.unlink()
def validate_prefix(d,port):
 out=[]
 for name in ['live.sqlite','backfill.sqlite']:
  path=d/name
  db=sqlite3.connect(path);cursor=db.execute('SELECT position FROM cursor').fetchone()[0];n=0;sha=hashlib.sha256();expected=hashlib.sha256()
  for payload,stored,count in db.execute('SELECT payload,sha,n FROM batches ORDER BY id'):
   assert hashlib.sha256(payload).hexdigest()==stored;n+=count;sha.update(payload)
  assert n==cursor
  for i in range(1,n+1):expected.update(f'{i},{i%97},{(i+port%10)%10000}\n'.encode())
  assert sha.hexdigest()==expected.hexdigest();assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';db.close();out.append({'name':name,'rows':n,'cursor':cursor,'sha':sha.hexdigest()})
 return out
def worker(base,cpu,name):
 d=base/'compute';d.mkdir(parents=True,exist_ok=True)
 argv=['docker','run','--name',name,'--network','none','--cpuset-cpus',cpu,'--cpus','2','--memory','1536m','--memory-swap','1536m','--mount',f'type=bind,source={ROOT if base.drive.upper()=="C:" else OTHER}/inputs,target=/inputs,readonly','--mount',f'type=bind,source={d},target=/out','--mount',f'type=bind,source={ROOT/"worker.py"},target=/worker.py,readonly','-e','EIDOS_READ_ONLY=1','-e',"SORT_MEMORY="+os.getenv('EIDOS_SORT_MEMORY','64MB'),IMAGE,'/usr/bin/python3','/worker.py']
 argv=['docker','exec',name,'/usr/bin/python3','/worker.py']
 f=open(d/'container.log','w');p=subprocess.Popen(argv,stdout=f,stderr=subprocess.STDOUT,text=True);return p,f,d,name
def capture(base,mode,batch,cool,name):
 children=[]
 for i,db in enumerate(['db-a','db-b']):
  d=base/f'capture{i+1}';d.mkdir(parents=True,exist_ok=True)
  argv=['docker','run','--name',name+f'-{i}','--network',NET,'--cpuset-cpus','2,3','--cpus','1','--memory','512m','--memory-swap','512m','--mount',f'type=bind,source={d},target=/out','-e',f'EIDOS_PG=Host={db};Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false;Application Name=isolation-capture',IMAGE,'/app/eidos-cs','probe',mode,'/out',str(WINDOW),str(batch),str(cool)]
  argv=['docker','exec',name+f'-{i}','/app/eidos-cs','probe',mode,'/out',str(WINDOW),str(batch),str(cool)]
  f=open(d/'events.log','w');p=subprocess.Popen(argv,stdout=f,stderr=subprocess.STDOUT,text=True);children.append((p,f,d,name+f'-{i}'))
 return children

def provision(base,phase):
 d=base/'compute';d.mkdir(parents=True,exist_ok=True)
 name='eidos-iso-'+phase+'-compute'
 call(['docker','run','-d','--name',name,'--network','none','--cpuset-cpus','4,5','--cpus','2','--memory','1536m','--memory-swap','1536m','--mount',f'type=bind,source={OTHER}/inputs,target=/inputs,readonly','--mount',f'type=bind,source={d},target=/out','--mount',f'type=bind,source={ROOT/"worker.py"},target=/worker.py,readonly','-e','EIDOS_READ_ONLY=1','-e','SORT_MEMORY=128MB',IMAGE,'/bin/sleep','infinity'])
 for i,db in enumerate(['db-a','db-b']):
  d=base/f'capture{i+1}';d.mkdir(parents=True,exist_ok=True)
  call(['docker','run','-d','--name','eidos-iso-'+phase+f'-{i}','--network',NET,'--cpuset-cpus','2,3','--cpus','1','--memory','512m','--memory-swap','512m','--mount',f'type=bind,source={d},target=/out','-e',f'EIDOS_PG=Host={db};Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false;Application Name=isolation-capture',IMAGE,'/bin/sleep','infinity'])

def main():
 global CLOCK_OFFSET
 # Containers have separate roles; all still share one WSL VM and physical PC.
 ops=Stream(['docker','run','--name','eidos-isolation-load','--network',NET,'--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={ROOT/"ops.py"},target=/ops.py,readonly',IMAGE,'/usr/bin/python3','/ops.py'],RUN/'linux-ops.jsonl')
 host=Stream([sys.executable,str(ROOT/'host_probe.py')],RUN/'windows-probe.jsonl')
 stats=Stream(['docker','stats','--format','{{json .}}',*SOURCES],RUN/'docker-stats.jsonl')
 ps=Stream(['pwsh','-NoProfile','-File',str(ROOT/'host_metrics.ps1')],RUN/'host-metrics.jsonl')
 result={'scope':'Docker Desktop logical hosts, one WSL VM and PC; C and D are distinct physical NVMe devices','source_cpu':['0','1'],'capture_cpu':'2,3','loadgen_cpu':'6,7','offered_tps_per_source':{'linux':180,'windows':20},'baseline_seconds':BASELINE,'minimum_load_seconds':WINDOW,'image':IMAGE,'runs':[]}
 if (RUN/'measurements.json').exists():result=json.loads((RUN/'measurements.json').read_text())
 try:
  time.sleep(5)
  clock0=time.time();vm=float(call(['docker','exec','eidos-isolation-load','/usr/bin/python3','-c','import time; print(time.time())']));clock1=time.time();offset=vm-(clock0+clock1)/2;CLOCK_OFFSET=offset;result.setdefault('resume_clocks',[]).append({'offset_s':offset,'uncertainty_s':(clock1-clock0)/2})
  assert abs(offset)<1,'unhandled VM clock skew'
  cases=[
   ('query_only','query','C:',None,5000,100),
   ('capture_only','capture','C:',None,5000,100),
   ('offline_shared',None,'C:','0,1',None,None),
   ('offline_cpu',None,'C:','4,5',None,None),
   ('offline_disk',None,'D:','0,1',None,None),
   ('offline_split',None,'D:','4,5',None,None),
   ('full_split','capture','D:','4,5',5000,100),
   ('budget_split','capture','D:','4,5',100,200)]
  if os.getenv('EIDOS_CASES')=='budget_safe':cases.append(('budget_safe','capture','D:','4,5',100,200))
  allowed=set(os.getenv('EIDOS_CASES','').split(','));completed={(r['label'],r['rep']) for r in result['runs']}
  for rep in range(3):
   order=cases if rep==0 else (list(reversed(cases)) if rep==1 else cases[3:]+cases[:3])
   for label,mode,drive,cpu,batch,cool in order:
    if label not in allowed or (label,rep) in completed:continue
    phase=f'{label}-{rep}';base=(RUN if drive=='C:' else OTHER/'runs'/STAMP)/phase;base.mkdir(parents=True)
    provision(base,phase)
    time.sleep(3);baseline_start=time.time();time.sleep(BASELINE);baseline_end=time.time()
    before=snapshot();start=time.time();children=[]
    if mode:children+=capture(base,mode,batch,cool,'eidos-iso-'+phase)
    if cpu:children.append(worker(base,cpu,'eidos-iso-'+phase+'-compute'))
    until=time.monotonic()+180
    while time.time()-start<WINDOW or any(p.poll() is None for p,_,_,_ in children):
     if time.monotonic()>until:raise TimeoutError(phase)
     time.sleep(.2)
    end=time.time()
    for p,f,d,name in children:f.close();assert p.returncode==0,(phase,name,p.returncode,(d/('container.log' if 'compute' in name else 'events.log')).read_text())
    time.sleep(1);after=snapshot()
    native=summaries(ops,host,start+offset,end+offset)
    baseline=summaries(ops,host,baseline_start+offset,baseline_end+offset)
    # Clock alignment uncertainty is <1s; all requests use their local monotonic latency.
    gates={}
    for port,v in native.items():
     gates[port]={}
     for cohort in ['linux','windows']:
      b=baseline[port][cohort]['p99_ms'];limit=max(b*1.1,b+5)
      gates[port][cohort]={'limit_p99_ms':limit,'pass':v[cohort]['p99_ms']<=limit}
    r={'persistent_roles':True,'clock_offset_s':offset,'sort_memory':os.getenv('EIDOS_SORT_MEMORY','64MB'),'path':str(base),'label':label,'rep':rep,'start_utc':start,'end_utc':end,'baseline_start_utc':baseline_start,'baseline_end_utc':baseline_end,'drive':drive,'compute_cpu':cpu,'capture_mode':mode,'batch':batch,'cooldown_ms':cool,'baseline':baseline,'operational':native,'gate':gates,'operational_pass':all(x['pass'] for p in gates.values() for x in p.values()) and all(not v['linux_errors'] and not v['windows_errors'] for v in native.values()),'delta':delta(before,after),'validation':{}}
    if mode=='capture':
     for i,port in enumerate([55440,55441]):r['validation'][str(port)]=validate_prefix(base/f'capture{i+1}',port)
    if cpu:
     d=base/'compute';wr=json.loads((d/'worker-result.json').read_text());assert wr['exit_codes']==[0,0,0];r['worker']=wr
     jr=json.loads((d/'job/result.json').read_text());r['result']=jr
     with open(d/'job/output.csv','rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==jr['sha']=="0fa015846d3df5613abfef6adaffcd0a2284951c4ee87220638a84a835ce9d5d"
     for which in ['join','sort']:
      prof=json.loads((d/f'job/{which}-profile.json').read_text());r[which+'_spill_mib']=prof['system_peak_temp_dir_size']/2**20
     r['active_operational']=summaries(ops,host,wr['started_utc'],wr['ended_utc'])
     assert r['sort_spill_mib']>0
     cleanup_heavy(d)
    result['runs'].append(r);(RUN/'measurements.json').write_text(json.dumps(result,indent=2));print(json.dumps({'phase':phase,'seconds':end-start,'pass':r['operational_pass'],'p99':{p:{c:v[c]['p99_ms'] for c in ['linux','windows']} for p,v in native.items()},'queries':{p:v['capture_queries']['calls'] for p,v in r['delta'].items()}}),flush=True)
    for _,_,_,name in children:subprocess.run(['docker','rm','-f',name],check=True,stdout=subprocess.DEVNULL)
 finally:
  subprocess.run(['docker','stop','eidos-isolation-load'],stdout=subprocess.DEVNULL)
  ops.p.wait(timeout=20);ops.close()
  host.p.kill();host.p.wait();host.close()
  for s in [stats,ps]:s.p.kill();s.p.wait();s.close()
  (RUN/'measurements.json').write_text(json.dumps(result,indent=2))
 print(str(RUN),flush=True)
if __name__=='__main__':main()

