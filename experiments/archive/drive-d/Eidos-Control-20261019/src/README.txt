Eidos Control prototype — Windows Local Executor / Go 1.26.4
2026-10-19

Implemented
- internal/control/control.go: atomic multi-resource Admission, explicit rejection reasons,
  idempotent reservation, synchronized append+fsync audit, Governor health/TTL/hysteresis,
  shared startup/source-start credits, status snapshots, last decision and current headroom.
- internal/local/local_windows.go: Go-owned root Job (CPU rate1000 / private commit1GiB),
  suspended worker creation+memory-limit readback, tree termination confirmation,
  stable native process handles and Windows-only pause/resume.
- control_integration.go: loopback JSON API and live HTML status at 127.0.0.1:58102.
- policies.go: common Governor routing, bounded fixed-DAG dispatch via Admission,
  Local Executor calls. pgengine/credits.go integrates legacy DB actors with shared credits.

Important scopes
- This is an experimental prototype; no stable qualified maximum throughput was established.
- CPU reservations (800m pool, join400m/unary200m/background400m) are conservative estimates.
  Actual hard CPU enforcement is the whole Go-owned Windows Job at10% of machine capacity.
- Memory is Windows Job private commit, not a cap on OS file cache or total system RAM.
- Root1GiB = workers/background768MiB reservation pool +256MiB control/headroom.
  background384MiB; join192MiB; unary96MiB; spill reservation2048MiB per compute task.
- Shared startup grant spacing750ms; source-operation start grants250ms (4/s across both DBs).
  A source grant occurs before connection creation. It is not a hard storage-IOPS or
  strict server-execution timestamp guarantee. At most two legacy collectors run here.
- Inputs are sealed test snapshots: A originally file; B/C originally PostgreSQL captures.
  Concurrent polling reads source_records in the same two PostgreSQL instances;
  operational writers update the separate operational table at200TPS per DB.
- Compaction is gzip repack+hash verification, not real segment merge/delete/GC.
- Metrics collection/load generation/independent qualification are Python; decisions and
  process enforcement are Go. No collector => metrics expire and new work is rejected.
- The current DAG is fixed AB, BC, A1, A2, M(AB+BC). General Scheduler, automatic cost
  inference, Kubernetes/Linux Executor, general adapter factories, durable controller
  restart reconciliation and production sandbox/authentication are not implemented.
- Nonempty admission journal refuses controller restart until reconciliation. Worker
  cleanup/re-execution was tested; transparent manager/host/disk failure recovery was not.
- Explicit worker retry keeps sealed inputs. It is not a claim of zero repeated computation.
- Native pause uses Windows Nt suspend/resume for this prototype and holds reservations;
  it is not a portable persistent checkpoint. Inputs are trusted fixed fixtures, not a
  security sandbox. Legacy source actors retain their existing per-process limits.

Build (PowerShell, this source directory)
  & 'C:\Program Files\Go\bin\go.exe' test ./internal/control
  & 'C:\Program Files\Go\bin\go.exe' build -o eidos-fanout.exe .
  Push-Location pgengine
  & 'C:\Program Files\Go\bin\go.exe' build -o ..\eidos-bg.exe .
  Pop-Location

Fixtures used on this machine
  D:\Eidos-Admission-20261019\pg-raw\capture.json and A/B/C.csv
  D:\Eidos-Control-20261019\raw-60000\capture.json and A/B/C.csv
  Docker network eidos-mp-20261018
  Existing test containers eidos-mp-a-20261018:58080 and eidos-mp-b-20261018:58081
  Existing image eidos-governor:20261017 (Python source-load observer)
  Bundled duckdb.exe/sqlite3.dll; Go module cache; miniconda Python with psutil/psycopg.
  Legacy harness scripts copied from the earlier lab are retained as references only.
  Use ramp_final.py/functional_confirmed.py below; they use a CPU-unrestricted parent
  observer Job (10000). Go applies the sole10% root quota. Do not wrap it in another10%
  CPU Job, which would unintentionally nest quotas.

Re-run sequentially, keeping old evidence (never run benchmark harnesses concurrently)
  $env:EIDOS_RUN_TAG = Get-Date -Format 'yyyyMMdd-HHmmss'
  & '<home>\miniconda3\python.exe' functional_confirmed.py
  docker start eidos-mp-a-20261018 eidos-mp-b-20261018
  & '<home>\miniconda3\python.exe' ramp_final.py final-low
  # Additional profiles in ramp_profile.py: floor-paced / low-paced-v3 / medium / high.
  # Promote only when all first93/active/full/tail and baseline gates pass.
  docker stop eidos-mp-a-20261018 eidos-mp-b-20261018

Live standalone controller demo
  $env:EIDOS_WORKER_LIMIT='1'
  $env:GOMAXPROCS='1'
  $env:GOMEMLIMIT='128MiB'
  $dir='D:\Eidos-Control-20261019\manual-'+(Get-Date -Format 'yyyyMMdd-HHmmss')
  New-Item -ItemType Directory -Path $dir
  .\eidos-fanout.exe control-only $dir
  Open http://127.0.0.1:58102 . Without fresh trusted /metrics input it stays RED/PAUSED.
  POST /submit is one-shot (no implicit queue); /admit reserves, /release returns a
  confirmed-stopped reservation, /status exposes resources and reasons.
  The prototype endpoint is loopback and intended for this trusted local harness.

Evidence
  report.html; dashboard-snapshots.html; measured-capacity.json
  functional-confirmed/result.json — synthetic metrics, actual execution/faults
  live-rejection/result.json — actual PostgreSQL/host metrics,20 rejected,0 workers
  audit-index.json; reservation-audit.json; go-tests.jsonl; source-binary-sha256.json
  profile-*/results.json + normal-1/result.json, events/resources/sql audits
  versions/v1,v2,v3 retain implementation stages; final source/binary remain in src.


Governor v5 follow-up (2026-10-19T08:45:17+09:00)
Latest: ../guard-report.html; ../guard-analysis.json
V4 binary retained as eidos-fanout-v4.exe; v5 hash in guard-source-binary-sha256.json.
3 direct full repetitions did NOT qualify. Hardware maximum / recommended fixed capacity remain null.
Captured RED effective capacity 0 is a health rejection, not permanent hardware capacity.
Audit authority is common Go Governor, not compatibility health bridge. Legacy audit false positives retained.
Functional fault test used real native worker with synthetic metrics and source DBs stopped; explicit resubmit, not automatic controller recovery.
