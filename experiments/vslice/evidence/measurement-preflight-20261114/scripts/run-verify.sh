#!/bin/sh
# Verify the measurement preflight on the real harnesses, under the measurement lock:
# 1. refusal: a 120 s pg_sleep on the sink, threshold 5 s -> v1_reconcile_mysql.py must exit 78 before starting anything;
# 2. Oracle R2+R3 with the preflight (RMAN archive cleanup, FRA check) on the final binary prE2;
# 3. MySQL R2+R3 with the preflight on prE2.
export MSYS_NO_PATHCONV=1
A=D:/Eidos-Reference-Archive/working/runtime/vslice
cd "$(dirname "$0")/../../.." || exit 1   # experiments/vslice
until mkdir D:/vs/measure.lock 2>/dev/null; do sleep 20; done
echo "rubin-f12015 preflight-verify $(date -u +%FT%TZ)" > D:/vs/measure.lock/owner

R=$A/preflight-refuse-mysql; mkdir -p $R
docker exec verdandi-cdc-sink psql -U postgres -d postgres -c "SELECT pg_sleep(120)" > /dev/null 2>&1 &
sleep 10
t0=$(date +%s)
VERDANDI_PREFLIGHT_STMT_S=5 python v1_reconcile_mysql.py $R D:/vs/obin/prE2 --steps R2,R3 --result pf-refuse.json > $R/run.log 2>&1
echo "exit=$? seconds=$(( $(date +%s) - t0 ))" > $R/exit.txt
ls $R > $R/files.txt
docker exec verdandi-cdc-sink psql -U postgres -d postgres -tAc "SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query = 'SELECT pg_sleep(120)'" > /dev/null
rm -f results/pf-refuse.json

for spec in oracle:prE2 mysql:prE2; do
  e=${spec%%:*}; b=${spec#*:}
  R=$A/$e-preflight-$b; mkdir -p $R
  sha256sum D:/vs/obin/$b/verdandi-cdc.exe > $R/bin.sha
  ( while true; do echo "T $(date +%s)"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}'; sleep 3; done ) > $R/dstats.txt 2>&1 &
  DP=$!
  if [ $e = mysql ]; then
    python v1_reconcile_mysql.py $R D:/vs/obin/$b --steps R2,R3 --result pf-$e-$b.json > $R/run.log 2>&1
  else
    python v1_reconcile_oracle.py $R D:/vs/obin/$b --steps R2,R3 > $R/run.log 2>&1
  fi
  echo "exit=$?" > $R/exit.txt
  kill $DP 2>/dev/null
  rm -f results/pf-$e-$b.json
done
rm D:/vs/measure.lock/owner
rmdir D:/vs/measure.lock
echo VERIFY-DONE
