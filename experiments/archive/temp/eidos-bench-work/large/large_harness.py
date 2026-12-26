import multiprocessing
import os,sys,time,json,math,threading,subprocess,sqlite3,hashlib,statistics,ctypes,shutil,random,gzip
from pathlib import Path
import psutil,psycopg
import harness as h
ROOT=Path(__file__).parent;RUN=ROOT/'runs'/time.strftime('%Y%m%d-%H%M%S');RUN.mkdir(exist_ok=True)
N=2000000;BATCH=5000;DUCK=ROOT.parent/'duckdb-cli/duckdb.exe';CONTAINERS=['eidos-join-a-20261017','eidos-join-b-20261017'];PORTS=[55440,55441]
SLA95=20.;SLA99=50.
h.k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32];h.k.OpenProcess.restype=ctypes.c_void_p
def exe(lang):return str(ROOT/('bin-cs/eidos-cs.exe' if lang=='cs' else 'bin-go/eidos-go.exe'))
def connstr(port,lang):
 return f'Host=127.0.0.1;Port={port};Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false;Application Name=eidos-{lang}' if lang=='cs' else f'postgres://postgres:eidos-bench-only@127.0.0.1:{port}/eidosbench?sslmode=disable&application_name=eidos-{lang}'
def denv(port,lang,historical=False,pause=None):
 e=h.noenv();e['EIDOS_SOURCE_MUTEX']=f'Local\\EidosJoin-{port}';e['EIDOS_PG']=connstr(port,lang);e['EIDOS_READ_DELAY_MS']='30' if historical else '2';e['EIDOS_HISTORICAL']='1' if historical else '0'
 if pause:e['EIDOS_PAUSE_FILE']=str(pause)
 return e
def pct(x,p):
 if not x:return None
 return sorted(x)[min(len(x)-1,int((len(x)-1)*p))]
class OpsThreads:
 def __init__(self):
  self.stop=threading.Event();self.samples=[];self.errors=[];self.lock=threading.Lock();self.threads=[]
  for port in PORTS:
   for client in range(4):
    t=threading.Thread(target=self.loop,args=(port,client),daemon=True);t.start();self.threads.append(t)
 def loop(self,port,client):
  rng=random.Random(port+client)
  try:
   with psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',autocommit=True,connect_timeout=5,application_name='eidos-operational') as conn:
    deadline=time.perf_counter()
    while not self.stop.is_set():
     now=time.perf_counter()
     if now<deadline:self.stop.wait(deadline-now)
     if self.stop.is_set():break
     start=time.perf_counter();lag=max(0,start-deadline)*1000
     try:
      conn.execute('UPDATE operational SET balance=balance+1 WHERE id=%s RETURNING balance',(rng.randrange(1,100001),)).fetchone();ms=(time.perf_counter()-start)*1000
      with self.lock:self.samples.append((time.time(),port,ms,lag))
     except Exception as e:
      with self.lock:self.errors.append((time.time(),port,str(e)))
     deadline+=.02 # Fixed offered rate 50 TPS/client, 200 TPS/source.
     if time.perf_counter()-deadline>1:deadline=time.perf_counter()
  except Exception as e:
   with self.lock:self.errors.append((time.time(),port,str(e)))
 def end(self):
  self.stop.set()
  for t in self.threads:t.join(10)
 def summary(self,start=0):
  with self.lock:s=[x for x in self.samples if x[0]>=start];errors=[x for x in self.errors if x[0]>=start]
  r={}
  for port in PORTS:
   a=[x for x in s if x[1]==port];lat=[x[2] for x in a];lag=[x[3] for x in a];r[str(port)]={'n':len(a),'p50_ms':pct(lat,.5),'p95_ms':pct(lat,.95),'p99_ms':pct(lat,.99),'max_ms':max(lat) if lat else None,'schedule_lag_p95_ms':pct(lag,.95),'errors':sum(x[1]==port for x in errors)}
  return r
def ops_process(queue,stop):
 ops=OpsThreads();sent=0;errors=0
 while not stop.wait(.2):
  with ops.lock:s=ops.samples[sent:];e=ops.errors[errors:];sent=len(ops.samples);errors=len(ops.errors)
  queue.put((s,e))
 ops.end()
 with ops.lock:queue.put((ops.samples[sent:],ops.errors[errors:]))
class Ops:
 def __init__(self):
  ctx=multiprocessing.get_context('spawn');self.queue=ctx.Queue();self.stop=ctx.Event();self.samples=[];self.errors=[];self.lock=threading.Lock();self.p=ctx.Process(target=ops_process,args=(self.queue,self.stop));self.p.start();self.reader=threading.Thread(target=self.read,daemon=True);self.reader.start()
 def read(self):
  import queue
  while self.p.is_alive() or not self.queue.empty():
   try:s,e=self.queue.get(timeout=.1)
   except queue.Empty:continue
   with self.lock:self.samples.extend(s);self.errors.extend(e)
 def summary(self,start=0):
  return OpsThreads.summary(self,start)
 def age(self):
  with self.lock:return time.time()-self.samples[-1][0] if self.samples else 99
 def end(self):
  self.stop.set();self.p.join(15);self.reader.join(5)
class Meter:
 def __init__(self):self.handles={};self.peak=0;self.peaks={};self.temp_peak=0
 def sample(self,children,spill=None):
  rss=0
  for role,c in children:
   try:plist=[c.proc]+c.proc.children(recursive=True)
   except psutil.NoSuchProcess:plist=[]
   for p in plist:
    try:
     if p.pid not in self.handles:
      ph=h.k.OpenProcess(0x1000,False,p.pid)
      if ph:self.handles[p.pid]=(role,ph)
     m=p.memory_info().rss;rss+=m;self.peaks[role]=max(self.peaks.get(role,0),m)
    except (psutil.NoSuchProcess,psutil.AccessDenied):pass
  self.peak=max(self.peak,rss)
  if spill:
   try:self.temp_peak=max(self.temp_peak,sum(p.stat().st_size for p in Path(spill).glob('*') if p.is_file()))
   except FileNotFoundError:pass
 def finish(self):
  totals={}
  for role,ph in self.handles.values():
   a,b,c,d=h.FT(),h.FT(),h.FT(),h.FT()
   if h.k.GetProcessTimes(ph,ctypes.byref(a),ctypes.byref(b),ctypes.byref(c),ctypes.byref(d)):totals[role]=totals.get(role,0)+((c.high<<32)+c.low+(d.high<<32)+d.low)/1e7
   h.k.CloseHandle(ph)
  return {'cpu_s_by_role':totals,'cpu_s':sum(totals.values()),'peak_combined_rss_mib':self.peak/2**20,'peak_individual_rss_mib_by_role':{a:b/2**20 for a,b in self.peaks.items()},'sampled_spill_peak_mib':self.temp_peak/2**20}
def sql(dir,memory='64MB',tempmax='4GB'):
 def path(p):return str(p).replace('\\','/').replace("'","''")
 scan=lambda i:f"read_csv('{path(dir/f'source{i}.csv')}',header=false,columns={{'id':'BIGINT','station_id':'INTEGER','raw_value':'INTEGER'}},buffer_size=1048576,parallel=false,max_line_size=4096)"
 return f"""SET memory_limit='{memory}'; SET threads=2; SET preserve_insertion_order=false; SET temp_directory='{path(dir/'spill')}'; SET max_temp_directory_size='{tempmax}';
PRAGMA enable_profiling='json'; SET profiling_output='{path(dir/'join-profile.json')}';
ATTACH '{path(dir/'join.duckdb')}' AS work;
CREATE TABLE work.joined AS SELECT a.id,a.station_id,(a.raw_value::BIGINT+b.raw_value)*10-25 AS v,repeat(md5(b.id::VARCHAR),4) AS tag FROM {scan(1)} a JOIN {scan(2)} b ON a.id=b.id;
SET memory_limit='128MB'; SET profiling_output='{path(dir/'sort-profile.json')}';
COPY (SELECT * FROM work.joined ORDER BY md5(id::VARCHAR),id) TO '{path(dir/'output.csv.part')}' (HEADER false);
"""
def init():
 for container,port in zip(CONTAINERS,PORTS):
  for _ in range(30):
   x=subprocess.run(['docker','exec',container,'pg_isready','-U','postgres'],capture_output=True)
   if x.returncode==0:break
   time.sleep(1)
  q=f"""DROP TABLE IF EXISTS source_records,historical_records,operational;
CREATE TABLE source_records(id bigint PRIMARY KEY,station_id integer NOT NULL,raw_value integer NOT NULL);
INSERT INTO source_records SELECT i,i%97,(i+{port%10})%10000 FROM generate_series(1,{N}) i;
CREATE TABLE historical_records (LIKE source_records INCLUDING ALL);
INSERT INTO historical_records SELECT i,i%97,(i+{port%10})%10000 FROM generate_series(1,{N}) i;
CREATE TABLE operational(id integer PRIMARY KEY,balance bigint NOT NULL);
INSERT INTO operational SELECT i,0 FROM generate_series(1,100000) i;
ANALYZE;"""
  subprocess.run(['docker','exec',container,'psql','-U','postgres','-d','eidosbench','-v','ON_ERROR_STOP=1','-c',q],check=True,stdout=subprocess.DEVNULL)
def verify_store(path,port):
 db=sqlite3.connect(path);hasher=hashlib.sha256();n=0
 for payload,sha,rows in db.execute('SELECT payload,sha,n FROM batches ORDER BY id'):
  assert hashlib.sha256(payload).hexdigest()==sha;hasher.update(payload);n+=rows
 assert n==N;assert db.execute('SELECT position FROM cursor').fetchone()[0]==N;assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';db.close()
 expected=hashlib.sha256()
 for i in range(1,N+1):expected.update(f'{i},{i%97},{(i+port%10)%10000}\n'.encode())
 assert expected.hexdigest()==hasher.hexdigest()
 return {'rows':n,'sha':hasher.hexdigest(),'cursor':N}
def profile(path):
 if not path.exists():return None
 p=json.loads(path.read_text());return {'latency_s':p.get('latency'),'peak_buffer_mib':p.get('system_peak_buffer_memory',0)/2**20,'peak_temp_mib':p.get('system_peak_temp_dir_size',0)/2**20,'rows_returned':p.get('rows_returned'),'operators':list_ops(p)}
def list_ops(p):
 r=[]
 if p.get('operator_name'):r.append({'name':p['operator_name'],'cardinality':p.get('operator_cardinality'),'extra':p.get('extra_info')})
 for c in p.get('children',[]):r+=list_ops(c)
 return r
def scenario(lang,combined,rep,ops):
 name=f'{lang}-{"combined" if combined else "foreground"}-{rep}';d=RUN/name;d.mkdir();pause=d/'pause';children=[];meter=Meter();start=time.perf_counter();started=time.time();transitions=[];paused=False;healthy=None;pause_seconds=0;pause_start=None
 for i,port in enumerate(PORTS):
  c=h.Child([exe(lang),'collect','db','unused',str(d/f'source{i+1}.sqlite'),str(BATCH),str(N)],denv(port,lang,pause=pause if combined else None));children.append((f'live{i}',c))
 if combined:
  for i,port in enumerate(PORTS):
   c=h.Child([exe(lang),'collect','db','unused',str(d/f'backfill{i+1}.sqlite'),str(BATCH),str(N)],denv(port,lang,True,pause));children.append((f'backfill{i}',c))
 job=None;compstarted=False;until=time.monotonic()+180;sample=0;failure=None
 try:
  while True:
   if time.monotonic()>until:raise TimeoutError(name)
   if job is None and all(c.p.poll() is not None for role,c in children if role.startswith('live')):
    if any(c.p.returncode for role,c in children if role.startswith('live')):raise RuntimeError([(role,c.err) for role,c in children])
    work=d/'join';work.mkdir();(work/'query.sql').write_text(sql(work));job=h.Child([exe(lang),'join',str(d/'source1.sqlite'),str(d/'source2.sqlite'),str(work),str(DUCK)],h.noenv(),True,1024,1000);children.append(('join',job))
    if combined:
     for i in range(2):
      e=h.noenv();e['EIDOS_PAUSE_FILE']=str(pause);c=h.Child([exe(lang),'compact',str(d/f'source{i+1}.sqlite'),str(d/f'source{i+1}.gz')],e,True,256,500);children.append((f'compact{i}',c))
     compstarted=True
   if combined and sample%25==0:
    recent=ops.summary(time.time()-1);bad=ops.age()>1 or any(s['errors'] or (s['n']>=20 and s['p95_ms']>SLA95) for s in recent.values())
    if bad:
     healthy=None
     if not paused:pause.touch();paused=True;pause_start=time.perf_counter();transitions.append({'at_s':time.perf_counter()-start,'state':'PAUSED'})
    elif paused:
     healthy=healthy or time.perf_counter()
     if time.perf_counter()-healthy>=2:
      pause.unlink(missing_ok=True);paused=False;pause_seconds+=time.perf_counter()-pause_start;transitions.append({'at_s':time.perf_counter()-start,'state':'NORMAL'});healthy=None
   meter.sample(children,d/'join/spill');sample+=1
   if job and all(c.p.poll() is not None for _,c in children):break
   time.sleep(.02)
  if any(c.p.returncode for _,c in children):failure=[{'role':role,'exit':c.p.returncode,'stderr':c.err} for role,c in children if c.p.returncode]
  wall=time.perf_counter()-start;metrics=meter.finish()
  for role,c in children:(d/(role+'-events.json')).write_text(json.dumps(c.events,indent=2))
  operational=ops.summary(started)
  stores=[verify_store(d/f'source{i+1}.sqlite',port) for i,port in enumerate(PORTS)]
  if combined:
   bf=[verify_store(d/f'backfill{i+1}.sqlite',port) for i,port in enumerate(PORTS)]
   for i in range(2):
    manifest=json.loads((d/f'source{i+1}.gz.json').read_text());assert manifest['sha']==stores[i]['sha'];assert manifest['rows']==N
   compact=[next(e for e in c.events if e['type']=='compact_done') for role,c in children if role.startswith('compact')]
  else:bf=[];compact=[]
  output=d/'join/output.csv';sha=hashlib.file_digest(open(output,'rb'),'sha256').hexdigest() if output.exists() else None
  # Streaming output semantic check, independent of DuckDB.
  rows=0;seen=bytearray(N+1);sumv=0
  if output.exists():
   with open(output,'rb') as f:
    for line in f:
     p=line.rstrip(b'\n\r').split(b',');i=int(p[0]);assert 1<=i<=N and seen[i]==0;seen[i]=1
     expected=((i+PORTS[0]%10)%10000+(i+PORTS[1]%10)%10000)*10-25
     assert int(p[1])==i%97 and int(p[2])==expected and p[3]==(hashlib.md5(str(i).encode()).hexdigest()*4).encode();rows+=1;sumv+=int(p[2])
   assert rows==N
  result={'started_utc':started,'ended_utc':started+wall,'name':name,'lang':lang,'combined':combined,'rep':rep,'wall_s':wall,**metrics,'operational':operational,'sla_met':all(x['p95_ms'] is not None and x['p95_ms']<=SLA95 and x['p99_ms']<=SLA99 and x['errors']==0 for x in operational.values()),'governor_transitions':transitions,'failure':failure,'live_stores':stores,'backfill_stores':bf,'compaction':compact,'join_profile':profile(d/'join/join-profile.json'),'sort_profile':profile(d/'join/sort-profile.json'),'output':{'rows':rows,'sha':sha,'sum_v':sumv,'bytes':output.stat().st_size if output.exists() else 0}}
  return result
 finally:
  pause.unlink(missing_ok=True)
  for _,c in children:c.close()
def main():
 result={'environment':{'rows_per_db':N,'historical_rows_per_db':N,'batch':BATCH,'source_instances':2,'source_cpu_each':1,'source_memory_mib_each':768,'source_offered_tps_each':200,'engine':'DuckDB v1.5.6','join_memory':'64MB','sort_memory':'128MB','engine_threads':2,'worker_process_memory_mib':1024,'worker_cpu_host_percent':10,'compactor_process_memory_mib':256,'compactor_cpu_host_percent':5,'sla_p95_ms':SLA95,'sla_p99_ms':SLA99,'source_active_query_limit_each':1,'scope':'synthetic single-host two PostgreSQL instances; common Python governor'},'baselines':[],'runs':[]}
 ops=Ops()
 try:
  for rep in range(3):
   begin=time.time();time.sleep(20);baseline=ops.summary(begin);result['baselines'].append(baseline);print(json.dumps({'baseline':rep,'stats':baseline}),flush=True)
   for combined in [False,True]:
    for lang in (['cs','go'] if rep%2==0 else ['go','cs']):
     r=scenario(lang,combined,rep,ops);result['runs'].append(r);print(json.dumps(r),flush=True);(RUN/'measurements.json').write_text(json.dumps(result,indent=2))
 finally:
  ops.end();(RUN/'operational-samples.json').write_text(json.dumps({'columns':['utc','port','latency_ms','schedule_lag_ms'],'samples':ops.samples,'errors':ops.errors}));(RUN/'measurements.json').write_text(json.dumps(result,indent=2))
 print(str(RUN),flush=True)
if __name__=='__main__':main()

