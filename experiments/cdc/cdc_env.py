"""Dedicated PostgreSQL 16 primary + physical standby (+ the shared sink) for log-based capture tests.

Separate from the eidos-mp-* load-test sources, whose configuration stays untouched.
  python cdc_env.py up [--wal-cap-mb N]   create network, primary, standby (idempotent)
  python cdc_env.py down                  remove containers and volumes
  python cdc_env.py status
"""
import argparse, subprocess, time, sys

NET = 'eidos-cdc-20261020'
PRIMARY, STANDBY, SINK = 'verdandi-cdc-primary', 'verdandi-cdc-standby', 'verdandi-cdc-sink'
PORTS = {PRIMARY: 58110, STANDBY: 58111, SINK: 58112}
IMAGE = 'postgres:16'
PASSWORD = 'verdandi-cdc-only'  # local test fixture, not a production credential
INIT = r"""
echo "host replication all all scram-sha-256" >> "$PGDATA/pg_hba.conf"
psql -v ON_ERROR_STOP=1 -U postgres -d verdandicdc <<'SQL'
CREATE ROLE repl WITH LOGIN REPLICATION PASSWORD 'verdandi-cdc-only';
CREATE TABLE cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note text NOT NULL, ver bigint NOT NULL);
CREATE TABLE cdc_audit(token text PRIMARY KEY, ops int NOT NULL, created timestamptz NOT NULL DEFAULT now());
CREATE TABLE wal_filler(id bigint, pad text);
GRANT SELECT ON cdc_src, cdc_audit TO repl;
CREATE PUBLICATION verdandi_pub FOR TABLE cdc_src, cdc_audit;
SQL
"""


def sh(*cmd, check=True):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def exists(name):
    return sh('docker', 'inspect', name, check=False).returncode == 0


def wait_sql(name, sql, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        r = sh('docker', 'exec', name, 'psql', '-U', 'postgres', '-d', 'verdandicdc', '-tAc', sql, check=False)
        if r.returncode == 0:
            return r.stdout.strip()
        time.sleep(1)
    raise RuntimeError(f'{name}: {sql} not ready')


def up(cap_mb):
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    for name in (PRIMARY, STANDBY, SINK):
        if exists(name):
            sh('docker', 'start', name, check=False)  # containers stopped since an earlier run
    if not exists(PRIMARY):
        sh('docker', 'volume', 'create', PRIMARY + '-data')
        sh('docker', 'run', '-d', '--name', PRIMARY, '--network', NET, '-p', f'127.0.0.1:{PORTS[PRIMARY]}:5432',
           '--cpus', '1', '--memory', '768m', '-e', f'POSTGRES_PASSWORD={PASSWORD}', '-e', 'POSTGRES_DB=verdandicdc',
           '-v', PRIMARY + '-data:/var/lib/postgresql/data', IMAGE, 'bash', '-c',
           f"mkdir -p /docker-entrypoint-initdb.d && cat > /docker-entrypoint-initdb.d/10-cdc.sh <<'EOF'\n{INIT}\nEOF\n"
           'exec docker-entrypoint.sh postgres -c wal_level=logical -c max_wal_senders=10 -c max_replication_slots=10 '
           f'-c max_slot_wal_keep_size={cap_mb}MB -c wal_keep_size=0 -c hot_standby=on -c synchronous_commit=on')
    wait_sql(PRIMARY, "SELECT 1 FROM pg_publication WHERE pubname='verdandi_pub'")
    if not exists(STANDBY):
        sh('docker', 'volume', 'create', STANDBY + '-data')
        boot = ('set -e; if [ ! -s "$PGDATA/PG_VERSION" ]; then '
                f'gosu postgres pg_basebackup -h {PRIMARY} -U repl -D "$PGDATA" -R -X stream -C -S standby1; fi; '
                'chmod 700 "$PGDATA"; exec gosu postgres postgres -c hot_standby=on -c hot_standby_feedback=on '
                '-c wal_level=logical -c max_wal_senders=10 -c max_replication_slots=10 '
                f'-c max_slot_wal_keep_size={cap_mb}MB')
        sh('docker', 'run', '-d', '--name', STANDBY, '--network', NET, '-p', f'127.0.0.1:{PORTS[STANDBY]}:5432',
           '--cpus', '1', '--memory', '768m', '-e', f'PGPASSWORD={PASSWORD}', '-e', 'PGDATA=/var/lib/postgresql/data/pgdata',
           '-v', STANDBY + '-data:/var/lib/postgresql/data', IMAGE, 'bash', '-c', boot)
    wait_sql(STANDBY, 'SELECT pg_is_in_recovery()')
    if not exists(SINK):
        sh('docker', 'volume', 'create', SINK + '-data')
        sh('docker', 'run', '-d', '--name', SINK, '--network', NET, '-p', f'127.0.0.1:{PORTS[SINK]}:5432',
           '--cpus', '1', '--memory', '512m', '-e', f'POSTGRES_PASSWORD={PASSWORD}', '-e', 'POSTGRES_DB=verdandisink',
           '-v', SINK + '-data:/var/lib/postgresql/data', IMAGE)
    end = time.time() + 90
    while sh('docker', 'exec', SINK, 'psql', '-U', 'postgres', '-d', 'verdandisink', '-tAc', 'SELECT 1', check=False).returncode:
        if time.time() > end:
            raise RuntimeError('sink not ready')
        time.sleep(1)
    status()


def down():
    for name in (SINK, STANDBY, PRIMARY):
        sh('docker', 'rm', '-f', name, check=False)
        sh('docker', 'volume', 'rm', name + '-data', check=False)
    sh('docker', 'network', 'rm', NET, check=False)


def status():
    for name in (PRIMARY, STANDBY):
        if exists(name):
            print(name, PORTS[name], wait_sql(name, "SELECT pg_is_in_recovery()||' '||current_setting('wal_level')||' cap='||current_setting('max_slot_wal_keep_size')"))
    if exists(PRIMARY):
        print(wait_sql(PRIMARY, "SELECT string_agg(slot_name||':'||slot_type||':'||coalesce(wal_status,'-'),', ') FROM pg_replication_slots"))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('action', choices=['up', 'down', 'status'])
    p.add_argument('--wal-cap-mb', type=int, default=256)
    a = p.parse_args()
    {'up': lambda: up(a.wal_cap_mb), 'down': down, 'status': status}[a.action]()
