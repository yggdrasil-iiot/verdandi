"""MySQL 8.4 (or 8.0) source + replica for verdandi-cdc, and the cdc_matrix adapter.

  python engine_mysql.py up | down | status

Source verdandi-cdc-mysql (58120) and replica verdandi-cdc-mysql-replica (58121) run with GTIDs,
ROW binlog and full row metadata. The replica writes its own binlog (log_replica_updates),
so capture can read either node. GTIDs are reset at setup so one source UUID numbers
transactions contiguously from 1. VERDANDI_MYSQL_IMAGE picks another image (mysql:8.0 for the 8.0 compatibility
check, issue R23); the GTID reset statement follows the server version (RESET MASTER before 8.4).
"""
import os
import subprocess, sys, time

try:
    from cdc_matrix import PW
except ImportError:  # standalone env use
    PW = 'verdandi-cdc-only'

NET = 'eidos-cdc-20261020'
IMAGE = os.environ.get('VERDANDI_MYSQL_IMAGE', 'mysql:8.4')
NODES = {'source': ('verdandi-cdc-mysql', 58120, 1), 'replica': ('verdandi-cdc-mysql-replica', 58121, 2)}
SERVER_OPTS = ['--gtid-mode=ON', '--enforce-gtid-consistency=ON', '--binlog-format=ROW', '--binlog-row-metadata=FULL',
               '--binlog-row-image=FULL', '--log-replica-updates=ON']
SETUP = f"""
CREATE DATABASE verdandicdc;
CREATE USER 'repl'@'%' IDENTIFIED BY '{PW}';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'%';
CREATE USER 'cdc'@'%' IDENTIFIED BY '{PW}';
GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO 'cdc'@'%';
GRANT SELECT ON verdandicdc.* TO 'cdc'@'%';
CREATE USER 'verdandi'@'%' IDENTIFIED BY '{PW}';
GRANT ALL ON verdandicdc.* TO 'verdandi'@'%';
CREATE TABLE verdandicdc.cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note varchar(4000) NOT NULL, ver bigint NOT NULL);
CREATE TABLE verdandicdc.cdc_audit(token varchar(64) PRIMARY KEY, ops int NOT NULL, created datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6));
"""


def sh(*cmd, check=True, input=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, input=input)


def sql(container, text, check=True):
    # TCP to 127.0.0.1 so the entrypoint's temporary socket-only server is never used.
    r = sh('docker', 'exec', '-i', container, 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-N', '-B',
           input=text, check=False)
    if check and r.returncode:
        raise RuntimeError(f'{container}: {r.stderr.strip()}')
    return r.stdout.strip()


def wait(container, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        if sh('docker', 'exec', container, 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-e', 'SELECT 1', check=False).returncode == 0:
            return
        time.sleep(2)
    raise RuntimeError(f'{container} not ready')


def reset_gtids(container):
    """RESET BINARY LOGS AND GTIDS exists from 8.4; 8.0 has only RESET MASTER (removed in 8.4)."""
    major, minor = map(int, sql(container, 'SELECT VERSION()').split('.')[:2])
    return 'RESET BINARY LOGS AND GTIDS;\n' if (major, minor) >= (8, 4) else 'RESET MASTER;\n'


def exists(name):
    return sh('docker', 'inspect', name, check=False).returncode == 0


def up():
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    fresh = []
    for node, (name, port, sid) in NODES.items():
        if not exists(name):
            sh('docker', 'run', '-d', '--name', name, '--network', NET, '-p', f'127.0.0.1:{port}:3306', '--cpus', '1',
               '--memory', '768m', '-e', f'MYSQL_ROOT_PASSWORD={PW}', IMAGE, f'--server-id={sid}', *SERVER_OPTS)
            fresh.append(node)
    for name, _, _ in NODES.values():
        wait(name)
    if 'source' in fresh:
        sql(NODES['source'][0], reset_gtids(NODES['source'][0]) + SETUP)
    if 'replica' in fresh:
        sql(NODES['replica'][0], reset_gtids(NODES['replica'][0]) + f"""
CHANGE REPLICATION SOURCE TO SOURCE_HOST='{NODES['source'][0]}', SOURCE_PORT=3306, SOURCE_USER='repl',
  SOURCE_PASSWORD='{PW}', SOURCE_AUTO_POSITION=1, GET_SOURCE_PUBLIC_KEY=1;
START REPLICA;""")
    status()


def down():
    for name, _, _ in NODES.values():
        sh('docker', 'rm', '-f', '-v', name, check=False)


def status():
    for node, (name, port, _) in NODES.items():
        if exists(name):
            print(node, name, port, sql(name, "SELECT @@gtid_executed, @@binlog_format, @@binlog_row_metadata", check=False))
    if exists(NODES['replica'][0]):
        print('replica', sql(NODES['replica'][0], "SELECT SERVICE_STATE FROM performance_schema.replication_applier_status", check=False))


class MySQL:
    """MySQL binlog capture from the source or the replica."""
    name, nodes, sink_db = 'mysql', {'source': 58120, 'replica': 58121}, 'verdandisink_mysql'
    writer_dsn = verify_dsn = f'verdandi:{PW}@tcp(127.0.0.1:58120)/verdandicdc?parseTime=true&loc=UTC&tls=skip-verify'

    def capture_cmd(self, node, slot, sink):
        port = self.nodes[node]
        return ['capture-mysql', f'127.0.0.1:{port}', 'cdc', PW,
                f'cdc:{PW}@tcp(127.0.0.1:{port})/verdandicdc?parseTime=true&loc=UTC&tls=skip-verify', sink, slot,
                str(1000 + NODES[node][2]), '0']

    def reset(self, node, slot):
        pass  # binlog capture keeps no server-side state; the sink holds the position

    cleanup = reset

    def lag(self, node, slot):
        return None

    def stall_until_lost(self, node, slot, lags):
        # MySQL keeps no binlog for an absent consumer: purging past its position is the gap.
        name = NODES[node][0]
        time.sleep(5)  # let the writer commit past the stopped capturer's position
        before = sql(name, 'SELECT @@gtid_executed')
        sql(name, 'FLUSH BINARY LOGS;')
        current = sql(name, 'SHOW BINARY LOGS').splitlines()[-1].split()[0]
        sql(name, f"PURGE BINARY LOGS TO '{current}';")
        purged = sql(name, 'SELECT @@gtid_purged')
        return {'retention_status': 'purged', 'gtid_executed': before, 'gtid_purged': purged}


ENGINE = MySQL

if __name__ == '__main__':
    {'up': up, 'down': down, 'status': status}[sys.argv[1]]()
