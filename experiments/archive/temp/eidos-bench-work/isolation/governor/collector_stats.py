import pathlib,time,subprocess,json,os,sys
root=pathlib.Path(sys.argv[1]);stamp=root.name;seen=set();out=root/'collector-cpu-stats.jsonl';(root/'collector-stats.pid').write_text(str(os.getpid()))
droot=pathlib.Path('D:/Eidos-Isolation-Bench-20261017/govruns')/stamp
with open(out,'w') as log:
 until=time.monotonic()+1800
 while time.monotonic()<until:
  for kind in ['fixed90','governed']:
   for rep in range(3):
    label=f'{kind}-{rep}'
    for i in [1,2]:
     key=(label,i)
     if key in seen:continue
     p=droot/label/f'capture{i}'/'events.log'
     if not p.exists():continue
     try:
      with p.open('rb') as f:f.seek(max(0,p.stat().st_size-1500));lines=f.read().splitlines()
      last=json.loads(lines[-1])
      if last.get('type')!='probe_done':continue
     except Exception:continue
     name=f'eidos-gov-{stamp}-{label}-{i-1}'
     result=subprocess.run(['docker','exec',name,'cat','/sys/fs/cgroup/cpu/cpu.stat'],capture_output=True,text=True)
     log.write(json.dumps({'utc':time.time(),'label':label,'source':i,'rc':result.returncode,'cpu_stat':result.stdout.strip(),'error':result.stderr.strip()})+'\n');log.flush();seen.add(key)
  if len(seen)==12:break
  time.sleep(.25)

