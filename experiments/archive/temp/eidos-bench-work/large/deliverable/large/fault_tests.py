import large_harness as l,harness as h
import json,time,subprocess,hashlib,os
from pathlib import Path
def wait_done(child,seconds=120):
 child.p.wait(timeout=seconds);time.sleep(.1)
def main():
 source=Path(os.environ['EIDOS_SUCCESS_RUN']);data=json.loads((source/'measurements.json').read_text());tests=[]
 for lang in ['cs','go']:
  base=source/f'{lang}-combined-0';d=source/f'{lang}-faults';d.mkdir(exist_ok=True);ops=l.Ops();time.sleep(2);started=time.time()
  work=d/'killed-join';work.mkdir(exist_ok=True);(work/'query.sql').write_text(l.sql(work))
  c=h.Child([l.exe(lang),'join',str(base/'source1.sqlite'),str(base/'source2.sqlite'),str(work),str(l.DUCK)],h.noenv(),True,1024,1000);meter=l.Meter();deadline=time.monotonic()+120
  while time.monotonic()<deadline:
   meter.sample([('join',c)],work/'spill')
   if meter.temp_peak>1024*1024:break
   if c.p.poll() is not None:raise RuntimeError(('no spill before exit',c.err))
   time.sleep(.02)
  assert meter.temp_peak>1024*1024
  hog=h.Child([l.exe(lang),'hog'],h.noenv(),True,128,500);wait_done(hog,15);assert hog.p.returncode!=0;hog_exit=hog.p.returncode;hog.close();assert c.p.poll() is None
  c.close();time.sleep(2);ops.end();killstats=ops.summary(started);assert all(x['errors']==0 for x in killstats.values())
  assert not (work/'result.json').exists() and not (work/'output.csv').exists()
  pids=[e['pid'] for e in c.events if e['type']=='engine_started'];assert pids and all(not l.psutil.pid_exists(p) for p in pids)
  killmetric=meter.finish()
  pause=d/'compact.pause';pause.touch();e=h.noenv();e['EIDOS_PAUSE_FILE']=str(pause)
  cp=h.Child([l.exe(lang),'compact',str(base/'source1.sqlite'),str(d/'paused.gz')],e,True,256,500);time.sleep(1);assert cp.p.poll() is None and not (d/'paused.gz.json').exists();pause.unlink();cp.wait_event('compact_done',60);wait_done(cp);assert cp.p.returncode==0;cp.close()
  manifest=base/'source1.gz.json';before=manifest.read_bytes();e=h.noenv();e['EIDOS_COMPACT_FAULT']='1'
  cp=h.Child([l.exe(lang),'compact',str(base/'source1.sqlite'),str(base/'source1.gz')],e,True,256,500);cp.wait_event('compaction_fault',120);cp.close();assert manifest.read_bytes()==before
  for name in l.CONTAINERS:subprocess.run(['docker','stop',name],check=True,stdout=subprocess.DEVNULL)
  hidden=[];w=None
  try:
   for i in [1,2]:
    p=base/f'source{i}.sqlite';q=base/f'source{i}.sqlite.offline';p.rename(q);hidden.append((p,q))
   replay=d/'replay';replay.mkdir(exist_ok=True);(replay/'query.sql').write_text(l.sql(replay));t=time.perf_counter()
   w=h.Child([l.exe(lang),'join',str(base/'source1.sqlite'),str(base/'source2.sqlite'),str(replay),str(l.DUCK)],h.noenv(),True,1024,1000);meter=l.Meter()
   while w.p.poll() is None:
    meter.sample([('join',w)],replay/'spill');time.sleep(.02)
    if time.perf_counter()-t>120:raise TimeoutError('replay')
   wall=time.perf_counter()-t;time.sleep(.1);assert w.p.returncode==0,w.err
   assert len([x for x in w.events if x['type']=='export_done' and x['format']=='compacted'])==2
   with open(replay/'output.csv','rb') as f:sha=hashlib.file_digest(f,'sha256').hexdigest()
   assert sha==next(r['output']['sha'] for r in data['runs'] if r['name']==f'{lang}-combined-0')
   replaymetrics=meter.finish();w.close();(d/'replay-events.json').write_text(json.dumps(w.events,indent=2))
  finally:
   if w:w.close()
   for p,q in hidden:q.rename(p)
   for name in l.CONTAINERS:subprocess.run(['docker','start',name],check=True,stdout=subprocess.DEVNULL)
  for port in l.PORTS:
   for _ in range(40):
    try:
     with l.psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',connect_timeout=1):break
    except Exception:time.sleep(.25)
  ops=l.Ops();time.sleep(2);started=time.time();limited=d/'spill-quota';limited.mkdir(exist_ok=True);(limited/'query.sql').write_text(l.sql(limited,tempmax='1MB'))
  q=h.Child([l.exe(lang),'join',str(base/'source1.sqlite'),str(base/'source2.sqlite'),str(limited),str(l.DUCK)],h.noenv(),True,1024,1000);wait_done(q);err=''.join(q.err);assert q.p.returncode!=0
  assert not (limited/'result.json').exists() and not (limited/'output.csv').exists();q.close();time.sleep(2);ops.end();quota=ops.summary(started);assert all(x['errors']==0 for x in quota.values())
  tests.append({'lang':lang,'worker_kill':{'spill_mib':killmetric['sampled_spill_peak_mib'],'no_final_output':True,'descendants_gone':True,'hog_exit':hog_exit,'join_survived_hog':True,'operational':killstats,**killmetric},'compaction_kill':{'previous_manifest_unchanged':True,'compactor_obeyed_pause_and_resumed':True,'generation_sha':json.loads(before)['sha']},'offline_replay':{'both_source_databases_stopped':True,'both_sqlite_raw_stores_hidden':True,'input_format':'verified_compacted_gzip','wall_s':wall,'sha':sha,**replaymetrics,'join_profile':l.profile(replay/'join-profile.json'),'sort_profile':l.profile(replay/'sort-profile.json')},'spill_quota_failure':{'max_temp':'1MB','nonzero_exit':True,'no_final_output':True,'stderr':err,'operational':quota}})
  (source/'fault-tests.json').write_text(json.dumps(tests,indent=2));print(json.dumps(tests[-1]),flush=True)
if __name__=='__main__':main()

