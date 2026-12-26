import pathlib,json,statistics,collections
root=pathlib.Path(__file__).parent;run=root/'runs/20261017-092009'
m=json.loads((run/'measurements-reconciled.json').read_text())
raw=[]
for line in (run/'linux-ops.jsonl').open():
 try:raw.append(json.loads(line))
 except ValueError:pass
host=[json.loads(x) for x in (run/'windows-probe.jsonl').open()]
linux=[s for r in raw if r.get('type')=='samples' for s in r['samples']]
windows=[s for r in host if r.get('type')=='host_samples' for s in r['samples']]
def pct(a,p=.95):return sorted(a)[int((len(a)-1)*p)] if a else None
out=[]
for r in m['runs']:
 if r['label'] not in ['budget_split','budget_safe']:continue
 offset=r.get('clock_offset_s',m['clock']['offset_s']);events=[]
 for i in [1,2]:
  for line in (pathlib.Path(r['path'])/f'capture{i}'/'events.log').open():
   x=json.loads(line)
   if x.get('type')=='probe_batch':x['source']=i;x['utc']=x['observed_us']/1e6-offset;events.append(x)
 st,en=r['start_utc'],r['end_utc'];a=[s for s in linux if st+offset<=s[0]<en+offset];b=[s for s in windows if st<=s[0]<en]
 bins=[]
 for k in range(int(en-st)+1):
  aa=[s for s in a if st+k+offset<=s[0]<st+k+1+offset];bb=[s for s in b if st+k<=s[0]<st+k+1];ee=[e for e in events if st+k<=e['utc']<st+k+1]
  bins.append({'second':k,'windows_p99':pct([s[2] for s in bb],.99),'linux_p99':pct([s[3] for s in aa],.99),'read_p95':pct([e['read_ms'] for e in ee]),'commit_p95':pct([e['commit_ms'] for e in ee]),'commit_max':max([e['commit_ms'] for e in ee],default=None),'batches':len(ee)})
 tail=[]
 for s in b:
  limit=r['gate'][str(s[1])]['windows']['limit_p99_ms']
  if s[2]<=limit:continue
  start=s[0]-s[2]/1000;end=s[0]
  # Intervals approximate SQL-read and transaction elapsed, both measured by collector stopwatch.
  overlap=[e for e in events if e['utc']+e['read_ms']/1000<=end and e['utc']+(e['read_ms']+e['commit_ms'])/1000>=start]
  tail.append({'utc':end,'ms':s[2],'source':s[1],'overlapping_commit':bool(overlap)})
 d={'case':r['label']+'-'+str(r['rep']),'pass':r['operational_pass'],'commit_p50':pct([e['commit_ms'] for e in events],.5),'commit_p95':pct([e['commit_ms'] for e in events]),'commit_p99':pct([e['commit_ms'] for e in events],.99),'read_p99':pct([e['read_ms'] for e in events],.99),'tail_n':len(tail),'tail_without_commit_overlap':sum(not x['overlapping_commit'] for x in tail),'worst_seconds':sorted(bins,key=lambda x:x['windows_p99'] or 0,reverse=True)[:6],'bins':bins}
 out.append(d)
(root/'governor').mkdir(exist_ok=True);(root/'governor/prior-comparison.json').write_text(json.dumps(out,indent=2))
print(json.dumps([{k:v for k,v in x.items() if k!='bins'} for x in out],indent=2))

