"""SQL Server 2022 (Developer edition, EULA accepted for testing) for verdandi-cdc, and the
cdc_matrix adapter.

  python engine_mssql.py up | down | status

CDC needs SQL Server Agent: the capture job reads the log into cdc.* change tables and
the cleanup job removes rows past retention. Enabling CDC creates those jobs and tables
on the source: this is the L2 (source configuration change) level.
"""
import subprocess, sys, time

NET = 'eidos-cdc-20261020'
IMAGE = 'mcr.microsoft.com/mssql/server:2022-latest'
NAME, PORT = 'verdandi-cdc-mssql', 58130
SA_PW = 'Verdandi-cdc-only1'  # local test fixture (SQL Server password policy needs this shape)
SQLCMD = ['/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost', '-U', 'sa', '-P', SA_PW, '-h', '-1', '-W', '-b']
SETUP = f"""
CREATE DATABASE verdandicdc;
GO
USE verdandicdc;
CREATE LOGIN verdandi WITH PASSWORD = '{SA_PW}', CHECK_POLICY = OFF;
CREATE USER verdandi FOR LOGIN verdandi;
ALTER ROLE db_owner ADD MEMBER verdandi;
CREATE TABLE dbo.cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note nvarchar(4000) NOT NULL, ver bigint NOT NULL);
CREATE TABLE dbo.cdc_audit(token varchar(64) PRIMARY KEY, ops int NOT NULL, created datetime2(6) NOT NULL DEFAULT SYSUTCDATETIME());
EXEC sys.sp_cdc_enable_db;
EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'cdc_src', @role_name = NULL;
EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'cdc_audit', @role_name = NULL;
EXEC sys.sp_cdc_change_job @job_type = N'capture', @pollinginterval = 1;
GO
"""
# The polling interval applies when the capture job restarts; restarting it inside the
# setup batch races the job's own first start, so up() restarts it after a pause.


def sh(*cmd, check=True, input=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, input=input)


def sql(text, db='verdandicdc', check=True):
    r = sh('docker', 'exec', '-i', NAME, *SQLCMD, '-d', db, input=text, check=False)
    if check and r.returncode:
        raise RuntimeError(f'{NAME}: {r.stdout.strip()} {r.stderr.strip()}')
    return r.stdout.strip()


def exists():
    return sh('docker', 'inspect', NAME, check=False).returncode == 0


def up():
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    fresh = not exists()
    if fresh:
        sh('docker', 'run', '-d', '--name', NAME, '--network', NET, '-p', f'127.0.0.1:{PORT}:1433', '--cpus', '2',
           '--memory', '2560m', '-e', 'ACCEPT_EULA=Y', '-e', 'MSSQL_PID=Developer', '-e', f'MSSQL_SA_PASSWORD={SA_PW}',
           '-e', 'MSSQL_AGENT_ENABLED=true', IMAGE)
    end = time.time() + 240
    while sh('docker', 'exec', NAME, *SQLCMD, '-Q', 'SELECT 1', check=False).returncode:
        if time.time() > end:
            raise RuntimeError('SQL Server not ready')
        time.sleep(3)
    # CDC registers its capture/cleanup jobs with SQL Server Agent; enabling CDC while the
    # Agent is still starting fails with error 14258, so wait for it first.
    while 'Running' not in sql("SELECT status_desc FROM sys.dm_server_services WHERE servicename LIKE 'SQL Server Agent%'", db='master', check=False):
        if time.time() > end:
            raise RuntimeError('SQL Server Agent not running')
        time.sleep(3)
    if fresh:
        sql(SETUP, db='master')
        time.sleep(5)
        sql("EXEC sys.sp_cdc_stop_job @job_type = N'capture';")
        time.sleep(5)
        sql("EXEC sys.sp_cdc_start_job @job_type = N'capture';")
    status()


def down():
    sh('docker', 'rm', '-f', '-v', NAME, check=False)


def status():
    print(NAME, PORT, sql("SELECT CONCAT(is_cdc_enabled, ' ', (SELECT COUNT(*) FROM cdc.change_tables)) FROM sys.databases WHERE name='verdandicdc'", check=False))
    print(sql("SELECT CONCAT(job_type, ' poll=', pollinginterval, ' retention_min=', retention) FROM msdb.dbo.cdc_jobs", check=False))


class MSSQL:
    """SQL Server CDC change-table polling on the source (no readable secondary here)."""
    name, nodes, sink_db = 'mssql', {'primary': PORT}, 'verdandisink_mssql'
    writer_dsn = verify_dsn = f'sqlserver://verdandi:{SA_PW}@127.0.0.1:{PORT}?database=verdandicdc&encrypt=disable'

    def capture_cmd(self, node, slot, sink):
        return ['capture-mssql', self.writer_dsn, sink, slot, '0']

    def reset(self, node, slot):
        pass  # change-table polling keeps no server-side subscriber state

    cleanup = reset

    def lag(self, node, slot):
        return None

    def stall_until_lost(self, node, slot, lags):
        # Retention cleanup past the stopped reader's position is the gap.
        time.sleep(8)  # writer commits past the stopped reader; capture job (1 s poll) catches up
        out = sql("""DECLARE @l binary(10) = sys.fn_cdc_get_max_lsn();
EXEC sys.sp_cdc_cleanup_change_table @capture_instance = N'dbo_cdc_src', @low_water_mark = @l, @threshold = 1000000;
EXEC sys.sp_cdc_cleanup_change_table @capture_instance = N'dbo_cdc_audit', @low_water_mark = @l, @threshold = 1000000;
SELECT CONVERT(varchar(40), @l, 1);""")
        return {'retention_status': 'cleaned', 'low_water_mark': out.splitlines()[-1] if out else None}


ENGINE = MSSQL

if __name__ == '__main__':
    {'up': up, 'down': down, 'status': status}[sys.argv[1]]()
