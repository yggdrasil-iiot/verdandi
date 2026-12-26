import json,sys,pathlib,collections,statistics
r=pathlib.Path(sys.argv[1]);m=json.loads((r/'measurements.json').read_text());obs=[]
for f in r.glob('causal-observer*.jsonl'):
 for line in f.open():
  try:obs.append(json.loads(line))
  except Exception:pass
obs.sort(key=lambda x:x['utc'])
def p(a,q):return sorted(a)[int((len(a)-1)*q)] if a else None
def window(a,b):
 out={}
 for g in ['db-a','db-b']:
  arows=[x for x in obs if x.get('type')=='source' and x['group']==g and a<=x['utc']<b]
  if len(arows)<2:continue
  first,last=arows[0]['stats'],arows[-1]['stats'];w0,w1=first['wal'],last['wal'];bg0,bg1=first['bg'],last['bg']
  d={k:float(w1[k])-float(w0[k]) for k in ['wal_write','wal_sync','wal_write_time','wal_sync_time','wal_bytes']}
  syncs=[]
  for prev,cur in zip(arows,arows[1:]):
   x,y=prev['stats']['wal'],cur['stats']['wal'];n=y['wal_sync']-x['wal_sync']
   if n>0:syncs.append((y['wal_sync_time']-x['wal_sync_time'])/n)
  out[g]={'samples':len(arows),'wal_delta':d,'avg_wal_sync_ms':d['wal_sync_time']/d['wal_sync'] if d['wal_sync'] else None,'sync_interval_p95_ms':p(syncs,.95),'sync_interval_max_ms':max(syncs) if syncs else None,'bg_delta':{k:bg1[k]-bg0[k] for k in ['checkpoints_timed','checkpoints_req','checkpoint_write_time','checkpoint_sync_time','buffers_checkpoint','buffers_clean','buffers_backend']},'table_deltas':{t['relname']:{k:t[k]-next(v for v in first['tables'] if v['relname']==t['relname'])[k] for k in ['vacuum_count','autovacuum_count','analyze_count','autoanalyze_count']} for t in last['tables']},'autovacuum_samples':sum(any(v['backend_type']=='autovacuum worker' for v in x['stats'].get('active') or []) for x in arows),'checkpointer_nonidle_samples':sum(any(v['backend_type']=='checkpointer' and v['wait_event']!='CheckpointerMain' for v in x['stats'].get('active') or []) for x in arows)}
 vm=[x for x in obs if x.get('type')=='vm' and a<=x['utc']<b]
 out['vm']={k:{'min':min(x['vmstat'][k] for x in vm),'max':max(x['vmstat'][k] for x in vm),'first':vm[0]['vmstat'][k],'last':vm[-1]['vmstat'][k]} for k in vm[0]['vmstat']} if vm else {}
 return out
out=[]
for x in m['runs']:
 z={k:x[k] for k in ['label','start','end','rtt_pass','end_to_end_pass','compute_completed','operational']}
 z['all']=window(x['start'],x['end'])
 z['tail']=window(x['start']+45,x['end'])
 z['tail_gate']=x.get('tail_gate');z['maintenance_events']=x.get('maintenance_events')
 z['rows']=sum(v['rows'] for li in x['integrity'].values() for v in li)
 z['exits']=x['exit_codes']
 if x.get('worker'):
  done=x['worker']['ended_utc']-x['clock_offset']
  z['worker_end_sec']=done-x['start'];z['post_worker']=window(max(done,x['start']+32),x['end'])
 out.append(z)
(r/'causal-analysis.json').write_text(json.dumps(out,indent=2))
for x in out:
 print(json.dumps({'label':x['label'],'pass':x['end_to_end_pass'],'win_p99':max(v['p99'] for k,v in x['operational'].items() if k.startswith('windows')),'tail_pass':all(all(v.values()) for v in (x['tail_gate'] or {}).values()),'worker_end':x.get('worker_end_sec'),'all':x['all'],'tail':x['tail']},ensure_ascii=False))

