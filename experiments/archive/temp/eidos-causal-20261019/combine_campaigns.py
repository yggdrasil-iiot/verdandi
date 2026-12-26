from pathlib import Path
import json,re,datetime
D=Path(r'D:\Eidos-Admission-20261019');O=D/'mixed-final';O.mkdir(exist_ok=True);campaigns=[];runs=[]
for name,folder in [('original','mixed'),('recovery','mixed-validated-recovery')]:
 p=D/folder;s=json.loads((p/'results.json').read_text());assert len(s['runs'])==(2 if name=='original' else 3);campaigns.append((name,p,s))
 for r in s['runs']:runs.append({**r,'label':name+'/'+r['label'],'original_label':r['label'],'campaign':name})
p=D/'mixed'/'fault-AB';failure=json.loads((p/'failure.json').read_text());events=[json.loads(x) for x in (p/'events.jsonl').read_text().splitlines() if x];runs.append({'label':'original/fault-AB-timeout','path':str(p),'start':min(e['utc']/1e9 for e in events if e.get('utc',0)>1e15),'end':(p/'events.jsonl').stat().st_mtime,'incomplete':True,'failure':failure,'campaign':'original'})
unc=max(s['clock']['uncertainty'] for _,_,s in campaigns);result={'limits':campaigns[0][2]['limits'],'clock':{'offset':0,'uncertainty':unc},'runs':runs,'unqualified_baseline':json.loads((D/'mixed-recovery'/'results.json').read_text()),'note':'Derived audit files normalize each campaign VM timestamp to host UTC; original raw evidence is preserved. Five full cases plus one incomplete 420s attempt.'}
for file,linux in [('linux-ops.jsonl',True),('windows-ops.jsonl',False)]:
 with (O/file).open('w',encoding='utf8') as out:
  for name,p,s in campaigns:
   offset=s['clock']['offset'] if linux else 0
   with (p/file).open(encoding='utf8') as f:
    for line in f:
     if not line.strip():continue
     rec=json.loads(line)
     if offset:
      if 'utc' in rec:rec['utc']-=offset
      for key in ['samples','errors']:
       for x in rec.get(key,[]):x[0]-=offset
     rec['campaign']=name;out.write(json.dumps(rec)+'\n')
for db in [0,1]:
 with (O/f'source-{db}-sql.log').open('w',encoding='utf8') as out:
  for name,p,s in campaigns:
   offset=s['clock']['offset'];out.write(f'# campaign={name} original_vm_to_host_offset={offset}\n')
   with (p/f'source-{db}-sql.log').open(encoding='utf8') as f:
    for line in f:
     m=re.match(r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) UTC',line)
     if m:
      t=datetime.datetime.fromisoformat(m[1]).replace(tzinfo=datetime.timezone.utc).timestamp()-offset;line=datetime.datetime.fromtimestamp(t,datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')+line[len(m[1]):]
     out.write(line)
(O/'results.json').write_text(json.dumps(result,indent=2));print('combined five full cases and one incomplete attempt')
