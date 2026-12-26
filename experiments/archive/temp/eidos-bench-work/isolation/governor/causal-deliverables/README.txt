Eidos WAL causal controls and Governor candidate,2026-10-17.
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
