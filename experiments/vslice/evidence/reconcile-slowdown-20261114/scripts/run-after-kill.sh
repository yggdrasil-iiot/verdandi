#!/bin/sh
# After killing the leftover MySQL query: MySQL prE2, MySQL prC, then Oracle prE2, each in its own directory.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
S="<work>"
cd "<repo>/experiments/vslice" || exit 1
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 after-kill $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
for spec in mysql:prE2 mysql:prC oracle:prE2; do
  e=${spec%%:*}; b=${spec#*:}
  R=$A/$e-afterkill-$b
  mkdir -p $R
  sha256sum D:/vs/obin/$b/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  if [ $e = mysql ]; then
    python v1_reconcile_mysql.py $R D:/vs/obin/$b --steps R2,R3 --result ak-$e-$b.json > $R/run.log 2>&1
  else
    python v1_reconcile_oracle.py $R D:/vs/obin/$b --steps R2,R3 > $R/run.log 2>&1
  fi
  echo "exit=$?" > $R/exit.txt
  kill $DP 2>/dev/null
  mv results/ak-$e-$b.json "$S/" 2>/dev/null
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo AK-DONE
