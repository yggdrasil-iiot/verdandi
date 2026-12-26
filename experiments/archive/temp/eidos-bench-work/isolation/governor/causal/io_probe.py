import time,pathlib,json,sys
while True:
 v={'utc':time.time(),'container':sys.argv[1]}
 for n in ['io.stat','cpu.stat','memory.current','memory.events','io.pressure']:
  p=pathlib.Path('/sys/fs/cgroup')/n
  v[n]=p.read_text() if p.exists() else None
 print(json.dumps(v),flush=True);time.sleep(.25)

