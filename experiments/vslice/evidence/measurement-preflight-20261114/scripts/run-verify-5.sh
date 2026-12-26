#!/bin/sh
# Re-verification after the second review of PR #64, under the measurement lock:
# 1. preflight-check-4: preflight_check.sh with tagged sessions (cleanup ends only this check's own MySQL and PG ones);
# 2. oracle-preflight-prE2-5: Oracle R2+R3 on prE2 with the cleanup bounded by every kept consumer position too.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 preflight-verify-5 $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
sh preflight_check.sh $A/preflight-check-4; echo "preflight_check.sh exit=$?" >> $A/preflight-check-4/result.txt
R=$A/oracle-preflight-prE2-5; mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
DP=$!
typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
taskkill //F //IM typeperf.exe > /dev/null 2>&1   # no MSYS_NO_PATHCONV in this shell, so //F becomes /F
kill $DP 2>/dev/null
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo VERIFY5-DONE
