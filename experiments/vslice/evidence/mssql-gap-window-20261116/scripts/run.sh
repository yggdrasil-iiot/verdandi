#!/usr/bin/env bash
# One run of m2_mssql_gap_window.py under the measurement lock: LABEL (before / after the fix), RUNS_DIR (outside the
# repository), BIN_DIR. Logs the code and binary hashes to observations/procedure-LABEL.log (paths replaced).
#   bash experiments/vslice/evidence/mssql-gap-window-20261116/scripts/run.sh LABEL RUNS_DIR BIN_DIR [harness args]
set -u
L=$1; RUNS=$(mkdir -p "$2" && cd "$2" && pwd -W); BIN=$(cd "$3" && pwd -W); shift 3
B=$(cd "$(dirname "$0")/.." && pwd -W); REPO=$(cd "$B/../../../.." && pwd -W); VS="$REPO/experiments/vslice"
LOG="$B/observations/procedure-$L.log"; LOCK=D:/vs/measure.lock
: > "$LOG"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | sed -e "s|$REPO|<repo>|g" -e "s|$RUNS|<runs>|g" -e "s|$BIN|<bin>|g" >> "$LOG"; }
until mkdir "$LOCK" 2>/dev/null; do sleep 30; done
echo "owner=mssql-gap-window ($L)" > "$LOCK/owner.txt"; log "lock taken"
log "code: $(git -C "$REPO" rev-parse --short HEAD) dirty=$(git -C "$REPO" status --porcelain -- src | wc -l)"
log "SqlServerMain.java sha256=$(sha256sum "$REPO/src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java" | cut -c1-16)"
log "SqlServerMain.class sha256=$(sha256sum "$REPO/src/intake-pg/target/classes/verdandi/intake/SqlServerMain.class" | cut -c1-16)"
log "harness sha256=$(sha256sum "$VS/m2_mssql_gap_window.py" | cut -c1-16)"
for f in verdandi-fanout.exe verdandi-cdc.exe; do log "bin $f sha256=$(sha256sum "$BIN/$f" | cut -c1-16)"; done
rm -rf "$RUNS/$L"; log "start $L args: $*"
(cd "$VS" && python m2_mssql_gap_window.py "$RUNS/$L" --bin-dir "$BIN" "$@") > "$RUNS/$L.log" 2>&1; rc=$?
log "end $L exit=$rc"
rm "$LOCK/owner.txt" && rmdir "$LOCK"; log "lock released exit=$?"
