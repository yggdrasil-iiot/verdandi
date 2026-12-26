#!/usr/bin/env bash
# m2_mssql_collector.py (all five steps) on the fixed collector, under the measurement lock, after run.sh's runs.
# Its result.json stays in RUNS_DIR/regress (the harness writes nothing into the repository).
#   bash experiments/vslice/evidence/mssql-gap-window-20261116/scripts/run-regress.sh RUNS_DIR BIN_DIR
set -u
RUNS=$(mkdir -p "$1" && cd "$1" && pwd -W); BIN=$(cd "$2" && pwd -W)
B=$(cd "$(dirname "$0")/.." && pwd -W); REPO=$(cd "$B/../../../.." && pwd -W); VS="$REPO/experiments/vslice"
LOG="$B/observations/procedure-regress.log"; LOCK=D:/vs/measure.lock
: > "$LOG"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | sed -e "s|$REPO|<repo>|g" -e "s|$RUNS|<runs>|g" -e "s|$BIN|<bin>|g" >> "$LOG"; }
until mkdir "$LOCK" 2>/dev/null; do sleep 30; done
echo "owner=mssql-gap-window (regress)" > "$LOCK/owner.txt"; log "lock taken"
log "code: $(git -C "$REPO" rev-parse --short HEAD) dirty=$(git -C "$REPO" status --porcelain -- src | wc -l)"
log "SqlServerMain.java sha256=$(sha256sum "$REPO/src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java" | cut -c1-16)"
log "SqlServerMain\$Handler.class sha256=$(sha256sum "$REPO/src/intake-pg/target/classes/verdandi/intake/SqlServerMain\$Handler.class" | cut -c1-16)"
rm -rf "$RUNS/regress"; log "start m2_mssql_collector"
(cd "$VS" && python m2_mssql_collector.py "$RUNS/regress" --bin-dir "$BIN") > "$RUNS/regress.log" 2>&1; rc=$?
log "end m2_mssql_collector exit=$rc"
log "result: $RUNS/regress/result.json"
rm "$LOCK/owner.txt" && rmdir "$LOCK"; log "lock released exit=$?"
