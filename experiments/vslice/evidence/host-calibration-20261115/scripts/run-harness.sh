#!/bin/sh
# N: run number (-1: no collector build in this worktree; -2: refused by the preflight, no sink_cursor after -1; -3: no TLS trust store in this worktree; -4..-6 passed runs). One Oracle R2+R3 harness run on prE2 under the measurement lock, after the calibration series: preflight.json carries
# host_before (end of the preflight) and host_after (after the run's processes stopped); summary.json the short form.
N=${1:-4}
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "quirky-ellis host-calibration harness $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
R=$A/oracle-hostcal-prE2-$N; mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
DP=$!
typeperf "\Processor(_Total)\% Processor Time" "\Processor Information(_Total)\% Processor Performance" "\Memory\Available MBytes" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
taskkill //F //IM typeperf.exe > /dev/null 2>&1
kill $DP 2>/dev/null
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo HARNESS-DONE
