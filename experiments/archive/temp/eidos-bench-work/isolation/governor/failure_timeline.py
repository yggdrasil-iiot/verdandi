import pathlib,sys,json
script=pathlib.Path(__file__).with_name('analyze.py').read_text().split("for r in m['runs']:")[0];exec(compile(script,'analysis_prefix','exec'))
out=[]
for r in m['runs']:
 if r['label'] not in ['combined_diagnostic-1','fixed90-1','fixed90-2','governed-2']:continue
 st,en=r['start'],r['end'];bins=[]
 for i in range(int(en-st)):
  q=stats(st+i,st+i+1);mid=st+i+.5+off;s=state(mid);rr=[]
  for key,(_,rows) in data.items():
   islinux=key.startswith('linux');offset=off if islinux else 0;li=3 if islinux else 2
   rr.extend(x[li] for x in rows if st+i+offset<=x[0]<st+i+1+offset)
  bins.append({'second':i,'mode':s['mode'],'linux_p99':max(v['p99'] or 0 for k,v in q.items() if k.startswith('linux')),'windows_p99':max(v['p99'] or 0 for k,v in q.items() if k.startswith('windows')),'n':sum(v['n'] for v in q.values())})
 worker=r.get('worker');job_window=[worker['started_utc']-off-st,worker['ended_utc']-off-st] if worker else None
 ev=[];lasts=[]
 for p in pathlib.Path(r['path']).glob('capture*/events.log'):
  a=[json.loads(x) for x in p.open()];b=[x for x in a if x.get('type')=='probe_batch']
  if b:lasts.append({'file':p.parent.name,'last_batch_second':b[-1]['completed_us']/1e6-off-st,'done':a[-1] if a[-1].get('type')=='probe_done' else a[-1].get('type')})
 item={'label':r['label'],'compute_window_seconds':job_window,'source_finish':lasts,'worst_seconds':sorted(bins,key=lambda x:x['windows_p99'],reverse=True)[:12],'bins':bins}
 if worker:
  x,y=job_window
  item['windows_tail_after_compute']=stats(st+y,en)
 out.append(item)
(run/'failure-timeline.json').write_text(json.dumps(out,indent=2))
print(json.dumps([{k:v for k,v in r.items() if k not in ['bins','windows_tail_after_compute']} for r in out],indent=2))

