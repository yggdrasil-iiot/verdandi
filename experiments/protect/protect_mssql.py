"""Source-protection environment for SQL Server 2022 (plan v2 / v2.1). Developer edition, EULA
accepted for testing.

  python protect_mssql.py up | down | status | condition C0|C1b
  python protect_mssql.py collector-start C2 OUT | collector-stop | between-blocks | sampler-start OUT

One instance, no readable secondary, so no C3. C0 has CDC off; C1b has CDC enabled on the
database and both tables, which includes the capture and cleanup Agent jobs (plan v2.1 §7). C2 adds
the change-table polling collector. Recovery model SIMPLE; data and log files are presized so
autogrowth does not land inside a block; CDC retention 60 min with cleanup every 15 min (§6, a
test-scale setting: the defaults are 4,320 min and once a day).
"""
import argparse, json, subprocess, time

import protect_env as pe

IMAGE = 'mcr.microsoft.com/mssql/server@sha256:cf8f0ab2ebe61feec2eed2629061a07d247f791c2a8ddda74a4ac9f06a291718'
NAME, PORT = 'verdandi-prot-mssql', 58230
NODES = {'primary': {'name': NAME}}
SA_PW = 'Verdandi-prot-only1'  # local test fixture (SQL Server password policy needs this shape)
SQLCMD = ['/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost', '-U', 'sa', '-P', SA_PW, '-h', '-1', '-W', '-b']
MAX_SERVER_MEMORY_MB = 1536  # [제안값] inside a 2.5 GB container
RETENTION_MIN, CLEANUP_EVERY_MIN = 60, 15  # [제안값] plan v2.1 §6
SETUP = f"""
CREATE DATABASE verdandicdc
  ON (NAME = verdandicdc, FILENAME = '/var/opt/mssql/data/verdandicdc.mdf', SIZE = 2GB, FILEGROWTH = 256MB)
  LOG ON (NAME = verdandicdc_log, FILENAME = '/var/opt/mssql/data/verdandicdc_log.ldf', SIZE = 4GB, FILEGROWTH = 512MB);
ALTER DATABASE verdandicdc SET RECOVERY SIMPLE;
EXEC sp_configure 'show advanced options', 1; RECONFIGURE;
EXEC sp_configure 'max server memory (MB)', {MAX_SERVER_MEMORY_MB}; RECONFIGURE;
GO
USE verdandicdc;
CREATE LOGIN verdandi WITH PASSWORD = '{SA_PW}', CHECK_POLICY = OFF;
CREATE USER verdandi FOR LOGIN verdandi;
ALTER ROLE db_owner ADD MEMBER verdandi;
CREATE TABLE dbo.cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note nvarchar(4000) NOT NULL, ver bigint NOT NULL);
CREATE TABLE dbo.cdc_audit(token varchar(64) PRIMARY KEY, ops int NOT NULL, created datetime2(6) NOT NULL DEFAULT SYSUTCDATETIME());
WITH g AS (SELECT TOP ({pe.ROWS}) CAST(ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS bigint) AS n
           FROM sys.all_objects a CROSS JOIN sys.all_objects b CROSS JOIN sys.all_objects c)
INSERT INTO dbo.cdc_src WITH (TABLOCK) SELECT n, (n * 7919) % 1000000007, 'p' + RIGHT(REPLICATE('0', 190) + CAST(n AS varchar(20)), 190), 1 FROM g;
UPDATE STATISTICS dbo.cdc_src WITH FULLSCAN;
CHECKPOINT;
GO
"""
ENABLE = f"""
EXEC sys.sp_cdc_enable_db;
EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'cdc_src', @role_name = NULL;
EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'cdc_audit', @role_name = NULL;
EXEC sys.sp_cdc_change_job @job_type = N'cleanup', @retention = {RETENTION_MIN};
DECLARE @s int = (SELECT js.schedule_id FROM msdb.dbo.sysjobschedules js JOIN msdb.dbo.sysjobs j ON j.job_id = js.job_id
                  WHERE j.name = N'cdc.verdandicdc_cleanup');
EXEC msdb.dbo.sp_update_schedule @schedule_id = @s, @freq_type = 4, @freq_interval = 1,
  @freq_subday_type = 4, @freq_subday_interval = {CLEANUP_EVERY_MIN};
"""
SAMPLE_QUERIES = {
    'waits': "SELECT wait_type, waiting_tasks_count, wait_time_ms, signal_wait_time_ms FROM sys.dm_os_wait_stats WHERE wait_type IN "
             "('WRITELOG','LOGBUFFER','LCK_M_S','LCK_M_U','LCK_M_X','LCK_M_IX','LCK_M_SCH_S','LCK_M_SCH_M','PAGEIOLATCH_SH',"
             "'PAGEIOLATCH_EX','PAGELATCH_EX','PAGELATCH_SH','SOS_SCHEDULER_YIELD','ASYNC_IO_COMPLETION','IO_COMPLETION')",
    'counters': "SELECT RTRIM(object_name) AS obj, RTRIM(counter_name) AS counter, RTRIM(instance_name) AS inst, cntr_value "
                "FROM sys.dm_os_performance_counters WHERE counter_name IN ('Transactions/sec','Log Flushes/sec',"
                "'Log Bytes Flushed/sec','Log Flush Wait Time','Lock Waits/sec','Number of Deadlocks/sec','Page reads/sec',"
                "'Page writes/sec','Checkpoint pages/sec') AND RTRIM(instance_name) IN ('', 'verdandicdc', '_Total')",
    'log': 'SELECT total_log_size_in_bytes, used_log_space_in_bytes FROM sys.dm_db_log_space_usage',
    'database': "SELECT log_reuse_wait_desc, recovery_model_desc, is_cdc_enabled FROM sys.databases WHERE name = 'verdandicdc'",
    'io': "SELECT file_id, num_of_reads, num_of_bytes_read, io_stall_read_ms, num_of_writes, num_of_bytes_written, "
          "io_stall_write_ms FROM sys.dm_io_virtual_file_stats(DB_ID('verdandicdc'), NULL)",
    'cdc_scan': 'SELECT TOP 1 session_id, start_time, end_time, duration, scan_phase, tran_count, command_count, latency, '
                'empty_scan_count, error_count FROM sys.dm_cdc_log_scan_sessions ORDER BY session_id DESC',
    'cdc_errors': 'SELECT COUNT(*) AS n FROM sys.dm_cdc_errors',
    'table_rows': 'SELECT SCHEMA_NAME(t.schema_id) + \'.\' + t.name AS tbl, SUM(p.rows) AS row_count FROM sys.partitions p '
                  'JOIN sys.tables t ON t.object_id = p.object_id WHERE p.index_id IN (0, 1) GROUP BY t.schema_id, t.name',
    'jobs': 'SELECT j.name, a.start_execution_date, a.stop_execution_date FROM msdb.dbo.sysjobactivity a '
            'JOIN msdb.dbo.sysjobs j ON j.job_id = a.job_id WHERE a.session_id = (SELECT MAX(session_id) FROM msdb.dbo.syssessions)',
}
SAMPLE_FAST = {
    'requests': 'SELECT wait_type, status, command, COUNT(*) AS n FROM sys.dm_exec_requests '
                'WHERE session_id <> @@SPID AND session_id > 50 GROUP BY wait_type, status, command',
}


def sql(text, db='verdandicdc', check=True):
    # NOCOUNT keeps "(n rows affected)" out of values the harness compares.
    r = subprocess.run(['docker', 'exec', '-i', NAME, *SQLCMD, '-d', db], capture_output=True, text=True,
                       input='SET NOCOUNT ON;\n' + text)
    if check and r.returncode:
        raise RuntimeError(f'{NAME}: {r.stdout.strip()} {r.stderr.strip()}')
    return r.stdout.strip()


def up():
    pe.sink_up()
    fresh = not pe.exists(NAME)
    if fresh:
        pe.sh('docker', 'run', '-d', '--name', NAME, '--network', pe.NET, '-p', f'127.0.0.1:{PORT}:1433',
              '--cpuset-cpus', pe.CPUSET['source'], '--memory', '2560m', '--memory-swap', '2560m',
              '-e', 'ACCEPT_EULA=Y', '-e', 'MSSQL_PID=Developer', '-e', f'MSSQL_SA_PASSWORD={SA_PW}',
              '-e', 'MSSQL_AGENT_ENABLED=true', IMAGE)
    else:
        pe.sh('docker', 'start', NAME, check=False)  # a container stopped since an earlier run
    end = time.time() + 300
    while pe.sh('docker', 'exec', NAME, *SQLCMD, '-Q', 'SELECT 1', check=False).returncode:
        if time.time() > end:
            raise RuntimeError('SQL Server not ready')
        time.sleep(3)
    # CDC registers its jobs with SQL Server Agent; enabling CDC while the Agent is starting
    # fails with error 14258.
    while 'Running' not in sql("SELECT status_desc FROM sys.dm_server_services WHERE servicename LIKE 'SQL Server Agent%'",
                               db='master', check=False):
        if time.time() > end:
            raise RuntimeError('SQL Server Agent not running')
        time.sleep(3)
    if fresh:
        sql(SETUP, db='master')
    status()


def down():
    pe.sh('docker', 'rm', '-f', '-v', NAME, check=False)


def cdc_enabled():
    return sql("SELECT is_cdc_enabled FROM sys.databases WHERE name = 'verdandicdc'") == '1'


def status():
    info = json.loads(pe.sh('docker', 'inspect', NAME).stdout)[0]
    out = {'cpuset': info['HostConfig']['CpusetCpus'], 'memory': info['HostConfig']['Memory'], 'image': info['Config']['Image'],
           'database': sql("SELECT CONCAT(recovery_model_desc, ' cdc=', is_cdc_enabled) FROM sys.databases WHERE name = 'verdandicdc'"),
           'files': sql("SELECT CONCAT(name, ':', size / 128, 'MB growth=', growth / 128, 'MB') FROM sys.database_files"),
           'rows': sql('SELECT COUNT(*) FROM dbo.cdc_src')}
    if cdc_enabled():
        out['jobs'] = sql("SELECT CONCAT(job_type, ' poll=', pollinginterval, ' retention_min=', retention) FROM msdb.dbo.cdc_jobs")
        out['cleanup_schedule'] = sql("SELECT CONCAT('every ', s.freq_subday_interval, ' type=', s.freq_subday_type) "
                                      "FROM msdb.dbo.sysschedules s JOIN msdb.dbo.sysjobschedules js ON js.schedule_id = s.schedule_id "
                                      "JOIN msdb.dbo.sysjobs j ON j.job_id = js.job_id WHERE j.name = N'cdc.verdandicdc_cleanup'")
    print(json.dumps(out, indent=2))
    return out


def condition(name):
    """C0: CDC disabled (jobs and change tables dropped). C1b: CDC enabled with both jobs, entered
    only once the capture job has scanned past a marker written after enabling (plan v2.1 §7)."""
    if name == 'C0':
        if cdc_enabled():
            sql('EXEC sys.sp_cdc_disable_db;')
    elif name == 'C1b':
        if not cdc_enabled():
            sql(ENABLE)
        settle()  # the readiness marker must not stay in cdc_audit (review of v4, 2026-10-27)
    else:
        raise ValueError(name)
    pe.event(action='condition', engine='mssql', condition=name, cdc=cdc_enabled())


def capture_caught_up(timeout=300):
    """Wait until the capture job has scanned past a marker row written now."""
    mark = f'ready-{time.time_ns()}'
    sql(f"INSERT INTO dbo.cdc_audit(token, ops) VALUES ('{mark}', 0);")
    end = time.time() + timeout
    while sql(f"SELECT COUNT(*) FROM cdc.dbo_cdc_audit_CT WHERE token = '{mark}'") != '1':
        if time.time() > end:
            raise RuntimeError('capture job did not reach the marker')
        time.sleep(1)
    return mark


def settle(timeout=300):
    """capture_caught_up, then delete its marker and wait until the capture job has also seen that
    deletion, so cdc_audit is empty and nothing of the reset is still to be captured."""
    mark = capture_caught_up(timeout)
    sql(f"DELETE FROM dbo.cdc_audit WHERE token = '{mark}';")
    end = time.time() + timeout
    while sql(f"SELECT COUNT(*) FROM cdc.dbo_cdc_audit_CT WHERE token = '{mark}' AND __$operation = 1") != '1':
        if time.time() > end:
            raise RuntimeError('capture job did not reach the marker deletion')
        time.sleep(1)


def collector_start(cond, out, trace=False):
    if cond != 'C2':
        raise ValueError('SQL Server has C2 only (no readable secondary)')
    if not cdc_enabled():
        raise RuntimeError('C2 needs C1b (CDC enabled)')
    env = [f'VERDANDI_CDC_TRACE=/out/trace-{cond}.jsonl'] if trace else []
    return pe.collector_run(['capture-mssql', f'sqlserver://verdandi:{SA_PW}@{NAME}:1433?database=verdandicdc&encrypt=disable',
                             pe.SINK_DSN, pe.SLOT, '0'], out, cond, env, nodes=NODES)


def collector_stop():
    pe.sh('docker', 'rm', '-f', pe.COLLECTOR, check=False)  # change-table polling keeps no server-side state
    pe.event(action='collector_stop', engine='mssql')


def between_blocks():
    """No collector, empty sink, empty cdc_audit. DELETE, not TRUNCATE: a CDC-enabled table cannot
    be truncated, and the same statement is used in every condition."""
    collector_stop()
    pe.sink_reset()
    n = sql('DECLARE @n int = (SELECT COUNT(*) FROM dbo.cdc_audit); DELETE FROM dbo.cdc_audit; SELECT @n;')
    if cdc_enabled():
        # The DELETE is itself captured; let the capture job finish it here, not in the next block.
        settle()
    pe.event(action='between_blocks', engine='mssql', audit_rows_removed=int(n.split()[-1]))


def sampler_start(out):
    pe.sampler_start(out, [{'name': 'primary', 'driver': 'sqlserver', 'queries': SAMPLE_QUERIES, 'fast': SAMPLE_FAST,
                            'dsn': f'sqlserver://sa:{SA_PW}@{NAME}:1433?database=verdandicdc&encrypt=disable'}], NODES)


def load_dsn():
    return f'sqlserver://verdandi:{SA_PW}@{NAME}:1433?database=verdandicdc&encrypt=disable'


if __name__ == '__main__':
    actions = {'up': up, 'down': down, 'status': status, 'condition': condition, 'collector-start': collector_start,
               'collector-stop': collector_stop, 'between-blocks': between_blocks, 'sampler-start': sampler_start,
               'sampler-stop': pe.sampler_stop}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=list(actions))
    ap.add_argument('args', nargs='*')
    a = ap.parse_args()
    actions[a.action](*a.args)
