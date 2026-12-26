import pathlib,json,sys,collections,statistics,bisect,hashlib
run=pathlib.Path(sys.argv[1]);m=json.loads((run/'measurements.json').read_text());off=m['clock']['offset']
def load(name):
 a=[]
 for line in (run/name).open(encoding='utf8'):
  try:a.append(json.loads(line))
  except ValueError:pass
 return a
linux=load('linux-ops.jsonl');windows=load('windows-probe.jsonl');broker=load('broker.jsonl')
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else None
data={};errs={}
for c,raw,typ in [('linux',linux,'samples'),('windows',windows,'host_samples')]:
 for db,port in [('db-a',55440),('db-b',55441)]:
  k=c+'/'+db;target=db if c=='linux' else port
  a=sorted([s for r in raw if r.get('type')==typ for s in r['samples'] if s[1]==target],key=lambda x:x[0]);data[k]=([s[0] for s in a],a)
  errs[k]=[s for r in raw if r.get('type')==typ for s in r['errors'] if s[1]==target]
def stats(start,end):
 out={}
 for k,(ts,a) in data.items():
  islinux=k.startswith('linux');offset=off if islinux else 0;li,gi=(3,4) if islinux else (2,3)
  st,en=start+offset,end+offset;aa=a[bisect.bisect_left(ts,st):bisect.bisect_left(ts,en)]
  out[k]={'n':len(aa),'tps':len(aa)/(end-start),'p95':pct([x[li] for x in aa],.95),'p99':pct([x[li] for x in aa],.99),'scheduled_p99':pct([x[li]+x[gi] for x in aa],.99),'max':max([x[li] for x in aa],default=None),'errors':[x for x in errs[k] if st<=x[0]<en]}
 return out
def gate(s):
 return {'rtt':all(v['p99']<=m['limits'][k]['hard'] and not v['errors'] for k,v in s.items()),'scheduled':all(v['scheduled_p99']<=m['limits'][k]['scheduled'] for k,v in s.items()),'rate':all(v['tps']>=(180 if k.startswith('linux') else 20)*.95 for k,v in s.items())}
trans=sorted([x for x in broker if x.get('type')=='transition'],key=lambda x:x['utc']);tt=[x['utc'] for x in trans]
previous=None;entered=0
for event in trans:
 if event['mode']!=previous:entered=event['utc'];previous=event['mode']
 event['entered_mode_utc']=entered
def state(t):
 i=bisect.bisect_right(tt,t)-1
 return trans[i] if i>=0 else {'mode':'PAUSED','epoch':0,'utc':0}
def mode_durations(st,en):
 a=[st]+[t for t in tt if st<t<en]+[en];out=collections.Counter()
 for x,y in zip(a,a[1:]):out[state(x)['mode']]+=y-x
 return dict(out)
for r in m['runs']:
 st,en=r['start'],r['end'];r['operational']=stats(st,en);r['final_gate']=gate(r['operational']);r['mode_seconds']=mode_durations(st+off,en+off)
 base=pathlib.Path(r['path']);ev=[];begins=[]
 for p in base.glob('capture*/events.log'):
  for line in p.open():
   try:e=json.loads(line)
   except ValueError:continue
   if e.get('type')=='probe_batch':ev.append(e)
   if e.get('type')=='read_begin':begins.append(e)
 r['collector']={'batches':len(ev),'commit_p50':pct([x['commit_ms'] for x in ev],.5),'commit_p95':pct([x['commit_ms'] for x in ev],.95),'commit_p99':pct([x['commit_ms'] for x in ev],.99),'commit_max':max([x['commit_ms'] for x in ev],default=None),'read_p99':pct([x['read_ms'] for x in ev],.99),'live_rows':sum(x['n'] for x in ev if x['which']==0),'backfill_rows':sum(x['n'] for x in ev if x['which']==1)}
 r['collector']['rows_per_source_second']=(r['collector']['live_rows']+r['collector']['backfill_rows'])/2/(en-st)
 r['admission_audit']={'read_begins':len(begins),'begins_after_pause_500ms':[],'grants_in_paused':[],'late_grants':[],'oversized':[]}
 for x in begins:
  t=x['observed_us']/1e6;s=state(t)
  if s['mode']=='PAUSED' and t-s['entered_mode_utc']>.5:r['admission_audit']['begins_after_pause_500ms'].append(x)
 grants={x['token']:x for x in broker if x.get('type')=='grant' and st+off<=x['utc']<en+off}
 for token,x in grants.items():
  if x['mode']=='PAUSED':r['admission_audit']['grants_in_paused'].append(x)
 for x in begins:
  g=grants.get(x['token'])
  if g and x['observed_us']/1000>g['expires_ms']:r['admission_audit']['late_grants'].append(x)
  if g and x['limit']>g['batch']:r['admission_audit']['oversized'].append(x)
 ticks={}
 for c,raw in [('linux',linux),('windows',windows)]:
  offset=off if c=='linux' else 0
  a=[x[1] for row in raw if row.get('type')=='heartbeat_tick' for x in row['samples'] if st+offset<=x[0]<en+offset]
  ticks[c]={'p99_ms':pct(a,.99),'max_ms':max(a,default=None)}
 r['scheduler_ticks']=ticks
 if r.get('worker'):
  w=r['worker'];r['active_operational']=stats(w['started_utc']-off,w['ended_utc']-off);r['active_gate']=gate(r['active_operational'])
 if (base/'compute/actuator.jsonl').exists():
  ac=[]
  for line in (base/'compute/actuator.jsonl').open():
   try:ac.append(json.loads(line))
   except ValueError:pass
  last={};deltas=[]
  for x in ac:
   if x.get('type')!='process_metrics':continue
   for g in x['groups']:
    prior=last.get(g['kind'])
    if prior and x['mode']=='PAUSED' and prior[0]=='PAUSED' and all(s=='stopped' for s in g['statuses']+prior[1]['statuses']):
     d=g['cpu_s']-prior[1]['cpu_s']
     if d>=0:deltas.append(d)
    last[g['kind']]=(x['mode'],g)
  r['actuator_audit']={'paused_cpu_intervals':len(deltas),'max_paused_cpu_delta_s':max(deltas,default=None),'stop_events':sum(x.get('type')=='actuator' and not x['allow'] for x in ac),'continue_events':sum(x.get('type')=='actuator' and x['allow'] for x in ac)}
 r['pipeline_complete']=all(v==0 for v in r['exit_codes'].values()) and (r.get('compute_completed') if r['compute'] else True)
summary={}
groups=collections.defaultdict(list)
for r in m['runs']:groups[r['label'].rsplit('-',1)[0]].append(r)
for lab,rs in groups.items():
 summary[lab]={'n':len(rs),'rtt_pass':sum(r['final_gate']['rtt'] for r in rs),'operational_all_pass':sum(all(r['final_gate'].values()) for r in rs),'pipeline_complete':sum(r['pipeline_complete'] for r in rs),'active_rtt_pass':sum(r.get('active_gate',{}).get('rtt',False) for r in rs),'windows_p99':[max(v['p99'] for k,v in r['operational'].items() if k.startswith('windows')) for r in rs],'linux_p99':[max(v['p99'] for k,v in r['operational'].items() if k.startswith('linux')) for r in rs],'commit_p95':[r['collector']['commit_p95'] for r in rs],'rows_per_source_second':[r['collector']['rows_per_source_second'] for r in rs],'mode_seconds':[r['mode_seconds'] for r in rs]}
m['summary']=summary;(run/'measurements-reconciled.json').write_text(json.dumps(m,indent=2));(run/'summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2))

