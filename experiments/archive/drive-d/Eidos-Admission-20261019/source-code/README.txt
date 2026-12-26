Eidos admission and PostgreSQL mixed-workload prototype, 2026-10-19

Read ../report.html and ../checks.json first. This is local lab software, not a production installer.

Toolchain: Windows/amd64 Go1.26.4, DuckDB CLI1.5.6, sqlite3.dll3.53.1; Python with psutil and psycopg. Docker Desktop uses the dedicated postgres16.15 lab instances, ports58080/58081, eidosbench database, and network eidos-mp-20261018. The Linux load image eidos-governor:20261017 needs Python3, psycopg2 and psutil. No unrelated containers should be stopped.

Runtimes are in ../runtime: keep Go executables, duckdb.exe and sqlite3.dll together. eidos-causal.exe is the measured causal-control executable before mixed background integration. eidos-fanout.exe and eidos-bg.exe are the measured mixed executable pair. configuration.json and causal-build.json retain exact SHA256 values. The final Go source includes the mixed integration and Job-limit readback; source.zip excludes binaries and raw data.

Building in a fresh folder:
  go -C pgengine build -o ../eidos-bg.exe .
  go build -o eidos-fanout.exe .
Place duckdb.exe/sqlite3.dll and Python harness files beside these executables.

Reproduction requires a NEW dedicated output directory; do not overwrite retained results. Edit D in mixed.py/cause.py and the analysis scripts. The original benchmark used D:\Eidos-Admission-20261019. The tested SQL relation source_records has4m synthetic rows per DB; source-setup.sql documents exact columns/formulas. DB b raw_value must be DB a formula+1. Only run setup on empty dedicated lab databases, never production.

Prepare A CSV with600k rows, LF, no header: id, id%10000, (12-digit zero-padded id repeated8 times). Go pgseed captures this file and600k-row eidos_fanout_records from the two PostgreSQL instances, persisting raw files and SQLite cursors:
  eidos-fanout.exe pgseed RAW_DIRECTORY A_CSV_PATH
This setup snapshot capture was outside the operational measurement window.

The cause.py measurement uses EIDOS_POLICY natural/barrier/serial/bounded and identical immutable inputs. The completed14 causal cases are in ../cause. Reusing tested eidos-causal.exe reproduces the tested causal binary; to rerun cause.py with it, use that executable name in its Child invocation. A fresh cause/raw/capture.json must refer to the raw files, and a source-audit.json is retained as the unchanged capture-audit record.

mixed.py starts the dedicated Linux+Windows operational probes, records a60s baseline without redefining frozen limits, then runs four cases. Each case captures60k additional source_records rows (48k Live/12k Backfill), compacts raw/B.csv three times and runs the five-stage DAG three times. EIDOS_POLICY=bounded; EIDOS_DAG_ROUNDS=3. normal-2 injects a5s PAUSED control signal; fault-AB and fault-M kill only a Go worker. The background engine's source governor and the SQL worker monitor both honor health feedback. The job timeout is420s; independent result validation is outside the job CPU/memory interval and can take additional time. Operational probes remain active during validation, but those gaps are outside each measured case window.

The original controller completed two cases but timed out at59100 rows on the AB case. mixed_recovery.py preserves the420s deadline and all resource/workload/SLO limits, changes soft-warning recovery hysteresis and reruns normal/AB/M. Run combine_campaigns.py, audit_mixed.py, plot_causes.py, report_admission.py and pack_admission.py after those campaigns. An initial recovery baseline failed before Eidos admission and was stopped/preserved in mixed-recovery. mixed_validated.py requires a recorded healthy60s baseline before workload admission and then runs the same corrected policy. The combined audit retains the incomplete attempt and normalizes VM timestamps per campaign without changing the originals. They verify server SQL mapping, committed ranges, tail SLO, object hashes, all row formulas, actual pause/resume and worker-only orphan cleanup. The recording retains failed staging and all original/generation files; production segment merge/GC/pin release, continuous CDC and host-loss recovery are not implemented.

All Go/DuckDB workers together have1GiB private commit and10% CPU hard rate. Nested compute Job reservations are192MiB/join or96MiB/unary, max2 workers/384MiB; background group384MiB. These figures exclude PostgreSQL, Docker, probes, Python harness and OS file cache. NtSuspendProcess is used for the tested Windows file-only DuckDB suspension path; do not generalize it to arbitrary plugins or external transactions.
