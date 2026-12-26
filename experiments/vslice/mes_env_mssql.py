"""MES-style source on SQL Server 2022 for step 7 (docs/DIRECTION-CORE-CLAIMS-20261112.md), the counterpart of mes_env.py
and mes_env_mysql.py (docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3, step 2).

Adds the database verdandimes to the SQL Server container of experiments/cdc/engine_mssql.py (start that first).
  python mes_env_mssql.py up [--lots N]   create database, tables, CDC and accounts; seed when empty (idempotent)
  python mes_env_mssql.py accounts         create or refresh the least-privilege accounts (also part of `up`)
  python mes_env_mssql.py status
Same tables and seed generator as PostgreSQL (verdandi-cdc mes-seed). The string columns are varchar under
Latin1_General_100_BIN2_UTF8: UTF-8 compared byte by byte, so the reconciler can order lot_id as the sink's C
collation does (src/cdc/reconcile_rules_mssql.go mssqlKeyCast). Timestamps are datetime2(6) in UTC. mes_audit is the
verification aid, one token per writer transaction.

CDC (a source configuration change the source DBA makes, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3.7) is
enabled on the database and on the four tables, with the gating role verdandi_cdc_reader; the capture job polls every
second. The recovery model is SIMPLE: the lab takes no log backups, and CDC holds the log until the capture job has
read it either way.

Least-privilege accounts of Verdandi on this source (the harness's writer stays on sa):
  verdandi_capture   the collector (src/intake-pg SqlServerMain): SELECT on the four tables, membership of
                     verdandi_cdc_reader (the change functions), SELECT on cdc.change_tables and
                     cdc.captured_columns (Debezium's metadata queries), VIEW DATABASE PERFORMANCE STATE
                     (sys.dm_cdc_log_scan_sessions: the end of the last transaction) and EXECUTE on the DBA's signed Agent status function
                     dbo.verdandi_agent_running (AGENT_STATUS); no VIEW SERVER STATE
  verdandi_reconcile the reconciler (verdandi-cdc reconcile, reconcile-source): SELECT on the three retained tables
                     only; sys.fn_cdc_get_max_lsn() needs only the public role
  verdandi_monitor   the Governor's capture metrics (step 6, src/capture_metrics_mssql.go): SELECT on the columns
                     capture_instance and start_lsn of cdc.change_tables (each capture instance's low-water mark);
                     no table privilege
SQL Server has no per-login session limit like MySQL's MAX_USER_CONNECTIONS; how to bound the accounts' sessions is
settled with the least-privilege check (step 6).
"""
import argparse, os, subprocess, sys, time
from pathlib import Path

NAME, PORT = 'verdandi-cdc-mssql', 58130
DB = 'verdandimes'
SA_PW = 'Verdandi-cdc-only1'  # local test fixture (engine_mssql.py), not a production credential
PW = 'Verdandi-cdc-only1'     # the Verdandi accounts' password, same fixture
DSN = f'sqlserver://sa:{SA_PW}@127.0.0.1:{PORT}?database={DB}&encrypt=disable'
BIN = Path(os.environ.get('VERDANDI_CDC_BIN') or Path(__file__).resolve().parents[1] / 'cdc' / 'verdandi-cdc.exe')
SQLCMD = ['/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost', '-U', 'sa', '-P', SA_PW, '-h', '-1', '-W', '-b']
COLL = 'Latin1_General_100_BIN2_UTF8'
TABLES = ('lot', 'inspection', 'defect', 'mes_audit')
SCHEMA = f"""
IF DB_ID('{DB}') IS NULL CREATE DATABASE {DB};
GO
ALTER DATABASE {DB} SET RECOVERY SIMPLE;
GO
USE {DB};
IF OBJECT_ID('dbo.lot') IS NULL CREATE TABLE dbo.lot(lot_id varchar(16) COLLATE {COLL} PRIMARY KEY,
  product varchar(16) COLLATE {COLL} NOT NULL, line varchar(16) COLLATE {COLL} NOT NULL, started_at datetime2(6) NOT NULL,
  state varchar(8) COLLATE {COLL} NOT NULL);
IF OBJECT_ID('dbo.inspection') IS NULL CREATE TABLE dbo.inspection(insp_id bigint PRIMARY KEY,
  lot_id varchar(16) COLLATE {COLL} NOT NULL, station varchar(16) COLLATE {COLL} NOT NULL, measured_at datetime2(6) NOT NULL,
  value float NOT NULL, result varchar(8) COLLATE {COLL} NOT NULL);
IF OBJECT_ID('dbo.defect') IS NULL CREATE TABLE dbo.defect(defect_id bigint PRIMARY KEY,
  lot_id varchar(16) COLLATE {COLL} NOT NULL, station varchar(16) COLLATE {COLL} NOT NULL, code varchar(8) COLLATE {COLL} NOT NULL,
  qty int NOT NULL);
IF OBJECT_ID('dbo.mes_audit') IS NULL CREATE TABLE dbo.mes_audit(token varchar(64) COLLATE {COLL} PRIMARY KEY, ops int NOT NULL,
  created datetime2(6) NOT NULL DEFAULT SYSUTCDATETIME());
IF DATABASE_PRINCIPAL_ID('verdandi_cdc_reader') IS NULL CREATE ROLE verdandi_cdc_reader;
IF (SELECT is_cdc_enabled FROM sys.databases WHERE name = DB_NAME()) = 0 EXEC sys.sp_cdc_enable_db;
GO
""" + ''.join(f"""
IF NOT EXISTS (SELECT 1 FROM cdc.change_tables WHERE source_object_id = OBJECT_ID('dbo.{t}'))
  EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'{t}', @role_name = N'verdandi_cdc_reader';
""" for t in TABLES) + """
EXEC sys.sp_cdc_change_job @job_type = N'capture', @pollinginterval = 1;
GO
"""
# The SQL Server Agent status check of the collector (owner decision 2, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §7):
# a function the source DBA creates and signs with a certificate whose login in master holds VIEW SERVER STATE, so the
# capture account itself gets EXECUTE on the function and no instance-wide permission (module signing; the
# certificate's public key is copied to master). WITH INLINE = OFF keeps the function a module (an inlined scalar
# function would run without the signature). CREATE OR ALTER drops a signature, so the function is signed again, and
# with a new certificate each run: after signing, the private key is removed (ALTER CERTIFICATE ... REMOVE PRIVATE KEY),
# so nothing else can be signed with it, and a later signature needs a new key. The old certificate's login and copy
# in master go first (a login before its certificate), then the old certificate in the database (its signature
# already dropped by CREATE OR ALTER).
CERT, CERT_LOGIN = 'verdandi_agent_status_cert', 'verdandi_agent_status_login'
AGENT_FUNCTION = 'dbo.verdandi_agent_running'
AGENT_QUERY = f'SELECT #db.{AGENT_FUNCTION}()'  # database.sqlserver.agent.status.query (#db: [database])
AGENT_STATUS = f"""
USE {DB};
GO
CREATE OR ALTER FUNCTION {AGENT_FUNCTION}() RETURNS int WITH INLINE = OFF AS
BEGIN
  RETURN (SELECT TOP (1) CASE WHEN status = 4 THEN 1 ELSE 0 END FROM sys.dm_server_services
          WHERE servicename LIKE N'SQL Server Agent (%');
END;
GO
EXEC(N'USE master; IF SUSER_ID(''{CERT_LOGIN}'') IS NOT NULL DROP LOGIN {CERT_LOGIN};
  IF CERT_ID(''{CERT}'') IS NOT NULL DROP CERTIFICATE {CERT};');
IF CERT_ID('{CERT}') IS NOT NULL DROP CERTIFICATE {CERT};
CREATE CERTIFICATE {CERT} ENCRYPTION BY PASSWORD = '{PW}'
  WITH SUBJECT = 'Verdandi SQL Server Agent status check', EXPIRY_DATE = '2036-01-01';
ADD SIGNATURE TO {AGENT_FUNCTION} BY CERTIFICATE {CERT} WITH PASSWORD = '{PW}';
GRANT EXECUTE ON {AGENT_FUNCTION} TO verdandi_capture;
DECLARE @pub nvarchar(max) = CONVERT(nvarchar(max), CERTENCODED(CERT_ID('{CERT}')), 1);
EXEC(N'USE master; CREATE CERTIFICATE {CERT} FROM BINARY = ' + @pub + N';
  CREATE LOGIN {CERT_LOGIN} FROM CERTIFICATE {CERT};
  GRANT VIEW SERVER STATE TO {CERT_LOGIN};');
ALTER CERTIFICATE {CERT} REMOVE PRIVATE KEY;
GO
"""
ACCOUNTS = ''.join(f"""
IF SUSER_ID('{a}') IS NULL CREATE LOGIN {a} WITH PASSWORD = '{PW}', CHECK_POLICY = OFF, DEFAULT_DATABASE = {DB};
ALTER LOGIN {a} WITH PASSWORD = '{PW}';
""" for a in ('verdandi_capture', 'verdandi_reconcile', 'verdandi_monitor')) + f"""
GO
USE {DB};
""" + ''.join(f"""
IF DATABASE_PRINCIPAL_ID('{a}') IS NULL CREATE USER {a} FOR LOGIN {a};
""" for a in ('verdandi_capture', 'verdandi_reconcile', 'verdandi_monitor')) + """
-- Start from no table privilege, then grant exactly what each account needs.
""" + ''.join(f"""
REVOKE SELECT ON dbo.{t} FROM verdandi_capture, verdandi_reconcile, verdandi_monitor;
""" for t in TABLES) + ''.join(f"""
GRANT SELECT ON dbo.{t} TO verdandi_capture;
""" for t in TABLES) + ''.join(f"""
GRANT SELECT ON dbo.{t} TO verdandi_reconcile;
""" for t in TABLES[:3]) + """
IF IS_ROLEMEMBER('verdandi_cdc_reader', 'verdandi_capture') = 0 ALTER ROLE verdandi_cdc_reader ADD MEMBER verdandi_capture;
-- Debezium's capture-instance and column metadata (the change rows themselves come through the gating role's
-- cdc.fn_cdc_get_all_changes_* functions, data.query.mode=function in SqlServerMain).
GRANT SELECT ON cdc.change_tables TO verdandi_capture;
GRANT SELECT ON cdc.captured_columns TO verdandi_capture;
-- sys.dm_cdc_log_scan_sessions, from which Debezium learns that the last transaction before an idle stretch ended
-- (database scope; SQL Server 2022 splits it from VIEW DATABASE STATE).
GRANT VIEW DATABASE PERFORMANCE STATE TO verdandi_capture;
-- The capture metrics' low-water marks (sys.fn_cdc_get_min_lsn answers 0 without SELECT on the captured columns).
GRANT SELECT ON cdc.change_tables (capture_instance, start_lsn) TO verdandi_monitor;
GO
""" + AGENT_STATUS


def sql(text, db='master'):
    r = subprocess.run(['docker', 'exec', '-i', NAME, *SQLCMD, '-d', db], input=text, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'{NAME}: {r.stdout.strip()} {r.stderr.strip()}')
    return r.stdout.strip()


def accounts():
    sql(ACCOUNTS)
    print('accounts: verdandi_capture, verdandi_reconcile, verdandi_monitor on', NAME)


def up(lots):
    sql(SCHEMA)
    # The polling interval applies when the capture job restarts (engine_mssql.py does the same for verdandicdc).
    time.sleep(5)
    sql("EXEC sys.sp_cdc_stop_job @job_type = N'capture';", db=DB)
    time.sleep(5)
    sql("EXEC sys.sp_cdc_start_job @job_type = N'capture';", db=DB)
    accounts()
    if sql('SET NOCOUNT ON; SELECT count(*) FROM dbo.lot', db=DB) == '0':
        r = subprocess.run([str(BIN), 'mes-seed', DSN, str(lots), '1'], capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        print(r.stdout.strip())
    status()


def cleanup_now():
    """The CDC cleanup up to the current maximum LSN on every capture instance of the database, now: what the cleanup
    job does once the retention has passed (sys.sp_cdc_cleanup_change_table moves the low-water mark and removes the
    change rows below it, whatever a reader has read). Returns the new low-water marks."""
    sql("""SET NOCOUNT ON;
DECLARE @lsn binary(10) = sys.fn_cdc_get_max_lsn(), @ci sysname;
DECLARE c CURSOR LOCAL FAST_FORWARD FOR SELECT capture_instance FROM cdc.change_tables;
OPEN c; FETCH NEXT FROM c INTO @ci;
WHILE @@FETCH_STATUS = 0 BEGIN
  EXEC sys.sp_cdc_cleanup_change_table @capture_instance = @ci, @low_water_mark = @lsn, @threshold = 1000000;
  FETCH NEXT FROM c INTO @ci;
END;""", db=DB)
    return sql("SET NOCOUNT ON; SELECT capture_instance + '=' + CONVERT(varchar(22), sys.fn_cdc_get_min_lsn(capture_instance), 1) "
               "FROM cdc.change_tables ORDER BY capture_instance", db=DB).split()


def status():
    print(sql("SET NOCOUNT ON; SELECT CONCAT('lot=', (SELECT count(*) FROM dbo.lot), ' inspection=', (SELECT count(*) FROM dbo.inspection),"
              " ' defect=', (SELECT count(*) FROM dbo.defect), ' audit=', (SELECT count(*) FROM dbo.mes_audit),"
              " ' cdc_tables=', (SELECT count(*) FROM cdc.change_tables), ' max_lsn=', CONVERT(varchar(22), sys.fn_cdc_get_max_lsn(), 1))",
              db=DB))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('action', choices=['up', 'accounts', 'status'])
    p.add_argument('--lots', type=int, default=50000)
    a = p.parse_args()
    {'up': lambda: up(a.lots), 'accounts': accounts, 'status': status}[a.action]()
