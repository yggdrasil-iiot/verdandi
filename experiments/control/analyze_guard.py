import json,collections,statistics as S,sqlite3,hashlib,gzip,sys,re,datetime,subprocess,os,html
from pathlib import Path
R=Path(r'D:\Eidos-Control-20261019');sys.path.insert(0,str(R/'src'));REPORT={'campaigns':{},'historical':{},'audits':{},'limitations':['Sequential controls, no unrelated workload stopped; exact causal share and external owner cannot be identified.','VM CPU contains lab PostgreSQL, load generator and other containers; never counted wholly external.','Affinity restricts Verdandi placement; it does not reserve host cores.','Timeout tail can contain still-paused/running processes until harness cleanup; it is not necessarily a post-work tail.','Finite batch only; captured source_records and sealed DAG inputs are separate datasets.','No cgroup phase throttle counters; disk interval averages do not exclude individual fsync outliers.']}
def rows(p):
 if p.exists():
  for l in p.open(encoding='utf-8'):
   if l.strip():yield json.loads(l)
def pct(v,p=.99):return sorted(v)[int((len(v)-1)*p)] if v else None
for tag in ['guard-v5','guard-v5-direct']:
 O=R/('profile-final-low-'+tag);camp=json.loads((O/'campaign.json').read_text());phases=camp['phases'];tele=list(rows(O/'host-telemetry.jsonl'));proc=list(rows(O/'process-disk-telemetry.jsonl'));metrics=list(rows(O/'metric-feed.jsonl'));co={**camp,'diagnostics':{}}
 for x in phases:
  name=x['name'];a=x['start'];b=x['end'];t=[v for v in tele if a<=v['utc']<b];pp=[v for v in proc if a<=v['utc']<b];cc=collections.Counter();cats=collections.Counter();dt=sum(v['interval_s'] for v in pp)
  for v in pp:
   for z in v['processes']:
    if z['pid']==0:continue
    cc[z['name']]+=z['cpu_s']
    cat='Verdandi host processes' if z['name'].lower().startswith(('verdandi','duck')) else 'observer' if z['pid']==camp['observer_pid'] else 'shared VM' if z['name']=='vmmemWSL' else 'other host processes (includes probe/helpers)'
    cats[cat]+=z['cpu_s']
  mm=[v for v in metrics if a<=v['utc']<b];j=list(rows(O/name/'admission.jsonl'));events=list(rows(O/name/'events.jsonl'));pre=[v for v in j if v['type']=='GOVERNOR_STATE_CHANGED' and v['data']['reason']=='HEADROOM_EXHAUSTED'];grants=collections.Counter(v['data']['capture'] for v in j if v['type']=='CREDIT_GRANTED' and v['data']['kind']=='source')
  used=collections.Counter();active={};maxused=collections.Counter();seq=0
  for v in j:
   assert v['sequence']==seq+1;seq=v['sequence']
   if v['type']=='ADMISSION_ADMITTED':
    d=v['data'];assert d['id'] not in active;active[d['id']]=d['requested'];used.update(d['requested'])
   elif v['type']=='RESERVATION_RELEASED':
    r=active.pop(v['data']['id']);used.subtract(r)
   assert all(0<=used[k]<=cap for k,cap in [('memory_mib',768),('cpu_milli',800),('spill_mib',4096),('slots',1)])
   for k,w in used.items():maxused[k]=max(maxused[k],w)
  # A killed controller cannot append releases. Report held-at-termination separately; OS Job cleanup is the release authority.
  co['diagnostics'][name]={'host_cpu_mean':S.mean([S.mean(v['cpu']) for v in t]) if t else None,'host_cpu_max':max([S.mean(v['cpu']) for v in t],default=None),'host_cpu_assigned_mean':S.mean([S.mean(v['cpu'][16:]) for v in t]) if t else None,'top_process_cpu_s':cc.most_common(12),'sampled_category_cpu_s':dict(cats),'attribution_interval_seconds':dt,'observer_sample_wall_p99_s':pct([v['observer_sample_s'] for v in pp]),'attribution_gap_max_s':max([v['interval_s'] for v in pp],default=None),'disk_write_interval_ms':{drive:{'p99':pct([v['disk']['counters'][drive+'/Avg. Disk sec/Write']['value']*1000 for v in pp if v['disk']['counters'][drive+'/Avg. Disk sec/Write']['value'] is not None]),'max':max([v['disk']['counters'][drive+'/Avg. Disk sec/Write']['value']*1000 for v in pp if v['disk']['counters'][drive+'/Avg. Disk sec/Write']['value'] is not None],default=None)} for drive in ['0 C:','1 D:']},'headroom_actions':pre,'source_credits_by_mode':dict(grants),'worker_starts':sum(v['type']=='engine_started' for v in events),'native_pause_events':sum(v['type']=='engine_pause' and v.get('paused',False) for v in events),'watchdogs':[v for v in events if v['type']=='pg_adapter_watchdog'],'unique_requested_process_ids':len({v['data']['id'] for v in j if v['type'].startswith('ADMISSION_')}),'admission_decision_counts':dict(collections.Counter(v['type'] for v in j if v['type'].startswith('ADMISSION_'))),'reservation_max':dict(maxused),'reservations_at_controller_termination':active,'reservation_budget_valid':True,'hard_root_readback':[v for v in events if v['type']=='local_root_limits']}
  # raw and cursors, including incomplete workflow crash-recovery state
  db=O/name/'background/store.sqlite';dur={}
  if db.exists():
   c=sqlite3.connect(db);assert c.execute('pragma integrity_check').fetchone()[0]=='ok';seen=set();counts=collections.Counter();n=0
   for sid,pos,nn,payload,sha in c.execute('select stream,position,n,payload,sha from raw'):
    assert hashlib.sha256(payload).hexdigest()==sha;li=payload.decode().splitlines();assert len(li)==nn
    for line in li:
     i,st,val=map(int,line.split(','));g=sid//8;assert (g,i) not in seen;seen.add((g,i));assert st==i%97 and val==i%10000+g;n+=1;counts[sid]+=1
    assert int(li[-1].split(',')[0])==pos
   for sid,pos in c.execute('select id,position from cursors'):
    start=(sid%4)*10000+(1000000 if (sid%8)//4 else 0);assert pos-start==counts[sid]
   gens=c.execute('select id,sha,path from gens').fetchall()
   sha=hashlib.file_digest((Path(r'D:\Eidos-Admission-20261019\pg-raw')/'B.csv').open('rb'),'sha256').hexdigest()
   for idx,h,f in gens:
    assert h==sha
    with gzip.open(f,'rb') as gf:assert hashlib.file_digest(gf,'sha256').hexdigest()==h
   dur={'committed_rows':n,'cursor_equals_durable_rows':True,'integrity':'ok','unique_per_source':True,'generations_verified':len(gens)};c.close()
  dag=O/name/'round-01/catalog.sqlite';published=[]
  if dag.exists():
   c=sqlite3.connect(dag);assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
   for nm,path,h,sz,nr,attempt in c.execute('select * from published'):
    seen=bytearray(600001);count=0;digest=hashlib.sha256()
    with open(path,'rb') as f:
     for line in f:
      digest.update(line);aa,v,pad=line.rstrip(b'\r\n').split(b',');i=int(aa);xv=i%10000;expected={'AB':2*xv+1,'BC':3*xv+4,'A1':7*xv,'A2':xv*xv,'M':9*xv+7}[nm];assert 1<=i<=600000 and not seen[i] and int(v)==expected and pad==f'{i:012d}'.encode()*8;seen[i]=1;count+=1
    assert count==nr==600000 and digest.hexdigest()==h;published.append({'name':nm,'rows':count,'sha':h,'attempt':attempt,'oracle':'per-key arithmetic and pad independently verified'})
   c.close()
  co['diagnostics'][name]['durable_validation']=dur;co['diagnostics'][name]['published_outputs']=published
  if x['completed'] and x['actual_mode']=='full':assert len(published)==5 and dur['committed_rows']==6000 and dur['generations_verified']==1
  print(tag,name,'outputs',len(published),'raw',dur.get('committed_rows'),'workers',co['diagnostics'][name]['worker_starts'],flush=True)
 # Independent server SQL auditor reused with multi-case support and zero-source controls.
 rr=[{'label':x['name'],'path':str(O/x['name']),'start':x['start'],'end':x['end'],'incomplete':not x['completed']} for x in phases if (O/x['name']/'background-events.jsonl').exists()]
 (O/'results.json').write_text(json.dumps({'runs':rr,'limits':camp['limits'],'clock':camp['clock']},indent=2),encoding='utf-8')
 audit=(R/'src/audit_control.py').read_text(encoding='utf-8').replace("assert len(s['runs'])==1","assert len(s['runs'])>=1").replace("c['server_queries']>=c['committed_batches']>0","c['server_queries']>=c['committed_batches']>=0")
 (R/'src/audit_guard.py').write_text(audit,encoding='utf-8');p=subprocess.run([sys.executable,str(R/'src/audit_guard.py'),O.name],capture_output=True,text=True,encoding='utf-8');(O/'audit-stdout.txt').write_text(p.stdout,encoding='utf-8');(O/'audit-stderr.txt').write_text(p.stderr,encoding='utf-8');REPORT['audits'][tag]={'exit_code':p.returncode,'result':json.loads((O/'sql-and-tail-audit.json').read_text())};print('SQL audit',tag,p.returncode,p.stderr[-500:],flush=True)
 # Independent DB-free heartbeat vs transaction wait observations, per phase.
 for cohort,filename,typ,li,gi in [('linux','linux-ops.jsonl','samples',3,4),('windows','windows-ops.jsonl','host_samples',2,3)]:
  heart=collections.defaultdict(list);rtt=collections.defaultdict(list);lag=collections.defaultdict(list);wal=collections.Counter();check=collections.Counter();offset=camp['clock']['offset'] if cohort=='linux' else 0
  for rec in rows(O/filename):
   timestamp=rec.get('utc',rec.get('host_received',0))-offset
   targets=[x['name'] for x in phases if x['start']<=timestamp<x['end']]
   if rec['type']=='heartbeat_tick':
    for sample in rec['samples']:
     for x in phases:
      if x['start']<=sample[0]-offset<x['end']:heart[x['name']].append(sample[1])
   elif rec['type']==typ:
    for sample in rec['samples']:
     for x in phases:
      if x['start']<=sample[0]-offset<x['end']:rtt[x['name']].append(sample[li]);lag[x['name']].append(sample[gi])
   elif rec['type']=='wait':
    for nm in targets:
     for row in rec.get('rows',[]):
      if row[0]=='isolation-operational' and row[3] in ['WALSync','WALWrite']:wal[nm]+=row[4]
     if any(row[1] in ['CheckpointWriteDelay','DataFileWrite','DataFileSync'] for row in rec.get('checkpointer',[])):check[nm]+=1
  for x in phases:co['diagnostics'][x['name']][cohort+'_independent_probe']={'heartbeat_p99_ms':pct(heart[x['name']]),'heartbeat_max_ms':max(heart[x['name']],default=None),'arrival_lag_p99_ms':pct(lag[x['name']]),'arrival_lag_max_ms':max(lag[x['name']],default=None),'pooled_rtt_p99_ms':pct(rtt[x['name']]),'wal_wait_sampled_backends':wal[x['name']],'checkpoint_active_samples':check[x['name']]}
 REPORT['campaigns'][tag]=co
for nm in ['profile-low-paced-v3','profile-final-low']:
 p=R/nm;v=json.loads((p/'normal-1/result.json').read_text());ts=list(rows(p/'host-telemetry.jsonl'));a=v['start'];summary={}
 for label,aa,bb in [('pre',a-75,a-15),('admission',a-15,a),('active',a,v['workend']),('tail',v['workend'],v['end'])]:
  t=[x for x in ts if aa<=x['utc']<bb];summary[label]={'cpu_mean':S.mean(S.mean(x['cpu']) for x in t),'other_cores_mean':S.mean(S.mean(x['cpu'][:16]) for x in t)}
 REPORT['historical'][nm]={'cpu_s':v['cpu_s'],'peak_commit_mib':v['peak_commit_mib'],'work_seconds':v['work_seconds'],'pass_full':v['pass_full'],'phases':summary,'different_runtime_versions':True}
manifest=json.loads((R/'input-manifests.json').read_text());verified=[]
for key,v in manifest.items():
 with open(v['Path'],'rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
 assert h==v['SHA'];verified.append({'path':v['Path'],'sha256':h})
REPORT['input_hashes_verified']=verified
REPORT['capacity']={'status':'UNQUALIFIED','hardware_maximum':None,'recommended_fixed_rows':None,'verified_positive_safe_workload':None,'effective_additional_requests_when_source_unhealthy':0,'reason':'3 complete-pipeline repetitions did not qualify; zero-heavy-work controls also failed','measured_profile':{'capture_rows':6000,'sealed_input_rows_each':600000,'dag_rounds':1,'compaction_generations':1,'slot_ceiling':1,'job_cpu_rate':1000,'job_memory_mib':1024}}
(R/'guard-analysis.json').write_text(json.dumps(REPORT,indent=2),encoding='utf-8');print('ANALYSIS COMPLETE',flush=True)
