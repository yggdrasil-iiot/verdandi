"""Real combo/controller kills with PostgreSQL capture and immutable D: file inputs.
Metrics are synthetic for deterministic recovery; this is not a throughput/SLO qualification.
"""
import gzip,hashlib,json,os,psutil,shutil,sqlite3,subprocess,threading,time,urllib.request,traceback
from pathlib import Path
from winjob import Child
R=Path(__file__).parent;O=R.parent/('combo-recovery-'+os.environ['VERDANDI_RUN_TAG']);O.mkdir()
RAW=Path(r'D:\Eidos-Control-20261019\raw-60000')
NAMES=['eidos-mp-a-20261018','eidos-mp-b-20261018']
original=[json.loads(x) for x in subprocess.check_output(['docker','inspect','--format','{{json .State}}',*NAMES],text=True).splitlines()]
children=[];stop=threading.Event();cases={};c=None

def api(path,data=None):
 b=json.dumps(data).encode() if data is not None else None
 with urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:58102'+path,data=b,headers={'Content-Type':'application/json'}),timeout=3) as r:return json.load(r)

def feed():
 limits=json.loads((R/'frozen-limits.json').read_text())
 while not stop.wait(.2):
  try:api('/metrics',{'stats':{k:{'n':180 if k.startswith('linux') else 20,'tps':180 if k.startswith('linux') else 20,'p99':5,'scheduled_p99':5,'errors':[]} for k in limits},'disk_free_mib':100000,'window_end':time.time()-.1,'data_age_ms':0,'host_cpu':10,'host_memory':50})
  except Exception:pass

def wait(fn,timeout=120):
 end=time.monotonic()+timeout
 while time.monotonic()<end:
  value=fn()
  if value:return value
  if c and c.p.poll() is not None:raise RuntimeError('controller exited: '+''.join(c.err)[-8000:])
  time.sleep(.03)
 raise TimeoutError(str(fn))

def start(root,point=''):
 global c
 env=dict(os.environ,VERDANDI_WORKER_LIMIT='1',GOMAXPROCS='1',GOMEMLIMIT='128MiB',VERDANDI_PACED='1',VERDANDI_TEST_FAULTS='1',VERDANDI_COMBO_CHECKPOINT=point,VERDANDI_ROWS='800',VERDANDI_COMPACTIONS='2',VERDANDI_DAG_ROUNDS='1',VERDANDI_STRICT='1')
 c=Child([str(R/'verdandi-fanout.exe'),'combo',str(root),str(root/'source'),''],env,True,1024,10000);children.append(c)
 c.wait_event('controller_ready',45)
 owner=next(e for e in c.events if e['type']=='local_root_limits');assert owner['exclusive_owner'] and owner['previous_tree_fenced']
 if point=='dag_publish':api('/test/checkpoint',{'point':'after_file_link','id':'round-01-AB'})
 return c

def snapshot(root):
 with sqlite3.connect(root/'background/store.sqlite') as db:
  cursors=dict(db.execute('select id,position from cursors'))
  if db.execute("select count(*) from sqlite_master where name='file_cursor'").fetchone()[0]:filepos=db.execute('select position from file_cursor').fetchone()[0]
  else:filepos=0
 for path in (root/'background/spool').glob('*.json'):
  v=json.loads(path.read_text());s=v['Task']['Stream']['ID'];cursors[s]=max(cursors[s],v['After'])
 with sqlite3.connect(root/'tasks.sqlite') as db:published={x[0] for x in db.execute('select task_id from task_publications')}
 return cursors,filepos,published

def check(root,old,crash):
 cursors,filepos,published=old
 assert not any(e['type']=='task_attempt_started' and e['id'] in published for e in c.events),'re-executed committed DAG output'
 assert not [e for e in c.events if e['type']=='pg_source_begin' and int(e['id'].split('-p')[1])<cursors.get(e['stream'],0)],'re-read sealed DB prefix'
 assert not [e for e in c.events if e['type']=='pg_file_source_read' and e['start']<filepos],'re-read durable file prefix'
 with sqlite3.connect(root/'background/store.sqlite') as db:
  rows=db.execute('select id,stream,position,n,payload,sha from raw order by stream,position').fetchall()
  count=0;backfill=0;position={s:s%4*10000+(1000000 if s%8>=4 else 0) for s in range(16)}
  for batch,s,after,n,payload,sha in rows:
   assert hashlib.sha256(payload).hexdigest()==sha
   lines=payload.splitlines();assert len(lines)==n
   for line in lines:
    ident,station,value=map(int,line.split(b','));position[s]+=1
    assert ident==position[s] and station==ident%97 and value==ident%10000+s//8
   assert position[s]==after and batch==f's{s}-p{after-n}'
   count+=n;backfill+=n if s%8>=4 else 0
  assert count==800 and backfill==160,(count,backfill)
  assert dict(db.execute('select id,position from cursors'))==position
  assert db.execute('select count(*) from gens').fetchone()[0]==2
  for index,path in db.execute('select id,path from gens'):
   with gzip.open(path,'rb') as f:actual=hashlib.file_digest(f,'sha256').hexdigest()
   assert actual==json.loads((RAW/'capture.json').read_text())['B']['SHA']
  fbytes=b''.join(x[0] for x in db.execute('select payload from file_chunks order by position'))
  assert hashlib.sha256(fbytes).hexdigest()==json.loads((RAW/'capture.json').read_text())['B']['SHA']
 with sqlite3.connect(root/'tasks.sqlite') as db:
  pubs=db.execute('select task_id,path,rows from task_publications').fetchall();assert len(pubs)==5
  assert db.execute('select count(*) from publication_intents').fetchone()[0]==0
  for name,path,n in pubs:
   assert n==60000
   seen=set()
   for line in Path(path).open('rb'):
    ident,value,pad=line.rstrip(b'\r\n').split(b',');ident=int(ident);value=int(value)
    assert 1<=ident<=60000 and ident not in seen;seen.add(ident);v=ident%10000
    expected={'AB':2*v+1,'BC':3*v+4,'A1':v*7,'A2':v*v,'M':9*v+7}[name.split('-')[-1]]
    assert value==expected,(name,ident,value,expected)
   assert len(seen)==60000
 status=next(e for e in c.events if e['type']=='done')['status'];assert not status['active'] and all(v==0 for v in status['reserved'].values()),status
 return {'raw_rows':count,'backfill_rows':backfill,'file_bytes':len(fbytes),'compaction_publications':2,'dag_publications':len(pubs),'rows_per_dag_output':60000,'reserved':status['reserved'],'sealed_prefix_requeries':0,'old_tree_fenced':True,'crash_point':crash}

try:
 subprocess.check_call(['docker','start',*NAMES],stdout=subprocess.DEVNULL)
 threading.Thread(target=feed,daemon=True).start()
 for point in ['after_file_commit','after_capture_spool','after_capture_commit','after_backfill_commit','after_generation_intent','after_generation_rename','after_generation_commit','dag_publish','after_background_complete']:
  root=O/point;root.mkdir();source=root/'source';source.mkdir();manifest=json.loads((RAW/'capture.json').read_text());shutil.copyfile(manifest['B']['Path'],source/'B.csv');manifest['B']['Path']=str(source/'B.csv');(source/'capture.json').write_text(json.dumps(manifest));start(root,point)
  kind='controller_checkpoint' if point=='dag_publish' else 'pg_recovery_checkpoint'
  wait(lambda:next((e for e in c.events if e['type']==kind),None))
  identities=[(p.pid,p.create_time()) for p in psutil.Process(c.p.pid).children(recursive=True)]
  previous=c;previous.p.kill();previous.p.wait(10)
  old=snapshot(root)
  # Keep the old outer Job open; Verdandi must fence its own previous actors.
  if point=='after_background_complete':
   subprocess.check_call(['docker','stop',*NAMES],stdout=subprocess.DEVNULL)
   (source/'B.csv').rename(source/'B.source-offline')
  start(root)
  for pid,created in identities:
   try:
    old_process=psutil.Process(pid)
    if old_process.create_time()==created:
     try:old_process.wait(timeout=0)
     except psutil.TimeoutExpired:raise AssertionError(('unfenced old actor',pid))
   except psutil.NoSuchProcess:pass
  wait(lambda:next((e for e in c.events if e['type']=='done'),None),180)
  cases[point]=check(root,old,point)
  if point=='after_background_complete':
   assert not any(e['type']=='pg_source_begin' for e in c.events)
   cases[point]['db_offline_restart']=True
   cases[point]['file_source_offline_restart']=True
  c.close()
  (O/'progress.json').write_text(json.dumps(cases,indent=2))
  print(json.dumps({'case':point,'passed':True}),flush=True)
 (O/'summary.json').write_text(json.dumps({'passed':True,'cases':cases,'metrics':'synthetic recovery gates, not SLO qualification'},indent=2))
 print(json.dumps({'passed':True,'output':str(O),'cases':len(cases)}),flush=True)
except Exception:
 (O/'failure.txt').write_text(traceback.format_exc())
 raise
finally:
 stop.set()
 for i,child in enumerate(children):
  child.close();(O/f'generation-{i:02d}.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in child.events));(O/f'generation-{i:02d}.stderr.txt').write_text(''.join(child.err))
 for name,state in zip(NAMES,original):
  subprocess.run(['docker','start' if state['Running'] else 'stop',name],stdout=subprocess.DEVNULL,check=True)
