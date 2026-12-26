import pathlib,json,collections,sys
root=pathlib.Path(sys.argv[1]);m=json.loads((root/'measurements.json').read_text())
runs=m['runs'];bins={x['label']:collections.defaultdict(lambda:collections.defaultdict(list)) for x in runs}
for fn,cohort,typ,li,gi in [('linux-ops.jsonl','linux','samples',3,4),('windows-probe.jsonl','windows','host_samples',2,3)]:
 for line in (root/fn).open():
  r=json.loads(line)
  if r.get('type')!=typ:continue
  for x in r['samples']:
   utc=x[0]-(m.get('clock',{}).get('offset',0) if cohort=='linux' else 0)
   for run in runs:
    if run['start']<=utc<run['end']:
     db=x[1] if cohort=='linux' else ('db-a' if x[1]==55440 else 'db-b')
     bins[run['label']][int(utc-run['start'])][cohort+'/'+db].append((x[li],x[li]+x[gi]));break
def pct(a):return sorted(a)[int((len(a)-1)*.99)]
out=[]
for run in runs:
 bad=[];worker=run.get('worker',{}).get('ended_utc')
 worker=worker-run['clock_offset']-run['start'] if worker else None
 ev=[{'kind':e['kind'],'start':e['start']-run['start'],'end':e['end']-run['start']} for e in run.get('maintenance_events',[])]
 for sec,targets in sorted(bins[run['label']].items()):
  violations=[]
  for key,values in targets.items():
   lim=run['limits'][key];rtt=pct([v[0] for v in values]);scheduled=pct([v[1] for v in values])
   if rtt>lim['hard'] or scheduled>lim['scheduled']:violations.append({'key':key,'rtt':rtt,'scheduled':scheduled})
  if violations:bad.append({'sec':sec,'violations':violations,'after_worker':worker is not None and sec>worker,'maintenance_overlap':any(sec+1>=e['start'] and sec<=e['end'] for e in ev)})
 out.append({'label':run['label'],'whole_pass':run['end_to_end_pass'],'worker_end_sec':worker,'maintenance':ev,'bad_seconds':bad})
(root/'failure-alignment.json').write_text(json.dumps(out,indent=2))
print(json.dumps([{'label':r['label'],'whole_pass':r['whole_pass'],'worker_end':r['worker_end_sec'],'maintenance':r['maintenance'],'bad_seconds':[s['sec'] for s in r['bad_seconds']],'after_worker':[s['sec'] for s in r['bad_seconds'] if s['after_worker']],'during_maintenance':[s['sec'] for s in r['bad_seconds'] if s['maintenance_overlap']]} for r in out],indent=2))

