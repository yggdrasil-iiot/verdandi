from pathlib import Path
import zipfile,hashlib,json,zlib
R=Path(r'<legacy-temp>\eidos-runtime-compare-20261018');O=Path(r'D:\Eidos-Runtime-Compare-20261018\report')
source=[]
for name in ['rust','go','go-control','go-clock','cs','cs-control','cs-nogc','profiler']:
 for p in (R/name).rglob('*'):
  rel=p.relative_to(R/name)
  if p.is_file() and not any(x in rel.parts for x in ['target','bin','obj']):source.append(p)
for p in R.glob('*.py'):source.append(p)
source += [R/'sqlite3.dll',R/'environment.json']
with zipfile.ZipFile(O/'eidos-runtime-sources.zip','w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
 for p in source:z.write(p,str(Path('source')/p.relative_to(R)))
 for p in [O/'README.txt',O/'summary.json']:z.write(p,p.name)
files=sorted(p for p in (R/'runs').rglob('*') if p.is_file() and p.name!='gate')
for directory in ['failed-port-reservation-attempt','diagnostic-failed-256m']:
 files += sorted(p for p in (R/directory).rglob('*') if p.is_file() and p.name!='gate')
files += sorted(p for p in R.glob('*.log'))+[R/'idle-baseline-before.json',R/'idle-baseline-after.json',R/'recovery-results.json']
part=0;size=0;z=None
for p in files:
 data=p.read_bytes();estimate=len(zlib.compress(data,9))+len(str(p.relative_to(R)).encode())*2+200
 if z is None or size+estimate>8*1024*1024:
  if z:z.close()
  part+=1;z=zipfile.ZipFile(O/f'eidos-runtime-evidence-{part:02}.zip','w',zipfile.ZIP_DEFLATED,compresslevel=9);size=0
 z.writestr(str(p.relative_to(R)),data);size+=estimate
if z:z.close()
manifest=[]
for p in sorted(O.glob('*.zip')):
 with zipfile.ZipFile(p) as z:assert z.testzip() is None;count=len(z.namelist())
 assert p.stat().st_size<10*1024*1024
 manifest.append({'file':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'zip_entries':count})
for p in sorted(O.glob('*')):
 if p.is_file() and p.suffix in ['.html','.json','.csv','.png','.txt'] and p.name!='manifest.json':manifest.append({'file':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
(O/'manifest.json').write_text(json.dumps(manifest,indent=2));print(json.dumps([x for x in manifest if x['file'].endswith('.zip')],indent=2))
