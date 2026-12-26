"""One-off: rename the live CDC test cluster (primary, standby, sink) from the Eidos names to the Verdandi names in
place, without removing any container, volume or data (docs/RENAME-VERDANDI.md).

  python tools/rename_runtime_verdandi.py [--dry-run]

Renames, idempotently: databases (eidoscdc, eidosmes on the primary; eidossink*, eidosvs on the sink), roles
(eidos_capture, eidos_monitor, eidos_reconcile; SCRAM secrets survive a rename), publications (eidos_pub,
eidos_mes_pub), the fixture password of every login role to the new fixture password, the standby's
primary_conninfo, and the containers. Docker volumes and the dated network cannot be renamed in place and keep
their names. Stopped clusters of earlier recorded runs (eidos-prot-*, eidos-cdc-mysql/-mssql/-oracle) are left as
they are.
"""
import subprocess, sys, time

OLD_PW, NEW_PW = 'eidos' + '-cdc-only', 'verdandi-cdc-only'
CONTAINERS = [('eidos' + '-cdc-primary', 'verdandi-cdc-primary'), ('eidos' + '-cdc-standby', 'verdandi-cdc-standby'),
              ('eidos' + '-cdc-sink', 'verdandi-cdc-sink')]
DRY = '--dry-run' in sys.argv


def sh(*cmd, check=True):
    print('$', ' '.join(cmd)[:200])
    if DRY:
        return ''
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def q(container, db, sql, check=True):
    return sh('docker', 'exec', container, 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db, '-tAc', sql, check=check)


def exists(name):
    return subprocess.run(['docker', 'inspect', name], capture_output=True).returncode == 0


def rename_db(c, old, new):
    if q(c, 'postgres', f"SELECT 1 FROM pg_database WHERE datname='{old}'") == '1' or DRY:
        q(c, 'postgres', f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='{old}' AND pid <> pg_backend_pid()")
        q(c, 'postgres', f'ALTER DATABASE {old} RENAME TO {new}')


def main():
    old = 'eidos'
    p, s, k = (n for n, _ in CONTAINERS)
    if not exists(p):  # already renamed
        p, s, k = (n for _, n in CONTAINERS)
    # primary: databases, roles, publications, passwords
    for d in ('cdc', 'mes'):
        rename_db(p, old + d, 'verdandi' + d)
    for r in ('capture', 'monitor', 'reconcile'):
        if q(p, 'postgres', f"SELECT 1 FROM pg_roles WHERE rolname='{old}_{r}'") == '1' or DRY:
            q(p, 'postgres', f'ALTER ROLE {old}_{r} RENAME TO verdandi_{r}')
    for db, pub in (('verdandicdc', 'pub'), ('verdandimes', 'mes_pub')):
        if q(p, db, f"SELECT 1 FROM pg_publication WHERE pubname='{old}_{pub}'") == '1' or DRY:
            q(p, db, f'ALTER PUBLICATION {old}_{pub} RENAME TO verdandi_{pub}')
    for r in ('postgres', 'repl', 'verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile'):
        q(p, 'postgres', f"ALTER ROLE {r} PASSWORD '{NEW_PW}'")
    # sink: databases and password
    for d in ('sink', 'sink_mssql', 'sink_oracle', 'sink_mysql', 'vs'):
        rename_db(k, old + d, 'verdandi' + d)
    q(k, 'postgres', f"ALTER ROLE postgres PASSWORD '{NEW_PW}'")
    # containers, then the standby's connection to the primary under its new name and password
    for o, n in CONTAINERS:
        if exists(o):
            sh('docker', 'rename', o, n)
    conninfo = (f"user=repl password=''{NEW_PW}'' channel_binding=prefer host=''verdandi-cdc-primary'' port=5432 "
                'sslmode=prefer target_session_attrs=any')
    q('verdandi-cdc-standby', 'postgres', f"ALTER SYSTEM SET primary_conninfo = '{conninfo}'")
    q('verdandi-cdc-standby', 'postgres', 'SELECT pg_reload_conf()')
    if not DRY:
        end = time.time() + 60
        while q('verdandi-cdc-primary', 'postgres', "SELECT count(*) FROM pg_stat_replication WHERE state='streaming'") != '1':
            if time.time() > end:
                raise RuntimeError('standby did not reconnect')
            time.sleep(1)
    print('renamed; standby streaming')


if __name__ == '__main__':
    main()
