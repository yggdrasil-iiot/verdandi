#!/bin/sh
# MySQL R2+R3 interleaved A/B: prC -> prE2 -> prE2 -> prC, each in its own directory, under the measurement lock,
# with docker stats and host counters sampled every 5 s.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
S="<work>"
cd "<repo>/experiments/vslice" || exit 1
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 mysql-ab $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
i=0
for b in prC prE2 prE2 prC; do
  i=$((i+1))
  R=$A/mysql-ab-$i-$b
  mkdir -p $R
  sha256sum D:/vs/obin/$b/verdandi-cdc.exe D:/vs/obin/$b/verdandi-fanout.exe > $R/bin.sha
  date -u +%FT%TZ > $R/start.txt
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.BlockIO}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  TP=$!
  python v1_reconcile_mysql.py $R D:/vs/obin/$b --steps R2,R3 --result ab-mysql-$i-$b.json > $R/run.log 2>&1
  echo "exit=$?" > $R/exit.txt
  kill $DP $TP 2>/dev/null
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  mv results/ab-mysql-$i-$b.json "$S/" 2>/dev/null
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo AB-DONE
