#!/bin/sh
# MySQL R2+R3 then Oracle R2+R3 on the final binary (prE2), under the measurement lock.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
S="<work>"
cd "<repo>/experiments/vslice" || exit 1
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 r3-final $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
mkdir -p $A/mysql-reconcile-r3-final-1 $A/oracle-reconcile-r3-final-1
( while true; do docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' verdandi-cdc-mysql >> $A/mysql-reconcile-r3-final-1/mem.txt 2>&1; sleep 10; done ) &
MP=$!
python v1_reconcile_mysql.py $A/mysql-reconcile-r3-final-1 D:/vs/obin/prE2 --steps R2,R3 --result v1-reconcile-mysql-r3-final.json > $A/mysql-reconcile-r3-final-1/run.log 2>&1
echo "exit=$?" > $A/mysql-reconcile-r3-final-1/exit.txt
kill $MP
python v1_reconcile_oracle.py $A/oracle-reconcile-r3-final-1 D:/vs/obin/prE2 --steps R2,R3 > $A/oracle-reconcile-r3-final-1/run.log 2>&1
echo "exit=$?" > $A/oracle-reconcile-r3-final-1/exit.txt
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
tail -3 $A/mysql-reconcile-r3-final-1/run.log
tail -3 $A/oracle-reconcile-r3-final-1/run.log
