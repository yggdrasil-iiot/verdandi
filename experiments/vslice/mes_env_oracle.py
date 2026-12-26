"""MES-style source on Oracle AI Database 26ai Free for step 7 (docs/DIRECTION-CORE-CLAIMS-20261112.md), the counterpart
of mes_env.py and mes_env_mysql.py.

Adds the schema VERDANDIMES to FREEPDB1 of verdandi-prot-oracle (experiments/protect/protect_oracle.py: ARCHIVELOG, four
200 MB redo groups, 8 GB FRA, RMAN; start it first).
  python mes_env_oracle.py up [--lots N]   create schema, tables and accounts; seed when empty (idempotent)
  python mes_env_oracle.py accounts         create or refresh the least-privilege accounts (also part of `up`)
  python mes_env_oracle.py capture [--without G ...]   refresh the collector's account only
  python mes_env_oracle.py tls              TCPS for the collector (idempotent): an auto-login server wallet with a
                                            self-signed certificate CN=localhost, a TCPS listener address on 2484, the
                                            TCP relay container verdandi-prot-oracle-tcps (127.0.0.1:58241 -> 2484; the
                                            database container publishes only 1521 and is not recreated), and the client
                                            trust store experiments/vslice/tls/oracle-truststore.p12 (tls/ not in git)
  python mes_env_oracle.py status
Same tables and seed generator as PostgreSQL (verdandi-cdc mes-seed). Every table has ALL COLUMNS supplemental logging
(full row images for LogMiner). Keys are ordered under NLS_SORT=BINARY: for VARCHAR2 in AL32UTF8 that is code point
order, the order of the sink's C collation (src/cdc/reconcile_oracle.go). mes_audit is the verification aid, one token
per writer transaction.

Least-privilege accounts of Verdandi on this source (the harness's writer is the schema owner VERDANDIMES):
  verdandi_reconcile  local to FREEPDB1. The reconciler (verdandi-cdc reconcile, reconcile-source): CREATE SESSION,
                      SELECT and FLASHBACK (AS OF SCN) on the three retained tables, SELECT on V_$DATABASE (CURRENT_SCN,
                      read before each chunk statement), at most RECONCILE_CONN_LIMIT sessions (profile).
  C##VERDANDI_CAPTURE common user (the CDB root runs LogMiner). The collector (src/intake-pg verdandi.intake.OracleMain,
                      log.mining.read.only=true, online_catalog, snapshot.locking.mode=none): Debezium's documented list
                      without the write grants (CREATE TABLE, CREATE SEQUENCE, tablespace quota), without LOCK ANY TABLE,
                      EXECUTE_CATALOG_ROLE and EXECUTE ON DBMS_LOGMNR_D, with SELECT and FLASHBACK on the four captured tables instead
                      of SELECT ANY TABLE and FLASHBACK ANY TABLE, CONTAINER_DATA=ALL, at most CAPTURE_CONN_LIMIT
                      sessions (common profile). `capture --without G` drops grant G, to check that it is not needed.
  verdandi_monitor    local to FREEPDB1. The controller's capture metrics (src/capture_metrics_oracle.go): CREATE SESSION
                      and SELECT on V_$DATABASE (CURRENT_SCN), V_$LOG and V_$ARCHIVED_LOG (the oldest SCN still in redo);
                      REFERENCES on the three retained (approved) tables, so the periodic schema check
                      (src/schema_check.go) sees their ALL_OBJECTS, ALL_TAB_COLUMNS, ALL_CONSTRAINTS and ALL_LOG_GROUPS
                      rows; REFERENCES allows no SELECT (and the account has no CREATE TABLE to use it); at most
                      MONITOR_CONN_LIMIT sessions (profile).

TLS (step 4): the relay forwards bytes, so TLS runs end to end between the client and the listener and the client checks
the listener's certificate. The wallet is auto-login (the listener reads it without a password); the server does not
ask for client certificates (SSL_CLIENT_AUTHENTICATION = FALSE: the accounts authenticate by password inside TLS).
"""
import argparse, json, os, shutil, subprocess, sys
from pathlib import Path

NAME, PORT = 'verdandi-prot-oracle', 58240
PDB, SCHEMA = 'FREEPDB1', 'VERDANDIMES'
PW = 'verdandi-prot-only'  # local test fixture (experiments/protect/protect_env.py), not a production credential
DSN = f'oracle://verdandimes:{PW}@127.0.0.1:{PORT}/{PDB}'
BIN = Path(os.environ.get('VERDANDI_CDC_BIN') or Path(__file__).resolve().parents[1] / 'cdc' / 'verdandi-cdc.exe')
RECONCILE_CONN_LIMIT = 1
MONITOR_CONN_LIMIT = 1
CAPTURE, CAPTURE_CONN_LIMIT = 'C##VERDANDI_CAPTURE', 4
# EXECUTE_CATALOG_ROLE of Debezium's list is left out: the collector ran without it (docs/ORACLE-COLLECTOR-20261113.md);
# SELECT_CATALOG_ROLE stays (without it the start fails reading V$PARAMETER, ORA-00942).
CAPTURE_GRANTS = ('CREATE SESSION', 'SET CONTAINER', 'LOGMINING', 'SELECT ANY TRANSACTION', 'SELECT_CATALOG_ROLE')
CAPTURE_VIEWS = ('V_$DATABASE', 'V_$LOG', 'V_$LOG_HISTORY', 'V_$LOGMNR_LOGS', 'V_$LOGMNR_CONTENTS', 'V_$LOGMNR_PARAMETERS',
                 'V_$LOGFILE', 'V_$ARCHIVED_LOG', 'V_$ARCHIVE_DEST_STATUS', 'V_$TRANSACTION', 'V_$MYSTAT', 'V_$STATNAME')
TABLES = ('LOT', 'INSPECTION', 'DEFECT', 'MES_AUDIT')
RETAINED = ('LOT', 'INSPECTION', 'DEFECT')
Q = 'SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 400 TRIMSPOOL ON\n'
SETUP = f"""
WHENEVER SQLERROR EXIT FAILURE
ALTER SESSION SET CONTAINER = {PDB};
DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_users WHERE username = '{SCHEMA}';
  IF n = 0 THEN
    EXECUTE IMMEDIATE 'CREATE USER {SCHEMA} IDENTIFIED BY "{PW}" QUOTA UNLIMITED ON users';
    EXECUTE IMMEDIATE 'GRANT CREATE SESSION, CREATE TABLE TO {SCHEMA}';
  END IF;
END;
/
DECLARE
  PROCEDURE t(name VARCHAR2, ddl VARCHAR2) IS n NUMBER;
  BEGIN
    SELECT COUNT(*) INTO n FROM dba_tables WHERE owner = '{SCHEMA}' AND table_name = name;
    IF n = 0 THEN
      EXECUTE IMMEDIATE ddl;
      EXECUTE IMMEDIATE 'ALTER TABLE {SCHEMA}.' || name || ' ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS';
    END IF;
  END;
BEGIN
  t('LOT', 'CREATE TABLE {SCHEMA}.lot(lot_id VARCHAR2(16) PRIMARY KEY, product VARCHAR2(16) NOT NULL,
    line VARCHAR2(16) NOT NULL, started_at TIMESTAMP(6) NOT NULL, state VARCHAR2(8) NOT NULL)');
  t('INSPECTION', 'CREATE TABLE {SCHEMA}.inspection(insp_id NUMBER(18) PRIMARY KEY, lot_id VARCHAR2(16) NOT NULL,
    station VARCHAR2(16) NOT NULL, measured_at TIMESTAMP(6) NOT NULL, value BINARY_DOUBLE NOT NULL, result VARCHAR2(8) NOT NULL)');
  t('DEFECT', 'CREATE TABLE {SCHEMA}.defect(defect_id NUMBER(18) PRIMARY KEY, lot_id VARCHAR2(16) NOT NULL,
    station VARCHAR2(16) NOT NULL, code VARCHAR2(8) NOT NULL, qty NUMBER(10) NOT NULL)');
  t('MES_AUDIT', 'CREATE TABLE {SCHEMA}.mes_audit(token VARCHAR2(64) PRIMARY KEY, ops NUMBER(10) NOT NULL,
    created TIMESTAMP(6) DEFAULT SYS_EXTRACT_UTC(SYSTIMESTAMP) NOT NULL)');
END;
/
EXIT
"""
ACCOUNTS = f"""
WHENEVER SQLERROR EXIT FAILURE
ALTER SESSION SET CONTAINER = {PDB};
DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_profiles WHERE profile = 'VERDANDI_RECONCILE_P';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE PROFILE verdandi_reconcile_p LIMIT SESSIONS_PER_USER {RECONCILE_CONN_LIMIT}'; END IF;
  SELECT COUNT(*) INTO n FROM dba_users WHERE username = 'VERDANDI_RECONCILE';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE USER verdandi_reconcile IDENTIFIED BY "{PW}"'; END IF;
END;
/
ALTER PROFILE verdandi_reconcile_p LIMIT SESSIONS_PER_USER {RECONCILE_CONN_LIMIT};
ALTER USER verdandi_reconcile IDENTIFIED BY "{PW}" PROFILE verdandi_reconcile_p ACCOUNT UNLOCK;
-- Refresh: revoke whatever the account holds, then grant exactly the list.
BEGIN
  FOR r IN (SELECT privilege FROM dba_sys_privs WHERE grantee = 'VERDANDI_RECONCILE') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' FROM verdandi_reconcile';
  END LOOP;
  FOR r IN (SELECT granted_role FROM dba_role_privs WHERE grantee = 'VERDANDI_RECONCILE') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.granted_role || ' FROM verdandi_reconcile';
  END LOOP;
  FOR r IN (SELECT owner, table_name, privilege FROM dba_tab_privs WHERE grantee = 'VERDANDI_RECONCILE') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' ON "' || r.owner || '"."' || r.table_name || '" FROM verdandi_reconcile';
  END LOOP;
END;
/
GRANT CREATE SESSION TO verdandi_reconcile;
GRANT SELECT ON SYS.V_$DATABASE TO verdandi_reconcile;
""" + ''.join(f'GRANT SELECT, FLASHBACK ON {SCHEMA}.{t} TO verdandi_reconcile;\n' for t in RETAINED) + 'EXIT\n'


MONITOR = f"""
WHENEVER SQLERROR EXIT FAILURE
ALTER SESSION SET CONTAINER = {PDB};
DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_profiles WHERE profile = 'VERDANDI_MONITOR_P';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE PROFILE verdandi_monitor_p LIMIT SESSIONS_PER_USER {MONITOR_CONN_LIMIT}'; END IF;
  SELECT COUNT(*) INTO n FROM dba_users WHERE username = 'VERDANDI_MONITOR';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE USER verdandi_monitor IDENTIFIED BY "{PW}"'; END IF;
END;
/
ALTER PROFILE verdandi_monitor_p LIMIT SESSIONS_PER_USER {MONITOR_CONN_LIMIT};
ALTER USER verdandi_monitor IDENTIFIED BY "{PW}" PROFILE verdandi_monitor_p ACCOUNT UNLOCK;
BEGIN
  FOR r IN (SELECT privilege FROM dba_sys_privs WHERE grantee = 'VERDANDI_MONITOR') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' FROM verdandi_monitor';
  END LOOP;
  FOR r IN (SELECT granted_role FROM dba_role_privs WHERE grantee = 'VERDANDI_MONITOR') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.granted_role || ' FROM verdandi_monitor';
  END LOOP;
  FOR r IN (SELECT owner, table_name, privilege FROM dba_tab_privs WHERE grantee = 'VERDANDI_MONITOR') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' ON "' || r.owner || '"."' || r.table_name || '" FROM verdandi_monitor';
  END LOOP;
END;
/
GRANT CREATE SESSION TO verdandi_monitor;
GRANT SELECT ON SYS.V_$DATABASE TO verdandi_monitor;
GRANT SELECT ON SYS.V_$LOG TO verdandi_monitor;
GRANT SELECT ON SYS.V_$ARCHIVED_LOG TO verdandi_monitor;
""" + ''.join(f'GRANT REFERENCES ON {SCHEMA}.{t} TO verdandi_monitor;\n' for t in RETAINED) + """EXIT
"""


def capture_sql(without=()):
    grants = [g for g in CAPTURE_GRANTS if g not in without]
    objs = [f'SELECT ON SYS.{v}' for v in CAPTURE_VIEWS if f'SELECT ON SYS.{v}' not in without]
    if 'EXECUTE ON SYS.DBMS_LOGMNR' not in without:
        objs.append('EXECUTE ON SYS.DBMS_LOGMNR')
    u = CAPTURE.lower()
    return f"""
WHENEVER SQLERROR EXIT FAILURE
DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_profiles WHERE profile = '{CAPTURE}_P';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE PROFILE {u}_p LIMIT SESSIONS_PER_USER {CAPTURE_CONN_LIMIT} CONTAINER = ALL'; END IF;
  SELECT COUNT(*) INTO n FROM dba_users WHERE username = '{CAPTURE}';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE USER {u} IDENTIFIED BY "{PW}" CONTAINER = ALL'; END IF;
END;
/
ALTER PROFILE {u}_p LIMIT SESSIONS_PER_USER {CAPTURE_CONN_LIMIT};
ALTER USER {u} IDENTIFIED BY "{PW}" PROFILE {u}_p ACCOUNT UNLOCK CONTAINER = ALL;
-- Refresh: revoke whatever the account holds (common grants from the root, local ones in the PDB), then grant the list.
BEGIN
  FOR r IN (SELECT privilege FROM dba_sys_privs WHERE grantee = '{CAPTURE}') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' FROM {u} CONTAINER = ALL';
  END LOOP;
  FOR r IN (SELECT granted_role FROM dba_role_privs WHERE grantee = '{CAPTURE}') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.granted_role || ' FROM {u} CONTAINER = ALL';
  END LOOP;
  FOR r IN (SELECT owner, table_name, privilege FROM dba_tab_privs WHERE grantee = '{CAPTURE}') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' ON "' || r.owner || '"."' || r.table_name || '" FROM {u} CONTAINER = ALL';
  END LOOP;
END;
/
""" + ''.join(f'GRANT {g} TO {u} CONTAINER = ALL;\n' for g in grants) + ''.join(
        f'GRANT {o} TO {u} CONTAINER = ALL;\n' for o in objs) + f"""
-- Without this a common user sees only CDB$ROOT rows in V$TRANSACTION (open PDB transactions would be invisible).
ALTER USER {u} SET CONTAINER_DATA = ALL CONTAINER = CURRENT;
ALTER SESSION SET CONTAINER = {PDB};
BEGIN
  FOR r IN (SELECT owner, table_name, privilege FROM dba_tab_privs WHERE grantee = '{CAPTURE}' AND common = 'NO') LOOP
    EXECUTE IMMEDIATE 'REVOKE ' || r.privilege || ' ON "' || r.owner || '"."' || r.table_name || '" FROM {u}';
  END LOOP;
END;
/
""" + ''.join(f'GRANT SELECT, FLASHBACK ON {SCHEMA}.{t} TO {u};\n' for t in TABLES if t not in without) + 'EXIT\n'


def capture(without=()):
    sysdba(capture_sql(without))
    print(f'capture: {CAPTURE} on {NAME}' + (f' without {", ".join(without)}' if without else ''))


def sysdba(text, check=True):
    r = subprocess.run(['docker', 'exec', '-i', NAME, 'sqlplus', '-s', '/', 'as', 'sysdba'], input=text, capture_output=True,
                       text=True, timeout=600)
    if check and (r.returncode or 'ORA-' in r.stdout or 'SP2-' in r.stdout):
        sys.exit(f'{NAME}: {r.stdout[-2000:]} {r.stderr[-500:]}')
    return r.stdout.strip()


def accounts():
    sysdba(ACCOUNTS)
    sysdba(MONITOR)
    print(f'accounts: verdandi_reconcile, verdandi_monitor on {NAME} {PDB}')
    capture()


def count(table):
    return int(sysdba(Q + f'ALTER SESSION SET CONTAINER = {PDB};\nSELECT COUNT(*) FROM {SCHEMA}.{table};').split()[-1])


def up(lots):
    sysdba(SETUP)
    accounts()
    if count('LOT') == 0:
        r = subprocess.run([str(BIN), 'mes-seed', DSN, str(lots), '1'], capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        print(r.stdout.strip())
        sysdba(f"EXEC DBMS_STATS.GATHER_SCHEMA_STATS('{SCHEMA}')\n".replace('EXEC', f'ALTER SESSION SET CONTAINER = {PDB};\nEXEC'))
    status()


def status():
    print(' '.join(f'{t.lower()}={count(t)}' for t in TABLES))


TLS_PORT, TLS_RELAY, TLS_NET = 58241, 'verdandi-prot-oracle-tcps', 'eidos-prot'
TLS_RELAY_IMAGE = 'ghcr.io/shopify/toxiproxy:2.5.0'  # a TCP relay already on this host (no download)
WALLET = '/opt/oracle/oradata/verdandi-wallet'
TLS_DIR = Path(__file__).resolve().parent / 'tls'
TRUSTSTORE = TLS_DIR / 'oracle-truststore.p12'
# The image has no Java and no PKI jars, so orapki cannot run in it: the wallet is made on this host with Oracle's
# com.oracle.database.security:oraclepki from Maven Central (the version of ojdbc11 in src/intake-pg/pom.xml).
ORAPKI_JAR = Path.home() / '.m2' / 'repository' / 'com' / 'oracle' / 'database' / 'security' / 'oraclepki' / \
    '23.26.1.0.0' / 'oraclepki-23.26.1.0.0.jar'
TLS_LISTENER = f"""set -e
H=$ORACLE_HOME/network/admin
# both files are links into oradata/dbconfig, relinked by the image at every start: edit the target, not the link
if ! grep -q TCPS $H/listener.ora; then
  sed -i --follow-symlinks 's|(ADDRESS = (PROTOCOL = TCP)(HOST=)(PORT = 1521))|&\\n      (ADDRESS = (PROTOCOL = TCPS)(HOST=)(PORT = 2484))|' $H/listener.ora
fi
for f in listener.ora sqlnet.ora; do
  grep -q WALLET_LOCATION $H/$f || printf '\\nWALLET_LOCATION = (SOURCE = (METHOD = FILE)(METHOD_DATA = (DIRECTORY = {WALLET})))\\nSSL_CLIENT_AUTHENTICATION = FALSE\\n' >> $H/$f
done
lsnrctl stop >/dev/null || true
lsnrctl start >/dev/null
echo 'ALTER SYSTEM REGISTER;' | sqlplus -s / as sysdba >/dev/null
lsnrctl status | grep -c 'PROTOCOL=tcps'
"""


def orapki(*args):
    java = shutil.which('java') or 'java'
    r = subprocess.run([java, '--add-opens', 'java.base/sun.security.pkcs=ALL-UNNAMED', '--add-opens',
                        'java.base/sun.security.x509=ALL-UNNAMED', '-cp', str(ORAPKI_JAR),
                        'oracle.security.pki.textui.OraclePKITextUI', *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'orapki {args[:2]}: {r.stdout[-800:]} {r.stderr[-800:]}')


def tls():
    if not ORAPKI_JAR.exists():
        sys.exit(f'{ORAPKI_JAR} missing: mvn dependency:get -Dartifact=com.oracle.database.security:oraclepki:23.26.1.0.0')
    wallet = TLS_DIR / 'server-wallet'
    if not (wallet / 'cwallet.sso').exists():
        wallet.mkdir(parents=True, exist_ok=True)
        orapki('wallet', 'create', '-wallet', str(wallet), '-pwd', PW + '1', '-auto_login')
        orapki('wallet', 'add', '-wallet', str(wallet), '-pwd', PW + '1', '-dn', 'CN=localhost', '-keysize', '2048',
               '-self_signed', '-validity', '3650')
        orapki('wallet', 'export', '-wallet', str(wallet), '-pwd', PW + '1', '-dn', 'CN=localhost', '-cert',
               str(wallet / 'server.crt'))
    sh = lambda *c: subprocess.run(['docker', 'exec', '-u', '0', NAME, *c], capture_output=True, check=True)
    sh('mkdir', '-p', WALLET)
    for f in ('cwallet.sso', 'ewallet.p12'):
        subprocess.run(['docker', 'cp', str(wallet / f), f'{NAME}:{WALLET}/{f}'], check=True, capture_output=True)
    sh('chown', '-R', 'oracle:oinstall', WALLET)
    sh('chmod', '600', f'{WALLET}/cwallet.sso', f'{WALLET}/ewallet.p12')
    # bytes: text mode on Windows would send CRLF line ends to bash
    r = subprocess.run(['docker', 'exec', '-i', NAME, 'bash'], input=TLS_LISTENER.encode(), capture_output=True, timeout=300)
    out = r.stdout.decode(errors='replace').split()
    if r.returncode or not out or not out[-1].isdigit() or int(out[-1]) < 1:
        sys.exit(f'tls listener: {r.stdout.decode(errors="replace")[-1500:]} {r.stderr.decode(errors="replace")[-1500:]}')
    if subprocess.run(['docker', 'inspect', TLS_RELAY], capture_output=True).returncode:
        cfg = TLS_DIR / 'relay.json'
        cfg.write_text(json.dumps([{'name': 'oracle_tcps', 'listen': '0.0.0.0:2484', 'upstream': f'{NAME}:2484',
                                    'enabled': True}]))
        subprocess.run(['docker', 'create', '--name', TLS_RELAY, '--network', TLS_NET, '-p', f'127.0.0.1:{TLS_PORT}:2484',
                        TLS_RELAY_IMAGE, '-host=0.0.0.0', '-config=/relay.json'], check=True, capture_output=True)
        subprocess.run(['docker', 'cp', str(cfg), f'{TLS_RELAY}:/relay.json'], check=True, capture_output=True)
    subprocess.run(['docker', 'start', TLS_RELAY], check=True, capture_output=True)
    keytool = shutil.which('keytool') or 'keytool'
    if TRUSTSTORE.exists():
        TRUSTSTORE.unlink()
    subprocess.run([keytool, '-importcert', '-noprompt', '-alias', 'verdandi-prot-oracle', '-file', str(wallet / 'server.crt'),
                    '-keystore', str(TRUSTSTORE), '-storetype', 'PKCS12', '-storepass', PW], check=True, capture_output=True)
    print(f'tls: TCPS on {NAME}:2484 via {TLS_RELAY} 127.0.0.1:{TLS_PORT}, trust store {TRUSTSTORE}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('action', choices=['up', 'accounts', 'capture', 'tls', 'status'])
    p.add_argument('--lots', type=int, default=50000)
    p.add_argument('--without', action='append', default=[], help='a grant to leave out (capture), e.g. EXECUTE_CATALOG_ROLE')
    a = p.parse_args()
    {'up': lambda: up(a.lots), 'accounts': accounts, 'capture': lambda: capture(a.without), 'tls': tls,
     'status': status}[a.action]()
