import ctypes,time
from ctypes import wintypes as W
class VAL(ctypes.Structure):_fields_=[('status',W.DWORD),('value',ctypes.c_double)]
class DiskProbe:
 def __init__(self):
  self.p=ctypes.WinDLL('pdh');self.q=W.HANDLE();self.handles={};self.errors={}
  self.p.PdhOpenQueryW.argtypes=[W.LPCWSTR,ctypes.c_size_t,ctypes.POINTER(W.HANDLE)]
  self.p.PdhAddEnglishCounterW.argtypes=[W.HANDLE,W.LPCWSTR,ctypes.c_size_t,ctypes.POINTER(W.HANDLE)]
  self.p.PdhCollectQueryData.argtypes=[W.HANDLE]
  self.p.PdhGetFormattedCounterValue.argtypes=[W.HANDLE,W.DWORD,ctypes.c_void_p,ctypes.POINTER(VAL)]
  self.p.PdhCloseQuery.argtypes=[W.HANDLE]
  code=self.p.PdhOpenQueryW(None,0,ctypes.byref(self.q));assert code==0,code
  for inst in ['0 C:','1 D:']:
   for field in ['Avg. Disk sec/Write','Avg. Disk sec/Read','Current Disk Queue Length','Disk Writes/sec','Disk Reads/sec']:
    h=W.HANDLE();name=inst+'/'+field;code=self.p.PdhAddEnglishCounterW(self.q,'\\PhysicalDisk('+inst+')\\'+field,0,ctypes.byref(h))
    if code==0:self.handles[name]=h
    else:self.errors[name]=hex(code&0xffffffff)
  self.p.PdhCollectQueryData(self.q)
 def sample(self):
  self.p.PdhCollectQueryData(self.q);out={}
  for name,h in self.handles.items():
   v=VAL();code=self.p.PdhGetFormattedCounterValue(h,0x200,None,ctypes.byref(v));out[name]={'value':v.value if code==0 and v.status in [0,1] else None,'api_status':hex(code&0xffffffff),'counter_status':hex(v.status)}
  return {'counters':out,'add_errors':self.errors}
 def close(self):self.p.PdhCloseQuery(self.q)
if __name__=='__main__':
 import json
 p=DiskProbe();time.sleep(1);print(json.dumps(p.sample()));p.close()
