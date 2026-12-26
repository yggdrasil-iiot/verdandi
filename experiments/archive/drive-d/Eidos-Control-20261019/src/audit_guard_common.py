import sys
import re,json,datetime,collections,sqlite3
from pathlib import Path
D=Path(r'D:\Eidos-Control-20261019');O=D/sys.argv[1];s=json.loads((O/'results.json').read_text());assert len(s['runs'])>=1
lookup=collections.defaultdict(list);cases=[]
for r in s['runs']:
 es=[json.loads(x) for x in (Path(r['path'])/'background-events.jsonl').read_text().splitlines()];tasks={e['task']['ID']:e['task'] for e in es if e['type']=='task_begin'};dur=collections.defaultdict(list)
 dbx=sqlite3.connect(Path(r['path'])/'background'/'store.sqlite');batch_count,committed_rows=dbx.execute('select count(*),sum(n) from raw').fetchone();dbx.close()
 journal=[json.loads(l) for l in (Path(r['path'])/'admission.jsonl').read_text().splitlines()]
 common_states=[{'utc':v['utc']/1e9,'to':v['data']['capture']} for v in journal if v['type']=='GOVERNOR_STATE_CHANGED']
 c={'committed_batches':batch_count,'committed_rows':committed_rows,'label':r['label'],'start':r['start'],'end':r['end'],'states':common_states,'durables':dur,'server_queries':0,'late_paused_2s':0,'late_degraded_2s':0,'committed_range_rereads':0,'max_limit':0};cases.append(c)
 for e in es:
  if e['type']=='durable':dur[e['stream']].append(e)
  if e['type']=='source_begin':
   t=tasks[e['id']];key=(e['db'],t['Pos'],t['Stream']['End'],e['limit']);lookup[key].append((c,e))
unknown=[];mapped=collections.Counter();snapshot_queries=0
for db in [0,1]:
 pending={}
 for line in (O/f'source-{db}-sql.log').open(encoding='utf-8'):
  m=re.match(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) UTC \[(\d+)\]',line)
  if not m:continue
  ts=datetime.datetime.fromisoformat(m[1]).replace(tzinfo=datetime.timezone.utc).timestamp();pid=m[2]
  if 'execute ' in line and ': SELECT id,v,pad FROM eidos_fanout_records ' in line:snapshot_queries+=1
  if 'execute ' in line and ': SELECT id,station_id,raw_value FROM source_records ' in line:pending[pid]=ts
  elif 'DETAIL:  parameters:' in line and pid in pending:
   a=re.findall(r"\$[123] = '(-?\d+)'",line)
   if len(a)!=3:continue
   start,end,lim=map(int,a);ts=pending.pop(pid);options=lookup[(db,start,end,lim)]
   if not options:unknown.append({'db':db,'ts':ts,'key':[start,end,lim]});continue
   c,e=min(options,key=lambda z:abs(ts-s['clock']['offset']-z[1]['utc']));utc=ts-s['clock']['offset']
   if abs(utc-e['utc'])>10:unknown.append({'db':db,'ts':ts,'key':[start,end,lim]});continue
   mapped[(c['label'],e['utc'],e['pid'])]+=1;c['server_queries']+=1;c['max_limit']=max(c['max_limit'],lim)
   client_utc=e['utc'];old=[x for x in c['states'] if x['utc']<=client_utc];state=old[-1] if old else {'to':'PAUSED','utc':c['start']};gap=client_utc-state['utc']-s['clock']['uncertainty']
   if state['to']=='PAUSED' and gap>2:c['late_paused_2s']+=1
   if state['to']=='DEGRADED' and (lim>25 or end>1000000) and gap>2:c['late_degraded_2s']+=1
   prior=[x for x in c['durables'][e['stream']] if x['utc']<utc-s['clock']['uncertainty']]
   if prior and max(x['after'] for x in prior)>start:c['committed_range_rereads']+=1
out={'policy_authority':'common Go Governor journal; client clock for policy and VM clock bounds for server matching','snapshot_table_selects_after_seed':snapshot_queries,'unmatched_queries':unknown,'repeated_client_mappings':sum(v-1 for v in mapped.values() if v>1),'cases':[{k:c[k] for k in ['label','server_queries','committed_batches','committed_rows','late_paused_2s','late_degraded_2s','committed_range_rereads','max_limit']} for c in cases]}
# Audit the tail separately, using the unchanged frozen gates.
limits=s['limits'];out['tail']={}
for r in s['runs']:
 if r.get('incomplete'):continue
 rows={}
 for cohort,file,typ in [('linux','linux-ops.jsonl','samples'),('windows','windows-ops.jsonl','host_samples')]:
  records=[json.loads(x) for x in (O/file).read_text().splitlines() if x.strip()]
  for i,name in enumerate(['db-a','db-b']):
   dest=name if cohort=='linux' else 58080+i;li,gi=(3,4) if cohort=='linux' else (2,3);offset=s['clock']['offset'] if cohort=='linux' else 0;a=r['end']-30;b=r['end']
   samples=[x for rec in records if rec.get('type')==typ for x in rec['samples'] if x[1]==dest and a+offset<=x[0]<b+offset];errors=[x for rec in records if rec.get('type')==typ for x in rec['errors'] if x[1]==dest and a+offset<=x[0]<b+offset]
   pct=lambda v:sorted(v)[int((len(v)-1)*.99)] if v else None;key=cohort+'/'+name;p99=pct([x[li] for x in samples]);scheduled=pct([x[li]+x[gi] for x in samples]);rate=len(samples)/30
   rows[key]={'p99':p99,'scheduled_p99':scheduled,'tps':rate,'errors':errors,'pass':p99 is not None and p99<=limits[key]['hard'] and scheduled<=limits[key]['scheduled'] and rate>=(180 if cohort=='linux' else 20)*.95 and not errors}
 out['tail'][r['label']]=rows
(O/'sql-and-tail-audit-common-controller.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2));assert not unknown and not out['repeated_client_mappings'] and snapshot_queries==0
assert all(c['server_queries']>=c['committed_batches']>=0 for c in out['cases'])
assert all(c['late_paused_2s']==0 and c['late_degraded_2s']==0 and c['committed_range_rereads']==0 and c['max_limit']<=100 for c in out['cases'])
out['tail_all_pass']=all(x['pass'] for rows in out['tail'].values() for x in rows.values());(O/'sql-and-tail-audit-common-controller.json').write_text(json.dumps(out,indent=2))
