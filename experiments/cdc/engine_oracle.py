"""Oracle Database 23ai Free (gvenzl/oracle-free) for verdandi-cdc, and the cdc_matrix adapter.

  python engine_oracle.py up | down | status

LogMiner needs ARCHIVELOG mode (a restart into MOUNT), database-level minimal
supplemental logging, and table-level ALL COLUMNS logging for full row images: this is
the L2 (source configuration change) level. Capture uses the common user C##CDC from the
CDB root; the application schema VERDANDI lives in FREEPDB1.
"""
import subprocess, sys, time
from urllib.parse import quote

NET = 'eidos-cdc-20261020'
IMAGE = 'gvenzl/oracle-free:23-slim'
NAME, PORT = 'verdandi-cdc-oracle', 58140
PW = 'verdandi-cdc-only'  # local test fixture
CDB_SETUP = f"""
WHENEVER SQLERROR EXIT FAILURE
HOST mkdir -p /opt/oracle/oradata/FRA
ALTER SYSTEM SET db_recovery_file_dest_size = 8G SCOPE = BOTH;
ALTER SYSTEM SET db_recovery_file_dest = '/opt/oracle/oradata/FRA' SCOPE = BOTH;
SHUTDOWN IMMEDIATE
STARTUP MOUNT
ALTER DATABASE ARCHIVELOG;
ALTER DATABASE OPEN;
ALTER PLUGGABLE DATABASE ALL OPEN;
ALTER PLUGGABLE DATABASE ALL SAVE STATE;
ALTER DATABASE ADD SUPPLEMENTAL LOG DATA;
CREATE USER c##cdc IDENTIFIED BY "{PW}" CONTAINER = ALL;
GRANT CREATE SESSION, SET CONTAINER, LOGMINING, SELECT ANY TRANSACTION, SELECT ANY DICTIONARY,
  FLASHBACK ANY TABLE, SELECT ANY TABLE, EXECUTE_CATALOG_ROLE TO c##cdc CONTAINER = ALL;
GRANT EXECUTE ON DBMS_LOGMNR TO c##cdc CONTAINER = ALL;
-- Without this a common user sees only CDB$ROOT rows in V$TRANSACTION, so open PDB
-- transactions are invisible and mining windows cut through them.
ALTER USER c##cdc SET CONTAINER_DATA = ALL CONTAINER = CURRENT;
ALTER SESSION SET CONTAINER = FREEPDB1;
CREATE TABLE verdandi.cdc_src(id NUMBER(19) PRIMARY KEY, val NUMBER(19) NOT NULL, note VARCHAR2(4000) NOT NULL, ver NUMBER(19) NOT NULL);
CREATE TABLE verdandi.cdc_audit(token VARCHAR2(64) PRIMARY KEY, ops NUMBER(10) NOT NULL,
  created TIMESTAMP(6) DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL);
ALTER TABLE verdandi.cdc_src ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;
ALTER TABLE verdandi.cdc_audit ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;
EXIT
"""


def sh(*cmd, check=True, input=None, timeout=900):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, input=input, timeout=timeout)


def sysdba(text, check=True):
    r = sh('docker', 'exec', '-i', NAME, 'sqlplus', '-s', '/', 'as', 'sysdba', input=text, check=False)
    if check and (r.returncode or 'ORA-' in r.stdout):
        raise RuntimeError(f'{NAME}: {r.stdout[-2000:]} {r.stderr[-500:]}')
    return r.stdout.strip()


def exists():
    return sh('docker', 'inspect', NAME, check=False).returncode == 0


def up():
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    fresh = not exists()
    if fresh:
        sh('docker', 'run', '-d', '--name', NAME, '--network', NET, '-p', f'127.0.0.1:{PORT}:1521', '--cpus', '2',
           '--memory', '3g', '-e', f'ORACLE_PASSWORD={PW}', '-e', 'APP_USER=verdandi', '-e', f'APP_USER_PASSWORD={PW}', IMAGE)
    end = time.time() + 600
    while 'DATABASE IS READY TO USE' not in sh('docker', 'logs', NAME, check=False).stdout:
        if time.time() > end:
            raise RuntimeError('Oracle not ready')
        time.sleep(5)
    if fresh:
        sysdba(CDB_SETUP)
    status()


def down():
    sh('docker', 'rm', '-f', '-v', NAME, check=False)


def status():
    print(NAME, PORT, sysdba("SET HEADING OFF FEEDBACK OFF\nSELECT log_mode||' suppl_min='||supplemental_log_data_min FROM v$database;", check=False))


class Oracle:
    """Oracle LogMiner over archived and online redo, from the CDB root."""
    name, nodes, sink_db = 'oracle', {'primary': PORT}, 'verdandisink_oracle'
    writer_dsn = verify_dsn = f'oracle://verdandi:{quote(PW)}@127.0.0.1:{PORT}/FREEPDB1'

    def capture_cmd(self, node, slot, sink):
        user = quote('c##cdc', safe='')
        return ['capture-oracle', f'oracle://{user}:{quote(PW)}@127.0.0.1:{PORT}/FREE',
                f'oracle://{user}:{quote(PW)}@127.0.0.1:{PORT}/FREEPDB1', sink, slot, '0']

    def reset(self, node, slot):
        pass  # LogMiner keeps no server-side subscriber state

    cleanup = reset

    def lag(self, node, slot):
        return None

    def stall_until_lost(self, node, slot, lags):
        # Archived redo removed past the stopped reader's position is the gap. The slim
        # image has no RMAN, so the files are deleted the way an outside cleanup job would.
        time.sleep(5)
        sysdba('ALTER SYSTEM ARCHIVE LOG CURRENT;\n' * 4)
        names = sysdba("SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 400\n"
                       "SELECT name FROM v$archived_log WHERE name IS NOT NULL AND deleted = 'NO';").split()
        for n in names:
            sh('docker', 'exec', NAME, 'rm', '-f', n, check=False)
        return {'retention_status': 'archived redo files deleted', 'deleted_files': len(names)}


ENGINE = Oracle

if __name__ == '__main__':
    {'up': up, 'down': down, 'status': status}[sys.argv[1]]()
