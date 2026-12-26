import psutil,time,json,sys
from pathlib import Path
out=Path(r'D:\Eidos-Multiprocess-20261018\host-background.jsonl');previous={};p=psutil.Process();start=time.time()
with out.open('a') as f:
 while time.time()-start<2700:
  now=time.time();rr=[];current={}
  for q in psutil.process_iter(['pid','name','cpu_times']):
   try:
    t=q.info['cpu_times'];v=t.user+t.system;current[q.pid]=(now,v);old=previous.get(q.pid)
    if old:rr.append({'pid':q.pid,'name':q.info['name'],'cores':max(0,v-old[1])/(now-old[0])})
   except psutil.Error:pass
  previous=current;io=psutil.disk_io_counters();f.write(json.dumps({'utc':now,'host_cpu_percent':psutil.cpu_percent(),'top_cpu':sorted(rr,key=lambda x:x['cores'],reverse=True)[:12],'disk_read':io.read_bytes,'disk_write':io.write_bytes})+'\n');f.flush();time.sleep(1)
