import time,threading,json,pathlib,sys,os,psutil
run=pathlib.Path(sys.argv[1]);(run/'independent-host.pid').write_text(str(os.getpid()))
deadline=time.monotonic();stop=threading.Event();buf=[];until=deadline+2400;last=time.monotonic()
with open(run/'independent-host.jsonl','w') as f:
 while time.monotonic()<until:
  stop.wait(max(0,deadline-time.monotonic()));now=time.monotonic();buf.append([time.time(),max(0,now-deadline)*1000]);deadline+=.05
  if now-deadline>.5:deadline=now+.05
  if now-last>=1:
   vm=psutil.virtual_memory();v={'type':'independent_host','utc':time.time(),'ticks':buf,'cpu_percent':psutil.cpu_percent(),'available_memory':vm.available,'swap_used':psutil.swap_memory().used}
   f.write(json.dumps(v)+'\n');f.flush();buf=[];last=now

