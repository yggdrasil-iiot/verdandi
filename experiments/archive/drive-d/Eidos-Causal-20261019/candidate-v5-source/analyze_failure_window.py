import json,time,statistics,collections
from pathlib import Path
base=Path(r'D:\Eidos-Causal-20261019');o=base/'validation-v4';r=json.loads((o/'normal-repeat'/'result.json').read_text());meta=json.loads((o/'results.json').read_text());off=meta['clock']['offset'];errs=[x for k,v in r['active'].items() if k.startswith('linux') for x in v['errors']];pivot=min(x[0] for x in errs)-off
resources=json.loads((o/'normal-repeat'/'resources.json').read_text());host=[json.loads(x) for x in (o/'host-telemetry.jsonl').read_text().splitlines()];events=[json.loads(x) for x in (o/'normal-repeat'/'events.jsonl').read_text().splitlines()];bg=[json.loads(x) for x in (o/'normal-repeat'/'background-events.jsonl').read_text().splitlines()];out=[]
for a,b in zip(host,host[1:]):
 t=b['utc'];dt=t-a['utc']
 if not pivot-12<=t<=pivot+15:continue
 cur=min(resources,key=lambda x:abs(x['utc']-t));prev=min(resources,key=lambda x:abs(x['utc']-(t-dt)));rr={'utc':t,'relative_work':t-r['start'],'relative_reset':t-pivot,'host_cpu_mean':sum(b['cpu'])/len(b['cpu']),'cores16_17':b['cpu'][16:18],'eidos_cpu_cores':(cur['cpu_s']-prev['cpu_s'])/dt,'private_mib':cur['private']/2**20,'disks':{},'engine_starts':[(x.get('name'),x['utc']/1e9-r['start']) for x in events if x['type']=='engine_started' and t-dt<=x['utc']/1e9<t],'source_queries':sum(x['type']=='source_begin' and t-dt<=x.get('utc',0)<t for x in bg)}
 for disk,stats in b['disk'].items():
  old=a['disk'][disk];rr['disks'][disk]={'read_mib_s':(stats['read_bytes']-old['read_bytes'])/dt/2**20,'write_mib_s':(stats['write_bytes']-old['write_bytes'])/dt/2**20}
 out.append(rr)
res={'pivot':pivot,'work_relative_reset':pivot-r['start'],'clock_uncertainty':meta['clock']['uncertainty'],'windows':out};(base/'failure-window-host.json').write_text(json.dumps(res,indent=2));print(json.dumps(res,indent=2))
