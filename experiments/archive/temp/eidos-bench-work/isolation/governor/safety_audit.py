import pathlib,json,sys,bisect,collections
run=pathlib.Path(sys.argv[1]);m=json.loads((run/'measurements-reconciled.json').read_text());off=m['clock']['offset']
br=[json.loads(x) for x in (run/'broker.jsonl').open()]
trans=sorted([x for x in br if x.get('type')=='transition'],key=lambda x:x['utc']);entered=0;prev=None
for x in trans:
 if x['mode']!=prev:entered=x['utc'];prev=x['mode']
 x['entered']=entered
ts=[x['utc'] for x in trans]
def state(t):return trans[max(0,bisect.bisect_right(ts,t)-1)]
server=[]
for line in (run/'server-sql-audit.jsonl').open(encoding='utf-8-sig'):
 try:v=json.loads(line)
 except ValueError:continue
 server.append(v)
ind=[json.loads(x) for x in (run/'independent-host.jsonl').open()]
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else None
out=[]
for r in m['runs']:
 if not r['label'].startswith(('fixed90','governed')):continue
 st,en=r['start'],r['end'];queries=[x for x in server if x.get('type')=='server_query_start' and st+off<=x['query_start_utc']<en+off]
 violations=[x for x in queries if state(x['query_start_utc'])['mode']=='PAUSED' and x['query_start_utc']-state(x['query_start_utc'])['entered']>.5]
 actual_calls=sum(v['capture_queries']['calls'] for v in r['delta'].values())
 ticks=[p[1] for x in ind for p in x['ticks'] if st<=p[0]<en]
 e={'label':r['label'],'server_observed_statements':len(queries),'source_statement_calls':actual_calls,'server_starts_after_pause_500ms':violations,'independent_host_tick_p99_ms':pct(ticks,.99),'independent_host_tick_max_ms':max(ticks,default=None),'admission_audit':r['admission_audit'],'actuator_audit':r.get('actuator_audit'),'active_gate':r.get('active_gate')}
 if r['label']=='governed-2':
  lo=st+59;hi=st+65
  e['late_pause_59_65']={'server_data_queries':sum(lo+off<=x['query_start_utc']<hi+off for x in queries),'client_read_begins':0,'client_commit_completions':0,'compute_ended_before_interval':r['worker']['ended_utc']<lo+off}
  for f in pathlib.Path(r['path']).glob('capture*/events.log'):
   for line in f.open():
    v=json.loads(line)
    if v.get('type')=='read_begin' and lo+off<=v['observed_us']/1e6<hi+off:e['late_pause_59_65']['client_read_begins']+=1
    if v.get('type')=='probe_batch' and lo+off<=v['completed_us']/1e6<hi+off:e['late_pause_59_65']['client_commit_completions']+=1
  r['late_pause_audit']=e['late_pause_59_65']
 r['server_audit']={k:v for k,v in e.items() if k not in ['admission_audit','actuator_audit']}
 out.append(e)
(run/'safety-audit.json').write_text(json.dumps(out,indent=2));(run/'measurements-reconciled.json').write_text(json.dumps(m,indent=2))
print(json.dumps(out,indent=2))

