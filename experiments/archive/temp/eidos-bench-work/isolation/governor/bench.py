import os,sys,time,json,threading,pathlib,subprocess,statistics,urllib.request,ast,sqlite3,hashlib
ROOT=pathlib.Path(__file__).parent.parent;CODE=ROOT/'governor';STAMP=time.strftime('%Y%m%d-%H%M%S');RUN=CODE/'runs'/STAMP;RUN.mkdir(parents=True);OTHER=pathlib.Path('D:/Eidos-Isolation-Bench-20261017/govruns')/STAMP;OTHER.mkdir(parents=True)
IMAGE='eidos-governor:20261017';NET='eidos-isolation-20261017';RID='gov-'+STAMP;CONTROL='eidos-gov-ctrl-'+STAMP;OFFSET=0
# Reuse source audit and independent payload validator only, without controller startup side effects.
tree=ast.parse((ROOT/'controller.py').read_text());env={'subprocess':subprocess,'psycopg':__import__('psycopg'),'sqlite3':sqlite3,'hashlib':hashlib,'SOURCES':['eidos-join-a-20261017','eidos-join-b-20261017']}
for name in ['call','snapshot','delta','validate_prefix']:
 node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name);exec(compile(ast.Module(body=[node],type_ignores=[]),'existing_validator','exec'),env)
snapshot=env['snapshot'];delta=env['delta'];validate=env['validate_prefix']
def call(a):return subprocess.check_output(a,text=True,encoding='utf8').strip()
def request(path,data=None):
 body=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:55449'+path,data=body,headers={'Content-Type':'application/json'}),timeout=2) as r:return json.load(r)
class Stream:
 def __init__(self,args,file):
  self.rows=[];self.lock=threading.Lock();self.file=open(file,'w',encoding='utf8');self.p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8')
  self.t=threading.Thread(target=self.read,daemon=True);self.t.start();self.err=[];threading.Thread(target=lambda:self.err.extend(self.p.stderr.readlines()),daemon=True).start()
 def read(self):
  for line in self.p.stdout:
   try:v=json.loads(line);v['received_host_utc']=time.time()
   except Exception:continue
   self.file.write(json.dumps(v)+'\n');self.file.flush()
   with self.lock:self.rows.append(v)
 def close(self):
  self.t.join(10);self.file.close()
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else None
def stats(start,end):
 out={}
 for cohort,s,typ in [('linux',ops,'samples'),('windows',host,'host_samples')]:
  with s.lock:rr=list(s.rows)
  for port,db in [('55440','db-a'),('55441','db-b')]:
   off=OFFSET if cohort=='linux' else 0;dest=db if cohort=='linux' else int(port);li,gi=(3,4) if cohort=='linux' else (2,3)
   a=[x for r in rr if r.get('type')==typ for x in r['samples'] if x[1]==dest and start+off<=x[0]<end+off]
   e=[x for r in rr if r.get('type')==typ for x in r['errors'] if x[1]==dest and start+off<=x[0]<end+off]
   lat=[x[li] for x in a];total=[x[li]+x[gi] for x in a]
   out[cohort+'/'+db]={'n':len(a),'tps':len(a)/(end-start),'p95':pct(lat,.95),'p99':pct(lat,.99),'max':max(lat) if lat else None,'scheduled_p99':pct(total,.99),'lag_p99':pct([x[gi] for x in a],.99),'errors':e}
 return out
def gate(s,limits):
 return {k:{'rtt':v['p99']<=limits[k]['hard'],'scheduled':v['scheduled_p99']<=limits[k]['scheduled'],'rate':v['tps']>=(180 if k.startswith('linux') else 20)*.95,'no_errors':not v['errors']} for k,v in s.items()}
def cleanup(d):
 if not d.resolve().is_relative_to(OTHER.resolve()):raise RuntimeError('unsafe scratch cleanup')
 for f in d.rglob('*'):
  if f.is_file() and (f.suffix in ['.csv','.duckdb','.gz','.part'] or 'spill' in f.parts):f.unlink()
def provision(label,mode,storage,compute):
 base=(ROOT/'governor'/'c-runs'/STAMP/label) if storage=='C' else OTHER/label;base.mkdir(parents=True)
 names=[];captures=[]
 if mode:
  for i,db in enumerate(['db-a','db-b']):
   name='eidos-gov-'+STAMP+'-'+label+f'-{i}';d=base/f'capture{i+1}';d.mkdir()
   volume='eidos-gov-native-'+STAMP+'-'+label+f'-{i}'
   if storage=='native':call(['docker','volume','create',volume]);mount=f'type=volume,source={volume},target=/out'
   else:mount=f'type=bind,source={d},target=/out'
   argv=['docker','run','-d','--name',name,'--network',NET,'--cpuset-cpus','2,3','--cpus','1','--memory','512m','--memory-swap','512m','--mount',mount,'-e','EIDOS_CONTROL_URL=http://control:8090','-e','EIDOS_GROUP='+db,'-e','EIDOS_RUN_ID='+RID]
   if mode!='synthetic':argv+=['-e',f'EIDOS_PG=Host={db};Database=eidosbench;Username=postgres;Password=eidos-bench-only;Pooling=false;Application Name=isolation-capture']
   call(argv+[IMAGE,'/bin/sleep','infinity']);names.append(name);captures.append((name,d,i))
 if compute:
  name='eidos-gov-'+STAMP+'-'+label+'-compute';d=base/'compute';d.mkdir()
  call(['docker','run','-d','--name',name,'--network','none','--cpuset-cpus','4,5','--cpus','2','--memory','1536m','--memory-swap','1536m','--mount',f'type=bind,source={OTHER.parent.parent}/inputs,target=/inputs,readonly','--mount',f'type=bind,source={d},target=/out','--mount',f'type=bind,source={CODE},target=/code,readonly','--mount',f'type=volume,source={CONTROL},target=/ctrl,readonly','-e','EIDOS_READ_ONLY=1','-e','EIDOS_RUN_ID='+RID,IMAGE,'/bin/sleep','infinity']);names.append(name)
 return base,names,captures
def phase(label,mode,storage,compute,enabled,seconds,limits,inject=False):
 base,names,captures=provision(label,mode,storage,compute)
 time.sleep(5);idle0=time.time();time.sleep(10);idle1=time.time()
 request('/configure',{'limits':limits,'enabled':enabled})
 before=snapshot();start=time.time();children=[];files=[]
 for name,d,i in captures:
  f=open(d/'events.log','w');p=subprocess.Popen(['docker','exec',name,'/app/eidos-cs','probe',mode,'/out',str(seconds),'100','200'],stdout=f,stderr=subprocess.STDOUT);children.append((p,name));files.append(f)
 if compute:
  f=open(base/'compute/actuator.jsonl','w');p=subprocess.Popen(['docker','exec',names[-1],'/usr/bin/python3','/code/worker_guard.py'],stdout=f,stderr=subprocess.STDOUT);children.append((p,names[-1]));files.append(f)
 fault=None
 deadline=time.monotonic()+seconds+3
 while time.monotonic()<deadline:
  if inject and fault is None and time.time()-start>=20:fault={'start':time.time(),'response':request('/fault',{'seconds':2})}
  time.sleep(.1)
 end=time.time();exit_codes={}
 for p,name in children:
  if p.poll() is None:
   subprocess.run(['docker','kill',name],stdout=subprocess.DEVNULL);p.wait(timeout=20);exit_codes[name]='deadline_killed'
  else:exit_codes[name]=p.returncode
 for f in files:f.close()
 time.sleep(.5);after=snapshot();measured=stats(start,end);g=gate(measured,limits)
 r={'label':label,'enabled':enabled,'mode':mode,'storage':storage,'compute':compute,'start':start,'end':end,'clock_offset':OFFSET,'limits':limits,'idle':stats(idle0,idle1),'operational':measured,'gate':g,'rtt_pass':all(x['rtt'] and x['no_errors'] for x in g.values()),'end_to_end_pass':all(x['rtt'] and x['scheduled'] and x['rate'] and x['no_errors'] for x in g.values()),'delta':delta(before,after),'exit_codes':exit_codes,'fault':fault,'path':str(base),'integrity':{},'broker_state':request('/state')}
 for name,d,i in captures:
  if storage=='native':
   call(['docker','cp',name+':/out/.',str(d)])
  if mode!='query':r['integrity'][str(i)]=validate(d,[55440,55441][i])
 if compute and (base/'compute/worker-result.json').exists():
  wr=json.loads((base/'compute/worker-result.json').read_text());r['worker']=wr;r['compute_completed']=wr['exit_codes']==[0,0,0]
  if r['compute_completed']:
   meta=json.loads((base/'compute/job/result.json').read_text());actual=hashlib.file_digest(open(base/'compute/job/output.csv','rb'),'sha256').hexdigest();assert actual==meta['sha']=='0fa015846d3df5613abfef6adaffcd0a2284951c4ee87220638a84a835ce9d5d'
   r['sha']=actual
   for k in ['join','sort']:r[k+'_spill_mib']=json.loads((base/f'compute/job/{k}-profile.json').read_text())['system_peak_temp_dir_size']/2**20
 else:r['compute_completed']=False if compute else None
 results['runs'].append(r);(RUN/'measurements.json').write_text(json.dumps(results,indent=2))
 print(json.dumps({'label':label,'rtt_pass':r['rtt_pass'],'end_to_end_pass':r['end_to_end_pass'],'compute_completed':r['compute_completed'],'p99':{k:round(v['p99'],3) for k,v in measured.items()},'rows':{k:sum(x['rows'] for x in v) for k,v in r['integrity'].items()}}),flush=True)
 if compute:cleanup(base/'compute')
 for name in names:subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,check=True)
 return r
results={'run':RID,'root':str(RUN),'scope':'Docker Desktop shared VM, rootfs C; data path or native-volume controls','runs':[]}
ops=host=broker=metrics=wal=None
try:
 call(['docker','volume','create',CONTROL])
 broker=Stream(['docker','run','--name','eidos-gov-broker-'+STAMP,'--network',NET,'--network-alias','control','--cpuset-cpus','8','--cpus','.5','--memory','192m','--memory-swap','192m','-p','127.0.0.1:55449:8090','--mount',f'type=volume,source={CONTROL},target=/ctrl','--mount',f'type=bind,source={CODE},target=/code,readonly','-e','EIDOS_RUN_ID='+RID,IMAGE,'/usr/bin/python3','/code/broker.py'],RUN/'broker.jsonl')
 for _ in range(100):
  try:request('/state');break
  except OSError:time.sleep(.1)
 ops=Stream(['docker','run','--name','eidos-gov-load-'+STAMP,'--network',NET,'--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={CODE},target=/code,readonly',IMAGE,'/usr/bin/python3','/code/ops.py'],RUN/'linux-ops.jsonl')
 host=Stream([sys.executable,str(CODE/'host_probe.py')],RUN/'windows-probe.jsonl')
 metrics=Stream(['pwsh','-NoProfile','-File',str(ROOT/'host_metrics.ps1')],RUN/'host-metrics.jsonl')
 wal=Stream([sys.executable,str(ROOT/'wal_sampler.py'),str(RUN)],RUN/'wal-sampler-stdout.jsonl')
 time.sleep(15)
 t0=time.time();vm=float(call(['docker','exec','eidos-gov-broker-'+STAMP,'/usr/bin/python3','-c','import time;print(time.time())']));t1=time.time();OFFSET=vm-(t0+t1)/2;results['clock']={'offset':OFFSET,'uncertainty':(t1-t0)/2}
 print(json.dumps({'stage':'healthy_baseline_60s','run':str(RUN)}),flush=True)
 b0=time.time();time.sleep(60);b1=time.time();b=stats(b0,b1)
 limits={k:{'hard':max(v['p99']*1.1,v['p99']+5),'warn':min(max(v['p95']+2,3),max(v['p99']*1.1,v['p99']+5)*.85),'scheduled':max(v['scheduled_p99']*1.1,v['scheduled_p99']+5)} for k,v in b.items()}
 results.update(baseline=b,baseline_start=b0,baseline_end=b1,limits=limits);(RUN/'measurements.json').write_text(json.dumps(results,indent=2));print(json.dumps({'stage':'frozen_limits','limits':limits}),flush=True)
 cases=[('idle',None,'D',False),('query','query','D',False),('synthetic_D','synthetic','D',False),('synthetic_C','synthetic','C',False),('synthetic_native','synthetic','native',False),('capture_D','capture','D',False),('capture_native','capture','native',False),('combined_diagnostic','capture','D',True)]
 for rep in range(2):
  for label,mode,storage,compute in (cases if rep==0 else list(reversed(cases))):phase(label+'-'+str(rep),mode,storage,compute,False,40,limits)
 for rep in range(3):
  order=[False,True] if rep!=1 else [True,False]
  for enabled in order:phase(('governed' if enabled else 'fixed90')+'-'+str(rep),'capture','D',True,enabled,90,limits,inject=rep==2)
finally:
 for s in [host,metrics,wal]:
  if s:s.p.kill();s.p.wait(timeout=20);s.close()
 for name,s in [('eidos-gov-load-'+STAMP,ops),('eidos-gov-broker-'+STAMP,broker)]:
  if s:
   subprocess.run(['docker','stop',name],stdout=subprocess.DEVNULL);s.p.wait(timeout=20);s.close()
 (RUN/'measurements.json').write_text(json.dumps(results,indent=2))
 print(str(RUN),flush=True)

