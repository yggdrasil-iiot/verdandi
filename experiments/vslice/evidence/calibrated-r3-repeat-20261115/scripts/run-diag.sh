#!/bin/sh
# Diagnostic Oracle R2+R3 runs: why does R3 fall into a fast (~750 s) or a slow (~830 s) mode with equal host calibration?
# On top of run-repeat.sh each run records
#   lp.csv     per logical processor % Processor Time and % Processor Performance (5 s): where the busy time sits
#              (efficiency class 1 = 0,1,10-15 on this host; class 0 = the rest, preflight.json lp_efficiency_class)
#   proc.csv   % Processor Time of every process present when typeperf started (5 s); bundle.py keeps only the run's
#              own processes and totals
#   probe-before.json / probe-after.json   probe.py: Docker VM sha256, Oracle PL/SQL loop, Oracle full scans
# H (second argument, default 0): busy single-thread Python processes kept running from before the preflight to after
# the run (load.txt): the induced-load test of whether a small extra host load alone moves R3 into the slow mode.
# Runs 1-3 ran an earlier copy of this script without H, whose probe path came from `pwd` (MSYS form): python got
# C:\c\Users\..., so run 1 had no probe-before and a temporary shim at that path ran probe.py for later probes.
# Usage: run-diag.sh "1 2 3" [H]
A=D:/Eidos-Reference-Archive/working/runtime/vslice
H=${2:-0}
P="$(cd "$(dirname "$0")" && pwd -W)/probe.py"
STOP=D:/vs/calrep-diag-load.run   # the busy processes spin while this file exists
HOG="import os
while os.path.exists('$STOP'):
    for _ in range(2000000): pass"
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
for n in ${1:-1 2 3}; do
  R=$A/oracle-calrep-diag-prE2-$n
  until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
  echo "vigorous-rubin calibrated-r3-repeat diag $n H=$H $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
  mkdir -p $R
  sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
  HOGS=
  if [ "$H" -gt 0 ]; then
    echo on > $STOP
    for i in $(seq $H); do python -c "$HOG" & HOGS="$HOGS $!"; done
    echo "busy_processes=$H" > $R/load.txt
    sleep 3
  fi
  python "$P" before > $R/probe-before.json 2> $R/probe-before.err
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  typeperf "\Processor Information(*)\% Processor Time" "\Processor Information(*)\% Processor Performance" -si 5 -o "$(cygpath -w $R/lp.csv)" -y > /dev/null 2>&1 &
  typeperf "\Process(*)\% Processor Time" -si 5 -o "$(cygpath -w $R/proc.csv)" -y > /dev/null 2>&1 &
  echo "start d$n $(date -u +%FT%TZ) H=$H"
  python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  echo "exit=$?" > $R/exit.txt
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  kill $DP 2>/dev/null
  python "$P" after > $R/probe-after.json 2> $R/probe-after.err
  if [ -n "$HOGS" ]; then rm -f $STOP; wait $HOGS; fi
  echo "end d$n $(date -u +%FT%TZ) $(cat $R/exit.txt)"
  rm D:/vs/measure.lock/owner
  rmdir D:/vs/measure.lock
done
echo DIAG-DONE
