#!/bin/sh
# Controlled re-injection: the same MySQL cross join (no hint) running on the MySQL source while Oracle prE2 runs.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "<repo>/experiments/vslice" || exit 1
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 inject $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner
R=$A/oracle-inject-prE2; mkdir -p $R
docker exec verdandi-cdc-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -e "SELECT count(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c" 2>/dev/null' > /dev/null 2>&1 &
sleep 15
docker exec verdandi-cdc-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "select id,time from information_schema.processlist where info like \"SELECT count(*) FROM information_schema.columns a%\"" 2>/dev/null' > $R/inject.txt
( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
DP=$!
python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
echo "exit=$?" > $R/exit.txt
kill $DP
ID=$(docker exec verdandi-cdc-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -e "select id from information_schema.processlist where info like \"SELECT count(*) FROM information_schema.columns a%\" and id<>connection_id()" 2>/dev/null')
echo "kill $ID" >> $R/inject.txt
[ -n "$ID" ] && docker exec verdandi-cdc-mysql sh -c "mysql -uroot -p\"\$MYSQL_ROOT_PASSWORD\" -e \"KILL $ID\" 2>/dev/null"
rm D:/vs/measure.lock/owner; rmdir D:/vs/measure.lock
echo INJ-DONE
