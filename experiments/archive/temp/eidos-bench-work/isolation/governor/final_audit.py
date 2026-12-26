import json,pathlib,collections,statistics
g=pathlib.Path(__file__).parent
ids=['20261017-112444','20261017-114627','20261017-115521']
def pct(a,q=.95):return sorted(a)[int((len(a)-1)*q)] if a else None
def read(p):
 if not p.exists():return []
 out=[]
 for line in p.open(encoding='utf-8-sig'):
  try:out.append(json.loads(line))
  except Exception:pass
 return out
out={'experiments':{},'paired':[]}
for rid in ids:
 root=g/'runs'/rid;m=json.loads((root/'measurements.json').read_text());out['experiments'][rid]=[]
 for r in m['runs']:
  z={'label':r['label'],'all_pass':r['end_to_end_pass'],'rtt_pass':r['rtt_pass'],'compute_complete':r['compute_completed'],'worker_s':r.get('worker',{}).get('ended_utc',0)-r['clock_offset']-r['start'] if r.get('worker') else None,'windows_p99':max(v['p99'] for k,v in r['operational'].items() if k.startswith('windows')),'wal_mean':{p:d['wal_mean_sync_ms'] for p,d in r['delta'].items()},'source_checkpoint_count':{p:d['bg.checkpoints_req']+d['bg.checkpoints_timed'] for p,d in r['delta'].items()},'source_automatic_count':{p:d['table.autovacuum_count']+d['table.autoanalyze_count'] for p,d in r['delta'].items()}}
  if 'standard93_gate' in r:
   z.update(first93_pass=all(all(v.values()) for v in r['standard93_gate'].values()),tail_pass=all(all(v.values()) for v in r['tail_gate'].values()),windows93_p99=max(v['p99'] for k,v in r['standard93'].items() if k.startswith('windows')),rows=[sum(x['rows'] for x in v) for v in r['integrity'].values()],all_roles_exit0=all(v==0 for v in r['exit_codes'].values()),sha=r.get('sha'))
   out['paired'].append(z)
  out['experiments'][rid].append(z)
root=g/'runs'/ids[-1];m=json.loads((root/'measurements.json').read_text());trans=sorted([v for v in read(root/'broker.jsonl') if v.get('type')=='transition'],key=lambda x:x['utc'])
for r in m['runs']:
 b=root # capture logs are on D r.path
 base=pathlib.Path(r['path']);offset=r['clock_offset'];current='PAUSED';entry=None;periods=[]
 for t in trans:
  if t['utc']>r['end']+offset:break
  mode=t['mode'];utc=t['utc']-offset
  if mode!=current:
   if current=='PAUSED' and entry is not None:periods.append((entry,utc))
   current=mode;entry=utc if mode=='PAUSED' else None
 if current=='PAUSED' and entry is not None:periods.append((entry,r['end']))
 periods=[(max(a,r['start']),min(b,r['end'])) for a,b in periods if b>r['start'] and a<r['end']]
 batches=[v for f in base.glob('capture*/events.log') for v in read(f)]
 begins=[v for v in batches if v.get('type')=='read_begin']
 late=[v for v in begins if any(a+.5<v['observed_us']/1e6-offset<b for a,b in periods)]
 metrics=[v for v in read(base/'compute/actuator.jsonl') if v.get('type')=='process_metrics']
 serial_bad=[];stopped_deltas=[]
 def stopped(v):return v.get('groups') and all(all(s=='stopped' for s in x['statuses']) for x in v['groups'])
 for v in metrics:
  active=[x['kind'] for x in v['groups'] if any(s not in ['stopped','zombie'] for s in x['statuses'])]
  if r['profile']=='revised' and len(active)>1:serial_bad.append(v)
 for a,b in zip(metrics,metrics[1:]):
  if a['mode']==b['mode']=='PAUSED' and stopped(a) and stopped(b):
   aa={x['kind']:x['cpu_s'] for x in a['groups']};bb={x['kind']:x['cpu_s'] for x in b['groups']}
   if aa.keys()==bb.keys():stopped_deltas.append(sum(bb[k]-aa[k] for k in aa))
 z=next(x for x in out['paired'] if x['label']==r['label'])
 z.update(pause_seconds=sum(b-a for a,b in periods),late_source_starts=len(late),serial_violations=len(serial_bad),continuously_stopped_intervals=len(stopped_deltas),max_stopped_cpu_delta=max(stopped_deltas) if stopped_deltas else None)
# Late-window evidence, preserve missing coverage instead of filling zeros.
late=[]
for rid,label,lo,hi in [('20261017-112444','full_vacuum-0',55,65),('20261017-112444','full_vacuum-1',0,19),('20261017-112444','full_vacuum-1',55,65),('20261017-114627','compute_native_compute-0',55,65),('20261017-114627','compute_native_compute-1',55,65),('20261017-112444','idle_quiet-0',55,65)]:
 root=g/'runs'/rid;m=json.loads((root/'measurements.json').read_text());r=next(x for x in m['runs'] if x['label']==label);a=r['start']+lo;b=r['start']+hi;offset=r['clock_offset']
 ob=sorted([v for f in root.glob('causal-observer*.jsonl') for v in read(f)],key=lambda x:x.get('utc',0))
 z={'run':rid,'label':label,'seconds':[lo,hi],'source':{}}
 for group in ['db-a','db-b']:
  vals=[v for v in ob if v.get('type')=='source' and v['group']==group and a<=v['utc']-offset<b]
  if len(vals)<2:z['source'][group]={'coverage':'missing'};continue
  x,y=vals[0]['stats']['wal'],vals[-1]['stats']['wal'];n=y['wal_sync']-x['wal_sync']
  z['source'][group]={'samples':len(vals),'wal_sync_ms':(y['wal_sync_time']-x['wal_sync_time'])/n if n else None,'maintenance_samples':sum(any(t['backend_type']=='autovacuum worker' or (t['backend_type']=='checkpointer' and t['wait_event']!='CheckpointerMain') for t in v['stats']['active'] or []) for v in vals)}
 disk=collections.defaultdict(list)
 for v in read(root/'host-metrics.jsonl'):
  if a<=v.get('utc',0)<b:
   for x in v['values']:disk[x['path']].append(x['value'])
 z['disk']={k:{'p95':pct(v),'max':max(v)} for k,v in disk.items() if 'physicaldisk' in k.lower()}
 ticks=[x[1] for v in read(root/'independent-host.jsonl') for x in v.get('ticks',[]) if a<=x[0]<b]
 z['independent_ticks']={'n':len(ticks),'p99_ms':pct(ticks,.99),'max_ms':max(ticks) if ticks else None}
 late.append(z)
out['late']=late
for rep in range(3):
 a=next(z for z in out['paired'] if z['label']=='old-'+str(rep));b=next(z for z in out['paired'] if z['label']=='revised-'+str(rep))
 b['row_reduction_percent']=[(1-y/x)*100 for x,y in zip(a['rows'],b['rows'])]
(g/'causal-final-audit.json').write_text(json.dumps(out,indent=2))
print(json.dumps({'paired':out['paired'],'late':late},indent=2))



