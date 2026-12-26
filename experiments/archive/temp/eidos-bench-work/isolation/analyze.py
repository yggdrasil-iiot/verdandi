import json,pathlib,sys,statistics,collections,bisect
run=pathlib.Path(sys.argv[1]);m=json.loads((run/'measurements.json').read_text());offset=m['clock']['offset_s']
def rows(name):
 out=[]
 for line in (run/name).open(encoding='utf8'):
  try:out.append(json.loads(line))
  except ValueError:pass
 return out
raw=rows('linux-ops.jsonl');host=rows('windows-probe.jsonl');hm=rows('host-metrics.jsonl');wal=rows('wal-timeline.jsonl')
samples={};errors={}
for cohort,rs,kind in [('linux',raw,'samples'),('windows',host,'host_samples')]:
 for port,dbname in [('55440','db-a'),('55441','db-b')]:
  a=[s for r in rs if r.get('type')==kind for s in r['samples'] if s[1]==(dbname if cohort=='linux' else int(port))]
  a.sort(key=lambda s:s[0]);samples[cohort,port]=([s[0] for s in a],a)
  errors[cohort,port]=[s for r in rs if r.get('type')==kind for s in r['errors'] if s[1]==(dbname if cohort=='linux' else int(port))]
def pct(a,p):
 return sorted(a)[min(len(a)-1,int((len(a)-1)*p))] if a else None
def stats(cohort,port,start,end):
 ts,a=samples[cohort,port];start+=offset if cohort=='linux' else 0;end+=offset if cohort=='linux' else 0
 a=a[bisect.bisect_left(ts,start):bisect.bisect_left(ts,end)];li,gi=(3,4) if cohort=='linux' else (2,3);lat=[s[li] for s in a]
 return {'n':len(a),'tps':len(a)/(end-start),'p50_ms':pct(lat,.5),'p95_ms':pct(lat,.95),'p99_ms':pct(lat,.99),'schedule_lag_p99_ms':pct([s[gi] for s in a],.99),'scheduled_response_p99_ms':pct([s[li]+s[gi] for s in a],.99),'errors':[s for s in errors[cohort,port] if start<=s[0]<end]}
def telemetry(start,end):
 vmstart=start+offset;vmend=end+offset
 cp=[r['percpu'] for r in raw if r.get('type')=='vm_cpu' and vmstart<=r['utc']<vmend]
 waits=collections.Counter()
 for r in raw:
  if r.get('type')=='wait' and vmstart<=r['utc']<vmend:
   for app,state,typ,event,n in r['rows']:
    if app=='isolation-operational':waits[str(event)]+=n
 counter=collections.defaultdict(list)
 for r in hm:
  if start<=r['utc']<end:
   for v in r['values']:
    if '_total' not in v['path'] and ('physicaldisk' in v['path']):counter[v['path'].split('physicaldisk',1)[1]].append(v['value'])
 ws={}
 for port in [55440,55441]:
  a=[r for r in wal if r['port']==port and start<=r['utc']<end]
  if len(a)>1:
   x,y=a[0]['stats']['wal'],a[-1]['stats']['wal'];n=y['wal_sync']-x['wal_sync']
   ws[str(port)]={'samples':len(a),'mean_wal_sync_ms':(y['wal_sync_time']-x['wal_sync_time'])/n if n else None}
 return {'vm_cpu_mean':[statistics.mean(a[i] for a in cp) for i in range(18)] if cp else [],'operational_wait_samples':dict(waits),'host_disk':{k:{'mean':statistics.mean(v),'p95':pct(v,.95),'n':len(v)} for k,v in counter.items()},'wal':ws}
for r in m['runs']:
 offset=r.get('clock_offset_s',m['clock']['offset_s'])
 for label,start,end in [('baseline',r['baseline_start_utc'],r['baseline_end_utc']),('operational',r['start_utc'],r['end_utc'])]:
  for port in ['55440','55441']:
   for cohort in ['linux','windows']:r[label][port][cohort]=stats(cohort,port,start,end)
 r['operational_pass']=True
 for port in ['55440','55441']:
  for cohort in ['linux','windows']:
   b=r['baseline'][port][cohort]['p99_ms'];a=r['operational'][port][cohort];limit=max(b*1.1,b+5);ok=a['p99_ms']<=limit and not a['errors']
   r['gate'][port][cohort]={'limit_p99_ms':limit,'pass':ok};r['operational_pass']&=ok
 if 'worker' in r:
  lo=r['worker']['started_utc']-offset;hi=r['worker']['ended_utc']-offset
  r['active_operational_reconciled']={p:{c:stats(c,p,lo,hi) for c in ['linux','windows']} for p in ['55440','55441']}
 r['baseline_telemetry']=telemetry(r['baseline_start_utc'],r['baseline_end_utc']);r['load_telemetry']=telemetry(r['start_utc'],r['end_utc'])
 if r['capture_mode']=='capture':
  ev=[]
  for i in [1,2]:
   for line in (pathlib.Path(r['path'])/f'capture{i}'/'events.log').open():
    try:x=json.loads(line)
    except ValueError:continue
    if x.get('type')=='probe_batch':ev.append(x)
  r['capture_detail']={'batches':len(ev),'commit_p95_ms':pct([x['commit_ms'] for x in ev],.95),'read_p95_ms':pct([x['read_ms'] for x in ev],.95)}
  if 'worker' in r:
   lo,hi=r['worker']['started_utc'],r['worker']['ended_utc']
   r['capture_detail']['backfill_batches_during_compute']=sum(x['which']==1 and lo<=x['observed_us']/1e6<hi for x in ev)
groups=collections.defaultdict(list)
for r in m['runs']:groups[r['label']].append(r)
summary={}
for k,rr in groups.items():
 s={'repeats':len(rr),'pass_count':sum(r['operational_pass'] for r in rr),'linux_worst_source_p99_ms':[],'windows_worst_source_p99_ms':[],'worst_excess_ms':[],'wal_sync_ms':[],'source_read_calls':[],'source_query_exec_per_call_ms':[]}
 for r in rr:
  for c in ['linux','windows']:s[c+'_worst_source_p99_ms'].append(max(v[c]['p99_ms'] for v in r['operational'].values()))
  s['worst_excess_ms'].append(max(r['operational'][p][c]['p99_ms']-r['baseline'][p][c]['p99_ms'] for p in ['55440','55441'] for c in ['linux','windows']))
  s['wal_sync_ms'].append(max(v['wal_mean_sync_ms'] or 0 for v in r['delta'].values()))
  s['source_read_calls'].append([v['capture_queries']['calls'] for v in r['delta'].values()])
  s['source_query_exec_per_call_ms'].append([v['capture_queries']['exec_ms']/v['capture_queries']['calls'] if v['capture_queries']['calls'] else None for v in r['delta'].values()])
 for c in ['linux','windows']:s[c+'_median_p99_ms']=statistics.median(s[c+'_worst_source_p99_ms'])
 summary[k]=s
m['summary']=summary;m['reconciliation']='Final raw streams, completion timestamp windows, unchanged percentile estimator; 0.171s initial clock uncertainty'
(run/'measurements-reconciled.json').write_text(json.dumps(m,indent=2))
(run/'summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2))

