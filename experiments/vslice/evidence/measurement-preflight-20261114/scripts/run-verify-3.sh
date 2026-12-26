#!/bin/sh
# Re-verification after the first review of PR #64, under the measurement lock:
# 1. preflight-check-3: preflight_check.sh with the asserting negative check (MySQL text and prepared, PG two-line,
#    SQL Server, Oracle);
# 2. msys-pathconv: the SQL Server and Oracle launch lines of preflight-check-1 without MSYS_NO_PATHCONV, stderr kept;
# 3. refusal of each of the four harnesses (120 s pg_sleep on the sink, threshold 5 s): exit 78 before the set-up;
# 4. Oracle and MySQL R2+R3 on prE2 with the preflight called before the set-up.
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 preflight-verify-3 $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner

sh preflight_check.sh $A/preflight-check-3; echo "preflight_check.sh exit=$?" >> $A/preflight-check-3/result.txt

R=$A/msys-pathconv; mkdir -p $R
SA=$(python -c "from mes_env_mssql import SA_PW; print(SA_PW)")
( unset MSYS_NO_PATHCONV
  docker exec verdandi-cdc-mssql /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P "$SA" -Q "SELECT 1" > $R/mssql.out 2>&1; echo "exit=$?" >> $R/mssql.out
  printf "SELECT 1 FROM dual;\nEXIT\n" | docker exec -i verdandi-prot-oracle sqlplus -s / as sysdba > $R/oracle.out 2>&1; echo "exit=$?" >> $R/oracle.out )
export MSYS_NO_PATHCONV=1
docker exec verdandi-cdc-mssql /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P "$SA" -Q "SELECT 1" > $R/mssql-nopathconv.out 2>&1; echo "exit=$?" >> $R/mssql-nopathconv.out
printf "SELECT 1 FROM dual;\nEXIT\n" | docker exec -i verdandi-prot-oracle sqlplus -s / as sysdba > $R/oracle-nopathconv.out 2>&1; echo "exit=$?" >> $R/oracle-nopathconv.out

docker exec verdandi-cdc-sink psql -U postgres -d postgres -c "SET statement_timeout = 150000" -c "SELECT pg_sleep(120)" > /dev/null 2>&1 &
sleep 10
for h in v1_reconcile v1_reconcile_mysql v1_reconcile_mssql v1_reconcile_oracle; do
  R=$A/preflight-refuse-$h; mkdir -p $R
  t0=$(date +%s)
  VERDANDI_PREFLIGHT_STMT_S=5 python $h.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  echo "exit=$? seconds=$(( $(date +%s) - t0 ))" > $R/exit.txt
  ls $R > $R/files.txt
done
docker exec verdandi-cdc-sink psql -U postgres -d postgres -tAc "SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query = 'SELECT pg_sleep(120)'" > /dev/null
wait

for e in oracle mysql; do
  R=$A/$e-preflight-prE2-3; mkdir -p $R
  sha256sum D:/vs/obin/prE2/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  typeperf "\Processor(_Total)\% Processor Time" "\Memory\Available MBytes" "\Memory\Pages/sec" "\PhysicalDisk(_Total)\Avg. Disk sec/Transfer" "\PhysicalDisk(_Total)\% Disk Time" -si 5 -o "$(cygpath -w $R/host.csv)" -y > /dev/null 2>&1 &
  if [ $e = mysql ]; then
    python v1_reconcile_mysql.py $R D:/vs/obin/prE2 --steps R2,R3 --result pf-mysql-3.json > $R/run.log 2>&1
  else
    python v1_reconcile_oracle.py $R D:/vs/obin/prE2 --steps R2,R3 > $R/run.log 2>&1
  fi
  echo "exit=$?" > $R/exit.txt
  taskkill //F //IM typeperf.exe > /dev/null 2>&1
  kill $DP 2>/dev/null
  rm -f results/pf-mysql-3.json
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo VERIFY3-DONE
