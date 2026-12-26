"""Source-protection environment for Oracle Database 23ai Free (plan v2 / v2.1), non-slim image
with RMAN.

  python protect_oracle.py up | down | status | condition C0|C1a|C1b | archive-cleanup
  python protect_oracle.py collector-start C2 OUT | collector-stop | between-blocks | sampler-start OUT

Fixed in every condition: ARCHIVELOG mode, FRA 8 GB, four 200 MB online redo groups, and the
same periodic RMAN archive cleanup (plan v2.1 §6). Conditions differ only in supplemental
logging: C0 none, C1a database minimal, C1b minimal plus ALL COLUMNS on both tables (§7). The
application schema VERDANDI lives in FREEPDB1; capture uses the common user C##CDC from the root.
"""
import argparse, json, subprocess, time
from urllib.parse import quote

import protect_env as pe

IMAGE = 'gvenzl/oracle-free:23@sha256:7ed34d0ade89c91a553c9cbe9d42457c758fa29a762aaaa3137541ff30a2d1cb'
NAME, PORT = 'verdandi-prot-oracle', 58240
NODES = {'primary': {'name': NAME}}
PW = pe.PW
REDO_GROUPS, REDO_MB = 4, 200  # [제안값]
ARCHIVE_KEEP_MIN = 60  # [제안값] archives younger than this are never deleted
PDB_SETUP = f"""
WHENEVER SQLERROR EXIT FAILURE
ALTER SESSION SET CONTAINER = FREEPDB1;
CREATE TABLE verdandi.cdc_src(id NUMBER(19) PRIMARY KEY, val NUMBER(19) NOT NULL, note VARCHAR2(4000) NOT NULL, ver NUMBER(19) NOT NULL);
CREATE TABLE verdandi.cdc_audit(token VARCHAR2(64) PRIMARY KEY, ops NUMBER(10) NOT NULL,
  created TIMESTAMP(6) DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL);
INSERT /*+ APPEND */ INTO verdandi.cdc_src
  SELECT n, MOD(n * 7919, 1000000007), 'p' || LPAD(n, 190, '0'), 1
  FROM (SELECT (a.r - 1) * 1000 + b.r AS n FROM (SELECT LEVEL r FROM dual CONNECT BY LEVEL <= 1000) a,
                                             (SELECT LEVEL r FROM dual CONNECT BY LEVEL <= 1000) b)
  WHERE n <= {pe.ROWS};
COMMIT;
EXEC DBMS_STATS.GATHER_TABLE_STATS('VERDANDI', 'CDC_SRC');
EXIT
"""
# Preloaded before ARCHIVELOG so the 1M-row load does not fill the FRA.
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
CREATE USER c##cdc IDENTIFIED BY "{PW}" CONTAINER = ALL;
GRANT CREATE SESSION, SET CONTAINER, LOGMINING, SELECT ANY TRANSACTION, SELECT ANY DICTIONARY,
  FLASHBACK ANY TABLE, SELECT ANY TABLE, EXECUTE_CATALOG_ROLE TO c##cdc CONTAINER = ALL;
GRANT EXECUTE ON DBMS_LOGMNR TO c##cdc CONTAINER = ALL;
-- Without this a common user sees only CDB$ROOT rows in V$TRANSACTION.
ALTER USER c##cdc SET CONTAINER_DATA = ALL CONTAINER = CURRENT;
EXIT
"""
Q = 'SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 400 TRIMSPOOL ON\n'
SAMPLE_QUERIES = {
    'sysstat': "SELECT name, value FROM v$sysstat WHERE name IN ('redo size','redo writes','redo synch writes','redo synch time',"
               "'user commits','user rollbacks','physical reads','physical writes','redo log space requests','redo wastage',"
               "'session logical reads','CPU used by this session','enqueue waits','DB time')",
    'events': "SELECT event, total_waits, time_waited_micro FROM v$system_event WHERE event IN ('log file sync',"
              "'log file parallel write','log file switch completion','log file switch (checkpoint incomplete)',"
              "'log file switch (archiving needed)','enq: TX - row lock contention','db file sequential read',"
              "'db file scattered read','buffer busy waits','free buffer waits','direct path read','LogMiner reader: buffer',"
              "'LogMiner builder: memory','LogMiner preparer: memory','control file sequential read')",
    'redo': 'SELECT group# AS grp, sequence# AS seq, bytes, status, archived FROM v$log',
    'archive': "SELECT COUNT(*) AS files, SUM(blocks * block_size) AS bytes, MAX(sequence#) AS max_seq FROM v$archived_log "
               "WHERE deleted = 'NO' AND name IS NOT NULL",
    'fra': 'SELECT space_limit, space_used, space_reclaimable, number_of_files FROM v$recovery_file_dest',
    'cdc_session': "SELECT s.sid, s.status, s.event, p.pga_used_mem, p.pga_alloc_mem FROM v$session s "
                   "JOIN v$process p ON p.addr = s.paddr WHERE s.username = 'C##CDC'",
    'transactions': 'SELECT COUNT(*) AS active, MIN(start_scn) AS oldest_start_scn FROM v$transaction',
    'scn': 'SELECT current_scn, supplemental_log_data_min AS suppl_min FROM v$database',
}
SAMPLE_FAST = {
    'waits': "SELECT wait_class, event, state, COUNT(*) AS n FROM v$session WHERE type = 'USER' "
             "AND sid <> SYS_CONTEXT('USERENV', 'SID') GROUP BY wait_class, event, state",
}


def sysdba(text, check=True, timeout=1800):
    r = subprocess.run(['docker', 'exec', '-i', NAME, 'sqlplus', '-s', '/', 'as', 'sysdba'], capture_output=True, text=True,
                       input=text, timeout=timeout)
    if check and (r.returncode or 'ORA-' in r.stdout or 'SP2-' in r.stdout):
        raise RuntimeError(f'{NAME}: {r.stdout[-2000:]} {r.stderr[-500:]}')
    return r.stdout.strip()


def rman(text):
    r = subprocess.run(['docker', 'exec', '-i', NAME, 'rman', 'target', '/'], capture_output=True, text=True, input=text,
                       timeout=1800)
    if r.returncode or 'RMAN-' in r.stdout:
        raise RuntimeError(f'rman: {r.stdout[-2000:]} {r.stderr[-500:]}')
    return r.stdout


def redo_layout():
    """Replace the image's online redo groups with REDO_GROUPS groups of REDO_MB."""
    old = [int(x) for x in sysdba(Q + 'SELECT group# FROM v$log ORDER BY 1;').split()]
    for g in range(1, REDO_GROUPS + 1):
        sysdba(f"ALTER DATABASE ADD LOGFILE GROUP {100 + g} ('/opt/oracle/oradata/FREE/redo_p{g}.log') SIZE {REDO_MB}M;")
    files = sysdba(Q + f"SELECT member FROM v$logfile WHERE group# IN ({','.join(map(str, old))});").split()
    for g in old:
        end = time.time() + 300
        while sysdba(Q + f'SELECT status FROM v$log WHERE group# = {g};') not in ('INACTIVE', 'UNUSED'):
            if time.time() > end:
                raise RuntimeError(f'redo group {g} never became inactive')
            sysdba('ALTER SYSTEM SWITCH LOGFILE;\nALTER SYSTEM CHECKPOINT;')
            time.sleep(2)
        sysdba(f'ALTER DATABASE DROP LOGFILE GROUP {g};')
    for f in files:
        pe.sh('docker', 'exec', NAME, 'rm', '-f', f, check=False)


def up():
    pe.sink_up()
    fresh = not pe.exists(NAME)
    since = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 5))  # a restarted container's log keeps the old banner
    if fresh:
        pe.sh('docker', 'run', '-d', '--name', NAME, '--network', pe.NET, '-p', f'127.0.0.1:{PORT}:1521',
              '--cpuset-cpus', pe.CPUSET['source'], '--memory', '3g', '--memory-swap', '3g',
              '-e', f'ORACLE_PASSWORD={PW}', '-e', 'APP_USER=verdandi', '-e', f'APP_USER_PASSWORD={PW}', IMAGE)
    else:
        pe.sh('docker', 'start', NAME, check=False)  # a container stopped since an earlier run
    end = time.time() + 900
    while 'DATABASE IS READY TO USE' not in pe.sh('docker', 'logs', '--since', since, NAME, check=False).stdout:
        if time.time() > end:
            raise RuntimeError('Oracle not ready')
        time.sleep(5)
    if fresh:
        sysdba(PDB_SETUP)
        sysdba(CDB_SETUP)
        redo_layout()
    status()


def down():
    pe.sh('docker', 'rm', '-f', '-v', NAME, check=False)


def supplemental():
    db = sysdba(Q + 'SELECT supplemental_log_data_min FROM v$database;')
    tables = sysdba(Q + "SELECT COUNT(*) FROM cdb_log_groups WHERE owner = 'VERDANDI' AND log_group_type = 'ALL COLUMN LOGGING';")
    return db, int(tables)


def status():
    info = json.loads(pe.sh('docker', 'inspect', NAME).stdout)[0]
    db, tables = supplemental()
    out = {'cpuset': info['HostConfig']['CpusetCpus'], 'memory': info['HostConfig']['Memory'], 'image': info['Config']['Image'],
           'log_mode': sysdba(Q + 'SELECT log_mode FROM v$database;'), 'suppl_min': db, 'all_column_tables': tables,
           'redo': sysdba(Q + "SELECT group# || ':' || bytes / 1048576 || 'MB:' || status FROM v$log ORDER BY 1;").split(),
           'fra': sysdba(Q + "SELECT space_limit / 1073741824 || 'GB used=' || ROUND(space_used / 1048576) || 'MB' "
                             "FROM v$recovery_file_dest;"),
           'rows': sysdba(Q + 'ALTER SESSION SET CONTAINER = FREEPDB1;\nSELECT COUNT(*) FROM verdandi.cdc_src;')}
    print(json.dumps(out, indent=2))
    return out


def condition(name):
    """C0: no supplemental logging; C1a: database minimal; C1b: minimal + ALL COLUMNS on both
    tables (plan v2.1 §7). Run between blocks, with no load: the table-level change takes a lock."""
    db, tables = supplemental()
    want_db, want_tables = {'C0': ('NO', False), 'C1a': ('YES', False), 'C1b': ('YES', True)}[name]
    # Wait for the table lock behind in-flight DML instead of failing with ORA-00054.
    pdb = 'ALTER SESSION SET CONTAINER = FREEPDB1;\nALTER SESSION SET ddl_lock_timeout = 120;\n'
    if tables and not want_tables:
        sysdba(pdb + 'ALTER TABLE verdandi.cdc_src DROP SUPPLEMENTAL LOG DATA (ALL) COLUMNS;\n'
                     'ALTER TABLE verdandi.cdc_audit DROP SUPPLEMENTAL LOG DATA (ALL) COLUMNS;')
    if db != want_db:
        sysdba('ALTER DATABASE ' + ('ADD' if want_db == 'YES' else 'DROP') + ' SUPPLEMENTAL LOG DATA;')
    if want_tables and not tables:
        sysdba(pdb + 'ALTER TABLE verdandi.cdc_src ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;\n'
                     'ALTER TABLE verdandi.cdc_audit ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;')
    sysdba('ALTER SYSTEM ARCHIVE LOG CURRENT;')  # later redo carries the new logging only
    got = supplemental()
    if got != (want_db, 2 if want_tables else 0):
        raise RuntimeError(f'supplemental logging is {got} after {name}')
    pe.event(action='condition', engine='oracle', condition=name, suppl_min=got[0], all_column_tables=got[1])


def sink_query(sql):
    """One psql query on the protect sink; a sink that cannot be read (missing or stopped container, query error)
    raises, so the caller cannot mistake it for a sink without a position."""
    r = pe.sh('docker', 'exec', pe.NODES['sink']['name'], 'psql', '-U', 'postgres', '-d', 'verdandisink',
              '-v', 'ON_ERROR_STOP=1', '-qtAF', '|', '-c', sql, check=False)
    if r.returncode:
        raise RuntimeError(f"{pe.NODES['sink']['name']}: position not checkable: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def kept_position():
    """The SCN the protect consumer (slot pe.SLOT) needs on restart, whether or not it runs: the smaller of the
    connector's restart SCN (sink_cursor.resume, written by OracleMain, which restarts from it and checks redo
    availability against it; '' before the first restart point, then the commit SCN alone) and the commit SCN in the
    first 8 bytes of sink_cursor.src_pos. The rule of experiments/vslice/preflight.py oracle_cursors(). None when the
    sink holds no position (no sink_cursor table, as after sink_reset(), or no row for the slot). A restart or commit
    value that is not a number raises: the position cannot be checked."""
    if sink_query("SELECT to_regclass('public.sink_cursor') IS NOT NULL") != 't':
        return None
    got = sink_query("SELECT ('x' || substr(encode(src_pos, 'hex'), 1, 16))::bit(64)::bigint, resume "
                     f"FROM sink_cursor WHERE slot = '{pe.SLOT}'")
    if not got:
        return None
    commit, _, resume = got.partition('|')
    commit, resume = commit.strip(), resume.strip()
    if not commit.isdigit():
        raise RuntimeError(f'slot {pe.SLOT}: commit SCN {commit[:40]!r} is not a number')
    if resume and not resume.isdigit():
        raise RuntimeError(f'slot {pe.SLOT}: restart SCN {resume[:40]!r} is not a number')
    return {'commit_scn': int(commit), 'restart_scn': int(resume) if resume else None,
            'scn': min(int(commit), int(resume)) if resume else int(commit)}


def archive_cleanup():
    """The periodic cleanup, identical in every condition: RMAN deletes archived redo that is older
    than ARCHIVE_KEEP_MIN and ends before the kept consumer position (kept_position(): the smaller of
    the restart SCN and the commit SCN, stopped consumer included) and before the oldest open
    transaction (V$TRANSACTION). A position that cannot be checked refuses the cleanup."""
    try:
        kept = kept_position()
    except RuntimeError as e:
        pe.event(action='archive_cleanup_refused', engine='oracle', reason=str(e))
        raise
    bound = int(sysdba(Q + 'SELECT current_scn FROM v$database;'))
    if kept:
        bound = min(bound, kept['scn'])
    oldest = sysdba(Q + 'SELECT MIN(start_scn) FROM v$transaction;')
    if oldest.strip().isdigit():
        bound = min(bound, int(oldest))
    seq = sysdba(Q + f"SELECT NVL(MAX(sequence#), 0) FROM v$archived_log WHERE deleted = 'NO' AND name IS NOT NULL "
                     f"AND next_change# < {bound} AND completion_time < SYSDATE - {ARCHIVE_KEEP_MIN} / 1440;")
    if int(seq) > 0:
        rman(f'DELETE NOPROMPT ARCHIVELOG SEQUENCE BETWEEN 1 AND {int(seq)} THREAD 1;\nEXIT;\n')
    pe.event(action='archive_cleanup', engine='oracle', kept_position=kept, bound_scn=bound, deleted_through_seq=int(seq))


def collector_start(cond, out, trace=False):
    if cond != 'C2':
        raise ValueError('Oracle has C2 only (no standby in Free)')
    if supplemental() != ('YES', 2):
        raise RuntimeError('C2 needs C1b (minimal + ALL COLUMNS supplemental logging)')
    user = quote('c##cdc', safe='')
    env = [f'VERDANDI_CDC_TRACE=/out/trace-{cond}.jsonl'] if trace else []
    return pe.collector_run(['capture-oracle', f'oracle://{user}:{quote(PW)}@{NAME}:1521/FREE',
                             f'oracle://{user}:{quote(PW)}@{NAME}:1521/FREEPDB1', pe.SINK_DSN, pe.SLOT, '0'],
                            out, cond, env, nodes=NODES)


def collector_stop():
    pe.sh('docker', 'rm', '-f', pe.COLLECTOR, check=False)  # LogMiner keeps no server-side subscriber state
    pe.event(action='collector_stop', engine='oracle')


def between_blocks():
    collector_stop()
    pe.sink_reset()
    n = sysdba(Q + 'ALTER SESSION SET CONTAINER = FREEPDB1;\nSELECT COUNT(*) FROM verdandi.cdc_audit;')
    sysdba('ALTER SESSION SET CONTAINER = FREEPDB1;\nALTER SESSION SET ddl_lock_timeout = 120;\nTRUNCATE TABLE verdandi.cdc_audit;')
    pe.event(action='between_blocks', engine='oracle', audit_rows_removed=int(n))


def sampler_start(out):
    pe.sampler_start(out, [{'name': 'primary', 'driver': 'oracle', 'queries': SAMPLE_QUERIES, 'fast': SAMPLE_FAST,
                            'dsn': f'oracle://system:{quote(PW)}@{NAME}:1521/FREE'}], NODES)


def load_dsn():
    return f'oracle://verdandi:{quote(PW)}@{NAME}:1521/FREEPDB1'


if __name__ == '__main__':
    actions = {'up': up, 'down': down, 'status': status, 'condition': condition, 'archive-cleanup': archive_cleanup,
               'collector-start': collector_start, 'collector-stop': collector_stop, 'between-blocks': between_blocks,
               'sampler-start': sampler_start, 'sampler-stop': pe.sampler_stop}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=list(actions))
    ap.add_argument('args', nargs='*')
    a = ap.parse_args()
    actions[a.action](*a.args)
