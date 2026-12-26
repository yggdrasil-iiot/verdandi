import os,sys,time,json,signal,subprocess,pathlib,threading,psutil
out=pathlib.Path('/out');job=out/'job';job.mkdir(parents=True,exist_ok=True);inp=pathlib.Path('/inputs')
def path(p):return str(p).replace("'","''")
scan=lambda i:f"read_csv('{path(job/f'source{i}.csv')}',header=false,columns={{'id':'BIGINT','station_id':'INTEGER','raw_value':'INTEGER'}},buffer_size=1048576,parallel=false,max_line_size=4096)"
sql=f"""SET memory_limit='32MB'; SET threads=2; SET preserve_insertion_order=false; SET temp_directory='{job}/spill'; SET max_temp_directory_size='2GB';
PRAGMA enable_profiling='json'; SET profiling_output='{job}/join-profile.json';
ATTACH '{job}/join.duckdb' AS work;
CREATE TABLE work.joined AS SELECT a.id,a.station_id,(a.raw_value::BIGINT+b.raw_value)*10-25 AS v,repeat(md5(b.id::VARCHAR),4) AS tag FROM {scan(1)} a JOIN {scan(2)} b ON a.id=b.id WHERE a.id<=1000000 AND b.id<=1000000;
SET memory_limit='128MB'; SET profiling_output='{job}/sort-profile.json';
COPY (SELECT * FROM work.joined ORDER BY md5(id::VARCHAR),id) TO '{job}/output.csv.part' (HEADER false);
"""
(job/'query.sql').write_text(sql)
children=[];stop=threading.Event();run=os.environ['EIDOS_RUN_ID'];ctrl=pathlib.Path(os.environ.get('EIDOS_CTRL_PATH','/ctrl')+'/state.json');start=time.time();states={};lastmetrics=0
def emit(v):print(json.dumps(dict(utc=time.time(),**v)),flush=True)
def wait_stopped(p):
 deadline=time.monotonic()+5
 while time.monotonic()<deadline:
  if p.poll() is not None:raise RuntimeError('child exited before admission')
  if psutil.Process(p.pid).status()==psutil.STATUS_STOPPED:return
  time.sleep(.005)
 raise TimeoutError('child stop handshake')
def supervise():
 global lastmetrics
 while not stop.wait(.02):
  try:
   c=json.loads(ctrl.read_text());valid=c['run']==run and time.monotonic_ns()<=c['expires_mono_ns'];mode=c['mode'] if valid else 'PAUSED';reason=c['reason'] if valid else 'control_stale'
  except Exception:c={};mode='PAUSED';reason='control_missing'
  active_kind=next((k for pp,ff,k in list(children) if pp.poll() is None),None)
  for p,f,kind in list(children):
   if p.poll() is not None:continue
   allow=(mode=='NORMAL' or (kind=='join' and ((mode=='DEGRADED' and time.monotonic()%1<.25) or (mode=='RECOVERING' and time.monotonic()%1<.5))))
   allow=allow and kind==active_kind and (mode!='NORMAL' or time.monotonic()%1<(.75 if kind=='join' else .5))
   if states.get(p.pid)!=allow:
    try:os.killpg(p.pid,signal.SIGCONT if allow else signal.SIGSTOP)
    except ProcessLookupError:continue
    states[p.pid]=allow;emit({'type':'actuator','kind':kind,'pid':p.pid,'allow':allow,'mode':mode,'reason':reason,'epoch':c.get('epoch')})
  if time.monotonic()-lastmetrics>=.5:
   metrics=[]
   for p,f,kind in list(children):
    if p.poll() is not None:continue
    try:
     pp=psutil.Process(p.pid);tree=[pp]+pp.children(recursive=True)
     metrics.append({'kind':kind,'cpu_s':sum(x.cpu_times().user+x.cpu_times().system for x in tree),'statuses':[x.status() for x in tree]})
    except psutil.Error:pass
   emit({'type':'process_metrics','mode':mode,'groups':metrics});lastmetrics=time.monotonic()
threading.Thread(target=supervise,daemon=True).start()
for i in [1,2]:
 f=open(out/f'compact{i}.log','w');cmd=['/app/eidos-cs','compact',str(inp/f'source{i}.sqlite'),str(out/f'compact{i}.gz')]
 p=subprocess.Popen(['/usr/bin/python3','/code/hold_exec.py',*cmd],stdout=f,stderr=subprocess.STDOUT,start_new_session=True);wait_stopped(p);children.append((p,f,f'compact{i}'))
f=open(out/'join.log','w');cmd=['/app/eidos-cs','join',str(inp/'source1.sqlite'),str(inp/'source2.sqlite'),str(job),'/app/duckdb']
p=subprocess.Popen(['/usr/bin/python3','/code/hold_exec.py',*cmd],stdout=f,stderr=subprocess.STDOUT,start_new_session=True);wait_stopped(p);children.append((p,f,'join'))
codes=[]
for p,f,k in children:codes.append(p.wait());f.close()
# Existing output Flush(true) is retained. Durably publish parent directory entries.
for directory in [job,out]:
 fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)
stop.set();result={'started_utc':start,'ended_utc':time.time(),'exit_codes':codes,'network_database_access':False};(out/'worker-result.json').write_text(json.dumps(result));emit(dict(type='worker_done',**result))
sys.exit(0 if all(c==0 for c in codes) else 2)

