#!/usr/bin/env bash
# One run of TestCancelServerLive (src/cdc/reconcile_cancel_live_test.go) under the measurement lock. The DSN file is
# written into RUNS_DIR (outside the repository): the reconciler accounts of mes_env_oracle.py / mes_env_mssql.py and,
# as observers, verdandi_cancel_obs (scripts/oracle-observer.sql, made once with sysdba) and sa. TEST_BIN is the test binary
# built from src/cdc (go test -c). The log goes to RUNS_DIR/LABEL.log; observations/procedure-LABEL.log records hashes.
#   bash experiments/vslice/evidence/server-cancel-20261116/scripts/run.sh LABEL RUNS_DIR TEST_BIN
set -u
L=$1; RUNS=$(mkdir -p "$2" && cd "$2" && pwd -W); BIN=$3
B=$(cd "$(dirname "$0")/.." && pwd -W); REPO=$(cd "$B/../../../.." && pwd -W)
LOG="$B/observations/procedure-$L.log"; LOCK=D:/vs/measure.lock
: > "$LOG"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | sed -e "s|$REPO|<repo>|g" -e "s|$RUNS|<runs>|g" >> "$LOG"; }
python - "$RUNS/dsns-$L.txt" <<'PY'
import sys
from urllib.parse import quote
out = sys.argv[1]
o, m = 'verdandi-prot-only', 'Verdandi-cdc-only1'  # committed local fixtures (engine_oraclemes.py, engine_mssqlmes.py)
open(out, 'w').write('\n'.join([
    f'oracle://verdandi_reconcile:{quote(o)}@127.0.0.1:58240/FREEPDB1',
    f'oracle://verdandi_cancel_obs:{quote(o)}@127.0.0.1:58240/FREEPDB1',
    f'sqlserver://verdandi_reconcile:{quote(m)}@127.0.0.1:58130?database=verdandimes&encrypt=disable',
    f'sqlserver://sa:{quote(m)}@127.0.0.1:58130?database=verdandimes&encrypt=disable']) + '\n')
PY
until mkdir "$LOCK" 2>/dev/null; do sleep 30; done
echo "owner=server-cancel ($L)" > "$LOCK/owner.txt"; log "lock taken"
log "code: $(git -C "$REPO" rev-parse --short HEAD) dirty=$(git -C "$REPO" status --porcelain -- src | wc -l)"
log "reconcile_cancel_live_test.go sha256=$(sha256sum "$REPO/src/cdc/reconcile_cancel_live_test.go" | cut -c1-16)"
log "test binary sha256=$(sha256sum "$BIN" | cut -c1-16)"
log "start $L"
VERDANDI_CANCEL_LIVE_DSNS="$RUNS/dsns-$L.txt" "$BIN" -test.run '^TestCancelServerLive$' -test.v -test.timeout 30m > "$RUNS/$L.log" 2>&1; rc=$?
log "end $L exit=$rc"
rm "$LOCK/owner.txt" && rmdir "$LOCK"; log "lock released exit=$?"
rm -f "$RUNS/dsns-$L.txt"; log "dsn file removed"
