import json,zipfile,hashlib,zlib,shutil,time
from pathlib import Path
R=Path(__file__).parent;D=Path(r'D:\Eidos-Multiprocess-20261018');O=D/'report';MAX=9*1024**2;manifest={'created':time.time(),'files':[],'raw_files':[],'excluded_full_data':'Full gzip generation files and compaction input remain on local D. Raw SQLite, exact logs and reproducible CSV generator are included. Pre-final pilots are separate and not final trial samples.'}
shutil.copyfile(D/'fanout-design-draft.md',O/'fanout-design.md')
for old,new in [('report.html','eidos-go-multiprocess-report.html'),('summary.json','eidos-go-multiprocess-summary.json')]:shutil.copyfile(O/old,O/new)
source=O/'eidos-go-multiprocess-source.zip'
with zipfile.ZipFile(source,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for p in sorted(R.rglob('*')):
  if p.is_file() and p.suffix in ['.py','.go','.mod','.sum','.txt','.sql','.json'] and '__pycache__' not in p.parts:z.write(p,str(p.relative_to(R)))
 for p in [D/'configuration.json',D/'dependency-metadata.json',D/'build-info.txt',O/'fanout-design.md',O/'spec-append.md']:z.write(p,p.name)
with zipfile.ZipFile(O/'eidos-go-multiprocess-binary.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
 for p in [R/'eidos-mp.exe',R/'sqlite3.dll',D/'build-info.txt']:z.write(p,p.name)
index=0;z=None;archive=None
raw=[]
for root in [D/'20261018-233930',D/'20261019-001632']:
 raw.extend(p for p in sorted(root.rglob('*')) if p.is_file() and p.suffix not in ['.gz','.part','-wal','-shm'] and not p.name.endswith(('-wal','-shm')))
raw.extend([D/'host-background.jsonl',D/'configuration.json',D/'dependency-metadata.json',D/'source-0-sql.log',D/'source-1-sql.log',D/'os-limits-probe/limits.json'])
raw.extend(sorted(D.glob('*/setup-failure.json')))
for p in raw:
 name=str(p.relative_to(D)).replace('\\','/');h=hashlib.sha256();size=0;part=0
 with p.open('rb') as f:
  while True:
   b=f.read(8*1024**2)
   if not b:break
   if p.suffix in ['.jsonl','.log'] and len(b)==8*1024**2:b+=f.readline()
   h.update(b);size+=len(b);part+=1;packed=len(zlib.compress(b,6))+len(name.encode())+1024
   if z is None or z.fp.tell()+packed>MAX:
    if z:z.close()
    index+=1;archive=O/f'eidos-go-multiprocess-evidence-{index:02d}.zip';z=zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6)
   entry=name if p.stat().st_size<=8*1024**2 else name+f'.chunk{part:03d}';z.writestr(entry,b)
 manifest['raw_files'].append({'path':name,'bytes':size,'sha256':h.hexdigest(),'chunks':part})
if z:z.close()
for p in sorted(O.glob('*.zip')):
 assert p.stat().st_size<10*1024**2
 with zipfile.ZipFile(p) as f:assert f.testzip() is None
 manifest['files'].append({'name':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
for p in [O/'eidos-go-multiprocess-report.html',O/'eidos-go-multiprocess-summary.json',O/'server-sql-audit.json',O/'host-background-summary.json',O/'fanout-design.md',O/'spec-append.md']:
 manifest['files'].append({'name':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
(O/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8');print(json.dumps(manifest['files'],indent=2));print('ZIP CRC and size checks pass; source/binary/evidence',index+2)
