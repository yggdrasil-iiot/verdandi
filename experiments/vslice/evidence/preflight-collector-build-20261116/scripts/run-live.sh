#!/usr/bin/env bash
# The live checks of docs/PREFLIGHT-COLLECTOR-BUILD-20261116.md, in order, with every step logged to
# observations/procedure.log: the measurement lock, a fresh worktree of origin/main in SCRATCH, live-check.py on it
# before and after `mvn -o -DskipTests package` and after copying the trust store, a rebuild of this checkout, the
# preflight CLI with the Oracle checks (once with --no-cleanup, once with cleanup and the trust store moved away), the
# removal of the fresh worktree and the release of the lock. Paths in the log are replaced by <repo> / <scratch>.
#
# bash experiments/vslice/evidence/preflight-collector-build-20261116/scripts/run-live.sh SCRATCH_DIR
set -u
SCRATCH=$(cd "$1" && pwd -W)
B=$(cd "$(dirname "$0")/.." && pwd -W)
REPO=$(cd "$B/../../../.." && pwd -W)
VS="$REPO/experiments/vslice"
LOG="$B/observations/procedure.log"
FRESH="$SCRATCH/fresh-wt"
LOCK=D:/vs/measure.lock
mkdir -p "$B/observations" "$B/runs"
: > "$LOG"
log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | sed -e "s|$REPO|<repo>|g" -e "s|$SCRATCH|<scratch>|g" >> "$LOG"; }
check() { python "$B/scripts/live-check.py" "$1" "$2" >> "$B/observations/live-check.ndjson"; log "live-check $1 exit=$?"; }

until mkdir "$LOCK" 2>/dev/null; do sleep 30; done
echo "owner=preflight-collector-build live checks (run-live.sh)" > "$LOCK/owner.txt"
log "lock taken $LOCK"
log "code: preflight.py sha256=$(sha256sum "$VS/preflight.py" | cut -d' ' -f1) (MANIFEST.json code entry of the commit that carries this log)"
: > "$B/observations/live-check.ndjson"

check this-worktree-before-build "$REPO/src/intake-pg"
git -C "$REPO" worktree add -q --detach "$FRESH" origin/main
log "fresh worktree added at <scratch>/fresh-wt from origin/main $(git -C "$FRESH" rev-parse --short HEAD) exit=$?"
check fresh-worktree-of-main "$FRESH/src/intake-pg"
(cd "$FRESH/src/intake-pg" && mvn -q -o -DskipTests package > /dev/null 2>&1); log "mvn -o -DskipTests package in fresh worktree exit=$?"
check fresh-worktree-after-build-no-truststore "$FRESH/src/intake-pg"
mkdir -p "$FRESH/experiments/vslice/tls" && cp "$VS/tls/oracle-truststore.p12" "$FRESH/experiments/vslice/tls/"
log "trust store copied sha256=$(sha256sum "$FRESH/experiments/vslice/tls/oracle-truststore.p12" | cut -c1-16)"
check fresh-worktree-after-build-and-truststore "$FRESH/src/intake-pg"
(cd "$REPO/src/intake-pg" && mvn -q -o -DskipTests package > /dev/null 2>&1); log "mvn -o -DskipTests package in this checkout exit=$?"
check this-worktree-after-build "$REPO/src/intake-pg"

cd "$VS"
rm -rf "$B/runs/cli-oracle-collector" "$B/runs/cli-oracle-no-truststore"
python preflight.py --out "$B/runs/cli-oracle-collector" --oracle --no-cleanup \
  --collector verdandi.intake.OracleMain mes-oracle.properties > /dev/null 2> "$B/runs/cli-oracle-collector.err"
echo "exit=$?" > "$B/runs/cli-oracle-collector-exit.txt"; log "preflight CLI --oracle --no-cleanup --collector $(cat "$B/runs/cli-oracle-collector-exit.txt")"
mv tls/oracle-truststore.p12 tls/oracle-truststore.p12.hold; log "trust store moved away"
python preflight.py --out "$B/runs/cli-oracle-no-truststore" --oracle \
  --collector verdandi.intake.OracleMain mes-oracle.properties > /dev/null 2> "$B/runs/cli-oracle-no-truststore.err"
echo "exit=$?" > "$B/runs/cli-oracle-no-truststore-exit.txt"; log "preflight CLI --oracle --collector (cleanup enabled) $(cat "$B/runs/cli-oracle-no-truststore-exit.txt")"
mv tls/oracle-truststore.p12.hold tls/oracle-truststore.p12
log "trust store put back sha256=$(sha256sum tls/oracle-truststore.p12 | cut -c1-16)"

git -C "$REPO" worktree remove --force "$FRESH"; log "fresh worktree removed exit=$? (still listed: $(git -C "$REPO" worktree list | grep -c fresh-wt))"
rm "$LOCK/owner.txt" && rmdir "$LOCK"; log "lock released exit=$?"
