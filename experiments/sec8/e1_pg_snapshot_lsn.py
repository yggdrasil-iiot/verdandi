"""E1 (STANDBY-OPTION §8): on a PostgreSQL 16 hot standby, does pg_last_wal_replay_lsn() read
inside a REPEATABLE READ transaction move past a commit that the transaction's snapshot does not see?

Unregistered observation on the protection test cluster (verdandi-prot-pg-primary/standby).
Uses its own table sec8_marker in database postgres; drops nothing else.
"""
import json, sys, time
import psycopg

sys.path.insert(0, 'experiments/protect')
import protect_env as pe  # noqa: E402  (PW: local test fixture)

PRIMARY = f'host=127.0.0.1 port=58210 user=postgres password={pe.PW} dbname=postgres'
STANDBY = f'host=127.0.0.1 port=58211 user=postgres password={pe.PW} dbname=postgres'


def lsn(conn, expr):
    return conn.execute(f'SELECT {expr}::text').fetchone()[0]


def wait_replay(standby_auto, target, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if standby_auto.execute('SELECT pg_wal_lsn_diff(pg_last_wal_replay_lsn(), %s::pg_lsn) >= 0',
                                (target,)).fetchone()[0]:
            return time.time() - t0
        time.sleep(0.05)
    raise TimeoutError(f'standby did not replay {target}')


def main():
    out = {'experiment': 'E1', 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    with psycopg.connect(PRIMARY, autocommit=True) as p, \
         psycopg.connect(STANDBY, autocommit=True) as s_auto, \
         psycopg.connect(STANDBY) as s_tx:
        out['primary_version'] = p.execute('SELECT version()').fetchone()[0]
        out['standby_in_recovery'] = s_auto.execute('SELECT pg_is_in_recovery()').fetchone()[0]
        p.execute('CREATE TABLE IF NOT EXISTS sec8_marker (id int PRIMARY KEY, v int NOT NULL)')
        p.execute('INSERT INTO sec8_marker VALUES (1, 0) ON CONFLICT (id) DO UPDATE SET v = 0')
        wait_replay(s_auto, lsn(p, 'pg_current_wal_insert_lsn()'))

        trials = []
        for i in range(5):
            s_tx.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            v0, r0 = s_tx.execute('SELECT v, pg_last_wal_replay_lsn()::text FROM sec8_marker WHERE id = 1').fetchone()
            p.execute('UPDATE sec8_marker SET v = v + 1 WHERE id = 1')
            commit_end = lsn(p, 'pg_current_wal_insert_lsn()')  # at or after the update's commit record
            v_primary = p.execute('SELECT v FROM sec8_marker WHERE id = 1').fetchone()[0]
            waited = wait_replay(s_auto, commit_end)
            v1, r1 = s_tx.execute('SELECT v, pg_last_wal_replay_lsn()::text FROM sec8_marker WHERE id = 1').fetchone()
            s_tx.execute('COMMIT')
            past = s_auto.execute('SELECT pg_wal_lsn_diff(%s::pg_lsn, %s::pg_lsn) >= 0', (r1, commit_end)).fetchone()[0]
            v_new = s_auto.execute('SELECT v FROM sec8_marker WHERE id = 1').fetchone()[0]
            trials.append({'trial': i, 'v_before': v0, 'replay_before': r0, 'v_primary_after_commit': v_primary,
                           'commit_end_lsn': commit_end, 'wait_s': round(waited, 3),
                           'v_in_same_tx': v1, 'replay_in_same_tx': r1, 'replay_past_commit': past,
                           'v_new_tx': v_new,
                           'decoupled': v1 == v0 and past and v_new == v_primary})
        out['trials'] = trials
        out['all_decoupled'] = all(t['decoupled'] for t in trials)
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
