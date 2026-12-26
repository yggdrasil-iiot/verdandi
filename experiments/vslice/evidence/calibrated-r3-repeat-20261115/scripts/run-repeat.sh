#!/bin/sh
# Repeated R2+R3 runs with host calibration (PR #67): Oracle and MySQL alternate, each run under the
# measurement lock taken per run, so the engines see the same host window in turn.
# preflight.json carries host_before / host_after; host.csv is the continuous typeperf record.
# Usage: run-repeat.sh "o1 m1 o2 m2 o3 m3"
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
for t in ${1:-o1 m1 o2 m2 o3 m3}; do
  e=${t%%[0-9]*}; n=${t#?}
  case $e in o) R=$A/oracle-calrep-prE2-$n ;; m) R=$A/mysql-calrep-prE2-$n ;; *) continue ;; esac
  until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
  echo "vigorous-rubin calibrated-r3-repeat $t $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
  mkdir -p $R
  sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  echo "start $t $(date -u +%FT%TZ)"
  if [ $e = o ]; then
    python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  else
    python v1_reconcile_mysql.py $R D:/vs/obin/prE2 --steps R2,R3 --result calrep-mysql-$n.json > $R/run.log 2>&1
  fi
  echo "exit=$?" > $R/exit.txt
  echo "end $t $(date -u +%FT%TZ) $(cat $R/exit.txt)"
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  kill $DP 2>/dev/null
  rm D:/vs/measure.lock/owner
  rmdir D:/vs/measure.lock
done
echo REPEAT-DONE
