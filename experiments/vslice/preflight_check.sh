#!/bin/sh
# Negative check of preflight.py: start long statements on every engine, confirm the preflight reports each one and
# fails (exit 78), end them, confirm it passes (exit 0). Exits 1 when any of that does not hold.
#   MySQL source: the 2026-11-14 leftover cross join (it also loads the container's CPU), as a text statement ('Query'),
#                 and SLEEP as a server-side prepared statement ('Execute', preflight_prepared, binary protocol)
#   PG sink:      pg_sleep written over two lines (statement text with a newline)
#   SQL Server:   WAITFOR DELAY 2 min;  Oracle: DBMS_SESSION.SLEEP(120)
# Every statement that has a server-side limit carries one (MySQL MAX_EXECUTION_TIME, PG statement_timeout) a little
# over its run time, and an exit trap ends the MySQL and PG ones, so an interrupted check leaves nothing running for long.
# Usage: sh preflight_check.sh <out-dir>   (run under D:/vs/measure.lock; touches no Verdandi data)
OUT=${1:?out dir}
export MSYS_NO_PATHCONV=1  # Git Bash would rewrite /opt/... and "/" into Windows paths
cd "$(dirname "$0")" || exit 1
mkdir -p "$OUT"
PW=$(python -c "import sys; sys.path.insert(0, '../cdc'); import cdc_matrix as cm; print(cm.PW)")
SA=$(python -c "from mes_env_mssql import SA_PW; print(SA_PW)")
PORT=$(docker port verdandi-cdc-mysql 3306/tcp | head -1 | sed 's/.*://')
PREP=D:/vs/obin/preflight-prepared.exe   # go build -o D:/vs/obin/preflight-prepared.exe ./preflight_prepared
TAG="pfcheck-$$-$(date +%s)"   # marks this check's own sessions; cleanup touches only those
CROSS="SELECT /*+ MAX_EXECUTION_TIME(150000) */ count(*) FROM information_schema.columns a, information_schema.columns b, information_schema.columns c /* $TAG */"

my() { docker exec verdandi-cdc-mysql mysql -h127.0.0.1 -uroot -p"$PW" -N -e "$1" 2>/dev/null; }
mine_mysql() { my "SELECT id FROM information_schema.processlist WHERE info LIKE '%/* $TAG */%' AND id <> CONNECTION_ID()"; }
mine_pg() { docker exec verdandi-cdc-sink psql -U postgres -d postgres -tAc "SELECT pid FROM pg_stat_activity WHERE application_name = '$TAG'"; }
end_all() {
  for id in $(mine_mysql); do my "KILL $id"; echo "mysql killed $id" >> "$OUT/result.txt"; done
  for pid in $(mine_pg); do
    docker exec verdandi-cdc-sink psql -U postgres -d postgres -tAc "SELECT pg_cancel_backend($pid)" > /dev/null; echo "pg cancelled $pid" >> "$OUT/result.txt"
  done
}
trap end_all EXIT
: > "$OUT/result.txt"

# --comments keeps the tag comment in the statement text the server sees (the client strips comments by default).
docker exec verdandi-cdc-mysql mysql --comments -h127.0.0.1 -uroot -p"$PW" -e "$CROSS" > /dev/null 2> "$OUT/launch-mysql.err" &
"$PREP" "root:$PW@tcp(127.0.0.1:$PORT)/" 120 "$TAG" > /dev/null 2> "$OUT/launch-mysql-prepared.err" &
docker exec -e PGAPPNAME="$TAG" verdandi-cdc-sink psql -U postgres -d postgres -c "SET statement_timeout = 150000" -c "SELECT
  pg_sleep(120)" > /dev/null 2> "$OUT/launch-pg.err" &
# SQL Server and Oracle have no server-side limit for these; each ends by itself after 120 s.
docker exec verdandi-cdc-mssql /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P "$SA" -Q "WAITFOR DELAY '00:02:00'" > /dev/null 2> "$OUT/launch-mssql.err" &
printf "BEGIN DBMS_SESSION.SLEEP(120); END;\n/\nEXIT\n" | docker exec -i verdandi-prot-oracle sqlplus -s / as sysdba > "$OUT/launch-oracle.out" 2>&1 &
sleep 15
{ echo "tag $TAG"; echo "mysql $(mine_mysql | tr '\n' ' ')"; echo "pg $(mine_pg | tr '\n' ' ')"; } > "$OUT/launched.txt"
VERDANDI_PREFLIGHT_STMT_S=5 python preflight.py --out "$OUT/loaded" --oracle --no-cleanup > /dev/null 2>&1
L=$?
echo "loaded exit=$L" >> "$OUT/result.txt"
end_all
wait
sleep 5
VERDANDI_PREFLIGHT_STMT_S=5 python preflight.py --out "$OUT/after" --oracle --no-cleanup > /dev/null 2>&1
A=$?
echo "after exit=$A" >> "$OUT/result.txt"
trap - EXIT
python - "$OUT" "$L" "$A" > "$OUT/verdict.txt" <<'PY'
import json, sys
out, loaded, after = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
p = json.load(open(f'{out}/loaded/preflight.json', encoding='utf-8'))['problems']
want = {'MySQL text statement': lambda x: x.startswith('verdandi-cdc-mysql: statement') and 'information_schema.columns a' in x,
        'MySQL prepared statement': lambda x: x.startswith('verdandi-cdc-mysql: statement') and 'SLEEP(' in x,
        'PG two-line statement': lambda x: x.startswith('verdandi-cdc-sink: statement') and 'pg_sleep(120)' in x,
        'SQL Server': lambda x: x.startswith('verdandi-cdc-mssql: statement') and 'WAITFOR' in x,
        'Oracle': lambda x: x.startswith('verdandi-prot-oracle: statement') and 'DBMS_SESSION.SLEEP' in x}
ok = loaded == 78 and after == 0
for k, f in want.items():
    hit = any(f(x) for x in p)
    ok &= hit
    print(f'{"found" if hit else "MISSING"}: {k}')
print('NEGATIVE CHECK ' + ('OK' if ok else 'FAILED') + f' (loaded exit {loaded}, after exit {after})')
sys.exit(0 if ok else 1)
PY
R=$?
cat "$OUT/verdict.txt" | tee -a "$OUT/result.txt"
exit $R
