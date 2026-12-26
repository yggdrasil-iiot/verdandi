Eidos runtime comparison 2026-10-18
Read report.html first. summary.json and CSVs contain aggregates; trial-results.json retains every analysed run.
Original code root: <legacy-temp>\eidos-runtime-compare-20261018
Raw SQLite stores and immutable fixtures: D:\Eidos-Runtime-Compare-20261018
The harness uses this host's absolute SDK/executable paths; adjust R/D and executable paths before relocating.
Primary source: rust/src/main.rs, go/main.go, cs/Program.cs.
go-control/cs-control only normalize uninstrumented batch telemetry. go-clock adds QPC brackets outside capture. cs-nogc uses a successful 160MiB optional NoGCRegion instead of 256MiB; both paired arms use this binary.
Build release: cargo build --release --locked; go build; dotnet publish -c Release -r win-x64 --self-contained true. Copy the same sqlite3.dll beside every executable. Versions and hashes are in environment.json.
PostgreSQL16: localhost58080, db eidosbench, postgres, local test password eidos-bench-only. source_records(id bigint primary key,station_id integer,raw_value integer), generated id1..4000000, station=id%97, raw=id%10000; query limits id<=2000000. CPU1,768MiB. Existing volume reused in own new container when Windows reserved port55440. Only eidos-runtime-source-20261018 was stopped afterwards; other service containers were not stopped.
bench.py suite/db/off/nogc, recovery.py, clock-runs.py were executed in stages. Run labels are create-only. Use fresh output/store roots for reruns. analyse.py derives phase alignment from raw traces. report.py regenerates the report.
Profiler is experimental x64 raw COM ABI implemented in Rust. BASIC_GC high16, SUSPENDS low65536. Buffered native events flush only at shutdown. Never infer CPU from GC wall time or convert cycles using GHz. Go runtime CPU metrics are estimates. Old unbracketed Go traces remain evidence but the clock variant supplies precise phase claims.
6 fault runs have done=null and intentionally truncated traces; their store invariants were checked on resume. This is cursor-based collection recovery, not a source-offline transform worker test. SQLite stores are retained locally, not zipped.
Shared OS/Docker background load remained. No physical host separation, production SLO, legacy-driver qualification, Rust spill or power-cut claim is made.
