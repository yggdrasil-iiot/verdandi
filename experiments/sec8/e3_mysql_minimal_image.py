"""E3 (STANDBY-OPTION §8): when a source session uses binlog_row_image=MINIMAL, what row image does the
replica (global binlog_row_image=FULL, log_replica_updates=ON) write to its own binary log?

Unregistered observation on verdandi-prot-mysql / verdandi-prot-mysql-replica. Own schema sec8.
The rows events of one known transaction are read from each node's own binary log over the replication
protocol with experiments/sec8/binlogimg (column bitmaps of the before and after images).
"""
import json, os, subprocess, sys, time

sys.path.insert(0, 'experiments/protect')
import protect_mysql as pm  # noqa: E402


TOOL = os.environ.get('SEC8_BINLOGIMG', 'binlogimg.exe')  # built from experiments/sec8/binlogimg


def decode(node, gtid):
    """Rows events of one GTID from the node's own binary log (mysql:8.4 ships no mysqlbinlog)."""
    sid, gno = gtid.split(':')
    r = subprocess.run([TOOL, '127.0.0.1', str(pm.NODES[node]['port']), 'root', pm.PW, sid, gno],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f'{node}: {r.stderr.strip()}')
    return json.loads(r.stdout)


def main():
    out = {'experiment': 'E3', 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'source_global': pm.sql('source', 'SELECT @@version, @@GLOBAL.binlog_row_image, @@GLOBAL.binlog_format'),
           'replica_global': pm.sql('replica', 'SELECT @@version, @@GLOBAL.binlog_row_image, @@log_replica_updates')}
    pm.sql('source', 'CREATE DATABASE IF NOT EXISTS sec8; DROP TABLE IF EXISTS sec8.w; '
                     'CREATE TABLE sec8.w (id int PRIMARY KEY, a int, b varchar(20), c int) ENGINE=InnoDB; '
                     "INSERT INTO sec8.w VALUES (1, 10, 'keep', 100);")
    before = pm.sql('source', 'SELECT @@gtid_executed').replace('\n', '')
    pm.sql('source', "SET SESSION binlog_row_image = 'MINIMAL'; UPDATE sec8.w SET c = 101 WHERE id = 1;")
    after = pm.sql('source', 'SELECT @@gtid_executed').replace('\n', '')
    gtid = pm.sql('source', f"SELECT GTID_SUBTRACT('{after}', '{before}')")
    out['update_gtid'] = gtid
    pm.caught_up()
    out['source_event'] = decode('source', gtid)
    out['replica_event'] = decode('replica', gtid)
    out['replica_row'] = pm.sql('replica', 'SELECT * FROM sec8.w')

    def full(ev):
        return all(e['before_image_columns'] == list(range(1, e['columns'] + 1)) and
                   e['after_image_columns'] == list(range(1, e['columns'] + 1)) for e in ev['events'])
    out['source_full_image'] = full(out['source_event'])
    out['replica_full_image'] = full(out['replica_event'])
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
