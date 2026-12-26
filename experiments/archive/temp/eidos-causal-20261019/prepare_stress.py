from pathlib import Path
import shutil,subprocess
r=Path(__file__).parent;t=r/'stress';t.mkdir()
for p in r.glob('*.go'):shutil.copy2(p,t/p.name)
for n in ['go.mod','go.sum','frozen-limits.json','winjob.py','host_probe.py','disk_pdh.py']:shutil.copy2(r/n,t/n)
shutil.copy2(r/'candidate'/'ops.py',t/'ops.py')
op=t/'ops.py';ss=op.read_text().replace("while not stop.wait(.1):","last_meter=0\n while not stop.wait(.1):")
ss=ss.replace("with lock:s=samples[:];e=errors[:];tt=ticks[:];samples.clear();errors.clear();ticks.clear()", "with lock:s=samples[:];e=errors[:];tt=ticks[:];samples.clear();errors.clear();ticks.clear()\n  if time.monotonic()-last_meter>=1:\n   last_meter=time.monotonic();cg={k:int(v) for k,v in (l.split() for l in open('/sys/fs/cgroup/cpu/cpu.stat'))};cg['usage_ns']=int(open('/sys/fs/cgroup/cpuacct/cpuacct.usage').read());print(json.dumps({'type':'vm_resources','utc':time.time(),'cgroup':cg,'disks':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()},'memory':psutil.virtual_memory()._asdict(),'swap':psutil.swap_memory()._asdict()}),flush=True)")
op.write_text(ss)
p=t/'causal_extra.go';s=p.read_text();old='b:=make([]byte,1024*1024);for time.Now().Before(deadline){sha256.Sum256(b);bytes+=int64(len(b))}'
new='var wg sync.WaitGroup;var mu sync.Mutex;for i:=0;i<2;i++{wg.Add(1);go func(){defer wg.Done();b:=make([]byte,1024*1024);var n int64;for time.Now().Before(deadline){sha256.Sum256(b);n+=int64(len(b))};mu.Lock();bytes+=n;mu.Unlock()}()};wg.Wait()'
assert old in s;s=s.replace(old,new);p.write_text(s)
s=(r/'phase_match.py').read_text().replace("/'phase-controls'","/'stress-controls'").replace("'/code/candidate/ops.py'","'/code/ops.py'")
s=s.replace('INJECT_CHECKPOINT=False','INJECT_CHECKPOINT=False\nOUTPUT_C=False')
s=s.replace("args=[str(R/'eidos-fanout.exe'),'surrogate',kind,str(d)]", "args=[str(R/'eidos-fanout.exe'),'surrogate',kind,str(R/'scratch-c' if OUTPUT_C else d)]")
s=s.replace("'checkpoint_control':INJECT_CHECKPOINT", "'scratch_volume':'C' if OUTPUT_C else 'D','checkpoint_control':INJECT_CHECKPOINT")
a=s.index(" for kind,index,cp in [");b=s.index('\nfinally:',a)
s=s[:a]+""" for bi in range(1,4):
  results['runs'].append(control_trial('baseline',bi));(O/'results.json').write_text(json.dumps(results,indent=2))
  if results['runs'][-1]['pass']:break
 else:raise RuntimeError('Stress baseline unqualified; no diagnostic stress admitted')
 for kind,index,on_c in [('cpu',2,False),('disk',2,False),('disk',3,True)]:
  OUTPUT_C=on_c
  results['runs'].append(control_trial(kind,index));(O/'results.json').write_text(json.dumps(results,indent=2))
 if not results['runs'][-1]['pass']:
  for index,on_c in [(4,False),(5,True)]:
   OUTPUT_C=on_c
   results['runs'].append(control_trial('disk',index));(O/'results.json').write_text(json.dumps(results,indent=2))
"""+s[b:]
a=s.index('def telemetry():');b=s.index('def control_trial',a)
s=s[:a]+"""def telemetry():
 from disk_pdh import DiskProbe
 pd=DiskProbe();f=(O/'host-telemetry.jsonl').open('w');psutil.cpu_percent(percpu=True);last={}
 while not STOP.wait(1):
  now=time.time();top=[]
  for p in psutil.process_iter(['pid','name','cpu_times']):
   try:
    ct=p.info['cpu_times'];v=ct.user+ct.system;old=last.get(p.pid,v);last[p.pid]=v
    if p.pid and v-old>.03:top.append({'pid':p.pid,'name':p.info['name'],'cpu_s':v-old})
   except psutil.Error:pass
  f.write(json.dumps({'utc':now,'cpu':psutil.cpu_percent(percpu=True),'disk':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()},'pdh':pd.sample(),'memory':psutil.virtual_memory()._asdict(),'swap':psutil.swap_memory()._asdict(),'top_cpu':sorted(top,key=lambda x:x['cpu_s'],reverse=True)[:8]})+'\\n');f.flush()
 pd.close()

"""+s[b:]
(t/'stress_confirm.py').write_text(s)
subprocess.run([r'C:\Program Files\Go\bin\go.exe','build','-o','eidos-fanout.exe','.'],cwd=t,check=True)
print(t)
