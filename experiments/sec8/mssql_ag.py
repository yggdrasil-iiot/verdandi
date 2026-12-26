"""Two-node SQL Server 2022 Developer read-scale availability group (CLUSTER_TYPE = NONE) for §8 E5/E6.

Containers verdandi-prot-mssql-ag1 (primary) and verdandi-prot-mssql-ag2 (readable secondary) on the protection
network, same image digest as protect_mssql. Database sec8 is in the group. Test fixture only:
one certificate shared by both endpoints, sa login, no cluster manager (manual failover only).
Usage: python experiments/sec8/mssql_ag.py up|status
"""
import os, subprocess, sys, tempfile, time

sys.path.insert(0, 'experiments/protect')
import protect_env as pe  # noqa: E402
import protect_mssql as pmss  # noqa: E402

NODES = {'ag1': {'name': 'verdandi-prot-mssql-ag1', 'port': 58231, 'cpus': pe.CPUSET['source']},
         'ag2': {'name': 'verdandi-prot-mssql-ag2', 'port': 58232, 'cpus': pe.CPUSET['replica']}}
PW = pmss.SA_PW
SQLCMD = pmss.SQLCMD
CERT_PW = PW  # local test fixture


def sql(node, text, db='master', check=True):
    r = subprocess.run(['docker', 'exec', '-i', NODES[node]['name'], *SQLCMD, '-d', db],
                       capture_output=True, text=True, input=text)
    if check and r.returncode:
        raise RuntimeError(f'{node}: {r.stdout.strip()} {r.stderr.strip()}')
    return r.stdout.strip()


def ready(node, timeout=300):
    end = time.time() + timeout
    while subprocess.run(['docker', 'exec', NODES[node]['name'], *SQLCMD, '-Q', 'SELECT 1'],
                         capture_output=True).returncode:
        if time.time() > end:
            raise RuntimeError(f'{node} not ready')
        time.sleep(3)
    while 'Running' not in sql(node, "SELECT status_desc FROM sys.dm_server_services "
                                     "WHERE servicename LIKE 'SQL Server Agent%'", check=False):
        if time.time() > end:
            raise RuntimeError(f'{node} agent not running')
        time.sleep(3)


def up():
    fresh = []
    for node, n in NODES.items():
        if not pe.exists(n['name']):
            pe.sh('docker', 'run', '-d', '--name', n['name'], '--hostname', node, '--network', pe.NET,
                  '--network-alias', node, '-p', f"127.0.0.1:{n['port']}:1433",
                  '--cpuset-cpus', n['cpus'], '--memory', '2560m', '--memory-swap', '2560m',
                  '-e', 'ACCEPT_EULA=Y', '-e', 'MSSQL_PID=Developer', '-e', f'MSSQL_SA_PASSWORD={PW}',
                  '-e', 'MSSQL_AGENT_ENABLED=true', '-e', 'MSSQL_ENABLE_HADR=1', pmss.IMAGE)
            fresh.append(node)
        else:
            pe.sh('docker', 'start', n['name'], check=False)
    for node in NODES:
        ready(node)
    if fresh != list(NODES):
        if fresh:
            raise RuntimeError(f'only {fresh} are new; rebuild needs both nodes fresh')
        status()
        return
    for node in NODES:
        sql(node, f"EXEC sp_configure 'show advanced options', 1; RECONFIGURE; "
                  f"EXEC sp_configure 'max server memory (MB)', {pmss.MAX_SERVER_MEMORY_MB}; RECONFIGURE;")
    # One certificate for both endpoints: created on ag1, copied to ag2.
    sql('ag1', f"""CREATE MASTER KEY ENCRYPTION BY PASSWORD = '{CERT_PW}';
CREATE CERTIFICATE ag_cert WITH SUBJECT = 'sec8 ag endpoint', EXPIRY_DATE = '2030-12-31';
BACKUP CERTIFICATE ag_cert TO FILE = '/var/opt/mssql/data/ag_cert.cer'
  WITH PRIVATE KEY (FILE = '/var/opt/mssql/data/ag_cert.pvk', ENCRYPTION BY PASSWORD = '{CERT_PW}');""")
    tmp = tempfile.mkdtemp(prefix='sec8ag-')
    for f in ('ag_cert.cer', 'ag_cert.pvk'):
        pe.sh('docker', 'cp', f"{NODES['ag1']['name']}:/var/opt/mssql/data/{f}", os.path.join(tmp, f))
        pe.sh('docker', 'cp', os.path.join(tmp, f), f"{NODES['ag2']['name']}:/var/opt/mssql/data/{f}")
        pe.sh('docker', 'exec', '-u', '0', NODES['ag2']['name'], 'chown', 'mssql', f'/var/opt/mssql/data/{f}')
    sql('ag2', f"""CREATE MASTER KEY ENCRYPTION BY PASSWORD = '{CERT_PW}';
CREATE CERTIFICATE ag_cert FROM FILE = '/var/opt/mssql/data/ag_cert.cer'
  WITH PRIVATE KEY (FILE = '/var/opt/mssql/data/ag_cert.pvk', DECRYPTION BY PASSWORD = '{CERT_PW}');""")
    for node in NODES:
        sql(node, """CREATE ENDPOINT hadr_endpoint STATE = STARTED AS TCP (LISTENER_PORT = 5022)
  FOR DATA_MIRRORING (ROLE = ALL, AUTHENTICATION = CERTIFICATE ag_cert, ENCRYPTION = REQUIRED ALGORITHM AES);""")
    sql('ag1', """CREATE DATABASE sec8;
GO
ALTER DATABASE sec8 SET RECOVERY FULL;
GO
BACKUP DATABASE sec8 TO DISK = 'NUL';
GO
CREATE AVAILABILITY GROUP ag_sec8 WITH (CLUSTER_TYPE = NONE)
  FOR DATABASE sec8 REPLICA ON
  N'ag1' WITH (ENDPOINT_URL = N'tcp://ag1:5022', AVAILABILITY_MODE = ASYNCHRONOUS_COMMIT,
               FAILOVER_MODE = MANUAL, SEEDING_MODE = AUTOMATIC, SECONDARY_ROLE (ALLOW_CONNECTIONS = ALL)),
  N'ag2' WITH (ENDPOINT_URL = N'tcp://ag2:5022', AVAILABILITY_MODE = ASYNCHRONOUS_COMMIT,
               FAILOVER_MODE = MANUAL, SEEDING_MODE = AUTOMATIC, SECONDARY_ROLE (ALLOW_CONNECTIONS = ALL));""")
    sql('ag2', 'ALTER AVAILABILITY GROUP ag_sec8 JOIN WITH (CLUSTER_TYPE = NONE); '
               'ALTER AVAILABILITY GROUP ag_sec8 GRANT CREATE ANY DATABASE;')
    end = time.time() + 300
    while sql('ag2', "SET NOCOUNT ON; SELECT state_desc FROM sys.databases WHERE name = 'sec8'",
              check=False) != 'ONLINE':
        if time.time() > end:
            raise RuntimeError('sec8 did not come online on ag2')
        time.sleep(3)
    status()


def status():
    for node in NODES:
        print(node, sql(node, "SELECT @@SERVERNAME, @@VERSION", check=False).splitlines()[:2])
        print(node, sql(node, "SELECT r.replica_server_name, rs.role_desc, drs.synchronization_state_desc, "
                              "drs.is_suspended FROM sys.dm_hadr_availability_replica_states rs "
                              "JOIN sys.availability_replicas r ON r.replica_id = rs.replica_id "
                              "LEFT JOIN sys.dm_hadr_database_replica_states drs ON drs.replica_id = rs.replica_id "
                              "AND drs.is_local = 1 WHERE rs.is_local = 1", check=False))


if __name__ == '__main__':
    {'up': up, 'status': status}[sys.argv[1]]()
