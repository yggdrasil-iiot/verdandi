import pathlib,json,collections
run=pathlib.Path('governor/runs/20261017-101701');m=json.loads((run/'measurements-reconciled.json').read_text());r=next(x for x in m['runs'] if x['label']=='governed-2');off=m['clock']['offset']
linux=[json.loads(x) for x in (run/'linux-ops.jsonl').open()];wal=[json.loads(x) for x in (run/'wal-timeline.jsonl').open()];host=[json.loads(x) for x in (run/'host-metrics.jsonl').open()]
def pct(a,p):return sorted(a)[int((len(a)-1)*p)] if a else None
out=[]
for lo,hi in [(45,50),(59,65),(66,71),(87,93)]:
 st,en=r['start']+lo,r['start']+hi;cp=[x['percpu'] for x in linux if x.get('type')=='vm_cpu' and st+off<=x['utc']<en+off];wait=collections.Counter();ex=[]
 for v in linux:
  if v.get('type')=='wait' and st+off<=v['utc']<en+off:
   for app,state,typ,event,n in v['rows']:
    if app=='isolation-operational':wait[str(event)]+=n
  if v.get('type')=='samples':ex.extend(x[5] for x in v['samples'] if st+off<=x[0]<en+off and x[5] is not None)
 data={}
 for port in [55440,55441]:
  a=[v for v in wal if v['port']==port and st<=v['utc']<en]
  if len(a)>1:
   x,y=a[0]['stats']['wal'],a[-1]['stats']['wal'];n=y['wal_sync']-x['wal_sync'];data[str(port)]=(y['wal_sync_time']-x['wal_sync_time'])/n if n else None
 disk=collections.defaultdict(list)
 for v in host:
  if st<=v['utc']<en:
   for c in v['values']:
    if 'avg. disk sec/transfer' in c['path'] and '_total' not in c['path']:disk[c['path'].split('physicaldisk')[-1]].append(c['value']*1000)
 out.append({'seconds':[lo,hi],'db_vcpu_mean':[sum(x[i] for x in cp)/len(cp) for i in [0,1]] if cp else [],'db_vcpu_peak':[max(x[i] for x in cp) for i in [0,1]] if cp else [],'operational_executor_p99_ms':pct(ex,.99),'wal_mean_sync_ms':data,'wait_samples':dict(wait),'physical_disk_transfer_p95_ms':{k:pct(v,.95) for k,v in disk.items()}})
(run/'late-window-diagnostics.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2))

