import json,sys,pathlib,statistics,sqlite3,time
root=pathlib.Path(sys.argv[1]);d=json.loads((root/'measurements.json').read_text());raw=json.loads((root/'operational-samples.json').read_text());samples=raw['samples'];errors=raw['errors']
def pct(x,p):return sorted(x)[min(len(x)-1,int((len(x)-1)*p))] if x else None
def stats(start,end):
 r={}
 for port in [55440,55441]:
  a=[x for x in samples if start<=x[0]<end and x[1]==port];lat=[x[2] for x in a];lag=[x[3] for x in a];response=[x[2]+x[3] for x in a]
  r[str(port)]={'n':len(a),'p50_ms':pct(lat,.5),'p95_ms':pct(lat,.95),'p99_ms':pct(lat,.99),'max_ms':max(lat) if lat else None,'schedule_lag_p95_ms':pct(lag,.95),'scheduled_response_p99_ms':pct(response,.99),'completed_tps':len(a)/(end-start),'errors':sum(start<=x[0]<end and x[1]==port for x in errors)}
 return r
def birth(p):
 s=p.stat();return getattr(s,'st_birthtime',s.st_ctime)
baselines=[]
for rep in range(3):
 candidates=[x for x in d['runs'] if x['rep']==rep];first=min(x.get('started_utc',birth(root/x['name'])) for x in candidates);b=stats(first-20,first);baselines.append({'start_utc':first-20,'end_utc':first,'statistics':b})
for r in d['runs']:
 path=root/r['name'];start=r.get('started_utc',birth(path));end=r.get('ended_utc',start+r['wall_s']);r['started_utc']=start;r['ended_utc']=end;r['window_origin']='recorded scenario start/end UTC when present; NTFS fallback only for preliminary records'
 r['operational_provisional']=r['operational'];r['operational']=stats(start,end)
 r['sla_met']=all(x['p95_ms']<=20 and x['p99_ms']<=50 and x['errors']==0 for x in r['operational'].values())
 limits={port:max(x['p99_ms']*1.1,x['p99_ms']+5) for port,x in baselines[r['rep']]['statistics'].items()}
 r['spec_p99_limit_ms']=limits;r['spec_short_run_pass']=all(x['p99_ms']<=limits[port] and x['errors']==0 for port,x in r['operational'].items())
 # Independently audit admissions during pause, allowing 0.5s for already admitted batches.
 audit=[]
 for i,t in enumerate(r['governor_transitions']):
  if t['state']!='PAUSED':continue
  resume=next((x['at_s'] for x in r['governor_transitions'][i+1:] if x['state']=='NORMAL'),r['wall_s'])
  a=start+t['at_s']+.5;b=start+resume;count=0
  for f in path.glob('*.sqlite'):
   db=sqlite3.connect(f);count+=db.execute('SELECT count(*) FROM batches WHERE observed_us > ? AND observed_us < ?',(int(a*1e6),int(b*1e6))).fetchone()[0];db.close()
  audit.append({'pause_s':t['at_s'],'resume_s':resume,'guard_s':.5,'batch_reads_started_in_pause':count})
 r['pause_admission_audit']=audit
 if r['combined']:
  workstart=birth(path/'join');workend=(path/'join/result.json').stat().st_mtime;bf=0
  for f in path.glob('backfill*.sqlite'):
   db=sqlite3.connect(f);bf+=db.execute('SELECT count(*) FROM batches WHERE observed_us>=? AND observed_us<=?',(int(workstart*1e6),int(workend*1e6))).fetchone()[0];db.close()
  r['concurrency_audit']={'backfill_batches_observed_during_join_worker':bf,'compaction_manifests_published_during_join_worker':sum(workstart<=(path/f'source{i}.gz.json').stat().st_mtime<=workend for i in [1,2])}
assert len({x['output']['sha'] for x in d['runs']})==1
assert all(x['output']['rows']==2000000 and x['failure'] is None for x in d['runs'])
d['baselines_provisional']=d['baselines'];d['baselines']=baselines;d['operational_reconciliation']='All final latency statistics recomputed from complete timestamped process samples; provisional IPC snapshots retained but not used.'
d['summary']=[]
for combined in [False,True]:
 for lang in ['cs','go']:
  runs=[x for x in d['runs'] if x['combined']==combined and x['lang']==lang]
  z={'lang':lang,'combined':combined,'n':len(runs)}
  for key in ['wall_s','cpu_s','peak_combined_rss_mib','sampled_spill_peak_mib']:z[key]=statistics.median(x[key] for x in runs)
  z['operational_worst_source_p95_median_ms']=statistics.median(max(x['p95_ms'] for x in r['operational'].values()) for r in runs)
  z['operational_worst_source_p99_median_ms']=statistics.median(max(x['p99_ms'] for x in r['operational'].values()) for r in runs)
  z['operational_worst_p99_ms']=max(x['p99_ms'] for r in runs for x in r['operational'].values())
  z['synthetic_sla_passes']=sum(x['sla_met'] for x in runs);z['spec_short_run_passes']=sum(x['spec_short_run_pass'] for x in runs)
  z['join_wrapper_ms']=statistics.median(next(e['elapsed_ms'] for e in json.loads((root/r['name']/'join-events.json').read_text()) if e['type']=='join_done') for r in runs)
  d['summary'].append(z)
(root/'measurements-reconciled.json').write_text(json.dumps(d,indent=2));print(json.dumps({'summary':d['summary'],'baselines':d['baselines'],'pause_audit':[(r['name'],r['pause_admission_audit'],r.get('concurrency_audit')) for r in d['runs'] if r['combined']]},indent=2))

