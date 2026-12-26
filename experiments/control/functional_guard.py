import os,json,time,threading,urllib.request,concurrent.futures,hashlib
from pathlib import Path
from winjob import Child
R=Path(__file__).parent;D=R.parent;O=D/('functional-confirmed'+('-'+os.environ['VERDANDI_RUN_TAG'] if os.environ.get('VERDANDI_RUN_TAG') else ''));O.mkdir();root=O
raw=json.loads(Path(r'D:\Eidos-Admission-20261019\pg-raw\capture.json').read_text())
def api(path,data=None):
 b=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=b,headers={'Content-Type':'application/json'}),timeout=3) as r:return json.load(r)
stop=threading.Event();pressure=threading.Event();feeds=[]
def feed():
 while not stop.wait(.2):
  now=time.time();m={'stats':{k:{'n':180 if k.startswith('linux') else 20,'tps':180 if k.startswith('linux') else 20,'p99':5,'scheduled_p99':5,'errors':[]} for k in json.loads((R/'frozen-limits.json').read_text())},'disk_free_mib':100000,'window_end':now-.5,'data_age_ms':0,'host_cpu':95 if pressure.is_set() else 10,'host_memory':50}
  try:feeds.append(api('/metrics',m))
  except Exception:pass
# Synthetic source metrics are for deterministic API/Executor tests only, never capacity qualification.
env=os.environ.copy();env.update(VERDANDI_WORKER_LIMIT='2',GOMAXPROCS='1',GOMEMLIMIT='128MiB',VERDANDI_PACED='1')
c=Child([str(R/'verdandi-fanout.exe'),'control-only',str(O)],env,True,1024,10000)
try:
 c.wait_event('controller_ready',20);threading.Thread(target=feed,daemon=True).start();time.sleep(11)
 def submit(i):
  p=O/('work-'+str(i));p.mkdir();w={'Mode':'ref','Name':'AB','Root':str(p),'SQL':'SELECT l.id,l.v+r.v AS v,l.pad FROM L l JOIN R r USING(id)','Output':str(p/'output.csv'),'Fault':'AB','Attempt':1,'Inputs':[raw['A'],raw['B']]};f=p/'work.json';f.write_text(json.dumps(w))
  return api('/submit',{'request':{'id':'external-'+str(i),'role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}},'work_file':str(f)})
 decisions=[submit(0)];replay=api('/submit',{'request':{'id':'external-0','role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}},'work_file':str(O/'work-0'/'work.json')});assert replay['reason']=='IDEMPOTENT';time.sleep(.8);decisions.append(submit(1));time.sleep(.8)
 with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:decisions+=list(pool.map(submit,range(2,22)))
 red=api('/status');(O/'red-status.json').write_text(json.dumps(red,indent=2));assert red['request_color']=='RED' and red['rejected']>=20 and red['estimated_additional_join']==0,red
 assert sum(x['outcome']=='ADMITTED' for x in decisions)==2,decisions
 assert all(x['reason']=='RESOURCE_EXHAUSTED' for x in decisions[2:]),decisions
 until=time.time()+90
 while time.time()<until and api('/status')['active']:time.sleep(.2)
 final=api('/status');assert not final['active'] and final['reserved']['memory_mib']==0
 for i in range(2):
  p=O/('work-'+str(i))/'output.csv';seen=bytearray(600001);n=0
  for line in p.open('rb'):
   a,b,pad=line.rstrip(b'\r\n').split(b',');key=int(a);assert 1<=key<=600000 and not seen[key] and int(b)==2*(key%10000)+1 and pad==f'{key:012d}'.encode()*8;seen[key]=1;n+=1
  assert n==600000
 assert not any((O/('work-'+str(i))/'output.csv').exists() for i in range(2,22))
 assert len([e for e in c.events if e['type']=='engine_started'])==2
 rootlimits=next(e for e in c.events if e['type']=='local_root_limits');assert rootlimits['cpu_rate']==1000 and rootlimits['memory_mib']==1024
 previous={e['worker_pid'] for e in c.events if e['type']=='engine_started'}
 fault=submit(100);assert fault['outcome']=='ADMITTED';until=time.time()+15;engine=None
 while time.time()<until:
  engine=next((e for e in c.events if e['type']=='engine_started' and e['worker_pid'] not in previous),None)
  if engine:break
  time.sleep(.02)
 assert engine, 'fault worker never started'
 pressure.set();until=time.time()+5
 while time.time()<until and not any(e['type']=='engine_pause' and e['pid']==engine['engine_pid'] and e['paused'] for e in c.events):time.sleep(.02)
 assert any(e['type']=='engine_pause' and e['pid']==engine['engine_pid'] and e['paused'] for e in c.events), 'Go Governor did not pause native engine'
 import psutil
 native=psutil.Process(engine['engine_pid']);creation=native.create_time();begin=time.time();psutil.Process(engine['worker_pid']).kill()
 until=begin+3
 while time.time()<until:
  try:alive=psutil.Process(native.pid).create_time()==creation
  except psutil.NoSuchProcess:alive=False
  if not alive:break
  time.sleep(.02)
 cleanup=time.time()-begin;assert not alive and cleanup<3
 # The original request remains reserved; no caller resubmission is allowed.
 time.sleep(1.5)
 assert api('/tasks?id=external-100')['state']=='RETRY_WAIT'
 pressure.clear();until=time.time()+120
 while time.time()<until and api('/tasks?id=external-100')['state'] not in ['SUCCEEDED','FAILED']:time.sleep(.2)
 recovered=api('/tasks?id=external-100');assert recovered['state']=='SUCCEEDED' and recovered['attempt']==2,recovered
 until=time.time()+5
 while time.time()<until and api('/status')['active']:time.sleep(.1)
 assert not api('/status')['active']
 attempt2=next(e for e in c.events if e['type']=='task_attempt_started' and e['id']=='external-100' and e['attempt']==2)
 w0=json.loads((O/'work-100'/'work.json').read_text());w1=json.loads(Path(attempt2['work_file']).read_text());assert w0['Inputs']==w1['Inputs']
 seen=bytearray(600001);n=0
 for line in (O/'work-100'/'output.csv').open('rb'):
  a,b,pad=line.rstrip(b'\r\n').split(b',');key=int(a);assert 1<=key<=600000 and not seen[key] and int(b)==2*(key%10000)+1 and pad==f'{key:012d}'.encode()*8;seen[key]=1;n+=1
 assert n==600000
 stop.set();time.sleep(2.3);stale=api('/status');assert stale['operating_color']=='RED' and stale['reason']=='METRICS_STALE'
 result={'test':'synthetic-metric contract/real worker execution; not throughput qualification','requested':22,'admitted':2,'rejected':20,'rejected_outputs':0,'accepted_outputs_verified':2,'red_status':red,'final_status':final,'stale_status':stale,'decisions':decisions,'duplicate_start_suppressed':True,'go_root_limits':rootlimits,'native_governor_pause':True,'worker_only_killed':True,'native_tree_cleanup_seconds':cleanup,'recovery':{'mode':'automatic retry without caller resubmission','same_immutable_inputs':True,'rows_verified':600000},'latest_status':api('/status')}
 (O/'result.json').write_text(json.dumps(result,indent=2));(O/'status.html').write_text('<!doctype html><meta charset="utf-8"><style>body{font:18px system-ui;margin:40px}.red{background:#a22;color:white;padding:20px}pre{white-space:pre-wrap}</style><h1>Verdandi external request rejection — actual execution test</h1><div class="red">RED: 22 requested / 2 admitted / 20 rejected / additional join 0</div><p>Synthetic source metrics: this is a functional test, not a measured operating capacity.</p><pre>'+json.dumps(red,indent=2)+'</pre>',encoding='utf-8');print(json.dumps({'requested':22,'admitted':2,'rejected':20,'verified_outputs':2,'stale_fail_closed':True,'duplicate_start_suppressed':True,'native_governor_pause':True,'native_tree_cleanup_seconds':cleanup,'replayed_rows_verified':600000}),flush=True)
finally:
 stop.set();(O/'events.jsonl').write_text('\n'.join(json.dumps(e) for e in c.events));(O/'stderr.txt').write_text(''.join(c.err));c.close()
