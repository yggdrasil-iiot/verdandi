"""Source-protection environment for MySQL 8.4 (plan v2 / v2.1): source + replica with GTIDs.

  python protect_mysql.py up | down | status | condition C0|C1
  python protect_mysql.py collector-start C2|C3 OUT | collector-stop | between-blocks | sampler-start OUT

Same placement and sink as the PostgreSQL environment (protect_env.py), which must not run its
own source containers at the same time. Binary logging is on in every condition, as the replica
needs it; C0 and C1 differ in binlog_row_metadata (MINIMAL / FULL), switched at runtime on both
nodes with SET PERSIST and a binlog rotation (plan v2.1 §7). Retention is fixed:
binlog_expire_logs_seconds = 4 h in every condition (§6).
"""
import argparse, json, subprocess, time

import protect_env as pe

IMAGE = 'mysql:8.4@sha256:0f51e63e537a1f176423fa03ef559aabe6fa4372a53160a44bc7e75da7d15364'
PW = pe.PW
NODES = {
    'source': {'name': 'verdandi-prot-mysql', 'port': 58220, 'cpus': pe.CPUSET['source'], 'mem': '2g', 'id': 1},
    'replica': {'name': 'verdandi-prot-mysql-replica', 'port': 58221, 'cpus': pe.CPUSET['replica'], 'mem': '2g', 'id': 2},
}
# Fixed for every condition. binlog_row_metadata is not here: a command-line value would be
# overridden by SET PERSIST at the next restart only, so it is set at runtime instead.
STATIC = ['--gtid-mode=ON', '--enforce-gtid-consistency=ON', '--binlog-format=ROW', '--binlog-row-image=FULL',
          '--log-replica-updates=ON', '--binlog-expire-logs-seconds=14400', '--innodb-buffer-pool-size=1G',
          '--innodb-redo-log-capacity=1G', '--innodb-flush-log-at-trx-commit=1', '--sync-binlog=1']
SETUP = f"""
RESET BINARY LOGS AND GTIDS;
CREATE DATABASE verdandicdc;
CREATE USER 'repl'@'%' IDENTIFIED BY '{PW}';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%';
CREATE USER 'cdc'@'%' IDENTIFIED BY '{PW}';
GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO 'cdc'@'%';
GRANT SELECT ON verdandicdc.* TO 'cdc'@'%';
CREATE USER 'verdandi'@'%' IDENTIFIED BY '{PW}';
GRANT ALL ON verdandicdc.* TO 'verdandi'@'%';
CREATE TABLE verdandicdc.cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note varchar(4000) NOT NULL, ver bigint NOT NULL);
CREATE TABLE verdandicdc.cdc_audit(token varchar(64) PRIMARY KEY, ops int NOT NULL, created datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6));
SET SESSION cte_max_recursion_depth = {pe.ROWS + 1};
INSERT INTO verdandicdc.cdc_src
  WITH RECURSIVE g(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM g WHERE n < {pe.ROWS})
  SELECT n, (n * 7919) % 1000000007, CONCAT('p', LPAD(n, 190, '0')), 1 FROM g;
ANALYZE TABLE verdandicdc.cdc_src;
"""
TLS_HOSTS = 'VERDANDI_CDC_TEST_TLS_HOSTS=' + ','.join(n['name'] for n in NODES.values())
SAMPLE_QUERIES = {
    'status': "SELECT VARIABLE_NAME AS name, VARIABLE_VALUE AS value FROM performance_schema.global_status WHERE VARIABLE_NAME IN "
              "('Innodb_os_log_written','Innodb_os_log_fsyncs','Innodb_log_waits','Innodb_data_fsyncs','Innodb_data_writes',"
              "'Innodb_data_reads','Innodb_row_lock_waits','Innodb_row_lock_time','Innodb_buffer_pool_reads',"
              "'Innodb_buffer_pool_read_requests','Innodb_buffer_pool_wait_free','Binlog_cache_use','Binlog_cache_disk_use',"
              "'Threads_running','Threads_connected','Com_commit','Com_rollback','Bytes_sent')",
    'innodb': "SELECT NAME AS name, COUNT AS value FROM information_schema.INNODB_METRICS WHERE NAME IN "
              "('trx_rseg_history_len','lock_deadlocks','lock_timeouts')",
    'file_io': "SELECT EVENT_NAME AS name, COUNT_READ, COUNT_WRITE, COUNT_MISC, SUM_NUMBER_OF_BYTES_READ, SUM_NUMBER_OF_BYTES_WRITE, "
               "SUM_TIMER_READ, SUM_TIMER_WRITE, SUM_TIMER_MISC FROM performance_schema.file_summary_by_event_name WHERE EVENT_NAME IN "
               "('wait/io/file/sql/binlog','wait/io/file/sql/relaylog','wait/io/file/innodb/innodb_log_file',"
               "'wait/io/file/innodb/innodb_data_file')",
    'binlogs': 'SHOW BINARY LOGS',
    'dump_threads': "SELECT PROCESSLIST_ID AS id, PROCESSLIST_STATE AS state, PROCESSLIST_TIME AS seconds FROM performance_schema.threads "
                    "WHERE PROCESSLIST_COMMAND LIKE 'Binlog Dump%'",
    'replication': 'SELECT WORKER_ID, SERVICE_STATE, LAST_APPLIED_TRANSACTION, APPLYING_TRANSACTION, LAST_ERROR_NUMBER '
                   'FROM performance_schema.replication_applier_status_by_worker',
    'gtid': 'SELECT @@gtid_executed AS executed, @@gtid_purged AS purged, @@binlog_row_metadata AS row_metadata',
}
SAMPLE_FAST = {
    'waits': 'SELECT COMMAND AS command, STATE AS state, COUNT(*) AS n FROM performance_schema.processlist '
             'WHERE ID <> CONNECTION_ID() GROUP BY 1, 2',
}


def sql(node, text, check=True):
    # TCP to 127.0.0.1 so the entrypoint's temporary socket-only server is never used.
    r = subprocess.run(['docker', 'exec', '-i', NODES[node]['name'], 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-N', '-B'],
                       capture_output=True, text=True, input=text)
    if check and r.returncode:
        raise RuntimeError(f"{node}: {r.stderr.strip()}")
    return r.stdout.strip()


def wait(node, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        if pe.sh('docker', 'exec', NODES[node]['name'], 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-e', 'SELECT 1',
                 check=False).returncode == 0:
            return
        time.sleep(2)
    raise RuntimeError(f'{node} not ready')


def up():
    pe.sink_up()
    fresh = []
    for node, n in NODES.items():
        if not pe.exists(n['name']):
            pe.sh('docker', 'run', '-d', '--name', n['name'], '--network', pe.NET, '-p', f"127.0.0.1:{n['port']}:3306",
                  '--cpuset-cpus', n['cpus'], '--memory', n['mem'], '--memory-swap', n['mem'],
                  '-e', f'MYSQL_ROOT_PASSWORD={PW}', IMAGE, f"--server-id={n['id']}", *STATIC)
            fresh.append(node)
        else:
            pe.sh('docker', 'start', n['name'], check=False)  # a container stopped since an earlier run
    for node in NODES:
        wait(node)
    if 'source' in fresh:
        sql('source', SETUP)
    if 'replica' in fresh:
        sql('replica', f"""RESET BINARY LOGS AND GTIDS;
CHANGE REPLICATION SOURCE TO SOURCE_HOST='{NODES['source']['name']}', SOURCE_PORT=3306, SOURCE_USER='repl',
  SOURCE_PASSWORD='{PW}', SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1;
START REPLICA;""")
        caught_up()
    status()


def caught_up(timeout=1800):
    """Wait until the replica has applied everything the source has committed so far."""
    gtids = sql('source', 'SELECT @@gtid_executed').replace('\n', '')
    got = sql('replica', f"SELECT WAIT_FOR_EXECUTED_GTID_SET('{gtids}', {timeout})")
    if got != '0':
        raise RuntimeError(f'replica did not reach {gtids}')


def down():
    for n in NODES.values():
        pe.sh('docker', 'rm', '-f', '-v', n['name'], check=False)


def status():
    out = {}
    for node, n in NODES.items():
        if pe.exists(n['name']):
            info = json.loads(pe.sh('docker', 'inspect', n['name']).stdout)[0]
            out[node] = {'cpuset': info['HostConfig']['CpusetCpus'], 'memory': info['HostConfig']['Memory'],
                         'image': info['Config']['Image'],
                         'settings': sql(node, "SELECT CONCAT_WS(' ', @@binlog_format, @@binlog_row_metadata, @@binlog_row_image, "
                                               "@@binlog_expire_logs_seconds, @@sync_binlog, @@innodb_flush_log_at_trx_commit, "
                                               "@@innodb_buffer_pool_size, @@innodb_redo_log_capacity)"),
                         'rows': sql(node, 'SELECT COUNT(*) FROM verdandicdc.cdc_src')}
    if 'replica' in out:
        out['replica']['state'] = sql('replica', 'SELECT SERVICE_STATE FROM performance_schema.replication_applier_status')
    print(json.dumps(out, indent=2))
    return out


def condition(name):
    """C0: binlog_row_metadata=MINIMAL; C1: FULL. Runtime change on both nodes, then a binlog
    rotation so the new value applies to whole files (plan v2.1 §7)."""
    meta = {'C0': 'MINIMAL', 'C1': 'FULL'}[name]
    for node in NODES:
        sql(node, f"SET PERSIST binlog_row_metadata = '{meta}'; FLUSH BINARY LOGS;")
        got = sql(node, 'SELECT @@binlog_row_metadata')
        if got != meta:
            raise RuntimeError(f'{node}: binlog_row_metadata is {got}')
    pe.event(action='condition', engine='mysql', condition=name, binlog_row_metadata=meta)


def collector_start(cond, out, trace=False):
    node = {'C2': 'source', 'C3': 'replica'}[cond]
    if sql(node, 'SELECT @@binlog_row_metadata') != 'FULL':
        raise RuntimeError(f'{cond} needs C1 (binlog_row_metadata=FULL) on the {node}')
    host = NODES[node]['name']
    env = [TLS_HOSTS] + ([f'VERDANDI_CDC_TRACE=/out/trace-{cond}.jsonl'] if trace else [])
    return pe.collector_run(['capture-mysql', f'{host}:3306', 'cdc', PW,
                             f'cdc:{PW}@tcp({host}:3306)/verdandicdc?parseTime=true&loc=UTC&tls=skip-verify',
                             pe.SINK_DSN, pe.SLOT, str(1000 + NODES[node]['id']), '0'],
                            out, cond, env, nodes=NODES)


def collector_stop():
    pe.sh('docker', 'rm', '-f', pe.COLLECTOR, check=False)  # binlog capture keeps no server-side state
    pe.event(action='collector_stop', engine='mysql')


def between_blocks():
    """Same reset as PostgreSQL: no collector, empty sink, empty cdc_audit (replicated)."""
    collector_stop()
    pe.sink_reset()
    n = sql('source', 'SELECT COUNT(*) FROM verdandicdc.cdc_audit')
    sql('source', 'TRUNCATE TABLE verdandicdc.cdc_audit')
    caught_up(120)
    pe.event(action='between_blocks', engine='mysql', audit_rows_removed=int(n))


def sampler_start(out):
    targets = [{'name': node, 'driver': 'mysql', 'queries': SAMPLE_QUERIES, 'fast': SAMPLE_FAST,
                'dsn': f"root:{PW}@tcp({n['name']}:3306)/verdandicdc?tls=skip-verify"} for node, n in NODES.items()]
    pe.sampler_start(out, targets, NODES)


def load_dsn():
    return f"verdandi:{PW}@tcp({NODES['source']['name']}:3306)/verdandicdc?tls=skip-verify"


if __name__ == '__main__':
    actions = {'up': up, 'down': down, 'status': status, 'condition': condition, 'collector-start': collector_start,
               'collector-stop': collector_stop, 'between-blocks': between_blocks, 'sampler-start': sampler_start,
               'sampler-stop': pe.sampler_stop}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=list(actions))
    ap.add_argument('args', nargs='*')
    a = ap.parse_args()
    actions[a.action](*a.args)
