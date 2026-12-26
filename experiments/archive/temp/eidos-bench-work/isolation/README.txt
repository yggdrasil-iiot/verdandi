Eidos source-query and shared-resource isolation benchmark, 2026-10-17
Scope: Docker Desktop WSL2 logical host model on ONE Windows PC. CPU affinity uses VM vCPUs, NOT separate physical hosts or guaranteed disjoint physical CPU cores.
Production source PostgreSQL volumes in Docker VHD on C: physical disk0. Offline compute uses C: or D: physical disk1 (different NVMe devices). Windows bind mount transport remains a shared VM/host resource. No Docker blkio bps/iops limits supported.

Reproduction:
1. Use a disposable Windows machine with Docker Desktop, .NET SDK10.0.402, Python3.12+ psycopg3.3.4 and psutil7.2.2. Inspect D: physical mapping first. Source fixtures and mounts can consume several GB.
2. dotnet publish cs/eidos.csproj -c Release -r linux-x64 --self-contained true -o app
3. Place official DuckDB CLI v1.5.6 Linux x64 in duckdb/duckdb. See toolchain evidence for exact binaries used. Docker build -t eidos-isolation:20261017 .
4. Run fixture.py inputs (refuses overwrites). Copy sealed source1.sqlite/source2.sqlite to D:/Eidos-Isolation-Bench-20261017/inputs after SQLite checkpoint and close.
5. Initialize TWO DISPOSABLE PostgreSQL16 instances per source-fixture.sql. Source instance names eidos-join-a-20261017 / eidos-join-b-20261017, ports55440/55441, database eidosbench, user postgres, test-only password eidos-bench-only, network eidos-isolation-20261017 with aliases db-a/db-b. Enable pg_stat_statements with preload and CREATE EXTENSION, track_io_timing=on, track_wal_io_timing=on. CPUquota1 each, cpuset0 and1, memory768m. Keep source native Docker volumes on C VHD. Controller assumes these names; don't run against real sources.
6. Check ROOT and OTHER constants in controller.py; working directory auto-detected. Run python controller.py. It starts only OWN named test load/capture/compute containers; never docker stop all.
7. In parallel run python wal_sampler.py runs/<actual timestamp>. Stop only its validated own PID once controller has finished. Then python analyze.py runs/<timestamp>.
8. AFTER controller finished: python handoff_replay.py runs/<timestamp>. This intentionally stops both owned source databases, interrupts transfer before ACK, retries from sealed spool, kills a worker during disk spill and verifies full replay SHA. It retains its own test containers for inspection.
9. Final run and JSON reconciliation are supplied in evidence archives. Raw traces use request-completion timestamps and nearest-rank floor((n-1)*p) quantiles. No cache flush. Per-case paired baseline15s, minload45s, three rotated/reversed rounds; not production certification.

Cases:
query_only: 5000 rows/100ms, formatting+SHA, no SQLite or compute.
capture_only: same read plan plus local FULL/WAL commit on C.
offline_shared/offline_cpu/offline_disk/offline_split: ZERO source reads, fixed sealed inputs, compute disk C/C/D/D, VM cpuset0,1 /4,5 /0,1 /4,5.
full_split: capture and compute D; 5000rows/100ms.
budget_split: capture and compute D; 100rows/200ms total per DB, 4Live:1Backfill.
One active source SQL per DB in both capture modes, pacing includes read+commit (not an extra delay after completion). Byte-cap1MiB, automatic production governor, distributed coordination and network transport are SPEC requirements not fully implemented here.

Compute runs two independent compactor child processes and a join wrapper+DuckDB concurrently within the same aggregate container2CPU/1536MiB memory+swap total1536MiB; network none, inputs readonly. Causal workload exports2m/source but joins1m/source, hash32MB then sort64MB, threads2, tempquota2GB. Recovery joins full2m with64/128MB. All joins must spill and preserve sorted SHA.

Operational offered load PER SOURCE: Linux4x45TPS + Windows20TPS =200TPS. Every tenth Linux UPDATE includes EXPLAIN ANALYZE; server Execution Time excludes COMMIT/WALsync. Scheduled lag and response incllag retained. PG wait sampling200ms; disk physical counters1s; WAL sampler1s; source cpu.stat audit. Absence of CPUquota throttling does not exclude scheduling or disk contention.
Final p99 gate applies separately BOTH sources and BOTH client cohorts: <=max(pairedbaseline*1.10, baseline+5ms), zero errors. A high baseline may relax this short-run gate; production must additionally freeze approved healthy baseline and apply absolute business SLA.

Data integrity: input prefixes verify payloadSHA+cursor+rows+integrity_check; 1m causal sorted outputSHA 0fa015846d3df5613abfef6adaffcd0a2284951c4ee87220638a84a835ce9d5d. Full2m SHA 7d9f388e5c508412bb9f84a6a4036fe2ae0e43684c7b98dd469e3e7dc522abd1. Existing full2m independent validation from earlier benchmark is attached to Eidos specification. New1m expected SHA was independently derived by filtering that validated sorted full result, not taken from the tested Linux worker.

Recovery transfer uses file relay C->D, not TCP. Sealed snapshot physical SHA, atomic rename after filefsync, manifest and FULL receipt ledger, duplicate snapshot receipt0, stale attempt CAS rejected. Processkill durability only; powerloss/filesystemrename metadata durability across host failure not certified. Inputsimmutable applies only to sealed checkpoints; never live SQLite WAL or network filesystem.

Archives exclude SDK/runtime binaries, source SQLite, transient CSV/DuckDB/spill/gzip files and own generated test password beyond fixture credentials. Sources and raw measurements included. Prototype image can be recreated; base OS package repositories are mutable, use recorded imageID/digests and version evidence for exact original.



Final continuation and limitations:
- Original controller aborted full_split-2 on DuckDB sort OOM (64MB = about61MiB). This attempt remains failed-attempt.json, with capture prefix integrity validation and no result publication. Normal latency table has23 original complete runs plus1 failed attempt, not24 successful runs.
- Continue missing cases only using controller_resume.py with EIDOS_RUN_STAMP=20261017-092009 and EIDOS_CASES=budget_split,query_only,capture_only,offline_shared. Completed(label,rep) pairs are skipped. Remove only stopped own eidos-isolation-load container before restart.
- Separate3-repeat profile controller_safe.py uses EIDOS_CASES=budget_safe, EIDOS_SORT_MEMORY=128MB and the same run stamp. It provisions sleeping roles before baseline, then starts child processes with docker exec; aggregate limits remain identical. Container provisioning and sort memory BOTH differ; cannot assign effects to just one change.
- Final27 attempted conditions:26 complete measurements,1 retained OOM failure. offline_split3/3 passed the old RTT gate; budget_split and budget_safe2/3 each. No concurrent capture+compute profile approved. These were fixed pacing causal experiments, not automatic source Governor verification.
- WAL timeline preceding the resume was overwritten after a shell-quoting error. Per-phase WAL deltas remain authoritative in measurements.json. Later WAL samples and all other raw streams remain; do not imply complete original continuous WAL timeline.
- Initial clock offset0.0370s, uncertainty0.1711s; resume session offsets stored and used in reconciliation.
- Docker images/rootfs/logs remain in C VHD even when bulk inputs/output/scratch use D. No complete disk-stack or VM/physical host isolation.
- Recovery passed with source DBs stopped, compute network none, transfer-kill noACK, duplicate receipt0, kill at2.375MiB spill, full2m replay SHA matches, stale attempt CAS0/current1. Single observed replay57.57s, not a recovery SLA.
- Role-compose model was docker compose config --quiet validated, not separately launched. Controller actual commands are the measured implementation. New reproduction should use disposable source instances and replace roots if needed.
- For reassembly, extract Linux trace ZIPs then concatenate linux-ops.jsonl.part001, part002, ... in numeric order without adding separators/newlines. Other trace ZIP contains Windows probe, VM/host counters and late WAL samples. ZIP integrity and max10MiB checked.

