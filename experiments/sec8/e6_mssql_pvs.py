"""E6 (STANDBY-OPTION §8): with accelerated database recovery (ADR) on, how much does a long transaction
held on a SQL Server 2022 readable secondary hold up persistent version store (PVS) cleanup and the
ghost cleanup low-water mark on the primary? Phases: baseline, secondary snapshot transaction held,
after release, while the primary updates rows continuously.

Unregistered observation on the sec8 read-scale AG (experiments/sec8/mssql_ag.py). Shows this
deployment only.
"""
import json, subprocess, sys, time

sys.path.insert(0, 'experiments/sec8')
import mssql_ag as ag  # noqa: E402

PHASES = [('baseline', 180), ('secondary_tx_held', 480), ('after_release', 300)]
ROWS = 200_000
LOG = 'experiments/sec8/results/e6-samples.jsonl'
PVS = ("SELECT persistent_version_store_size_kb, oldest_active_transaction_id, secondary_low_water_mark, "
       "pvs_off_row_page_skipped_low_water_mark, pvs_off_row_page_skipped_min_useful_xts "
       "FROM sys.dm_tran_persistent_version_store_stats WHERE database_id = DB_ID('sec8')")
GHOST = ("SELECT r.replica_server_name, d.low_water_mark_for_ghosts FROM sys.dm_hadr_database_replica_states d "
         "JOIN sys.availability_replicas r ON r.replica_id = d.replica_id WHERE d.database_id = DB_ID('sec8')")


def q(node, text, db='sec8'):
    return ag.sql(node, 'SET NOCOUNT ON; ' + text, db=db)


def session(node):
    return subprocess.Popen(['docker', 'exec', '-i', ag.NODES[node]['name'], *ag.SQLCMD, '-d', 'sec8'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def main():
    total = sum(d for _, d in PHASES) + 30
    out = {'experiment': 'E6', 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'phases': PHASES}
    if q('ag1', "SELECT is_accelerated_database_recovery_on FROM sys.databases WHERE name = 'sec8'",
         db='master') != '1':
        ag.sql('ag1', 'ALTER DATABASE sec8 SET ACCELERATED_DATABASE_RECOVERY = ON')
    out['adr_on'] = {n: q(n, "SELECT is_accelerated_database_recovery_on FROM sys.databases WHERE name = 'sec8'",
                          db='master') for n in ag.NODES}
    if q('ag1', "SELECT COUNT(*) FROM sys.tables WHERE name = 'big'") == '0':
        q('ag1', f"""CREATE TABLE dbo.big (id int PRIMARY KEY, v bigint NOT NULL, pad char(200) NOT NULL DEFAULT 'x');
WITH g AS (SELECT TOP ({ROWS}) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS n
           FROM sys.all_objects a CROSS JOIN sys.all_objects b)
INSERT INTO dbo.big (id, v) SELECT n, 0 FROM g;""")
    end = time.time() + 300
    while q('ag2', 'SELECT COUNT(*) FROM dbo.big') != str(ROWS):
        if time.time() > end:
            raise RuntimeError('dbo.big not on ag2')
        time.sleep(3)
    load = session('ag1')
    load.stdin.write(f"""DECLARE @end datetime2 = DATEADD(second, {total}, SYSUTCDATETIME());
WHILE SYSUTCDATETIME() < @end
BEGIN
  UPDATE dbo.big SET v = v + 1 WHERE id = 1 + ABS(CHECKSUM(NEWID())) % {ROWS};
  WAITFOR DELAY '00:00:00.010';
END
GO
""")
    load.stdin.flush()
    t0, samples, reader = time.time(), [], None
    for name, dur in PHASES:
        if name == 'secondary_tx_held':
            reader = session('ag2')
            reader.stdin.write('BEGIN TRAN; SELECT SUM(v) FROM dbo.big;\nGO\n'); reader.stdin.flush()
        if name == 'after_release' and reader:
            reader.stdin.write('COMMIT;\nGO\nexit\n'); reader.stdin.close()
            out['reader_output'] = reader.stdout.read().strip(); reader.wait(timeout=60)
        stop = time.time() + dur
        while time.time() < stop:
            samples.append({'t': round(time.time() - t0, 1), 'phase': name,
                            'pvs': q('ag1', PVS), 'ghost': q('ag1', GHOST, db='master'),
                            'secondary_pvs': q('ag2', PVS)})
            with open(LOG, 'a', encoding='utf-8') as f:  # kept even if the run fails later
                f.write(json.dumps(samples[-1]) + '\n')
            time.sleep(10)
    load.stdin.close()
    try:
        load.wait(timeout=600)
    except subprocess.TimeoutExpired:
        load.kill()
        out['load_session_killed'] = True
    out['samples'] = samples
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
