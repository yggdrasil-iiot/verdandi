import os,sys,json,time,threading,subprocess,hashlib,traceback
from pathlib import Path
SRC=Path(r'D:\Eidos-Control-20261019\src');sys.path.insert(0,str(SRC));sys.argv=['ramp_final.py','final-low'];os.environ['VERDANDI_RUN_TAG']='guard-v5'
exec(compile((SRC/'ramp_final.py').read_text(encoding='utf-8').split('linux=windows=None;results=')[0],str(SRC/'ramp_final.py'),'exec'),globals())
from disk_pdh import DiskProbe
CURRENT={'name':'setup','root':None};REPORT={'protocol':'Frozen v4 ablations, zero brackets, v5 guard repeats. No unrelated process stopped. No baseline retries.','phases':[],'limits':LIMITS,'observer_pid':os.getpid(),'binaries':{v:hashlib.sha256((R/('verdandi-fanout-'+v+'.exe')).read_bytes()).hexdigest() for v in ['v4','v5']}}
def api(path,data=None):
 b=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=b,headers={'Content-Type':'application/json'}),timeout=1) as response:return json.load(response)
def attribution():
 f=(O/'process-disk-telemetry.jsonl').open('w');prev={};last=time.time();probe=DiskProbe()
 while not STOP.wait(1):
  begin=time.perf_counter();now=time.time();out=[];cur={}
  for p in psutil.process_iter(['pid','ppid','name','create_time','cpu_times','io_counters']):
   try:
    x=p.info;c=x['cpu_times'];io=x['io_counters'];key=(x['pid'],x['create_time']);v=(c.user+c.system,io.read_bytes,io.write_bytes);cur[key]=v
    if key in prev:
     d=[max(0,v[i]-prev[key][i]) for i in range(3)]
     if any(d):out.append({'pid':x['pid'],'ppid':x['ppid'],'name':x['name'],'created':x['create_time'],'cpu_s':d[0],'read_bytes':d[1],'write_bytes':d[2]})
   except (psutil.Error,AttributeError):pass
  f.write(json.dumps({'utc':now,'interval_s':now-last,'phase':CURRENT['name'],'verdandi_root_pid':CURRENT['root'],'processes':out,'disk':probe.sample(),'observer_sample_s':time.perf_counter()-begin})+'\n');f.flush();prev=cur;last=now
 probe.close();f.close()
def launch(ver,root,mode,rows):
 env=os.environ.copy();env.update(VERDANDI_ROWS=str(rows),VERDANDI_COMPACTIONS='1',VERDANDI_WORKER_LIMIT='1',VERDANDI_STRICT='1',VERDANDI_COMPACT_MIB='3',VERDANDI_PACED='1',VERDANDI_POLICY='bounded',VERDANDI_DAG_ROUNDS='1',GOMAXPROCS='1',GOMEMLIMIT='128MiB',VERDANDI_NO_SOURCE='1' if mode=='replay-only' else '0',VERDANDI_NO_COMPUTE='1' if mode=='source-only' else '0',VERDANDI_NO_COMPACT='1' if mode=='source-only' else '0')
 args=[str(R/('verdandi-fanout-'+ver+'.exe')),'control-only' if mode=='none' else 'combo',str(root)]
 if mode!='none':args +=[str(Path(r'D:\Eidos-Admission-20261019\pg-raw')),'']
 c=Child(args,env,True,1024,10000);c.proc.cpu_affinity([16,17]);c.proc.nice(psutil.NORMAL_PRIORITY_CLASS);CURRENT['root']=c.p.pid;return c
def save_child(c,root,samples):
 (root/'events.jsonl').write_text('\n'.join(json.dumps(x) for x in c.events),encoding='utf-8');(root/'stderr.txt').write_text(''.join(c.err),encoding='utf-8');(root/'resources.json').write_text(json.dumps(samples),encoding='utf-8')
def phase(name,ver,mode,rows=6000,fault=False):
 root=O/name;root.mkdir();CURRENT.update(name=name,root=None);a=time.time();time.sleep(15);b=time.time();pre=stats(a,b)
 res={'name':name,'version':ver,'requested_mode':mode,'source_rows':rows,'prewindow':{'start':a,'end':b,'stats':pre,'gates':gate(pre)}};c=None;samples=[];done=None;inj=None;closed=None;seen=0
 try:
  if mode!='none' and not all(all(x.values()) for x in gate(pre).values()):res['not_started_reason']='HARD_PREWINDOW_FAILED';mode='none'
  if ver=='v5' and mode!='none':
   guard=root/'preflight';guard.mkdir();g=launch(ver,guard,'none',rows)
   try:
    g.wait_event('controller_ready',20);time.sleep(12);decision=api('/admit',{'id':name+'-preflight','role':'compute','resources':{'memory_mib':192,'cpu_milli':400,'spill_mib':2048,'slots':1}});res['preflight_decision']=decision;res['preflight_status']=api('/status')
    if decision['outcome']=='ADMITTED':api('/release',{'id':name+'-preflight'})
    if decision['outcome']!='ADMITTED':res['not_started_reason']='GOVERNOR_PREFLIGHT_REJECTED';mode='none'
   finally:save_child(g,guard,[]);g.close();CURRENT['root']=None
   time.sleep(.5)
  res['actual_mode']=mode;c=launch(ver,root,mode,rows);start=time.time()
  if mode=='none':c.wait_event('controller_ready',20)
  while True:
   for ev in c.events[seen:]:
    if ev['type']=='done':done=ev
    if fault and inj is None and ev['type']=='engine_started' and ev.get('name')=='AB':
     psutil.Process(ev['worker_pid']).kill();inj={'utc':time.time(),'worker_pid':ev['worker_pid'],'engine_pid':ev['engine_pid']}
   seen=len(c.events)
   if inj and closed is None and not psutil.pid_exists(inj['engine_pid']):closed=time.time()
   samples.append({'utc':time.time(),**acct(c)})
   if mode=='none' and time.time()-start>=93:break
   if done and time.time()-start>=93:break
   if c.p.poll() is not None and not done and mode!='none':res['runtime_error']=c.err[-8:];break
   if time.time()-start>420:res['deadline_exceeded']=True;break
   time.sleep(.1)
  active_end=done['utc']/1e9 if done else time.time();tail=time.time()
  if mode=='none':res['zero_load_status']=api('/status');c.close();CURRENT['root']=None
  time.sleep(30);end=time.time()
  for label,x,y in [('first93',start,min(start+93,tail)),('active',start,active_end),('full',start,end),('tail',tail,end)]:
   st=stats(x,y);gg=gate(st);res[label]={'start':x,'end':y,'stats':st,'gates':gg,'pass':all(all(v.values()) for v in gg.values())}
  res.update(start=start,workend=active_end,end=end,work_seconds=active_end-start,completed=done is not None,job_cpu_s=max(x['cpu_s'] for x in samples),peak_commit_mib=max(x['peak_job_commit'] for x in samples)/2**20,fault=inj,orphan_gone_seconds=closed-inj['utc'] if inj and closed else None)
 finally:
  if c:save_child(c,root,samples);c.close()
  CURRENT['root']=None
 (root/'result.json').write_text(json.dumps(res,indent=2),encoding='utf-8');REPORT['phases'].append(res);(O/'campaign.json').write_text(json.dumps(REPORT,indent=2),encoding='utf-8')
 print(json.dumps({'phase':name,'actual':res.get('actual_mode'),'complete':res.get('completed'),'seconds':round(res.get('work_seconds',0),2),'passes':{k:res[k]['pass'] for k in ['first93','active','full','tail']},'reject':res.get('not_started_reason')}),flush=True);return res
linux=windows=None;since=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
try:
 linux=Stream(['docker','run','--rm','--name','eidos-candidate-load-20261019','--network','eidos-mp-20261018','--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={R},target=/code,readonly','verdandi-governor:20261017','/usr/bin/python3','/code/ops.py'],'linux-ops')
 windows=Stream([sys.executable,str(R/'host_probe.py')],'windows-ops');threading.Thread(target=control,daemon=True).start();threading.Thread(target=telemetry,daemon=True).start();threading.Thread(target=attribution,daemon=True).start();time.sleep(10)
 a=time.time();vm=float(subprocess.check_output(['docker','exec','eidos-candidate-load-20261019','/usr/bin/python3','-c','import time;print(time.time())']));b=time.time();VMOFFSET=vm-(a+b)/2;REPORT['clock']={'offset':VMOFFSET,'uncertainty':(b-a)/2}
 plan=[('zero-before','v4','none'),('source-only','v4','source-only'),('zero-middle','v4','none'),('replay-only','v4','replay-only'),('full-v4','v4','full'),('zero-after-v4','v4','none'),('full-v5-1','v5','full'),('full-v5-2','v5','full'),('full-v5-3','v5','full'),('zero-after-v5','v5','none')]
 (O/'protocol.json').write_text(json.dumps({'plan':plan,'limits':LIMITS,'rows':6000,'dag_inputs_each':600000,'rounds':1,'compactions':1,'cpu_rate':1000,'memory_mib':1024,'observation_min_seconds':93,'tail_seconds':30,'deadline_seconds':420,'no_baseline_retry':True},indent=2),encoding='utf-8')
 for name,ver,mode in plan:phase(name,ver,mode)
 candidate=[x for x in REPORT['phases'] if x['name'].startswith('full-v5-')]
 if len(candidate)==3 and all(x.get('actual_mode')=='full' and x['completed'] and all(x[k]['pass'] for k in ['first93','active','full','tail']) for x in candidate):phase('full-v5-fault','v5','full',fault=True)
except BaseException as e:REPORT['failure']={'type':type(e).__name__,'message':str(e),'trace':traceback.format_exc()};print(traceback.format_exc(),flush=True)
finally:
 STOP.set()
 if windows:windows.p.kill();windows.p.wait(10)
 if linux:subprocess.run(['docker','stop','eidos-candidate-load-20261019'],stdout=subprocess.DEVNULL);linux.p.wait(20)
 for i,n in enumerate(['eidos-mp-a-20261018','eidos-mp-b-20261018']):
  p=subprocess.run(['docker','logs','--since',since,n],capture_output=True,text=True,encoding='utf-8');(O/f'source-{i}-sql.log').write_text(p.stdout+p.stderr,encoding='utf-8')
 (O/'campaign.json').write_text(json.dumps(REPORT,indent=2),encoding='utf-8');print('CAMPAIGN COMPLETE',flush=True)
