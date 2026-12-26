import re,json,datetime,collections,sys
from pathlib import Path
D=Path(r'D:\Eidos-Multiprocess-20261018');s=json.loads((D/'report/summary.json').read_text());cases=[];lookup=collections.defaultdict(list)
for group in ['main','fault']:
 clock=s[group]['clock']
 for r in s[group]['runs']:
  es=[json.loads(l) for l in (Path(r['path'])/'events.jsonl').read_text().splitlines()];tasks={e['task']['ID']:e['task'] for e in es if e['type']=='task_begin'};states=sorted([e for e in es if e['type']=='governor'],key=lambda e:e['utc']);dur=collections.defaultdict(list)
  c={'label':Path(r['path']).name,'group':group,'clock':clock,'start':r['start'],'end':r['end'],'states':states,'durables':dur,'server_queries':0,'matched':0,'late_paused_2s':0,'late_degraded_2s':0,'committed_reread':0,'max_limit':0,'starts':collections.defaultdict(list)};cases.append(c)
  for e in es:
   if e['type']=='durable':dur[e['stream']].append(e)
   elif e['type']=='source_begin':
    t=tasks[e['id']];key=(e['db'],int(e['id'].split('-p')[1]),t['Stream']['End'],e['limit']);lookup[key].append((c,e))
unknown=[];sqlcount=0;matched_client=collections.Counter()
for db in [0,1]:
 pending={}
 for line in (D/f'source-{db}-sql.log').read_text(encoding='utf8').splitlines():
  m=re.match(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) UTC \[(\d+)\]',line)
  if not m:continue
  ts=datetime.datetime.fromisoformat(m[1]).replace(tzinfo=datetime.timezone.utc).timestamp();pid=m[2]
  if 'execute ' in line and ': SELECT id,station_id,raw_value FROM source_records ' in line:pending[pid]=ts
  elif 'DETAIL:  parameters:' in line and pid in pending:
   a=re.findall(r"\$[123] = '(-?\d+)'",line)
   if len(a)!=3:continue
   start,end,lim=map(int,a);ts=pending.pop(pid);key=(db,start,end,lim);options=lookup[key];sqlcount+=1
   if not options:unknown.append({'db':db,'ts':ts,'key':key});continue
   c,e=min(options,key=lambda ce:abs(ts-ce[0]['clock']['offset']-ce[1]['utc']));utc=ts-c['clock']['offset'];delta=utc-e['utc']
   if abs(delta)>10:unknown.append({'db':db,'ts':ts,'key':key,'nearest_delta':delta});continue
   matched_client[(c['group'],c['label'],e['id'],e['pid'],e['utc'])]+=1;c['matched']+=1;c['server_queries']+=1;c['max_limit']=max(c['max_limit'],lim);c['starts'][db].append(ts);old=[x for x in c['states'] if x['utc']<=utc];state=old[-1] if old else {'to':'PAUSED','utc':c['start']};lower_gap=utc-state['utc']-c['clock']['uncertainty']
   if state['to']=='PAUSED' and lower_gap>2:c['late_paused_2s']+=1
   if state['to']=='DEGRADED' and (lim>25 or end>1000000) and lower_gap>2:c['late_degraded_2s']+=1
   prior=[x for x in c['durables'][e['stream']] if x['utc']<utc-c['clock']['uncertainty']]
   if prior and max(x['after'] for x in prior)>start:c['committed_reread']+=1
out={'repeated_client_begin_mappings':sum(v-1 for v in matched_client.values() if v>1),'total_server_queries':sqlcount,'unmatched':unknown,'clock_note':'PostgreSQL VM UTC corrected by campaign midpoint offset; two-second late-read test uses uncertainty lower bound','cases':[]}
for c in cases:
 out['cases'].append({k:c[k] for k in ['group','label','server_queries','matched','late_paused_2s','late_degraded_2s','committed_reread','max_limit']}|{'minimum_server_start_gap_s':{db:min([b-a for a,b in zip(sorted(xs),sorted(xs)[1:])],default=None) for db,xs in c['starts'].items()},'clock_uncertainty_s':c['clock']['uncertainty']})
(D/'report/server-sql-audit.json').write_text(json.dumps(out,indent=2));print({k:out[k] for k in ['total_server_queries','repeated_client_begin_mappings','unmatched']});assert not unknown;assert out['repeated_client_begin_mappings']==0;assert all(c['late_paused_2s']==0 and c['late_degraded_2s']==0 and c['committed_reread']==0 and c['max_limit']<=100 for c in out['cases'])
