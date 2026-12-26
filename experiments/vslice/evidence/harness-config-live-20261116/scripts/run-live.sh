#!/usr/bin/env bash
# The live runs of docs/HARNESS-CONFIG-LIVE-20261116.md, in order, with every step logged to observations/procedure.log:
# the measurement lock, v1_supervise_oracle.py and v1_resync_approval_mysql.py (both start the collector under the real
# verdandi-fanout collector-supervise, which writes intake.properties with intakeRewrite from the copy the harness
# writes with preflight.collector_config), then the release of the lock. Each run writes into RUNS/<name> (outside the
# repository: sink and state files); scripts/collect.py copies the small files into runs/. Paths in the log are
# replaced by <repo> / <runs> / <bin>.
#
# bash experiments/vslice/evidence/harness-config-live-20261116/scripts/run-live.sh RUNS_DIR BIN_DIR
set -u
RUNS=$(mkdir -p "$1" && cd "$1" && pwd -W)
BIN=$(cd "$2" && pwd -W)
B=$(cd "$(dirname "$0")/.." && pwd -W)
REPO=$(cd "$B/../../../.." && pwd -W)
VS="$REPO/experiments/vslice"
LOG="$B/observations/procedure.log"
LOCK=D:/vs/measure.lock
mkdir -p "$B/observations"
: > "$LOG"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | sed -e "s|$REPO|<repo>|g" -e "s|$RUNS|<runs>|g" -e "s|$BIN|<bin>|g" >> "$LOG"; }

until mkdir "$LOCK" 2>/dev/null; do sleep 30; done
echo "owner=harness-config-live (run-live.sh)" > "$LOCK/owner.txt"
log "lock taken $LOCK"
log "code: $(git -C "$REPO" rev-parse --short HEAD) dirty=$(git -C "$REPO" status --porcelain -- experiments/vslice/*.py src | wc -l)"
for f in preflight.py v1_supervise_oracle.py v1_resync_approval_mysql.py; do log "code $f sha256=$(sha256sum "$VS/$f" | cut -c1-16)"; done
for f in verdandi-fanout.exe verdandi-cdc.exe; do log "bin $f sha256=$(sha256sum "$BIN/$f" | cut -c1-16)"; done
cd "$VS"
for h in v1_supervise_oracle v1_resync_approval_mysql; do
  rm -rf "$RUNS/$h"
  log "start $h"
  python "$h.py" "$RUNS/$h" "$BIN" > "$RUNS/$h.log" 2>&1
  log "end $h exit=$?"
  r=results/$(echo "$h" | tr _ -).json
  cp "$r" "$RUNS/$h.result.json" && git -C "$REPO" checkout -- "experiments/vslice/$r"; log "result $r copied, restored from git exit=$?"
done
rm "$LOCK/owner.txt" && rmdir "$LOCK"; log "lock released exit=$?"
python "$B/scripts/collect.py" "$RUNS" > "$B/observations/collect.txt"; log "collect.py exit=$?"
