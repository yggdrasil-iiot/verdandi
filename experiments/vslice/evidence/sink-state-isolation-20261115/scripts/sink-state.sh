#!/bin/sh
# Snapshot of the sink (verdandi-cdc-sink) and Docker VM state, for the R3 gap after PR #64 (docs/MEASUREMENT-PREFLIGHT-20261114.md §5).
# sh sink-state.sh <out-file>
O=$1
q() { echo "### $1"; docker exec verdandi-cdc-sink psql -U postgres -d "${2:-postgres}" -qtAF '|' -c "SET statement_timeout = 20000" -c "$1" 2>&1; echo; }
{
echo "### date $(date -u +%FT%TZ)"
echo "### container"; docker inspect verdandi-cdc-sink --format 'started={{.State.StartedAt}} restarts={{.RestartCount}} mem_limit={{.HostConfig.Memory}} cpus={{.HostConfig.NanoCpus}} image={{.Config.Image}}'
echo "### docker stats"; docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.BlockIO}}'
echo "### running containers"; docker ps --format '{{.Names}} {{.Status}}'
echo "### docker info"; docker info --format 'ncpu={{.NCPU}} mem={{.MemTotal}} driver={{.Driver}} kernel={{.KernelVersion}}'
echo "### docker system df"; docker system df
echo "### volume df"; MSYS_NO_PATHCONV=1 docker exec verdandi-cdc-sink df -h /var/lib/postgresql/data   # without MSYS_NO_PATHCONV Git Bash rewrote the path (the five snapshots of the experiment show that failure)
echo "### meminfo"; docker exec verdandi-cdc-sink sh -c 'head -5 /proc/meminfo; cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.max 2>/dev/null; grep -E "^(file|anon|inactive_file|active_file) " /sys/fs/cgroup/memory.stat 2>/dev/null'
q "SELECT name, setting, unit FROM pg_settings WHERE name IN ('shared_buffers','work_mem','maintenance_work_mem','effective_cache_size','max_wal_size','checkpoint_timeout','synchronous_commit','fsync','wal_level','autovacuum')"
q "SELECT datname, pg_database_size(datname) FROM pg_database ORDER BY 2 DESC"
q "SELECT count(*), pg_size_pretty(sum(size)) FROM pg_ls_waldir()"
q "SELECT * FROM pg_stat_bgwriter"
q "SELECT * FROM pg_stat_checkpointer"
q "SELECT datname, xact_commit, blks_read, blks_hit, tup_inserted, tup_deleted, temp_bytes, stats_reset FROM pg_stat_database WHERE datname LIKE 'verdandi%'"
for db in verdandivs_oracle verdandivs_mysql; do
q "SELECT relname, pg_total_relation_size(oid) FROM pg_class WHERE relname IN ('pg_class','pg_attribute','pg_depend','pg_type','pg_index','pg_statistic') ORDER BY 1" $db
q "SELECT relname, n_live_tup, n_dead_tup, last_autovacuum FROM pg_stat_sys_tables WHERE relname IN ('pg_class','pg_attribute','pg_depend','pg_type') ORDER BY 1" $db
q "SELECT relname, pg_total_relation_size(relid), n_live_tup, n_dead_tup FROM pg_stat_user_tables ORDER BY 2 DESC LIMIT 12" $db
q "SELECT age(datfrozenxid) FROM pg_database WHERE datname = current_database()" $db
done
} > "$O" 2>&1
