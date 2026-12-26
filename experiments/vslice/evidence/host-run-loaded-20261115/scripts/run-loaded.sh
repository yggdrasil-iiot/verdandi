#!/bin/sh
# One Oracle R2+R3 run under induced host load, recorded by the harness's own run-wide host sampler
# (preflight.py -> hostrun.py, PR #69). The load is the one of PR #68 diag-4/diag-5 (run-diag.sh H=1): one busy
# single-thread Python process, started before the preflight and stopped after the run (load.txt). It is not a run
# process, so the harness should count it in other_processes_pct (about 100 points of one logical processor) as well
# as in the host total. Next to it the external 5 s host.csv of PR #68 (same counters) checks the harness numbers; the
# external typeperf is stopped by its own Windows PID, found by its output path in its command line.
# Cleanup (stop the external typeperf, remove the stop file and wait for the busy processes, release the lock) runs
# once on normal exit and on INT/TERM/HUP, set right after the lock is taken. Run 1 ran the copy before this trap was
# added (review round 1); it ended normally, so the same steps ran inline (observations/run-1.log). sh runs the trap only
# after the foreground command returns, so a TERM during the harness takes effect when the harness ends: the lock stays
# held while the harness runs (its own exit hook stops its sampler, PR #69). An interrupted run is not valid.
# observations/trap-test.txt: a copy with the harness replaced by sleep, paths in a scratch directory, sent TERM.
# Usage: run-loaded.sh [N] [H]   (run directory oracle-hostrun-load-prE2-N, default 1; H busy processes, default 1)
A=D:/Eidos-Reference-Archive/working/runtime/vslice
N=${1:-1}
H=${2:-1}
R=$A/oracle-hostrun-load-prE2-$N
STOP=D:/vs/hostrun-load.run   # the busy processes spin while this file exists
HOG="import os
while os.path.exists('$STOP'):
    for _ in range(2000000): pass"
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
TP=
HOGS=
DONE=
tp_pid() {  # the external typeperf's Windows PID, by its output path in its command line
  powershell -NoProfile -Command "(Get-CimInstance Win32_Process -Filter \"Name='typeperf.exe'\" | Where-Object { \$_.CommandLine -like '*oracle-hostrun-load-prE2-$N\\host.csv*' }).ProcessId" | tr -d '\r'
}
cleanup() {
  [ -n "$DONE" ] && return
  DONE=1
  [ -z "$TP" ] && TP=$(tp_pid)   # interrupted before the lookup below
  for p in $TP; do taskkill //F //PID $p > /dev/null 2>&1; done
  rm -f $STOP
  [ -n "$HOGS" ] && wait $HOGS
  rm -f D:/vs/measure.lock/owner
  rmdir D:/vs/measure.lock
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo "serene-zhukovsky host-run-loaded oracle $N H=$H $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
echo on > $STOP
for i in $(seq $H); do python -c "$HOG" & HOGS="$HOGS $!"; done
echo "busy_processes=$H" > $R/load.txt
sleep 3
typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
sleep 2
TP=$(tp_pid)
echo "start $N $(date -u +%FT%TZ) H=$H typeperf=$TP"
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
cleanup
echo "end $N $(date -u +%FT%TZ) $(cat $R/exit.txt)"
