#!/bin/sh
# Second MySQL R2+R3 run with the preflight on prE2, adding host counters (typeperf, as run-ab.sh) and a host process
# snapshot at start and end, to see whether the R3 gap of mysql-preflight-prE2 against the clean runs comes from the host.
export MSYS_NO_PATHCONV=1
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 preflight-verify-2 $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
R=$A/mysql-preflight-prE2-2; mkdir -p $R
sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
procs() { powershell -NoProfile -Command "Get-Process | Sort-Object CPU -Descending | Select-Object -First 15 Name,CPU,WorkingSet64 | Format-Table -AutoSize | Out-String -Width 200"; }
procs > $R/procs-start.txt 2>&1
( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
DP=$!
typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
python v1_reconcile_mysql.py $R D:/vs/obin/prE2 --steps R2,R3 --result pf-mysql-2.json > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
procs > $R/procs-end.txt 2>&1
taskkill //F //IM typeperf.exe > /dev/null 2>&1
kill $DP 2>/dev/null
rm -f results/pf-mysql-2.json
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo VERIFY2-DONE
