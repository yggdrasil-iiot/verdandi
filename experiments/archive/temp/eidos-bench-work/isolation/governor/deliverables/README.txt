Lab only. Full operating pass off1/3 on2/3; production NOT approved.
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
