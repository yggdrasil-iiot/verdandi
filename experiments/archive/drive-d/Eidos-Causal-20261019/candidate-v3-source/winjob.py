import os,sys,time,json,threading,queue,subprocess,ctypes,sqlite3,hashlib,statistics,platform
from pathlib import Path
import psutil
from ctypes import wintypes as W
ROOT=Path(__file__).parent; N=300000; BATCH=1000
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
   self.job=k.CreateJobObjectW(None,None);x=EXT();x.basic.flags=0x2000|0x200;x.jobmem=mem*1024*1024
   if env and env.get('EIDOS_PACED')=='1':x.basic.flags|=0x20;x.basic.priority=psutil.BELOW_NORMAL_PRIORITY_CLASS
   if not k.SetInformationJobObject(self.job,9,ctypes.byref(x),ctypes.sizeof(x)):raise ctypes.WinError(ctypes.get_last_error())
   c=CPU(1|4,rate)
   if not k.SetInformationJobObject(self.job,15,ctypes.byref(c),ctypes.sizeof(c)):raise ctypes.WinError(ctypes.get_last_error())
   if not k.AssignProcessToJobObject(self.job,W.HANDLE(int(self.p._handle))):raise ctypes.WinError(ctypes.get_last_error())
   if env and env.get('EIDOS_PACED')=='1':
    pp=psutil.Process(self.p.pid);pp.cpu_affinity([16,17]);pp.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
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
