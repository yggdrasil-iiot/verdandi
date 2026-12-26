"""E2 (STANDBY-OPTION §8): on a MySQL 8.4 replica, does an open read transaction hold a metadata
lock that makes the applier wait on a replicated DDL, and do later unrelated commits of the same
channel wait behind it (replica_preserve_commit_order=ON)?

Unregistered observation on verdandi-prot-mysql / verdandi-prot-mysql-replica. Own schema sec8.
"""
import json, subprocess, sys, time

sys.path.insert(0, 'experiments/protect')
import protect_mysql as pm  # noqa: E402

HOLD_S = 20


def subset(gtids):
    return pm.sql('replica', f"SELECT GTID_SUBSET('{gtids}', @@GLOBAL.gtid_executed)") == '1'


def sample():
    return {
        't': round(time.time() - T0, 2),
        'pending_mdl': pm.sql('replica', "SELECT OBJECT_SCHEMA, OBJECT_NAME, LOCK_TYPE, LOCK_STATUS FROM "
                                         "performance_schema.metadata_locks WHERE OBJECT_SCHEMA = 'sec8' "
                                         "ORDER BY LOCK_STATUS"),
        'waiting': pm.sql('replica', "SELECT STATE FROM performance_schema.processlist WHERE STATE LIKE "
                                     "'%metadata lock%' OR STATE LIKE '%preceding transaction%'"),
        'workers': pm.sql('replica', 'SELECT WORKER_ID, SERVICE_STATE, APPLYING_TRANSACTION FROM '
                                     'performance_schema.replication_applier_status_by_worker'),
        'u_applied': subset(U_GTIDS),
    }


def main():
    global T0, U_GTIDS
    out = {'experiment': 'E2', 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'replica_settings': pm.sql('replica', 'SELECT @@version, @@replica_preserve_commit_order, '
                                                 '@@replica_parallel_workers, @@replica_parallel_type')}
    pm.sql('source', 'CREATE DATABASE IF NOT EXISTS sec8; DROP TABLE IF EXISTS sec8.t, sec8.u; '
                     'CREATE TABLE sec8.t (id int PRIMARY KEY, a int) ENGINE=InnoDB; '
                     'CREATE TABLE sec8.u (id int AUTO_INCREMENT PRIMARY KEY, x int) ENGINE=InnoDB; '
                     'INSERT INTO sec8.t VALUES (1, 1);')
    pm.caught_up()
    # Replica reader: keep a transaction open after one SELECT on sec8.t.
    r = subprocess.Popen(['docker', 'exec', '-i', pm.NODES['replica']['name'], 'mysql', '-h127.0.0.1', '-uroot',
                          f'-p{pm.PW}', '-N', '-B', '--unbuffered'],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    r.stdin.write('START TRANSACTION; SELECT COUNT(*) FROM sec8.t;\n'); r.stdin.flush()
    out['reader_first_select'] = r.stdout.readline().strip()
    T0 = time.time()
    pm.sql('source', 'ALTER TABLE sec8.t ADD COLUMN b int')
    out['source_alter_s'] = round(time.time() - T0, 2)
    pm.sql('source', 'INSERT INTO sec8.u (x) VALUES (1)')
    U_GTIDS = pm.sql('source', 'SELECT @@gtid_executed').replace('\n', '')
    samples = []
    while time.time() - T0 < HOLD_S:
        samples.append(sample())
        time.sleep(2)
    out['while_held'] = samples
    r.stdin.write('COMMIT;\n'); r.stdin.close(); r.wait(timeout=30)
    t_release = time.time()
    while not subset(U_GTIDS) and time.time() - t_release < 60:
        time.sleep(0.1)
    out['u_applied_after_release_s'] = round(time.time() - t_release, 2)
    out['after_release'] = sample()
    # The applier's wait shows as an EXCLUSIVE metadata lock PENDING on sec8.t (processlist STATE of
    # replication workers is not matched by the filter above, so it is not used for the verdict).
    out['blocked_while_held'] = all(not s['u_applied'] and 'EXCLUSIVE\tPENDING' in s['pending_mdl'] for s in samples)
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
