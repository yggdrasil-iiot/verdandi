Eidos Go fan-out prototype — 2026-10-19

Start with report.html, analysis.json and configuration.json. Every final trial is preserved; pilot folders have non-positive rep numbers or debug-ref.

Runtime: Go 1.26.4 Windows/amd64; DuckDB CLI 1.5.6; sqlite3.dll 3.53.1; Python with psutil. External processes and DLLs are not in source.zip. The provided prototype runtime folder is <legacy-temp>\eidos-fanout-20261019. SHA256 of code/binaries actually tested is in configuration.json. native.go and winjob.py reuse the previous comparison's SQLite FFI and Windows Job harness.

Reproduce with a fresh data directory: copy the source to a new folder, place duckdb.exe and sqlite3.dll beside the executable, edit bench.py D to a NEW dedicated directory, create that directory, then run:
  go build -o eidos-fanout.exe .
  python bench.py fixture
  python bench.py main
Do not run fixture or main against existing evidence folders: creation is deliberately exclusive. fixture creates 600k rows per source, captures them with Go and renames source files offline. main runs 3 trials per delivery mode and 4 subtree fault trials; independent validation runs after each job's measured interval. A full campaign retains several GB including private copies, failed staging and five immutable results per trial.

Direct entrypoints:
  eidos-fanout.exe capture RAW_DIRECTORY SOURCE_DIRECTORY
  eidos-fanout.exe run TRIAL_DIRECTORY RAW_DIRECTORY copy|ref FAULT
  FAULT is empty, AB or M. AB/M enables a 3-second pre-publication interception window for that task's first attempt. The harness kills AB during engine execution and M at staging_ready. All modes run the identical DAG.

This is a bounded five-task prototype, not a production scheduler or a security sandbox. Go owns capture, reference delivery, subprocess lifecycle/retry and catalog publication; DuckDB owns joins/spill. Input retention is conservative: nothing is reclaimed. No physical network test, cold-cache claim, PostgreSQL operating SLO, concurrent Compaction/Backfill or complete OS crash durability is certified by this campaign.
