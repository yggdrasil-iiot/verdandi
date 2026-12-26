import os,sys,time,json,threading,queue,subprocess,ctypes,sqlite3,hashlib,statistics,platform
from pathlib import Path
import psutil
from ctypes import wintypes as W
ROOT=Path(__file__).parent; N=300000; BATCH=1000
RUNS=ROOT/'runs'/time.strftime('%Y%m%d-%H%M%S');RUNS.mkdir(parents=True,exist_ok=True)
SQLITE=ROOT/'sqlite3.dll'
k=ctypes.WinDLL('kernel32',use_last_error=True)
k.CreateJobObjectW.restype=W.HANDLE
k.AssignProcessToJobObject.argtypes=[W.HANDLE,W.HANDLE]
k.SetInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD]
k.CloseHandle.argtypes=[W.HANDLE]
class BASIC(ctypes.Structure):
 _fields_=[('a',ctypes.c_longlong),('b',ctypes.c_longlong),('flags',W.DWORD),('minws',ctypes.c_size_t),('maxws',ctypes.c_size_t),('active',W.DWORD),('affinity',ctypes.c_size_t),('priority',W.DWORD),('scheduling',W.DWORD)]
class IO(ctypes.Structure):
 _fields_=[(x,ctypes.c_ulonglong) for x in ['r','w','o','rb','wb','ob']]
class EXT(ctypes.Structure):
 _fields_=[('basic',BASIC),('io',IO),('processmem',ctypes.c_size_t),('jobmem',ctypes.c_size_t),('peakprocess',ctypes.c_size_t),('peakjob',ctypes.c_size_t)]
class CPU(ctypes.Structure):
 _fields_=[('flags',W.DWORD),('rate',W.DWORD)]
class FT(ctypes.Structure):
 _fields_=[('low',W.DWORD),('high',W.DWORD)]
k.GetProcessTimes.argtypes=[W.HANDLE,ctypes.POINTER(FT),ctypes.POINTER(FT),ctypes.POINTER(FT),ctypes.POINTER(FT)]
nt=ctypes.WinDLL('ntdll');nt.NtResumeProcess.argtypes=[W.HANDLE]
def cpu_seconds(p):
 a,b,c,d=FT(),FT(),FT(),FT()
 if not k.GetProcessTimes(W.HANDLE(int(p._handle)),ctypes.byref(a),ctypes.byref(b),ctypes.byref(c),ctypes.byref(d)):raise ctypes.WinError(ctypes.get_last_error())
 return ((c.high<<32)+c.low+(d.high<<32)+d.low)/1e7
class Child:
 def __init__(self,args,env=None,limit=False,mem=256,rate=500):
  self.q=queue.Queue();self.events=[];self.err=[];self.job=None
  self.p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',env=env,creationflags=4 if limit else 0)
  if limit:
   self.job=k.CreateJobObjectW(None,None);x=EXT();x.basic.flags=0x2000|0x100;x.processmem=mem*1024*1024
   if not k.SetInformationJobObject(self.job,9,ctypes.byref(x),ctypes.sizeof(x)):raise ctypes.WinError(ctypes.get_last_error())
   c=CPU(1|4,rate)
   if not k.SetInformationJobObject(self.job,15,ctypes.byref(c),ctypes.sizeof(c)):raise ctypes.WinError(ctypes.get_last_error())
   if not k.AssignProcessToJobObject(self.job,W.HANDLE(int(self.p._handle))):raise ctypes.WinError(ctypes.get_last_error())
   if nt.NtResumeProcess(W.HANDLE(int(self.p._handle)))!=0:raise RuntimeError('resume')
  self.proc=psutil.Process(self.p.pid)
  threading.Thread(target=self.reader,daemon=True).start()
  threading.Thread(target=lambda:self.err.extend(self.p.stderr.readlines()),daemon=True).start()
 def reader(self):
  for line in self.p.stdout:
   try:e=json.loads(line);self.events.append(e);self.q.put(e)
   except Exception:self.err.append(line)
 def wait_event(self,kind,timeout=60):
  until=time.monotonic()+timeout
  while time.monotonic()<until:
   try:e=self.q.get(timeout=.1)
   except queue.Empty:
    if self.p.poll() is not None:raise RuntimeError(str(self.err)+' exit '+str(self.p.returncode))
    continue
   if e['type']==kind:return e
  raise TimeoutError(kind)
 def close(self):
  if self.p.poll() is None:self.p.kill();self.p.wait()
  if self.job:k.CloseHandle(self.job);self.job=None
def exe(lang):return str(ROOT/('bin-cs/eidos-cs.exe' if lang=='cs' else 'bin-go/eidos-go.exe'))
def env(lang,fault=False):
 e=os.environ.copy();e['EIDOS_PG']='Host=127.0.0.1;Port=55439;Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false' if lang=='cs' else 'postgres://postgres:eidos-bench-only@127.0.0.1:55439/eidosbench?sslmode=disable'
 if fault:e['EIDOS_FAULT_BATCH']='20'
 else:e.pop('EIDOS_FAULT_BATCH',None)
 return e
def noenv():
 e=os.environ.copy();e.pop('EIDOS_PG',None);e.pop('EIDOS_FAULT_BATCH',None);return e
def collector(lang,mode,path,fault=False):return Child([exe(lang),'collect',mode,str(ROOT/'input.csv'),str(path),str(BATCH),str(N)],env(lang,fault))
def worker(lang,path):return Child([exe(lang),'worker',str(path),'0'],noenv(),True)
def init_fixture():
 with open(ROOT/'input.csv','w',newline='',encoding='utf8') as f:
  for i in range(1,N+1):f.write(f'{i},{i%97},{i%10000}\n')
 sql=f"DROP TABLE IF EXISTS source_records; CREATE TABLE source_records(id bigint PRIMARY KEY,station_id integer NOT NULL,raw_value integer NOT NULL); INSERT INTO source_records SELECT i,i%97,i%10000 FROM generate_series(1,{N}) i; ANALYZE source_records;"
 subprocess.run(['docker','exec','eidos-language-bench-20261017','psql','-U','postgres','-d','eidosbench','-v','ON_ERROR_STOP=1','-c',sql],check=True,stdout=subprocess.DEVNULL)
def validate(path,mode,results=True):
 db=sqlite3.connect(path);raw=hashlib.sha256();out=hashlib.sha256();count=0
 for payload,sha,n in db.execute('SELECT payload,sha,n FROM batches ORDER BY id'):
  assert hashlib.sha256(payload).hexdigest()==sha;raw.update(payload);count+=n
 assert count==N and raw.hexdigest()==hashlib.sha256((ROOT/'input.csv').read_bytes()).hexdigest()
 pos=db.execute('SELECT position FROM cursor').fetchone()[0];assert pos==(N if mode=='db' else (ROOT/'input.csv').stat().st_size)
 if results:
  count=0
  for payload,sha,n in db.execute('SELECT payload,sha,n FROM results ORDER BY batch_id'):
   assert hashlib.sha256(payload).hexdigest()==sha;out.update(payload);count+=n
  expected=hashlib.sha256()
  for i in range(1,N+1):expected.update(f'{i},{i%97},{(i%10000)*10-25}\n'.encode())
  assert count==N and out.hexdigest()==expected.hexdigest()
 assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok';db.close()
 return {'rows':N,'raw_sha':raw.hexdigest(),'output_sha':out.hexdigest() if results else None,'cursor':pos,'integrity':'ok'}
def bench(lang,mode,rep):
 path=RUNS/f'{lang}-{mode}-{rep}.sqlite';t=time.perf_counter();c=collector(lang,mode,path);ready=c.wait_event('ready');startup=time.perf_counter()-t;w=worker(lang,path)
 peak=0;peaks={};until=time.monotonic()+120
 while c.p.poll() is None or w.p.poll() is None:
  if time.monotonic()>until:raise TimeoutError('bench')
  rss=0
  for name,p in [('collector',c),('worker',w)]:
   try:m=p.proc.memory_info().rss;rss+=m;peaks[name]=max(peaks.get(name,0),m)
   except psutil.NoSuchProcess:pass
  peak=max(peak,rss)
  if c.p.poll() is not None:
   if c.p.returncode:raise RuntimeError(c.err)
   Path(str(path)+'.stop').touch()
  time.sleep(.02)
 elapsed=time.perf_counter()-t
 time.sleep(.05)
 if w.p.returncode:raise RuntimeError(w.err)
 cpuc=cpu_seconds(c.p);cpuw=cpu_seconds(w.p)
 done=next(x for x in c.events if x['type']=='done');commits=[x for x in c.events if x['type']=='commit']
 db=sqlite3.connect(path);obs=dict(db.execute('SELECT id,observed_us FROM batches'));db.close()
 delays=[(x['done_us']-obs[x['batch']])/1000 for x in w.events if x['type']=='worker_commit'];assert len(delays)==N//BATCH
 def pct(xs,p):return sorted(xs)[min(len(xs)-1,int((len(xs)-1)*p))]
 result={'lang':lang,'mode':mode,'rep':rep,'wall_s':elapsed,'startup_to_ready_ms':startup*1000,'capture_ms':done['elapsed_ms'],'rows_s':N/elapsed,'cpu_s':cpuc+cpuw,'collector_cpu_s':cpuc,'worker_cpu_s':cpuw,'peak_combined_rss_mib':peak/1048576,'peak_rss_mib':{a:b/1048576 for a,b in peaks.items()},'batch_read_p95_ms':pct([x['read_ms'] for x in commits],.95),'batch_commit_p95_ms':pct([x['commit_ms'] for x in commits],.95),'batch_e2e_p50_ms':pct(delays,.5),'batch_e2e_p95_ms':pct(delays,.95),'validation':validate(path,mode)}
 c.close();w.close();return result
def recovery(lang,mode):
 path=RUNS/f'{lang}-{mode}-recovery.sqlite';c=collector(lang,mode,path,True);c.wait_event('fault_window');c.close()
 db=sqlite3.connect(path);before=db.execute('SELECT position FROM cursor').fetchone()[0];n=db.execute('SELECT sum(n) FROM batches').fetchone()[0];db.close();assert n==19000
 t=time.perf_counter();c=collector(lang,mode,path);e=c.wait_event('ready');assert e['position']==before;c.wait_event('done');c.p.wait(timeout=60);assert c.p.returncode==0;c.close();capture_resume=time.perf_counter()-t;validate(path,mode,False)
 # Worker dies after a durable output ack; replay while PostgreSQL is actually stopped.
 w=worker(lang,path);w.wait_event('worker_commit');w.close()
 db=sqlite3.connect(path);donebefore=db.execute('SELECT count(*) FROM results').fetchone()[0];db.close()
 subprocess.run(['docker','stop','eidos-language-bench-20261017'],check=True,stdout=subprocess.DEVNULL)
 try:
  Path(str(path)+'.stop').touch();t=time.perf_counter();w=worker(lang,path);w.p.wait(timeout=60);replay=time.perf_counter()-t;assert w.p.returncode==0,w.err;w.close();v=validate(path,mode)
 finally:subprocess.run(['docker','start','eidos-language-bench-20261017'],check=True,stdout=subprocess.DEVNULL)
 return {'lang':lang,'mode':mode,'uncommitted_batch_killed':20,'retained_rows':n,'resume_position':before,'capture_resume_s':capture_resume,'outputs_before_worker_kill':donebefore,'worker_replay_source_offline_s':replay,'validation':v}
def isolation(lang):
 # Collector continues capture while a separately limited malicious/faulty child runs.
 path=RUNS/f'{lang}-isolation.sqlite';c=collector(lang,'file',path);c.wait_event('ready');hog=Child([exe(lang),'hog'],noenv(),True,128,500)
 peak=0;t=time.perf_counter()
 while hog.p.poll() is None and time.perf_counter()-t<15:
  try:peak=max(peak,hog.proc.memory_info().rss)
  except psutil.NoSuchProcess:pass
  time.sleep(.02)
 natural=hog.p.poll() is not None;exitcode=hog.p.poll();hog.close();c.wait_event('done');c.p.wait();assert c.p.returncode==0;v=validate(path,'file',False);c.close()
 spin=Child([exe(lang),'spin'],noenv(),True,128,100);t=time.perf_counter();time.sleep(5);cp=cpu_seconds(spin.p);wall=time.perf_counter()-t;alive=spin.p.poll() is None;spin.close()
 return {'lang':lang,'memory_limit_mib':128,'hog_failed_within_15s':natural,'hog_exit':exitcode,'hog_peak_sampled_rss_mib':peak/1048576,'collector_completed':True,'spin_cpu_cap_host_percent':1,'spin_cpu_s':cp,'spin_wall_s':wall,'spin_alive_before_supervisor_kill':alive,'host_logical_cpus':os.cpu_count(),'validation':v}
def main():
 results={'environment':{'platform':platform.platform(),'logical_cpus':os.cpu_count(),'ram_gib':psutil.virtual_memory().total/2**30,'rows':N,'batch_rows':BATCH,'validation_sqlite':sqlite3.sqlite_version,'prototype_sqlite':'3.53.1','worker_process_memory_limit_mib':256,'worker_cpu_host_cap_percent':5,'sample_ms':20},'benchmarks':[],'recovery':[],'isolation':[]}
 init_fixture()
 for rep in range(3):
  for mode in ['file','db']:
   for lang in (['cs','go'] if rep%2==0 else ['go','cs']):
    r=bench(lang,mode,rep);results['benchmarks'].append(r);print(json.dumps(r),flush=True);(ROOT/'measurements.json').write_text(json.dumps(results,indent=2))
 for lang in ['cs','go']:
  for mode in ['file','db']:
   r=recovery(lang,mode);results['recovery'].append(r);print(json.dumps(r),flush=True);(ROOT/'measurements.json').write_text(json.dumps(results,indent=2))
  r=isolation(lang);results['isolation'].append(r);print(json.dumps(r),flush=True);(ROOT/'measurements.json').write_text(json.dumps(results,indent=2))
if __name__=='__main__':main()

