"""MES-style source on MySQL 8.4 for step 7 (docs/DIRECTION-CORE-CLAIMS-20261112.md), the counterpart of mes_env.py.

Adds the database verdandimes to the MySQL containers of experiments/cdc/engine_mysql.py (start those first); the
replica receives it through replication.
  python mes_env_mysql.py up [--lots N]   create database, tables and accounts; seed when empty (idempotent)
  python mes_env_mysql.py accounts         create or refresh the least-privilege accounts (also part of `up`)
  python mes_env_mysql.py status
Same tables and seed generator as PostgreSQL (verdandi-cdc mes-seed). lot_id uses utf8mb4_0900_bin, a binary NO PAD
collation, so the reconciler can order it as the sink's C collation does (src/cdc/reconcile_mysql.go). mes_audit is
the verification aid, one token per writer transaction.

Least-privilege accounts of Verdandi on this source (the harness's writer stays on root):
  verdandi_capture   the collector: REPLICATION SLAVE and REPLICATION CLIENT (binlog), SELECT on the four tables only,
                     at most CAPTURE_CONN_LIMIT sessions
  verdandi_reconcile the reconciler (verdandi-cdc reconcile, reconcile-source): SELECT on the three retained tables
                     only, at most RECONCILE_CONN_LIMIT sessions
  verdandi_monitor   the Governor's capture metrics (src/capture_metrics_mysql.go): it reads @@GLOBAL.gtid_executed
                     and @@GLOBAL.gtid_purged, which need no privilege; REFERENCES on the three retained (approved)
                     tables only, so the periodic schema check (src/schema_check.go) sees their information_schema
                     rows; REFERENCES allows no SELECT (and the account has no CREATE to use it); at most
                     MONITOR_CONN_LIMIT sessions
MySQL creates no temporary tables without CREATE TEMPORARY TABLES, which neither account has.
"""
import argparse, os, subprocess, sys
from pathlib import Path

SOURCE, REPLICA = 'verdandi-cdc-mysql', 'verdandi-cdc-mysql-replica'
PORT = 58120
DB = 'verdandimes'
PW = 'verdandi-cdc-only'  # local test fixture, not a production credential
DSN = f'root:{PW}@tcp(127.0.0.1:{PORT})/{DB}'
BIN = Path(os.environ.get('VERDANDI_CDC_BIN') or Path(__file__).resolve().parents[1] / 'cdc' / 'verdandi-cdc.exe')
CAPTURE_CONN_LIMIT, RECONCILE_CONN_LIMIT, MONITOR_CONN_LIMIT = 4, 1, 1
SCHEMA = f"""
CREATE DATABASE IF NOT EXISTS {DB};
USE {DB};
CREATE TABLE IF NOT EXISTS lot(lot_id varchar(16) COLLATE utf8mb4_0900_bin PRIMARY KEY, product varchar(16) NOT NULL,
  line varchar(16) NOT NULL, started_at datetime(6) NOT NULL, state varchar(8) NOT NULL);
CREATE TABLE IF NOT EXISTS inspection(insp_id bigint PRIMARY KEY, lot_id varchar(16) COLLATE utf8mb4_0900_bin NOT NULL,
  station varchar(16) NOT NULL, measured_at datetime(6) NOT NULL, value double NOT NULL, result varchar(8) NOT NULL);
CREATE TABLE IF NOT EXISTS defect(defect_id bigint PRIMARY KEY, lot_id varchar(16) COLLATE utf8mb4_0900_bin NOT NULL,
  station varchar(16) NOT NULL, code varchar(8) NOT NULL, qty int NOT NULL);
CREATE TABLE IF NOT EXISTS mes_audit(token varchar(64) PRIMARY KEY, ops int NOT NULL,
  created datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6));
"""
ACCOUNTS = f"""
CREATE USER IF NOT EXISTS 'verdandi_capture'@'%' IDENTIFIED BY '{PW}';
CREATE USER IF NOT EXISTS 'verdandi_reconcile'@'%' IDENTIFIED BY '{PW}';
CREATE USER IF NOT EXISTS 'verdandi_monitor'@'%' IDENTIFIED BY '{PW}';
ALTER USER 'verdandi_capture'@'%' IDENTIFIED BY '{PW}' WITH MAX_USER_CONNECTIONS {CAPTURE_CONN_LIMIT};
ALTER USER 'verdandi_reconcile'@'%' IDENTIFIED BY '{PW}' WITH MAX_USER_CONNECTIONS {RECONCILE_CONN_LIMIT};
ALTER USER 'verdandi_monitor'@'%' IDENTIFIED BY '{PW}' WITH MAX_USER_CONNECTIONS {MONITOR_CONN_LIMIT};
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'verdandi_capture'@'%', 'verdandi_reconcile'@'%', 'verdandi_monitor'@'%';
GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO 'verdandi_capture'@'%';
GRANT SELECT ON {DB}.lot TO 'verdandi_capture'@'%';
GRANT SELECT ON {DB}.inspection TO 'verdandi_capture'@'%';
GRANT SELECT ON {DB}.defect TO 'verdandi_capture'@'%';
GRANT SELECT ON {DB}.mes_audit TO 'verdandi_capture'@'%';
GRANT SELECT ON {DB}.lot TO 'verdandi_reconcile'@'%';
GRANT SELECT ON {DB}.inspection TO 'verdandi_reconcile'@'%';
GRANT SELECT ON {DB}.defect TO 'verdandi_reconcile'@'%';
GRANT REFERENCES ON {DB}.lot TO 'verdandi_monitor'@'%';
GRANT REFERENCES ON {DB}.inspection TO 'verdandi_monitor'@'%';
GRANT REFERENCES ON {DB}.defect TO 'verdandi_monitor'@'%';
"""


def sql(text, container=SOURCE):
    r = subprocess.run(['docker', 'exec', '-i', container, 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-N', '-B'],
                       input=text, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    return r.stdout.strip()


def accounts():
    """Accounts on the source; the replica gets them through replication."""
    sql(ACCOUNTS)
    print('accounts: verdandi_capture, verdandi_reconcile, verdandi_monitor on', SOURCE)


def up(lots):
    sql(SCHEMA)
    accounts()
    if sql(f'SELECT count(*) FROM {DB}.lot') == '0':
        r = subprocess.run([str(BIN), 'mes-seed', DSN, str(lots), '1'], capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        print(r.stdout.strip())
    status()


def status():
    print(sql(f"SELECT CONCAT('lot=', (SELECT count(*) FROM {DB}.lot), ' inspection=', (SELECT count(*) FROM {DB}.inspection),"
              f" ' defect=', (SELECT count(*) FROM {DB}.defect), ' audit=', (SELECT count(*) FROM {DB}.mes_audit))"))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('action', choices=['up', 'accounts', 'status'])
    p.add_argument('--lots', type=int, default=50000)
    a = p.parse_args()
    {'up': lambda: up(a.lots), 'accounts': accounts, 'status': status}[a.action]()
