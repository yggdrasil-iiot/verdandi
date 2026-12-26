from pathlib import Path
import shutil
g=Path(__file__).parent;rev=g/'revision';rev.mkdir(exist_ok=True)
for n in ['broker.py','worker_guard.py','hold_exec.py','ops.py','host_probe.py','independent_host.py','causal_observer.py']:
 src=g/'causal'/n
 if src.exists():shutil.copy(src,rev/n)
b=(rev/'broker.py').read_text(encoding='utf-8-sig')
b=b.replace("ROOT=pathlib.Path('/ctrl')","ROOT=pathlib.Path(os.environ.get('EIDOS_CTRL_PATH','/ctrl'))")
b=b.replace("fault_until=0","fault_until=0\nsource_health={};drain_until=0")
b=b.replace("metrics={};severe=[];warn=[]","""metrics={};severe=[];warn=[]
 for g in groups:
  h=source_health.get(g)
  if h is None or now-h['received_mono']>2:severe.append('source_health_stale:'+g);continue
  if h.get('maintenance'):warn.append('source_maintenance:'+g)
  ms=h.get('wal_durable_ms')
  if ms is not None:
   if ms>7:severe.append('wal_durable>7ms:'+g)
   elif ms>4.5:warn.append('wal_durable>4.5ms:'+g)
 if now<drain_until:severe.append('post_work_drain')
""")
b=b.replace("state['metrics']=metrics","state['metrics']=metrics\n state['operational_health']='VIOLATED' if any(x.startswith(('latency:','stale:','source_health_stale:')) for x in severe) else ('UNKNOWN' if not metrics else 'HEALTHY')\n state['source_health']={g:{k:v for k,v in h.items() if k!='received_mono'} for g,h in source_health.items()}\n state['draining']=now<drain_until")
b=b.replace("fault_until\n","fault_until,drain_until\n")
b=b.replace("if self.path=='/telemetry':","""if self.path=='/source_health':
    source_health[v['group']]={**v,'received_mono':now};evaluate();self.send({'ok':True});return
   if self.path=='/drain':
    drain_until=max(drain_until,now+15);last_warn=now;last_bad=now;switch('PAUSED','post_work_drain');self.send({'ok':True});return
   if self.path=='/telemetry':""")
# Recovery from deliberate drain still requires the existing healthy steps.
(rev/'broker.py').write_text(b)
w=(rev/'worker_guard.py').read_text(encoding='utf-8-sig').replace("ctrl=pathlib.Path('/ctrl/state.json')","ctrl=pathlib.Path(os.environ.get('EIDOS_CTRL_PATH','/ctrl')+'/state.json')")
w=w.replace("for p,f,kind in list(children):\n   if p.poll() is not None:continue","active_kind=next((k for pp,ff,k in list(children) if pp.poll() is None),None)\n  for p,f,kind in list(children):\n   if p.poll() is not None:continue",1)
w=w.replace("if states.get(p.pid)!=allow:","allow=allow and kind==active_kind and (mode!='NORMAL' or time.monotonic()%1<(.75 if kind=='join' else .5))\n   if states.get(p.pid)!=allow:",1)
w=w.replace("stop.set();result=","""# Existing output Flush(true) is retained. Durably publish parent directory entries.
for directory in [job,out]:
 fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
 try:os.fsync(fd)
 finally:os.close(fd)
stop.set();result=""")
(rev/'worker_guard.py').write_text(w)
o=(rev/'causal_observer.py').read_text(encoding='utf-8-sig')
o=o.replace("import time,json,psycopg2,pathlib","import time,json,psycopg2,pathlib,urllib.request\nprev={}")
o=o.replace("print(json.dumps({'type':'source','utc':time.time(),'group':g,'stats':cur.fetchone()[0]},default=str),flush=True)","""stats=cur.fetchone()[0]
   print(json.dumps({'type':'source','utc':time.time(),'group':g,'stats':stats},default=str),flush=True)
   old=prev.get(g);wal=stats['wal'];ms=None
   if old:
    dw=wal['wal_write']-old['wal_write'];ds=wal['wal_sync']-old['wal_sync']
    # Combined durable boundary: open_datasync includes sync in write time.
    if dw>0:ms=((wal['wal_write_time']-old['wal_write_time'])+(wal['wal_sync_time']-old['wal_sync_time']))/dw
   if not old or wal['wal_write']!=old['wal_write']:prev[g]=wal
   maint=any(x['backend_type']=='autovacuum worker' or (x['backend_type']=='checkpointer' and x['wait_event']!='CheckpointerMain') for x in stats.get('active') or [])
   if n%5==0:
    body=json.dumps({'group':g,'wal_durable_ms':ms,'maintenance':maint,'sample_utc':time.time()}).encode()
    try:urllib.request.urlopen(urllib.request.Request('http://control:8090/source_health',data=body,headers={'Content-Type':'application/json'}),timeout=.25).close()
    except Exception:pass""")
(rev/'causal_observer.py').write_text(o)
import py_compile
for p in rev.glob('*.py'):py_compile.compile(str(p),doraise=True)
print('revision syntax OK')

