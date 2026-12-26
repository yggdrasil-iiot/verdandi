import pathlib,json
g=pathlib.Path(r'<legacy-temp>\eidos-bench-work\isolation\governor\runs\20261017-115521');m=json.loads((g/'measurements.json').read_text())
br=[json.loads(x) for x in (g/'broker.jsonl').open()]
for r in m['runs']:
 if r['label'] not in ['revised-0','revised-1','old-2','revised-2']:continue
 transitions=[x for x in br if x.get('type')=='transition' and r['start']-5<x['utc']<r['end']]
 for f in pathlib.Path(r['path']).glob('capture*/events.log'):
  for line in f.open():
   v=json.loads(line)
   if v.get('type')!='read_begin':continue
   t=v['observed_us']/1e6
   prior=[x for x in transitions if x['utc']<=t]
   if prior and prior[-1]['mode']=='PAUSED':
    grants=[x for x in br if x.get('type')=='grant' and x.get('token')==v['token']]
    nxt=[x for x in transitions if x['utc']>t]
    print(json.dumps({'label':r['label'],'read_utc':t,'transition':prior[-1],'grant':grants,'next':nxt[:1]},ensure_ascii=False)[:3000])

