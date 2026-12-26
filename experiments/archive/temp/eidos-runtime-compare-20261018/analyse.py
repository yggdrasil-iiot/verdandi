import json,re,subprocess,statistics,collections,math,sys
from pathlib import Path
R=Path(__file__).parent;GO=r'C:\Program Files\Go\bin\go.exe'
def pct(xs,p):
 if not xs:return None
 xs=sorted(xs);i=(len(xs)-1)*p;lo=int(i);return xs[lo]+(xs[min(lo+1,len(xs)-1)]-xs[lo])*(i-lo)
def analyse(rd):
 m=json.loads((rd/'meta.json').read_text());ev=[json.loads(x) for x in (rd/'stdout.jsonl').read_text().splitlines()];b=[x for x in ev if x['type']=='batch'];freq=next(x for x in ev if x['type']=='ready')['qpc_frequency'];lo=b[0]['read_begin'];hi=m['done']['qpc'];pauses=[];assist=[];cores=[];unpaired=0;gc_pairs=0
 if m['track'] and m['lang']=='cs':
  native=[json.loads(x) for x in (rd/'cs-gc.jsonl').read_text().splitlines()];pending=None;gc=None
  for e in native:
   if e.get('kind')=='suspend_begin':pending=e
   if e.get('kind')=='resume_end' and pending:
    if pending['arg'] in [1,7] and lo<=pending['qpc']<=e['qpc']<=hi:pauses.append((pending['qpc'],e['qpc']))
    pending=None
   if e.get('kind')=='gc_start':gc=e
   if e.get('kind')=='gc_end' and gc:
    if lo<=gc['qpc']<=e['qpc']<=hi:
     gc_pairs+=1
     if gc['tid']==e['tid']:cores.append((gc['qpc'],e['qpc'],e['thread_cycles']-gc['thread_cycles'],e['thread_cpu_100ns']-gc['thread_cpu_100ns']))
     else:unpaired+=1
    gc=None
 elif m['track'] and m['lang']=='go':
  target=rd/'go-parsed.txt'
  if not target.exists():
   with target.open('w') as f:
    proc=subprocess.Popen([GO,'tool','trace','-d=parsed',str(rd/'go.trace')],stdout=subprocess.PIPE,text=True,encoding='utf-8')
    for line in proc.stdout:
     if line.startswith('M=') and ('Category="eidos_sync"' in line or (' Range' in line and ('stop-the-world (GC ' in line or 'Name="GC mark assist"' in line))):f.write(line)
    assert proc.wait()==0
  sync=[];intervals=[];pending={}
  for line in target.open():
   if not line.startswith('M='):continue
   t=re.search(r'Time=(\d+)',line)
   if not t:continue
   t=int(t[1])
   if 'Category="eidos_sync"' in line:sync.append((t,int(re.search(r'Message="(\d+)"',line)[1])))
   name=re.search(r'Name="([^"]+)"',line)
   if not name:continue
   name=name[1]
   if not (name.startswith('stop-the-world (GC ') or name=='GC mark assist'):continue
   scope=re.search(r'Scope=(\S+)',line);key=(name,scope[1] if scope else '')
   if ' RangeBegin ' in line:pending[key]=t
   elif ' RangeEnd ' in line and key in pending:intervals.append((pending.pop(key),t,name))
  assert len(sync)==2,sync
  (t1,q1),(t2,q2)=sync
  brackets=[x for x in ev if x['type']=='clock_sync']
  clock_uncertainty=None
  if brackets:
   assert len(brackets)==2
   for j,x in enumerate(brackets):assert x['before']==sync[j][1]
   q1=(brackets[0]['before']+brackets[0]['after'])/2;q2=(brackets[1]['before']+brackets[1]['after'])/2
   clock_uncertainty=max(x['after']-x['before'] for x in brackets)*500000/freq
  def q(t):return q1+(t-t1)*(q2-q1)/(t2-t1)
  for a,z,name in intervals:
   a,z=q(a),q(z)
   if lo<=a<=z<=hi:(assist if name=='GC mark assist' else pauses).append((a,z))
 def overlap(a,z,ints):return sum(max(0,min(z,y)-max(a,x)) for x,y in ints)*1000/freq
 contained=[(a,z,c,cpu) for a,z,c,cpu in cores if any(s<=a and z<=y for s,y in pauses)]
 aligned=[]
 for x in b:
  v=dict(x)
  for phase in ['read','commit']:
   a,z=x[phase+'_begin'],x[phase+'_end'];v[phase+'_gc_pause_ms']=overlap(a,z,pauses);err=(clock_uncertainty or 0)*freq/1e6 if m['lang']=='go' and m['track'] else 0;v[phase+'_gc_hit_certain']=any(a<y-err and x+err<z for x,y in pauses);v[phase+'_gc_hit_possible']=any(a<y+err and x-err<z for x,y in pauses);v[phase+'_gc_assist_ms']=overlap(a,z,assist)
   v[phase+'_gc_core_cycles_exact']=sum(c for s,y,c,_ in contained if a<=s and y<=z)
   v[phase+'_gc_core_boundary_spans']=sum(1 for s,y,c,_ in contained if max(a,s)<min(z,y) and not (a<=s and y<=z))
   g0=x.get('gc_before_'+phase);g1=x.get('gc_after_'+phase)
   if g0 and m['lang']=='go':v[phase+'_gc_mark_cpu_estimate_ms']=sum(g1.get(k,0)-g0.get(k,0) for k in ['/cpu/classes/gc/mark/assist:cpu-seconds','/cpu/classes/gc/mark/dedicated:cpu-seconds','/cpu/classes/gc/mark/idle:cpu-seconds'])*1000
  aligned.append(v)
 with (rd/'aligned-batches.jsonl').open('w') as f:
  for v in aligned:f.write(json.dumps(v)+'\n')
 contained=[(a,z,c,cpu) for a,z,c,cpu in cores if any(s<=a and z<=y for s,y in pauses)]
 out={'label':m['label'],'lang':m['lang'],'mode':m['mode'],'batch_size':m['batch_size'],'rep':m['rep'],'track':m['track'],'variant':m['variant'],'n':m['n'],'elapsed_ms':m['done']['elapsed_ms'],'cpu_ms':m['done']['cpu_100ns']/10000,'cycles':m['done']['cycles'],'peak_rss_mib':m['peak_rss']/1048576,'peak_private_mib':m['peak_private']/1048576,'host_cpu_mean':m['host_cpu_mean'],'gc_pause_ms':sum(z-a for a,z in pauses)*1000/freq,'gc_pause_count':len(pauses),'gc_pause_max_ms':max(((z-a)*1000/freq for a,z in pauses),default=0),'gc_pairs':gc_pairs,'gc_cross_thread_pairs':unpaired,'gc_stw_core_cycles':sum(x[2] for x in contained),'gc_stw_core_cpu_ms':sum(x[3] for x in contained)/10000,'gc_stw_core_pairs':len(contained),'gc_assist_wall_ms':sum(z-a for a,z in assist)*1000/freq,'go_clock_uncertainty_us':clock_uncertainty if m['lang']=='go' and m['track'] else None}
 if m['lang']=='go':
  g=m['done']['gc'];g0=m['done']['gc_initial'];out['gc_mark_cpu_estimate_ms']=sum(g.get(k,0)-g0.get(k,0) for k in ['/cpu/classes/gc/mark/assist:cpu-seconds','/cpu/classes/gc/mark/dedicated:cpu-seconds','/cpu/classes/gc/mark/idle:cpu-seconds'])*1000;out['gc_pause_capacity_ms']=(g['/cpu/classes/gc/pause:cpu-seconds']-g0['/cpu/classes/gc/pause:cpu-seconds'])*1000
 if m['lang']=='go':out['runtime_gc_pause_ms']=out['gc_pause_capacity_ms']/2
 elif m['lang']=='cs':
  first=b[0].get('gc_before_read');out['runtime_gc_pause_ms']=(m['done']['gc']['pause_ns']-(first['pause_ns'] if first else 0))/1e6;out['pause_counter_scope']='capture' if first else 'process_lifetime'
 for phase in ['read','commit']:
  vals=[x[phase+'_ms'] for x in aligned];yes=[x[phase+'_ms'] for x in aligned if x[phase+'_gc_pause_ms']>0];no=[x[phase+'_ms'] for x in aligned if x[phase+'_gc_pause_ms']==0]
  out.update({phase+'_p50_ms':pct(vals,.5),phase+'_p99_ms':pct(vals,.99),phase+'_max_ms':max(vals),phase+'_gc_hit_batches':len(yes),phase+'_gc_hit_certain_batches':sum(x[phase+'_gc_hit_certain'] for x in aligned),phase+'_gc_hit_ambiguous_batches':sum(x[phase+'_gc_hit_possible'] and not x[phase+'_gc_hit_certain'] for x in aligned),phase+'_gc_hit_p50_ms':pct(yes,.5),phase+'_gc_miss_p50_ms':pct(no,.5),phase+'_gc_pause_ms':sum(x[phase+'_gc_pause_ms'] for x in aligned)})
 (rd/'analysis.json').write_text(json.dumps(out,indent=2));return out
if __name__=='__main__':
 results=[]
 for rd in sorted((R/'runs').iterdir()):
  if (rd/'meta.json').exists() and json.loads((rd/'meta.json').read_text())['done']:
   try:results.append(analyse(rd))
   except Exception as e:print(rd.name,type(e).__name__,str(e),flush=True);raise
 (R/'results.json').write_text(json.dumps(results,indent=2))
 print('analysed',len(results),flush=True)
