import os,json,ctypes,time,psutil
from pathlib import Path
from ctypes import wintypes as W
from winjob import Child,k,CPU,EXT
R=Path(__file__).parent;O=Path(r'D:\Eidos-Multiprocess-20261018\os-limits-probe');O.mkdir(exist_ok=True)
env=os.environ.copy();env.update(EIDOS_OUT=str(O),EIDOS_ROWS='8000',EIDOS_COMPACTIONS='1',EIDOS_INPUT=r'D:\Eidos-Runtime-Compare-20261018\source-2000000.csv',GOMAXPROCS='2',GOMEMLIMIT='128MiB')
c=Child([str(R/'eidos-mp.exe'),'8'],env,True,1024,1000);c.proc.cpu_affinity([16,17]);c.wait_event('ready',30)
k.QueryInformationJobObject.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.c_void_p];cpu=CPU();x=EXT();assert k.QueryInformationJobObject(c.job,15,ctypes.byref(cpu),ctypes.sizeof(cpu),None);assert k.QueryInformationJobObject(c.job,9,ctypes.byref(x),ctypes.sizeof(x),None)
k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];k.OpenProcess.restype=W.HANDLE;k.IsProcessInJob.argtypes=[W.HANDLE,W.HANDLE,ctypes.POINTER(W.BOOL)];members=[]
for p in [c.proc]+c.proc.children(recursive=True):
 h=k.OpenProcess(0x400,False,p.pid);assert h;flag=W.BOOL();assert k.IsProcessInJob(h,c.job,ctypes.byref(flag));k.CloseHandle(h);members.append({'pid':p.pid,'in_outer_job':bool(flag.value),'affinity':p.cpu_affinity()})
result={'cpu_flags':cpu.flags,'cpu_rate':cpu.rate,'job_flags':x.basic.flags,'job_memory_bytes':x.jobmem,'members':members,'source_queries':sum(e['type']=='source_begin' for e in c.events),'scope':'same launcher/API config verification after performance campaign; PAUSED, no source queries'};assert cpu.flags==5 and cpu.rate==1000 and x.jobmem==1024**3 and len(members)==8 and all(m['in_outer_job'] and m['affinity']==[16,17] for m in members)
k.TerminateJobObject.argtypes=[W.HANDLE,W.UINT];k.TerminateJobObject(c.job,1);c.p.wait(10);c.close();(O/'limits.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
