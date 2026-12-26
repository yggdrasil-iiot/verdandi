from pathlib import Path
import zipfile,json,hashlib
root=Path(r'<legacy-temp>\eidos-bench-work\isolation')
gov=root/'governor';out=gov/'deliverables'
readme="""Lab only. Full operating pass off1/3 on2/3; production NOT approved.
C# per-batch HTTP admission + Python broker + process group STOP/CONT.
Dependencies: .NET10/Npgsql10, Python3.13 psycopg psutil matplotlib,
SQLite3.40.1 DuckDB1.5.6, Docker image eidos-isolation:20261017.
Use previous isolation source archive on the same Page for source fixture/
sealed input bootstrap. Sources: eidos-join-a/b-20261017 PostgreSQL16,
network eidos-isolation-20261017. Never run fixture setup on production.
Publish cs-gov to app-gov linux-x64 self-contained, build Dockerfile.gov.
Inspect hardcoded paths/resource allocations in bench.py first (9+vCPUs).
Run governor/preflight.py then bench.py; ~20min. Auxiliary independent_host,
collector_stats and sql_audit add coverage. Only last governed run has
complete server SQL audit443/443. analyze.py then safety_audit.py reconcile.
failure_timeline, late_diagnostics, control_only use fixed baseline run ID.
This is test harness, not a portable deployment or production core language choice.
Baseline frozen before runs. PAUSED is admission state, not SLO recovery.
Two source roles reached Docker CLI shutdown deadline after probe_done:
retain exit_codes; do not claim all roles clean exit.
Source offline recovery was tested previously, not repeated in this turn.
Raw Linux part files: concatenate in numeric order within each run.
Archives contain existing measurements, not regenerated results.
"""
(out/'README.txt').write_text(readme,encoding='utf-8')
files=[]
for pat in ['governor/*.py','governor/*.json','governor/*.txt','cs-gov/*.cs','cs-gov/*.csproj']:
 files+=list(root.glob(pat))
for n in ['Dockerfile.gov','Dockerfile','controller.py','wal_sampler.py','host_metrics.ps1','fixture.py','compare_prior.py']:
 if (root/n).exists():files.append(root/n)
runs=[gov/'runs'/n for n in ['20261017-101701','20261017-110128']]
for run in runs:files += [p for p in run.iterdir() if p.is_file() and p.suffix in ['.json','.txt','.png']]
for base in [Path(r'D:\Eidos-Isolation-Bench-20261017\govruns\20261017-101701'),gov/'c-runs'/'20261017-101701']:
 if base.exists():files += [p for p in base.rglob('*') if p.is_file() and p.suffix in ['.json','.log','.txt'] and p.stat().st_size<1024*1024]
with zipfile.ZipFile(out/'eidos-governor-source-results.zip','w',zipfile.ZIP_DEFLATED) as z:
 z.write(out/'README.txt','README.txt');z.write(out/'report.txt','report.txt')
 seen=set()
 for p in files:
  arc=str(p.relative_to(root)) if p.is_relative_to(root) else 'D-case-evidence/'+str(p.relative_to(Path(r'D:\Eidos-Isolation-Bench-20261017\govruns\20261017-101701')))
  if arc not in seen:z.write(p,arc);seen.add(arc)
small=[]
for run in runs:
 for p in run.glob('*.jsonl'):
  if p.name!='linux-ops.jsonl':small.append(p);continue
  idx=1;buf=bytearray()
  def flush():
   global idx,buf
   name=f'{run.name}-linux-{idx:02d}'
   with zipfile.ZipFile(out/(name+'.zip'),'w',zipfile.ZIP_DEFLATED) as z:z.writestr(name+'.jsonl.part',buf)
   idx+=1;buf=bytearray()
  with p.open('rb') as f:
   for line in f:
    if len(buf)+len(line)>24*1024*1024 and buf:flush()
    buf.extend(line)
  if buf:flush()
with zipfile.ZipFile(out/'eidos-governor-other-traces.zip','w',zipfile.ZIP_DEFLATED) as z:
 for p in small:z.write(p,str(p.relative_to(gov)))
manifest=[]
for p in sorted(out.glob('*.zip')):
 with zipfile.ZipFile(p) as z:assert z.testzip() is None
 assert p.stat().st_size<=10*1024*1024,p
 manifest.append(dict(name=p.name,bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
(out/'manifest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest,indent=2))

