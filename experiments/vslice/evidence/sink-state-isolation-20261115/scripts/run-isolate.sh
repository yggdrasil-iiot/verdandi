#!/bin/sh
# Sink isolation for the R3 gap after PR #64: restart verdandi-cdc-sink (container and volume kept), then two Oracle R2+R3
# runs on prE2 under the measurement lock, with a sink state snapshot before the restart, after it and after each run.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
E=evidence/sink-state-isolation-20261115   # the snapshots and restart.txt were written here, then moved into observations/
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 sink-isolate $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
sh $E/scripts/sink-state.sh $E/state-1-before-restart.txt
docker restart verdandi-cdc-sink > $E/restart.txt 2>&1; echo "restart exit=$? $(date -u +%FT%TZ)" >> $E/restart.txt
until docker exec verdandi-cdc-sink pg_isready -U postgres > /dev/null 2>&1; do sleep 2; done
sh $E/scripts/sink-state.sh $E/state-2-after-restart.txt
for i in 1 2; do
  R=$A/oracle-sinkrestart-prE2-$i; mkdir -p $R
  sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  echo "exit=$?" > $R/exit.txt
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  kill $DP 2>/dev/null
  sh $E/scripts/sink-state.sh $E/state-3-after-run-$i.txt
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo ISOLATE-DONE
