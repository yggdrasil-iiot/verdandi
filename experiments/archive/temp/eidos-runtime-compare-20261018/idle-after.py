import time,json,psutil,pathlib,os
root=pathlib.Path(r'<legacy-temp>\eidos-runtime-compare-20261018');root.mkdir(parents=True,exist_ok=True)
def snap():
 d={}
 for p in psutil.process_iter():
  try:
   c=p.cpu_times();io=p.io_counters()
   d[p.pid]={'name':p.name(),'parent':p.ppid(),'cpu':c.user+c.system,'read':io.read_bytes,'write':io.write_bytes}
  except psutil.Error:pass
 return d
a=snap();samples=[];psutil.cpu_percent()
for _ in range(30):time.sleep(1);samples.append({'utc':time.time(),'cpu_percent':psutil.cpu_percent(),'disk':psutil.disk_io_counters()._asdict()})
b=snap();delta=[]
for pid,x in b.items():
 if pid in a:
  z=a[pid];dc=x['cpu']-z['cpu'];dw=x['write']-z['write'];dr=x['read']-z['read']
  if dc>.1 or dw>1024*1024:delta.append({'pid':pid,'name':x['name'],'parent':x['parent'],'cpu_s':dc,'write_bytes':dw,'read_bytes':dr})
v={'pid':os.getpid(),'seconds':30,'cpu_mean_percent':sum(x['cpu_percent'] for x in samples)/len(samples),'cpu_max_percent':max(x['cpu_percent'] for x in samples),'process_deltas':sorted(delta,key=lambda x:x['cpu_s'],reverse=True),'samples':samples}
(root/'idle-baseline-after.json').write_text(json.dumps(v,indent=2))
print(json.dumps({k:v[k] for k in ['seconds','cpu_mean_percent','cpu_max_percent','process_deltas']},indent=2))


