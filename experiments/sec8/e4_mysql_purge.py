"""E4 (STANDBY-OPTION §8): does a long consistent snapshot held on a MySQL 8.4 replica delay InnoDB purge
on the source? Source and replica history list lengths (trx_rseg_history_len) are sampled while the
source updates rows continuously: baseline, then with a replica snapshot held, then after release.

Unregistered observation on verdandi-prot-mysql / verdandi-prot-mysql-replica. Own schema sec8. The result
shows this deployment only and is not generalised to other topologies.
"""
import json, subprocess, sys, time

sys.path.insert(0, 'experiments/protect')
import protect_mysql as pm  # noqa: E402

PHASES = [('baseline', 120), ('replica_snapshot_held', 600), ('after_release', 120)]
HLEN = "SELECT COUNT FROM information_schema.INNODB_METRICS WHERE NAME = 'trx_rseg_history_len'"


def session(node):
    return subprocess.Popen(['docker', 'exec', '-i', pm.NODES[node]['name'], 'mysql', '-h127.0.0.1', '-uroot',
                             f'-p{pm.PW}', '-N', '-B', '--unbuffered'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def main():
    total = sum(d for _, d in PHASES) + 30
    out = {'experiment': 'E4', 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'phases': PHASES,
           'metric_enabled': {n: pm.sql(n, "SELECT STATUS FROM information_schema.INNODB_METRICS "
                                           "WHERE NAME = 'trx_rseg_history_len'") for n in pm.NODES}}
    # The mysql client needs a delimiter for the procedure body.
    pm.sql('source', """CREATE DATABASE IF NOT EXISTS sec8;
DROP TABLE IF EXISTS sec8.p;
CREATE TABLE sec8.p (id int PRIMARY KEY, v bigint NOT NULL) ENGINE=InnoDB;
INSERT INTO sec8.p WITH RECURSIVE s(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM s WHERE i < 1000) SELECT i, 0 FROM s;
DROP PROCEDURE IF EXISTS sec8.churn;
DELIMITER //
CREATE PROCEDURE sec8.churn(secs int)
BEGIN
  DECLARE t_end datetime(6) DEFAULT NOW(6) + INTERVAL secs SECOND;
  WHILE NOW(6) < t_end DO
    UPDATE sec8.p SET v = v + 1 WHERE id = 1 + FLOOR(RAND() * 1000);
    DO SLEEP(0.01);
  END WHILE;
END//
DELIMITER ;""")
    pm.caught_up()
    load = session('source')
    load.stdin.write(f'CALL sec8.churn({total});\n'); load.stdin.flush()
    t0 = time.time()
    samples, reader = [], None
    for name, dur in PHASES:
        if name == 'replica_snapshot_held':
            reader = session('replica')
            reader.stdin.write('START TRANSACTION WITH CONSISTENT SNAPSHOT; SELECT SUM(v) FROM sec8.p;\n')
            reader.stdin.flush()
            out['reader_first_sum'] = reader.stdout.readline().strip()
        if name == 'after_release' and reader:
            reader.stdin.write('COMMIT;\n'); reader.stdin.close(); reader.wait(timeout=30)
        end = time.time() + dur
        while time.time() < end:
            samples.append({'t': round(time.time() - t0, 1), 'phase': name,
                            'source_hlen': int(pm.sql('source', HLEN)), 'replica_hlen': int(pm.sql('replica', HLEN)),
                            'source_gtid': pm.sql('source', 'SELECT @@gtid_executed').replace('\n', '')[-12:]})
            time.sleep(5)
    load.stdin.close(); load.wait(timeout=120)
    out['samples'] = samples
    summary = {}
    for name, _ in PHASES:
        ph = [s for s in samples if s['phase'] == name]
        summary[name] = {k: {'min': min(s[k] for s in ph), 'max': max(s[k] for s in ph),
                             'last': ph[-1][k]} for k in ('source_hlen', 'replica_hlen')}
    out['summary'] = summary
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
