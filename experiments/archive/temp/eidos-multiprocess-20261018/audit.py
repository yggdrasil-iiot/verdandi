import json,statistics as S,collections,sys
from pathlib import Path
D=Path(r'D:\Eidos-Multiprocess-20261018')
def load_run(path):
 data=json.loads((path/'results.json').read_text());rr=[]
 for r in data['runs']:
  p=Path(r['path']);events=[json.loads(x) for x in (p/'events.jsonl').read_text().splitlines()];res=json.loads((p/'resources.json').read_text());beg=[e for e in events if e['type']=='source_begin'];durable={e['id']:e['utc'] for e in events if e['type']=='durable'};reads=[e for e in events if e['type']=='source_read'];states=sorted([e for e in events if e['type']=='governor'],key=lambda x:x['utc']);viol=[];latepaused=[]
  for e in beg:
   before=[s for s in states if s['utc']<=e['utc']];s=before[-1] if before else {'to':'PAUSED','utc':r['start']}
   if s['to']=='PAUSED' and e['utc']-s['utc']>.06:latepaused.append(e)
   if s['to']=='DEGRADED' and (e['limit']>25 or e['kind']==1):viol.append(e)
  overlap={};interval={}
  for db in [0,1]:
   bs=sorted([e for e in beg if e['db']==db],key=lambda x:x['utc']);interval[db]=min([y['utc']-x['utc'] for x,y in zip(bs,bs[1:])],default=None);active=set();maxa=0
   for e in sorted([e for e in events if (e['type'] in ['source_begin','source_read'] and e['db']==db) or (e['type']=='task_end' and e['task']['Kind']=='capture' and e['task']['Stream']['DB']==db)],key=lambda x:x['utc']):
    if e['type']=='source_begin':active.add(e['id']);maxa=max(maxa,len(active))
    elif e['type']=='task_end':active.discard(e['task']['ID'])
    else:active.discard(e['id'])
   overlap[db]=maxa
  inj=r.get('injected');manager=next(e['pid'] for e in events if e['type']=='ready');post_dur=[e for e in events if e['type']=='durable' and inj and e['utc']>inj['at']];spawns=[e for e in events if e['type']=='spawn'];epochs={e['epoch'] for e in events if e['type']=='ready' and 'epoch' in e};read_after_durable=[e for e in beg if e['id'] in durable and e['utc']>durable[e['id']]+.001]
  fault={'injected':bool(inj),'parent_restarted':sum(e['type']=='ready' for e in events)>1,'post_fault_store_event_count':sum(e['type'] in ['durable','generation'] and e.get('utc',0)>inj['at'] for e in events) if inj else 0,'first_post_fault_store_seconds':min([e['utc']-inj['at'] for e in events if inj and e['type'] in ['durable','generation'] and e['utc']>inj['at']],default=None),'post_fault_durable_count':len(post_dur),'first_post_fault_durable_seconds':min([e['utc']-inj['at'] for e in post_dur],default=None),'worker_replacement_seconds':min([e['utc']-inj['at'] for e in spawns if inj and e['worker']==inj['worker'] and e['utc']>inj['at']],default=None),'fault_worker_replaced':bool(inj and any(e['worker']==inj['worker'] and e['utc']>inj['at'] for e in spawns)),'ack_lost':sum(e['type']=='ack_lost' for e in events),'duplicate_ack':sum(e['type']=='duplicate_ack' for e in events),'reread_committed_tasks':len(read_after_durable),'worker_errors':[e for e in events if e['type']=='task_end' and e['error'] not in ['<nil>',''] and 'permit expired' not in e['error']]}
  transition_gaps=[]
  for ev in viol:
   st=[z for z in states if z['utc']<=ev['utc']][-1];transition_gaps.append((ev['utc']-st['utc'])*1000)
  audit={'degraded_transition_gaps_ms':transition_gaps,'degraded_after60ms':sum(x>60 for x in transition_gaps),'degraded_after2s':sum(x>2000 for x in transition_gaps),'begins':len(beg),'read_rows':sum(e['rows'] for e in reads),'durable_rows':sum(e['rows'] for e in events if e['type']=='durable'),'max_batch':max([e['limit'] for e in beg],default=0),'minimum_db_start_gap_s':interval,'source_client_max_unfinished':overlap,'post_paused_after60ms':len(latepaused),'degraded_violations':len(viol),'bf_batches':sum(e['kind']==1 for e in beg),'governor_transitions':collections.Counter(e['to'] for e in states),'checkpoint_events':sum(e['type']=='checkpoint_end' for e in events),'generation_events':sum(e['type']=='generation' for e in events),'task_errors':len(fault['worker_errors']),'orphan_parts':len(list(p.glob('*.part'))),'fault':fault,'done_wall_seconds':r['done']['utc']-r['start'] if r['done'] else None,'peak_cpu_10s_cores':None}
  windows=[]
  for i,x in enumerate(res):
   earlier=[y for y in res[max(0,i-120):i] if x['utc']-y['utc']>=10]
   if earlier:
    y=earlier[-1]
    if x['cpu_s']>=y['cpu_s']:windows.append((x['cpu_s']-y['cpu_s'])/(x['utc']-y['utc']))
  audit['peak_cpu_10s_cores']=max(windows,default=None);begins_by=collections.defaultdict(list)
  for e in beg:begins_by[(e['id'],e['pid'])].append(e)
  read_ms=[];commit_ms=[];previous_read={}
  for e in sorted(events,key=lambda x:x.get('utc',0)):
   if e['type']=='source_read':
    candidates=[x for x in begins_by[(e['id'],e['pid'])] if x['utc']<=e['utc']]
    if candidates:read_ms.append((e['utc']-candidates[-1]['utc'])*1000)
    previous_read[e['id']]=e['utc']
   elif e['type']=='durable' and e['id'] in previous_read:commit_ms.append((e['utc']-previous_read[e['id']])*1000)
  qp=lambda xs:sorted(xs)[int((len(xs)-1)*.99)] if xs else None
  audit['source_read_close_p99_ms']=qp(read_ms);audit['read_end_to_durable_p99_ms']=qp(commit_ms);audit['source_timing_n']=len(read_ms);audit['commit_timing_n']=len(commit_ms);r['audit']=audit;rr.append(r)
 data['runs']=rr;return data
if __name__=='__main__':
 data=load_run(Path(sys.argv[1]));(Path(sys.argv[1])/'audited.json').write_text(json.dumps(data,indent=2));print(json.dumps([{k:r[k] for k in ['processes','rep','total_cpu_s','job_peak_commit_mib','pass_full','timeout','audit']} for r in data['runs']],indent=2))
