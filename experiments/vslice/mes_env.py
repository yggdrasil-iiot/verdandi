"""MES-style source for the vertical slice (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.1).

Adds the database verdandimes to the CDC containers of experiments/cdc/cdc_env.py (start those first);
the standby receives it through physical replication.
  python mes_env.py up [--lots N]   create database, tables, publication; seed when empty (idempotent)
  python mes_env.py accounts         create or refresh the least-privilege accounts (also part of `up`)
  python mes_env.py status
mes_audit is the verification aid: the writer adds one token per transaction, the ground truth that
verdandi-cdc verify checks against the sink. It is captured but kept out of the retained tables.

Least-privilege accounts of Verdandi on this source (the harness's writer and verifier stay on postgres):
  verdandi_capture  the collector: LOGIN REPLICATION, SELECT on the four published tables only, at most
                 CAPTURE_CONN_LIMIT sessions; logical replication into verdandimes only (pg_hba rejects its
                 physical replication, i.e. base backups, and every other database)
  verdandi_monitor  the Governor's capture metrics: LOGIN without REPLICATION and without table privileges,
                 statement_timeout 2 s, at most MONITOR_CONN_LIMIT sessions; verdandimes only
  verdandi_reconcile the reconciler (verdandi-cdc reconcile): LOGIN without REPLICATION, SELECT on the three
                 retained tables only, at most RECONCILE_CONN_LIMIT sessions; verdandimes only. Its own account keeps
                 the collector's session budget whole (a blocking snapshot uses all of it)
The database's TEMPORARY privilege is revoked from PUBLIC, so no account can create temporary tables.
"""
import argparse, os, subprocess, sys
from pathlib import Path

PRIMARY, STANDBY = 'verdandi-cdc-primary', 'verdandi-cdc-standby'
DB = 'verdandimes'
PW = 'verdandi-cdc-only'  # local test fixture, not a production credential
DSN = f'postgres://postgres:{PW}@127.0.0.1:58110/{DB}'
BIN = Path(os.environ.get('VERDANDI_CDC_BIN') or Path(__file__).resolve().parents[1] / 'cdc' / 'verdandi-cdc.exe')
SCHEMA = """
CREATE TABLE IF NOT EXISTS lot(lot_id text PRIMARY KEY, product text NOT NULL, line text NOT NULL,
  started_at timestamptz NOT NULL, state text NOT NULL);
CREATE TABLE IF NOT EXISTS inspection(insp_id bigint PRIMARY KEY, lot_id text NOT NULL, station text NOT NULL,
  measured_at timestamptz NOT NULL, value double precision NOT NULL, result text NOT NULL);
CREATE TABLE IF NOT EXISTS defect(defect_id bigint PRIMARY KEY, lot_id text NOT NULL, station text NOT NULL,
  code text NOT NULL, qty int NOT NULL);
CREATE TABLE IF NOT EXISTS mes_audit(token text PRIMARY KEY, ops int NOT NULL, created timestamptz NOT NULL DEFAULT now());
GRANT SELECT ON lot, inspection, defect, mes_audit TO repl;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname='verdandi_mes_pub') THEN
    CREATE PUBLICATION verdandi_mes_pub FOR TABLE lot, inspection, defect, mes_audit;
  END IF;
END $$;
"""


CAPTURE_CONN_LIMIT, MONITOR_CONN_LIMIT, RECONCILE_CONN_LIMIT = 4, 2, 1
ACCOUNTS = f"""
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='verdandi_capture') THEN CREATE ROLE verdandi_capture; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='verdandi_monitor') THEN CREATE ROLE verdandi_monitor; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='verdandi_reconcile') THEN CREATE ROLE verdandi_reconcile; END IF;
END $$;
ALTER ROLE verdandi_capture LOGIN REPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT {CAPTURE_CONN_LIMIT} PASSWORD '{PW}';
ALTER ROLE verdandi_monitor LOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT {MONITOR_CONN_LIMIT} PASSWORD '{PW}';
ALTER ROLE verdandi_monitor SET statement_timeout = '2s';
ALTER ROLE verdandi_reconcile LOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT {RECONCILE_CONN_LIMIT} PASSWORD '{PW}';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM verdandi_capture, verdandi_monitor, verdandi_reconcile;
GRANT SELECT ON lot, inspection, defect, mes_audit TO verdandi_capture;
GRANT SELECT ON lot, inspection, defect TO verdandi_reconcile;
-- The collector reads its own walsender's write_lsn and reply_time (Handler.quiet). pg_stat_replication shows them only
-- to pg_read_all_stats, even for the role's own walsender, and that role also shows every session's statement text. So
-- a function owned by a NOLOGIN role holding it returns the two columns, for the calling account's walsenders only
-- (session_user), and the capture account may only execute it. One transaction: no state with both or neither.
BEGIN;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='verdandi_ops_owner') THEN CREATE ROLE verdandi_ops_owner; END IF;
END $$;
ALTER ROLE verdandi_ops_owner NOLOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS INHERIT;
GRANT pg_read_all_stats TO verdandi_ops_owner;
CREATE SCHEMA IF NOT EXISTS verdandi_ops AUTHORIZATION verdandi_ops_owner;
REVOKE ALL ON SCHEMA verdandi_ops FROM PUBLIC;
CREATE OR REPLACE FUNCTION verdandi_ops.walsender_reply(slot name) RETURNS TABLE (write_lsn pg_lsn, reply_time timestamptz)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  AS $f$ SELECT r.write_lsn, r.reply_time FROM pg_catalog.pg_replication_slots s
         JOIN pg_catalog.pg_stat_replication r ON r.pid = s.active_pid
         WHERE s.slot_name = slot AND r.usename = session_user $f$;
ALTER FUNCTION verdandi_ops.walsender_reply(name) OWNER TO verdandi_ops_owner;
REVOKE ALL ON FUNCTION verdandi_ops.walsender_reply(name) FROM PUBLIC;
GRANT USAGE ON SCHEMA verdandi_ops TO verdandi_capture;
GRANT EXECUTE ON FUNCTION verdandi_ops.walsender_reply(name) TO verdandi_capture;
REVOKE pg_read_all_stats FROM verdandi_capture;
COMMIT;
REVOKE TEMPORARY ON DATABASE {DB} FROM PUBLIC;
"""
HBA_MARK = '# verdandi least-privilege accounts (experiments/vslice/mes_env.py)'
HBA = [HBA_MARK,
       'local all verdandi_capture reject', 'local all verdandi_monitor reject', 'local all verdandi_reconcile reject',
       'local replication verdandi_capture reject',
       'host replication verdandi_capture all reject', 'host replication verdandi_monitor all reject',
       'host replication verdandi_reconcile all reject',
       f'host {DB} verdandi_capture all scram-sha-256', f'host {DB} verdandi_monitor all scram-sha-256',
       f'host {DB} verdandi_reconcile all scram-sha-256',
       'host all verdandi_capture all reject', 'host all verdandi_monitor all reject', 'host all verdandi_reconcile all reject']


def psql(db, sql):
    r = subprocess.run(['docker', 'exec', '-i', PRIMARY, 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db, '-tA'],
                       input=sql, capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    return r.stdout.strip()


def accounts():
    """Roles on the primary (the standby gets them through replication) and the pg_hba rules, placed ahead of
    the image's own lines on both nodes, since the first matching line decides. A block written before (from the
    mark through its verdandi_ account lines) is replaced, so a new account's rules reach existing containers."""
    psql(DB, ACCOUNTS)
    for node in (PRIMARY, STANDBY):
        cur = subprocess.run(['docker', 'exec', node, 'sh', '-c', 'cat "$PGDATA/pg_hba.conf"'],
                             capture_output=True, text=True, check=True).stdout.splitlines()
        if HBA_MARK in cur:
            i = j = cur.index(HBA_MARK)
            while j + 1 < len(cur) and ' verdandi_' in cur[j + 1]:
                j += 1
            cur = cur[:i] + cur[j + 1:]
        r = subprocess.run(['docker', 'exec', '-i', node, 'sh', '-c',
                            'cat > "$PGDATA/pg_hba.conf" && psql -U postgres -tAc "SELECT pg_reload_conf()"'],
                           input='\n'.join(HBA + cur) + '\n', capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
    print(f'accounts: verdandi_capture, verdandi_monitor, verdandi_reconcile; pg_hba on {PRIMARY}, {STANDBY}')


def up(lots):
    if not psql('postgres', f"SELECT 1 FROM pg_database WHERE datname='{DB}'"):
        psql('postgres', f'CREATE DATABASE {DB}')
    psql(DB, SCHEMA)
    accounts()
    if psql(DB, 'SELECT count(*) FROM lot') == '0':
        r = subprocess.run([str(BIN), 'mes-seed', DSN, str(lots), '1'], capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        print(r.stdout.strip())
    status()


def status():
    print(psql(DB, "SELECT 'lot='||(SELECT count(*) FROM lot)||' inspection='||(SELECT count(*) FROM inspection)"
                   "||' defect='||(SELECT count(*) FROM defect)||' audit='||(SELECT count(*) FROM mes_audit)"))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('action', choices=['up', 'accounts', 'status'])
    p.add_argument('--lots', type=int, default=2000)
    a = p.parse_args()
    {'up': lambda: up(a.lots), 'accounts': accounts, 'status': status}[a.action]()
