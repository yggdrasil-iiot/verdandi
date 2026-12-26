#!/bin/sh
# Where do the other-process points of an induced-load run come from? PR #70 (host-run-loaded-20261115): with one busy
# single-thread Python process the harness's other_processes_pct mean was 158.14 against 28.16 in the quiet PR #69 run,
# about 30 points more than the busy process alone (about 100) explains; the harness stores no process names.
# This run repeats PR #70's load (run-loaded.sh) and records per process, in three segments under the measurement lock:
#   idle  (IDLE_S, default 120 s): no busy process, no harness: proc-idle.csv
#   hog   (HOG_S, default 60 s): the busy process alone, no harness: first part of proc.csv
#   run   the harness (Oracle R2+R3) with the busy process, as in PR #70: rest of proc.csv; host_run of the harness
# proc-idle.csv / proc.csv: typeperf `\Process(*)\% Processor Time` and `\Process(*)\ID Process`, 5 s. typeperf fixes
# its process instances when it starts, so proc.csv is started after the busy process and before the harness, as the
# harness's own sampler is (end of the preflight); the per-process columns then cover the processes the harness counts.
# pids-*.txt: Windows PID, parent PID and image name (no command lines) of every process at the start of each segment
# and 20 s into the harness; roles.txt: the PIDs of the harness, the busy processes and the external typeperfs, found
# by their command lines (the command lines themselves are not written).
# host.csv: the external 5 s host counters of PR #68 / #70, from the idle segment to the run end.
# Cleanup as run-loaded.sh: once, on normal exit and on INT/TERM/HUP, set right after the lock is taken; sh runs the
# trap only after the foreground command returns, so the lock stays held while the harness runs.
# Run 1 ran a copy whose idle-typeperf stop matched any typeperf with proc-idle.csv in its command line (review round 1);
# whether another such typeperf was running then was not recorded. It is now matched by this run's directory.
# Usage: run-attr.sh [N] [H]   (run directory oracle-hostrun-attr-prE2-N, default 1; H busy processes, default 1)
A=D:/Eidos-Reference-Archive/working/runtime/vslice
N=${1:-1}
H=${2:-1}
IDLE_S=${IDLE_S:-120}
HOG_S=${HOG_S:-60}
R=$A/oracle-hostrun-attr-prE2-$N
RW=$(cygpath -w $R)
STOP=D:/vs/hostrun-attr.run   # the busy processes spin while this file exists
HOG="import os
while os.path.exists('$STOP'):
    for _ in range(2000000): pass"
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
HOGS=
DONE=
tp_pids() {  # Windows PIDs of the external typeperfs of this run, by the run directory in their command lines
  powershell -NoProfile -Command "(Get-CimInstance Win32_Process -Filter \"Name='typeperf.exe'\" | Where-Object { \$_.CommandLine -like '*oracle-hostrun-attr-prE2-$N\\*' }).ProcessId" | tr -d '\r'
}
pids() {  # every process: PID, parent PID, image name (no command line)
  echo "# $1 $(date -u +%FT%TZ)"
  powershell -NoProfile -Command "Get-CimInstance Win32_Process | ForEach-Object { '{0} {1} {2}' -f \$_.ProcessId, \$_.ParentProcessId, \$_.Name }" | tr -d '\r'
}
roles() {  # role PIDs by command line; only the PIDs are written
  powershell -NoProfile -Command "Get-CimInstance Win32_Process | ForEach-Object { \$c = \$_.CommandLine; if (\$_.Name -eq 'python.exe' -and \$c -like '*v1_reconcile_oracle.py*') { 'harness ' + \$_.ProcessId } elseif (\$_.Name -eq 'python.exe' -and \$c -like '*hostrun-attr.run*') { 'busy ' + \$_.ProcessId } elseif (\$_.Name -eq 'typeperf.exe' -and \$c -like '*oracle-hostrun-attr-prE2-$N\\*') { 'external_typeperf ' + \$_.ProcessId } }" | tr -d '\r'
}
stop_tp() { for p in $(tp_pids); do taskkill //F //PID $p > /dev/null 2>&1; done; }
cleanup() {
  [ -n "$DONE" ] && return
  DONE=1
  stop_tp
  rm -f $STOP
  [ -n "$HOGS" ] && wait $HOGS
  rm -f D:/vs/measure.lock/owner
  rmdir D:/vs/measure.lock
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo "serene-zhukovsky host-run-attribution oracle $N H=$H $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
echo "busy_processes=$H idle_s=$IDLE_S hog_s=$HOG_S" > $R/load.txt
typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$RW\\host.csv" -y > /dev/null 2>&1 &
# idle segment
pids idle > $R/pids-idle.txt
typeperf "\Process(*)\% Processor Time" "\Process(*)\ID Process" -si 5 -o "$RW\\proc-idle.csv" -y > /dev/null 2>&1 &
echo "idle $(date -u +%FT%TZ)" > $R/segments.txt
sleep $IDLE_S
for p in $(powershell -NoProfile -Command "(Get-CimInstance Win32_Process -Filter \"Name='typeperf.exe'\" | Where-Object { \$_.CommandLine -like '*oracle-hostrun-attr-prE2-$N\proc-idle.csv*' }).ProcessId" | tr -d '\r'); do taskkill //F //PID $p > /dev/null 2>&1; done
# hog segment
echo on > $STOP
for i in $(seq $H); do python -c "$HOG" & HOGS="$HOGS $!"; done
sleep 3
pids hog > $R/pids-hog.txt
typeperf "\Process(*)\% Processor Time" "\Process(*)\ID Process" -si 5 -o "$RW\\proc.csv" -y > /dev/null 2>&1 &
echo "hog $(date -u +%FT%TZ)" >> $R/segments.txt
sleep $HOG_S
# run segment
echo "run $(date -u +%FT%TZ)" >> $R/segments.txt
( sleep 20; pids run > $R/pids-run.txt; roles > $R/roles.txt ) &
echo "start $N $(date -u +%FT%TZ) H=$H"
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
echo "end $(date -u +%FT%TZ)" >> $R/segments.txt
cleanup
echo "end $N $(date -u +%FT%TZ) $(cat $R/exit.txt)"
