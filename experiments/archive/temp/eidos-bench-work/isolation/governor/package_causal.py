from pathlib import Path
import json,zipfile,hashlib,subprocess,py_compile
g=Path(__file__).parent;root=g.parent
ids=['20261017-112444','20261017-114627','20261017-115521']
out=g/'causal-deliverables';out.mkdir(exist_ok=True)
# Robust reproduction startup: require samples from both groups or expose failure.
for n in ['causal_bench.py','path_bench.py','paired_bench.py']:
 p=g/n;s=p.read_text(encoding='utf-8-sig')
 old=" time.sleep(30)\n t0=time.time();"
 new=""" for sample_attempt in range(100):
  with observer.lock:seen_groups={v.get('group') for v in observer.rows if v.get('type')=='source'}
  if seen_groups=={'db-a','db-b'}:break
  if observer.p.poll() is not None:raise RuntimeError('source observer exited: '+''.join(observer.err))
  time.sleep(.1)
 else:raise RuntimeError('source observer missing initial samples')
 time.sleep(30)
 t0=time.time();"""
 assert old in s,n;s=s.replace(old,new) if ' for sample_attempt in range(100):' not in s else s
 p.write_text(s);py_compile.compile(str(p),doraise=True)
readme="""Eidos WAL causal controls and Governor candidate,2026-10-17.
Existing and revised BOTH passed3/3; this DOES NOT identify a fixed root cause.
Source on C native PG volumes, capture+bulk on D, control shared memory IPC.
18compute sets validated1m outputSHA;6paired roles all exit0.
Existing 93sec operating criterion also evaluated, plus123sec and final30sec.
Source capacity cost revised~23-40% fewer captured rows; slower jobs.
No new source-offline Replay/power-fail/driver compatibility validation.

Order:
 1 Source fixture/bootstrap and base image from previous isolation source archive
   already attached to same Eidos Page. Never seed a production DB.
 2 cs-gov publish linux-x64 self-contained to app-gov; build Dockerfile.gov.
 3 revision_preflight.py (synthetic HTTP controls, no source SLA result).
 4 causal_bench.py; path_bench.py; paired_bench.py, one at a time.
 5 causal_analysis.py RUN, align_failures.py RUN, final_audit.py, plot_causal.py.
Requires Docker Desktop9+vCPU, PostgreSQL16 fixtures eidos-join-a/b-20261017
on eidos-isolation-20261017,ports55440/55441,Python3.13 psycopg psutil matplotlib,
.NET10/Npgsql10/SQLite3.40.1/DuckDB1.5.6. This lab is not a portable installer.
Paths C temp root and D:Eidos-Isolation-Bench-20261017 are hardcoded; inspect first.
Frozen limits refer to prior run20261017-101701; bundle includes that criterion.
Do not compute a new higher baseline to make a failure pass.
Maintenance source settings are changed and restored by harness finally.
If externally terminated, use saved original_settings to restore lab sources.
Scratch retained through measurement; do not delete fixture inputs or raw stores.

Evidence coverage:
 - first observer launch raced docker run; initial causal run manually restarted
   before first measured case; path continuous WAL trace MISSING, before/after
   source stats still present. Do not fill missing timeline with zeros.
 - first independent timer had omitted run arg; causal controls lack that timer.
   fixed+manually resumed during first native case; later55-65sec comparison
   has200ticks in bothnative repeats. Paired timer covers all cases.
 - paired observer manually resumed before first case, normalized maintenance
   pressure agent before first revised case; rest/rest2files preserve provenance.
 - final reproduction source adds container-ready + first-source-sample checks
   and error retention after measurements. This is disclosed, not regenerated data.
 - cgroupv1 blkio/PSI unavailable. io_probe nulls are not zero pending I/O.
 - source read audit compares both timestamps on same VM clock. Host offset
   must be applied consistently; 25ms end-boundary false positives were corrected.
 - paired same memory IPC and D placement on BOTH arms; changes are not a
   one-factor isolation of IPC, storage path, serial duty and drain.
 - maintenance signal legacy JSON field maintenance=pressure protection hint;
   maintenance_observed=raw flag. Agent combines raw maintenance+WAL>3.5ms.
 - WAL warn4.5ms,pause7ms; health TTL2s; drain15sec then healthy2/4/6steps.
Source mock password eidos-bench-only is synthetic fixture credential.

Raw traces: each .partNN of a file concatenates in numeric order to restore
the original JSONL. Files <=24MiB may be stored whole in other-traces ZIP.
manifest.json gives archive sizes/digests and file access is independent of Page.
"""
(out/'README.txt').write_text(readme,encoding='utf-8')
# Capture final source settings, including unchanged durability controls.
settings={}
for name in ['eidos-join-a-20261017','eidos-join-b-20261017']:
 settings[name]=subprocess.check_output(['docker','exec',name,'psql','-U','postgres','-d','eidosbench','-Atc',"SELECT name,setting FROM pg_settings WHERE name IN ('autovacuum','checkpoint_timeout','max_wal_size','log_autovacuum_min_duration','wal_sync_method','fsync','synchronous_commit','full_page_writes') ORDER BY name;"],text=True)
(out/'restored-source-settings.json').write_text(json.dumps(settings,indent=2))
files=[]
for pat in ['*.py','*.json','*.txt','*.log','*.png','causal/*.py','revision/*.py','paired_old/*.py']:
 files.extend(g.glob(pat))
for pat in ['cs-gov/*.cs','cs-gov/*.csproj']:
 files.extend(root.glob(pat))
for n in ['Dockerfile.gov','Dockerfile','controller.py','wal_sampler.py','host_metrics.ps1','fixture.py']:
 if (root/n).exists():files.append(root/n)
for rid in ids:
 run=g/'runs'/rid
 files += [p for p in run.iterdir() if p.is_file() and p.suffix in ['.json','.txt','.log','.err']]
 m=json.loads((run/'measurements.json').read_text())
 for r in m['runs']:
  base=Path(r['path'])
  files += [p for p in base.rglob('*') if p.is_file() and p.suffix in ['.json','.log','.sql'] and p.stat().st_size<2*1024*1024]
files += [g/'runs/20261017-101701/measurements.json']
with zipfile.ZipFile(out/'eidos-wal-causal-source-results.zip','w',zipfile.ZIP_DEFLATED) as z:
 for p in [out/'README.txt',out/'report.txt',out/'restored-source-settings.json']:z.write(p,p.name)
 seen=set()
 for p in files:
  arc=str(p.relative_to(root)) if p.is_relative_to(root) else 'D-evidence/'+str(p.relative_to(Path(r'D:\Eidos-Isolation-Bench-20261017')))
  if arc not in seen:z.write(p,arc);seen.add(arc)
small=[]
for rid in ids:
 for p in (g/'runs'/rid).glob('*.jsonl'):
  if p.stat().st_size<24*1024*1024:small.append(p);continue
  idx=1;buf=bytearray()
  def flush():
   global idx,buf
   name=f'{rid}-{p.stem}-{idx:02d}'
   with zipfile.ZipFile(out/(name+'.zip'),'w',zipfile.ZIP_DEFLATED) as z:z.writestr(f'{rid}/{p.name}.part{idx:02d}',buf)
   idx+=1;buf=bytearray()
  for line in p.open('rb'):
   if buf and len(buf)+len(line)>24*1024*1024:flush()
   buf.extend(line)
  if buf:flush()
obsolete=out/'eidos-wal-causal-other-traces.zip'
if obsolete.exists():
 assert obsolete.resolve().parent==out.resolve()
 obsolete.unlink()
batches=[];batch=[];size=0
for p in small:
 if batch and size+p.stat().st_size>24*1024*1024:batches.append(batch);batch=[];size=0
 batch.append(p);size+=p.stat().st_size
if batch:batches.append(batch)
for index,batch in enumerate(batches,1):
 with zipfile.ZipFile(out/f'eidos-wal-causal-other-traces-{index:02d}.zip','w',zipfile.ZIP_DEFLATED) as z:
  for p in batch:z.write(p,str(p.relative_to(g/'runs')))
manifest=[]
for p in sorted(out.glob('*.zip')):
 with zipfile.ZipFile(p) as z:assert z.testzip() is None,p
 assert p.stat().st_size<=10*1024*1024,p
 manifest.append({'name':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
(out/'manifest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest,indent=2))


