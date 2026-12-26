from pathlib import Path
import json,hashlib,shutil,sqlite3,zipfile
D=Path(r'D:\Eidos-Admission-20261019');R=Path(__file__).parent
s=json.loads((D/'mixed-final'/'results.json').read_text());a=json.loads((D/'sql-and-tail-audit.json').read_text());cfg=json.loads((D/'configuration.json').read_text());failed=[r for r in s['runs'] if r.get('incomplete')];s['runs']=[r for r in s['runs'] if not r.get('incomplete')];assert len(s['runs'])==5 and len(failed)==1
checks={}
for n,v in cfg['evidence'].items():assert hashlib.sha256((R/n).read_bytes()).hexdigest()==v['sha256'],n
checks['runtime_and_measured_sources_unchanged']=True
checks['operating_gates_all_windows']=all(r['pass_full'] and r['pass_first93'] and r['pass_active'] for r in s['runs']) and all(v['pass'] for group in a['tail'].values() for v in group.values())
assert all(c['server_queries']>=c['committed_batches']>0 and not c['committed_range_rereads'] and not c['late_paused_2s'] and not c['late_degraded_2s'] for c in a['cases']);assert a['snapshot_table_selects_after_seed']==0;checks['source_queries_audited']=True
old=json.loads(Path(r'D:\Eidos-Fanout-20261019\raw\capture.json').read_text());new=json.loads((D/'pg-raw'/'capture.json').read_text());assert all(new[n]['SHA']==old[n]['SHA'] for n in ['A','B','C']);checks['postgres_snapshots_identical_bytes_to_causal_input']=True
c=sqlite3.connect(D/'pg-raw'/'catalog.sqlite');assert c.execute('select count(*) from captured where n=600000 and cursor=600000').fetchone()[0]==3;c.close();checks['snapshot_cursors_unchanged']=True
r=next(x for x in s['runs'] if x['label']=='original/normal-2');fp=r['forced_pause'];assert fp
es=[json.loads(x) for x in (Path(r['path'])/'events.jsonl').read_text().splitlines()];pa=[e for e in es if e['type']=='engine_pause' and e['paused'] and fp['start']<=e['utc']/1e9<=fp['until']+1];assert pa
re=[e for e in es if e['type']=='engine_pause' and not e['paused'] and e['utc']/1e9>=fp['start']];assert re;checks['forced_pause_and_resume_observed']=True
for r in s['runs']:
 if r['label']=='recovery/fault-AB':assert r['fault']['engine_create_time'] is not None
 if r['fault']:assert r['fault']['killed_only_worker'] and r['orphan_engine_gone_seconds']<3
mcase=next(r for r in s['runs'] if r['label']=='recovery/fault-M');round1=Path(mcase['path'])/'round-01';one=json.loads((round1/'M'/'1'/'work.json').read_text());two=json.loads((round1/'M'/'2'/'work.json').read_text());objs=json.loads((round1/'outputs.json').read_text());assert one['Inputs']==two['Inputs'];assert [x['SHA'] for x in two['Inputs']]==[objs['AB']['SHA'],objs['BC']['SHA']];checks['m_recovery_reuses_published_intermediates']=True
checks['worker_only_fault_cleanup']=True;(D/'checks.json').write_text(json.dumps(checks,indent=2))
source=D/'source-code';source.mkdir(exist_ok=True)
for n in ['main.go','policies.go','pgseed.go','native.go','go.mod','go.sum','cause.py','mixed.py','mixed_recovery.py','mixed_validated.py','combine_campaigns.py','winjob.py','ops.py','host_probe.py','frozen-limits.json','audit_mixed.py','report_admission.py','pack_admission.py','plot_causes.py']:
 shutil.copy2(R/n,source/n)
(source/'pgengine').mkdir(exist_ok=True)
for n in ['main.go','native.go','go.mod','go.sum']:shutil.copy2(R/'pgengine'/n,source/'pgengine'/n)
shutil.copy2(Path(r'<legacy-temp>\eidos-multiprocess-20261018\fixture.sql'),source/'source-setup.sql')
readme='''Eidos admission and PostgreSQL mixed-workload prototype, 2026-10-19

Read ../report.html and ../checks.json first. This is local lab software, not a production installer.

Toolchain: Windows/amd64 Go1.26.4, DuckDB CLI1.5.6, sqlite3.dll3.53.1; Python with psutil and psycopg. Docker Desktop uses the dedicated postgres16.15 lab instances, ports58080/58081, eidosbench database, and network eidos-mp-20261018. The Linux load image eidos-governor:20261017 needs Python3, psycopg2 and psutil. No unrelated containers should be stopped.

Runtimes are in ../runtime: keep Go executables, duckdb.exe and sqlite3.dll together. eidos-causal.exe is the measured causal-control executable before mixed background integration. eidos-fanout.exe and eidos-bg.exe are the measured mixed executable pair. configuration.json and causal-build.json retain exact SHA256 values. The final Go source includes the mixed integration and Job-limit readback; source.zip excludes binaries and raw data.

Building in a fresh folder:
  go -C pgengine build -o ../eidos-bg.exe .
  go build -o eidos-fanout.exe .
Place duckdb.exe/sqlite3.dll and Python harness files beside these executables.

Reproduction requires a NEW dedicated output directory; do not overwrite retained results. Edit D in mixed.py/cause.py and the analysis scripts. The original benchmark used D:\\Eidos-Admission-20261019. The tested SQL relation source_records has4m synthetic rows per DB; source-setup.sql documents exact columns/formulas. DB b raw_value must be DB a formula+1. Only run setup on empty dedicated lab databases, never production.

Prepare A CSV with600k rows, LF, no header: id, id%10000, (12-digit zero-padded id repeated8 times). Go pgseed captures this file and600k-row eidos_fanout_records from the two PostgreSQL instances, persisting raw files and SQLite cursors:
  eidos-fanout.exe pgseed RAW_DIRECTORY A_CSV_PATH
This setup snapshot capture was outside the operational measurement window.

The cause.py measurement uses EIDOS_POLICY natural/barrier/serial/bounded and identical immutable inputs. The completed14 causal cases are in ../cause. Reusing tested eidos-causal.exe reproduces the tested causal binary; to rerun cause.py with it, use that executable name in its Child invocation. A fresh cause/raw/capture.json must refer to the raw files, and a source-audit.json is retained as the unchanged capture-audit record.

mixed.py starts the dedicated Linux+Windows operational probes, records a60s baseline without redefining frozen limits, then runs four cases. Each case captures60k additional source_records rows (48k Live/12k Backfill), compacts raw/B.csv three times and runs the five-stage DAG three times. EIDOS_POLICY=bounded; EIDOS_DAG_ROUNDS=3. normal-2 injects a5s PAUSED control signal; fault-AB and fault-M kill only a Go worker. The background engine's source governor and the SQL worker monitor both honor health feedback. The job timeout is420s; independent result validation is outside the job CPU/memory interval and can take additional time. Operational probes remain active during validation, but those gaps are outside each measured case window.

The original controller completed two cases but timed out at59100 rows on the AB case. mixed_recovery.py preserves the420s deadline and all resource/workload/SLO limits, changes soft-warning recovery hysteresis and reruns normal/AB/M. Run combine_campaigns.py, audit_mixed.py, plot_causes.py, report_admission.py and pack_admission.py after those campaigns. An initial recovery baseline failed before Eidos admission and was stopped/preserved in mixed-recovery. mixed_validated.py requires a recorded healthy60s baseline before workload admission and then runs the same corrected policy. The combined audit retains the incomplete attempt and normalizes VM timestamps per campaign without changing the originals. They verify server SQL mapping, committed ranges, tail SLO, object hashes, all row formulas, actual pause/resume and worker-only orphan cleanup. The recording retains failed staging and all original/generation files; production segment merge/GC/pin release, continuous CDC and host-loss recovery are not implemented.

All Go/DuckDB workers together have1GiB private commit and10% CPU hard rate. Nested compute Job reservations are192MiB/join or96MiB/unary, max2 workers/384MiB; background group384MiB. These figures exclude PostgreSQL, Docker, probes, Python harness and OS file cache. NtSuspendProcess is used for the tested Windows file-only DuckDB suspension path; do not generalize it to arbitrary plugins or external transactions.
'''
(source/'README.txt').write_text(readme,encoding='utf8')
with zipfile.ZipFile(D/'source.zip','w',zipfile.ZIP_DEFLATED) as z:
 for p in source.rglob('*'):
  if p.is_file():z.write(p,p.relative_to(source))
with zipfile.ZipFile(D/'source.zip') as z:assert z.testzip() is None
rt=D/'runtime';rt.mkdir(exist_ok=True)
for n in ['eidos-fanout.exe','eidos-bg.exe','eidos-causal.exe','duckdb.exe','sqlite3.dll']:shutil.copy2(R/n,rt/n)
manifest={}
for n in ['report.html','memory-overlap.png','analysis.json','memory-cause-analysis.json','sql-and-tail-audit.json','configuration.json','checks.json','source.zip','causal-build.json','mixed-final/results.json','mixed/fault-AB/failure.json','invalid-baseline-stop.json']:
 p=D/n;manifest[n]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
for p in rt.iterdir():manifest[str(p.relative_to(D))]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
(D/'manifest.json').write_text(json.dumps(manifest,indent=2));print(json.dumps(checks));print('Source ZIP and runtime saved.')
