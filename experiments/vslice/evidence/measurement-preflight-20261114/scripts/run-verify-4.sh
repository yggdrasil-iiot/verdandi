#!/bin/sh
# Oracle and MySQL R2+R3 on prE2 again after run-verify-3.sh: its two harness runs (*-preflight-prE2-3) failed with
# FileNotFoundError, because preflight.py, then called before the set-up, imported cdc_matrix before the harness set
# VERDANDI_CDC_BIN, so cm.BIN kept the default path. preflight.py now reads those constants without importing.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 preflight-verify-4 $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
for e in oracle mysql; do
  R=$A/$e-preflight-prE2-4; mkdir -p $R
  sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  if [ $e = mysql ]; then
    python v1_reconcile_mysql.py $R D:/vs/obin/prE2 --steps R2,R3 --result pf-mysql-4.json > $R/run.log 2>&1
  else
    python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  fi
  echo "exit=$?" > $R/exit.txt
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  kill $DP 2>/dev/null
  rm -f results/pf-mysql-4.json
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo VERIFY4-DONE
