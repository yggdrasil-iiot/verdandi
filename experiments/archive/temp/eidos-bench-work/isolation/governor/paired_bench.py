import pathlib,ast,os,sys,time,json,threading,subprocess,psycopg
ORIG=pathlib.Path(__file__).parent/'bench.py'
src=ORIG.read_text().split("results={'run':RID")[0]
# Preserve original harness definitions; tail is included, no early result selection.
src=src.replace("'-e','EIDOS_READ_ONLY=1'", "'--ipc=container:eidos-gov-broker-'+STAMP,'-e','EIDOS_CTRL_PATH=/dev/shm/eidos','-e','EIDOS_READ_ONLY=1'")
src=src.replace("'enabled':enabled})", "'enabled':enabled,'profile':PROFILE})")
src=src.replace("while time.monotonic()<deadline:", "drain_sent=False\n while time.monotonic()<deadline:")
src=src.replace("  time.sleep(.1)\n end=time.time()", "  if compute and PROFILE=='revised' and not drain_sent and (base/'compute/worker-result.json').exists():\n   request('/drain',{});drain_sent=True\n  time.sleep(.1)\n end=time.time()")
src=src.replace("if compute:cleanup(base/'compute')", "pass # defer scratch deletion beyond all measured operating windows")

src=src.replace("f'type=bind,source={d},target=/out','--mount',f'type=bind,source={CODE}", "(f'type=volume,source=eidos-causal-compute-'+STAMP+'-'+label+',target=/out' if storage=='native_compute' else f'type=bind,source={d},target=/out'),'--mount',f'type=bind,source={CODE}")
src=src.replace("time.sleep(.5);after=snapshot()", "if compute and storage=='native_compute':\n  (base/'compute/job').mkdir(exist_ok=True)\n  for ff in ['worker-result.json','job/result.json','job/join-profile.json','job/sort-profile.json','join.log','compact1.log','compact2.log']:\n   subprocess.run(['docker','cp',names[-1]+':/out/'+ff,str(base/'compute'/ff)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n time.sleep(.5);after=snapshot()")
src=src.replace("actual=hashlib.file_digest(open(base/'compute/job/output.csv','rb'),'sha256').hexdigest()", "actual=(call(['docker','exec',names[-1],'sha256sum','/out/job/output.csv']).split()[0] if storage=='native_compute' else hashlib.file_digest(open(base/'compute/job/output.csv','rb'),'sha256').hexdigest())")
src=src.replace("if compute:cleanup(base/'compute')","pass # retain measured scratch; defer deletion")
src=src.replace("str(seconds),'100','200'","str(CAPTURE_SECONDS),'100','200'")
src=src.replace("deadline=time.monotonic()+seconds+3","deadline=time.monotonic()+seconds")
exec(compile(src,str(ORIG),'exec'))
CODE=ROOT/'governor'/'revision';CAPTURE_SECONDS=90;PROFILE='old'
results={'run':RID,'root':str(RUN),'scope':'paired legacy/revised Governor; common memory IPC; frozen prior limits','runs':[]}
prior=json.loads((ROOT/'governor/runs/20261017-101701/measurements.json').read_text())
limits=prior['limits'];results['limits']=limits;results['baseline']=prior['baseline'];results['baseline_source']='20261017-101701'
sources=['eidos-join-a-20261017','eidos-join-b-20261017']
conns={g:psycopg.connect(host='127.0.0.1',port=p,dbname='eidosbench',user='postgres',password='eidos-bench-only',autocommit=True,application_name='eidos-causal-maintenance') for g,p in zip(sources,[55440,55441])}
settings=['autovacuum','checkpoint_timeout','max_wal_size','log_autovacuum_min_duration','log_checkpoints','wal_sync_method']
original={g:{n:c.execute('SELECT setting FROM pg_settings WHERE name=%s',(n,)).fetchone()[0] for n in settings} for g,c in conns.items()}
results['original_settings']=original
def configure(mode):
 for g,c in conns.items():
  vals=original[g].copy()
  vals.update(log_autovacuum_min_duration='0',log_checkpoints='on')
  if mode!='auto':vals.update(autovacuum='off',checkpoint_timeout='3600',max_wal_size='8192')
  for n,v in vals.items():c.execute("ALTER SYSTEM SET "+n+"='"+v+"'")
  c.execute('SELECT pg_reload_conf()')
 time.sleep(2)
 for c in conns.values():c.execute('CHECKPOINT')
 time.sleep(10)
 with open(RUN/'source-settings.jsonl','a') as f:
  for g,c in conns.items():f.write(json.dumps({'utc':time.time(),'mode':mode,'group':g,'settings':c.execute("SELECT json_object_agg(name,setting) FROM pg_settings WHERE name=ANY(%s)",(settings,)).fetchone()[0]})+'\n')
events=[]
def force(kind,delay):
 time.sleep(delay)
 def one(g,port):
  c=psycopg.connect(host='127.0.0.1',port=port,dbname='eidosbench',user='postgres',password='eidos-bench-only',autocommit=True,application_name='eidos-causal-maintenance')
  ev={'kind':kind,'group':g,'start':time.time()}
  try:
   if kind=='checkpoint':c.execute('CHECKPOINT')
   else:c.execute('VACUUM (ANALYZE) operational')
   ev['ok']=True
  except Exception as e:ev['error']=str(e)
  ev['end']=time.time();events.append(ev);c.close()
 ts=[threading.Thread(target=one,args=(g,p)) for g,p in zip(sources,[55440,55441])]
 for t in ts:t.start()
 for t in ts:t.join()
ops=host=broker=metrics=wal=observer=independent=None
try:
 call(['docker','volume','create',CONTROL])
 broker=Stream(['docker','run','--name','eidos-gov-broker-'+STAMP,'--network',NET,'--network-alias','control','--cpuset-cpus','8','--cpus','.5','--memory','192m','--memory-swap','192m','-p','127.0.0.1:55449:8090','--ipc=shareable','--shm-size','16m','-e','EIDOS_CTRL_PATH=/dev/shm/eidos','--mount',f'type=bind,source={CODE},target=/code,readonly','-e','EIDOS_RUN_ID='+RID,IMAGE,'/usr/bin/python3','/code/broker.py'],RUN/'broker.jsonl')
 # worker needs same control volume for old harness; broker uses volume, tmpfs removed below by launcher
 for _ in range(100):
  try:request('/state');break
  except OSError:time.sleep(.1)
 ops=Stream(['docker','run','--name','eidos-gov-load-'+STAMP,'--network',NET,'--cpuset-cpus','6,7','--cpus','1','--memory','256m','--mount',f'type=bind,source={CODE},target=/code,readonly',IMAGE,'/usr/bin/python3','/code/ops.py'],RUN/'linux-ops.jsonl')
 host=Stream([sys.executable,str(CODE/'host_probe.py')],RUN/'windows-probe.jsonl')
 metrics=Stream(['pwsh','-NoProfile','-File',str(ROOT/'host_metrics.ps1')],RUN/'host-metrics.jsonl')
 independent=Stream([sys.executable,str(CODE/'independent_host.py'),str(RUN)],RUN/'independent-launcher.jsonl')
 for ready_attempt in range(100):
  try:
   if call(['docker','inspect','--format','{{.State.Running}}','eidos-gov-load-'+STAMP])=='true':break
  except subprocess.CalledProcessError:pass
  time.sleep(.1)
 else:raise RuntimeError('load container not ready for observer')
 observer=Stream(['docker','exec','eidos-gov-load-'+STAMP,'/usr/bin/python3','/code/causal_observer.py'],RUN/'causal-observer.jsonl')
 for sample_attempt in range(100):
  with observer.lock:seen_groups={v.get('group') for v in observer.rows if v.get('type')=='source'}
  if seen_groups=={'db-a','db-b'}:break
  if observer.p.poll() is not None:raise RuntimeError('source observer exited: '+''.join(observer.err))
  time.sleep(.1)
 else:raise RuntimeError('source observer missing initial samples')
 time.sleep(30)
 t0=time.time();vm=float(call(['docker','exec','eidos-gov-broker-'+STAMP,'/usr/bin/python3','-c','import time;print(time.time())']));t1=time.time();OFFSET=vm-(t0+t1)/2;results['clock']={'offset':OFFSET,'uncertainty':(t1-t0)/2}
 results['initial_health']=stats(time.time()-20,time.time())
 print(json.dumps({'stage':'ready','run':str(RUN),'limits':limits,'initial_health':results['initial_health']}),flush=True)
 configure('auto')
 for rep in range(3):
  for profile in (['old','revised'] if rep!=1 else ['revised','old']):
   PROFILE=profile
   CODE=ROOT/'governor'/('paired_old' if profile=='old' else 'revision')
   r=phase(profile+'-'+str(rep),'capture','D',True,True,123,limits)
   r['profile']=profile;r['capture_seconds']=90;r['standard93']=stats(r['start'],r['start']+93)
   r['standard93_gate']=gate(r['standard93'],limits)
   r['tail']=stats(r['start']+93,r['end']);r['tail_gate']=gate(r['tail'],limits)
   (RUN/'measurements.json').write_text(json.dumps(results,indent=2))

finally:
 for g,c in conns.items():
  for n,v in original[g].items():c.execute("ALTER SYSTEM SET "+n+"='"+v+"'")
  c.execute('SELECT pg_reload_conf()');c.close()
 for s in [host,metrics,independent]:
  if s:s.p.kill();s.p.wait(timeout=20);s.close()
 for name,s in [('eidos-gov-load-'+STAMP,ops),('eidos-gov-broker-'+STAMP,broker)]:
  if s:
   subprocess.run(['docker','stop',name],stdout=subprocess.DEVNULL);s.p.wait(timeout=20);s.close()
 if observer:observer.p.wait(timeout=20);observer.close()
 for g in sources:
  (RUN/(g+'-postgres.log')).write_text(subprocess.check_output(['docker','logs','--since',str(int(results['runs'][0]['start'])-60) if results['runs'] else '5m',g],stderr=subprocess.STDOUT,text=True,encoding='utf8'))
 (RUN/'measurements.json').write_text(json.dumps(results,indent=2));(RUN/'observer-stderr.txt').write_text(''.join(observer.err) if observer else 'not started');print(str(RUN),flush=True)





