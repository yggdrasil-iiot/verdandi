import os,time,json,subprocess,threading,psutil,sqlite3,hashlib,ctypes,random,sys,statistics
from pathlib import Path
R=Path(__file__).parent;D=Path(r'D:\Eidos-Runtime-Compare-20261018');RUN=R/'runs';RUN.mkdir(exist_ok=True)
CPUSET=psutil.Process().cpu_affinity()[-2:]
class BASIC(ctypes.Structure):
 _fields_=[('a',ctypes.c_longlong),('b',ctypes.c_longlong),('flags',ctypes.c_ulong),('min',ctypes.c_size_t),('max',ctypes.c_size_t),('active',ctypes.c_ulong),('affinity',ctypes.c_size_t),('priority',ctypes.c_ulong),('sched',ctypes.c_ulong)]
class IO(ctypes.Structure):_fields_=[(x,ctypes.c_ulonglong) for x in ['a','b','c','d','e','f']]
class EXT(ctypes.Structure):_fields_=[('basic',BASIC),('io',IO),('processmem',ctypes.c_size_t),('jobmem',ctypes.c_size_t),('peakproc',ctypes.c_size_t),('peakjob',ctypes.c_size_t)]
k=ctypes.WinDLL('kernel32',use_last_error=True);k.CreateJobObjectW.restype=ctypes.c_void_p;k.CreateJobObjectW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p];k.SetInformationJobObject.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_ulong];k.AssignProcessToJobObject.argtypes=[ctypes.c_void_p,ctypes.c_void_p];k.CloseHandle.argtypes=[ctypes.c_void_p];k.GetProcessTimes.argtypes=[ctypes.c_void_p]+[ctypes.POINTER(ctypes.c_ulonglong)]*4
def snap():
 out={}
 for p in psutil.process_iter(['pid','name','cpu_times','io_counters']):
  try:
   x=p.info;c=x['cpu_times'];io=x['io_counters'];out[p.pid]={'name':x['name'],'cpu':c.user+c.system,'read':io.read_bytes,'write':io.write_bytes}
  except (psutil.Error,TypeError):pass
 return out
def run(lang,mode,size,n,rep,track=True,variant='default',fault=False,resume_store=None):
 label=f'{mode}-b{size}-n{n}-{lang}-{variant}-t{int(track)}-r{rep}';rd=RUN/label;rd.mkdir(exist_ok=False)
 store=Path(resume_store) if resume_store else D/(label+'.sqlite');fixture=D/f'source-{n}.csv'
 if mode=='file' and not fixture.exists():
  with fixture.open('w',newline='\n') as f:
   for i in range(1,n+1):f.write(f'{i},{i%97},{i%10000}\n')
 exe={'go':R/'eidos-go.exe','cs':R/'bin-cs/eidos-cs.exe','rust':R/'eidos-rust.exe'}[lang]
 if not track and lang=='go':exe=R/'eidos-go-control.exe'
 if not track and lang=='cs':exe=R/'bin-cs-control/eidos-cs.exe'
 if variant=='clock':exe=R/'eidos-go-clock.exe'
 if lang=='cs' and n==1000000 and variant in ['default','no-gc']:exe=R/'bin-cs-nogc/eidos-cs.exe'
 args=[str(exe)]+([] if lang=='rust' else ['collect'])+[mode,str(fixture),str(store),str(size),str(n)]
 env=os.environ.copy()
 for x in ['CORECLR_ENABLE_PROFILING','CORECLR_PROFILER','CORECLR_PROFILER_PATH','EIDOS_GC_EVENTS','EIDOS_NOGC','GOGC','GOMEMLIMIT','DOTNET_GCHeapHardLimit','DOTNET_gcServer','COMPlus_gcServer','EIDOS_FAULT_BATCH']:env.pop(x,None)
 env.update(EIDOS_GATE=str(rd/'gate'),EIDOS_GC='1' if track else '0',EIDOS_GO_TRACE=str(rd/'go.trace'),GOMAXPROCS='2',DOTNET_gcServer='0')
 env['EIDOS_PG']='Host=127.0.0.1;Port=58080;Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false;SSL Mode=Disable' if lang=='cs' else 'host=127.0.0.1 port=58080 dbname=eidosbench user=postgres password=eidos-bench-only sslmode=disable'
 if track and lang=='cs':env.update(CORECLR_ENABLE_PROFILING='1',CORECLR_PROFILER='{345F8F5D-0B51-44B4-AB10-D1D0276167F4}',CORECLR_PROFILER_PATH=str(R/'profiler/eidos_gc.dll'),EIDOS_GC_EVENTS=str(rd/'cs-gc.jsonl'))
 if variant=='no-gc':env.update(GOGC='off',EIDOS_NOGC='1' if lang=='cs' else '0')
 if fault:env['EIDOS_FAULT_BATCH']='20'
 a=snap();t0=time.perf_counter();psutil.cpu_percent()
 with (rd/'stdout.jsonl').open('w') as out,(rd/'stderr.txt').open('w') as err:
  child=subprocess.Popen(args,env=env,stdout=out,stderr=err);p=psutil.Process(child.pid);p.cpu_affinity(CPUSET)
  job=k.CreateJobObjectW(None,None);limits=EXT();limits.basic.flags=0x100|0x2000;limits.processmem=512*1024*1024
  if not k.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)):raise ctypes.WinError(ctypes.get_last_error())
  if not k.AssignProcessToJobObject(job,int(child._handle)):raise ctypes.WinError(ctypes.get_last_error())
  deadline=time.time()+60
  while '"ready"' not in (rd/'stdout.jsonl').read_text():
   if child.poll() is not None:raise RuntimeError((rd/'stderr.txt').read_text(encoding='utf-8',errors='replace'))
   if time.time()>deadline:child.kill();raise RuntimeError('ready timeout')
   time.sleep(.01)
  (rd/'gate').touch();samples=[]
  while child.poll() is None:
   try:
    m=p.memory_info();c=p.cpu_times();samples.append({'utc':time.time(),'rss':m.rss,'private':getattr(m,'private',0),'cpu_s':c.user+c.system,'host_cpu_percent':psutil.cpu_percent()})
    if fault and 'fault_window' in (rd/'stdout.jsonl').read_text():child.kill();break
   except psutil.Error:pass
   time.sleep(.02)
  child.wait();cts=ctypes.c_ulonglong();ets=ctypes.c_ulonglong();kts=ctypes.c_ulonglong();uts=ctypes.c_ulonglong();assert k.GetProcessTimes(int(child._handle),ctypes.byref(cts),ctypes.byref(ets),ctypes.byref(kts),ctypes.byref(uts));full_cpu_ms=(kts.value+uts.value)/10000;k.CloseHandle(job)
 elapsed=time.perf_counter()-t0;b=snap();delta=[]
 for pid,x in b.items():
  if pid in a and pid not in [0,child.pid,os.getpid()]:
   z=a[pid];dc=x['cpu']-z['cpu'];dw=x['write']-z['write'];dr=x['read']-z['read']
   if dc>.1 or dw>1048576:delta.append({'pid':pid,'name':x['name'],'cpu_s':dc,'read':dr,'write':dw})
 events=[json.loads(s) for s in (rd/'stdout.jsonl').read_text().splitlines()];done=next((x for x in events if x['type']=='done'),None)
 valid=None
 if not fault:
  if child.returncode:raise RuntimeError((rd/'stderr.txt').read_text(encoding='utf-8',errors='replace'))
  conn=sqlite3.connect(store);assert conn.execute('pragma integrity_check').fetchone()[0]=='ok';rows=0;h=hashlib.sha256()
  for payload,sha,count in conn.execute('select payload,sha,n from batches order by id'):
   assert hashlib.sha256(payload).hexdigest()==sha.lower();rows+=count;h.update(payload)
  cursor=conn.execute('select position from cursor').fetchone()[0];conn.close();assert rows==n;assert cursor==(fixture.stat().st_size if mode=='file' else n)
  valid={'rows':rows,'cursor':cursor,'payload_sha256':h.hexdigest()}
 meta={'label':label,'lang':lang,'mode':mode,'batch_size':size,'n':n,'rep':rep,'track':track,'variant':variant,'affinity':CPUSET,'memory_limit':512*1024*1024,'exit_code':child.returncode,'wall_full_s':elapsed,'full_cpu_ms':full_cpu_ms,'done':done,'validation':valid,'peak_rss':max((s['rss'] for s in samples),default=0),'peak_private':max((s['private'] for s in samples),default=0),'host_cpu_mean':statistics.mean([s['host_cpu_percent'] for s in samples]) if samples else None,'external':sorted(delta,key=lambda x:x['cpu_s'],reverse=True),'samples':samples}
 (rd/'meta.json').write_text(json.dumps(meta,indent=2));print(json.dumps({x:meta[x] for x in ['label','done','peak_rss','host_cpu_mean']}),flush=True)
 return meta
if __name__=='__main__':
 if sys.argv[1]=='preflight':
  for l in ['rust','go','cs']:run(l,'file',1000,300000,0,True)
 elif sys.argv[1] in ['suite','db']:
  for mode in (['db'] if sys.argv[1]=='db' else ['file','db']):
   for size in [1000,10000]:
    for rep in range(1,6):
     order=['rust','go','cs'];order=order[(rep-1)%3:]+order[:(rep-1)%3]
     for l in order:run(l,mode,size,2000000,rep,True)
 elif sys.argv[1]=='off':
  for mode in ['file','db']:
   for size in [1000,10000]:
    for rep in range(1,4):
     order=['go','cs','rust'];order=order[rep%3:]+order[:rep%3]
     for l in order:run(l,mode,size,2000000,rep,False)
 elif sys.argv[1]=='nogc':
  for rep in range(1,6):
   for l in ['cs','go']:
    for variant in (['default','no-gc'] if rep%2 else ['no-gc','default']):run(l,'file',1000,1000000,rep,True,variant)
