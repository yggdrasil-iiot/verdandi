"""MySQL collector check (step 7, docs/DIRECTION-CORE-CLAIMS-20261112.md): verdandi.intake.MySqlMain on the MySQL MES
source keeps the retained sink's contract. Unregistered.

  python m2_mysql_collector.py <out-dir> --bin-dir <dir with verdandi-cdc.exe, verdandi-fanout.exe>

Steps (engine_mysql.py up and mes_env_mysql.py up first; src/intake-pg built):
  initial  initial sync under the budget, then 30 s of MES load; the sink equals the source and every audit token
           streamed (verdandi-cdc verify mysqlmes)
  kill     hard kill during load, start again: the stream resumes from the offsets, the sink equals the source again
  purge    collector stopped, load, binary logs purged past its cursor: the start records GAP and resyncs
           (GAP_RESYNCED), the sink equals the source again
  idle     the reconciler's wait position set to the source head after a transaction outside the captured database:
           the sink reaches it within 30 s, through the cursor (Debezium emits the transaction's BEGIN/END without
           changes) or through sink_cursor.quiet_pos (the heartbeat's read-through GTID set); `via` records which
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
from vslice import Slice, cm  # noqa: E402
from engine_mysqlmes import MYSQLMES  # noqa: E402
from engine_mysql import sql  # noqa: E402

SOURCE = 'verdandi-cdc-mysql'


def load(s, name, seconds, rate=30):
    prof = {'dsn': s.engine.writer_dsn, 'conns': 4, 'max_ops': 5, 'seed': 7, 'queue_cap': 4000, 'timeout_ms': 10000,
            'phases': [{'name': name, 'seconds': seconds, 'rate': rate, 'read_frac': 0.0}], 'out': str(s.out / f'load-{name}')}
    p = s.out / f'profile-{name}.json'
    p.write_text(json.dumps(prof))
    return subprocess.Popen([str(cm.BIN), 'mes-load', str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def head():
    return int(sql(SOURCE, 'SELECT @@GLOBAL.gtid_executed').replace('\n', '').split('-')[-1])


def sink(q):
    return cm.psql('verdandi-cdc-sink', MYSQLMES.sink_db, q)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    a = ap.parse_args()
    s = Slice(a.out, a.bin_dir, 'mysqlmes_m2', node='source', engine=MYSQLMES())
    res = {'source': s.source_counts()}
    s.reset()
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started()
        w = load(s, 'initial', 30)
        w.wait()
        v, t = s.catch_up()
        res['initial'] = {'verify': v, 'catch_up_s': t}
        s.note('initial', **res['initial'])

        w = load(s, 'kill', 40)
        time.sleep(15)
        s.stop()
        s.note('killed')
        time.sleep(5)
        s.start()
        w.wait()
        v, t = s.catch_up()
        res['kill'] = {'verify': v, 'catch_up_s': t, 'starts': s.started_count()}
        s.note('kill', **res['kill'])

        s.stop()
        w = load(s, 'purge', 15)
        w.wait()
        sql(SOURCE, 'FLUSH BINARY LOGS;')
        current = sql(SOURCE, 'SHOW BINARY LOGS').splitlines()[-1].split()[0]
        sql(SOURCE, f"PURGE BINARY LOGS TO '{current}';")
        purged = sql(SOURCE, 'SELECT @@GLOBAL.gtid_purged')
        s.start()
        s.wait_started()
        v, t = s.catch_up(resyncs=1)
        res['purge'] = {'gtid_purged': purged, 'verify': v, 'catch_up_s': t, 'coverage': s.coverage(),
                        'states': sink("SELECT string_agg(state, ',' ORDER BY seq) FROM sink_coverage WHERE slot='mysqlmes_m2'")}
        s.note('purge', **res['purge'])

        # idle: a transaction outside the captured tables moves the head without any captured change
        sql(SOURCE, 'INSERT INTO verdandicdc.cdc_audit(token, ops) VALUES (UUID(), 0);')
        h = head()
        sink("CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL, "
             "tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now())")
        sink(f"INSERT INTO sink_reconcile_progress(slot,version,pass,tbl,wait_pos) VALUES('mysqlmes_m2',0,0,'',"
             f"decode(lpad(to_hex({h}),16,'0'),'hex')) ON CONFLICT (slot) DO UPDATE SET wait_pos=EXCLUDED.wait_pos")
        t0, reached, via = time.time(), None, None
        while time.time() - t0 < 30:
            c, q = sink("SELECT ('x'||encode(src_pos,'hex'))::bit(64)::bigint || ',' || "
                        "coalesce(('x'||encode(quiet_pos,'hex'))::bit(64)::bigint, 0) FROM sink_cursor WHERE slot='mysqlmes_m2'").split(',')
            if int(c) >= h or int(q) >= h:
                reached, via = round(time.time() - t0, 1), 'cursor' if int(c) >= h else 'quiet'
                break
            time.sleep(1)
        cursor = sink("SELECT ('x'||encode(src_pos,'hex'))::bit(64)::bigint FROM sink_cursor WHERE slot='mysqlmes_m2'")
        res['idle'] = {'head': h, 'cursor': int(cursor), 'reached_s': reached, 'via': via}
        s.note('idle', **res['idle'])
    finally:
        s.close()
    res['checks'] = {
        'initial_equal': res['initial']['verify']['state_equal'] and res['initial']['verify']['audit_txns_not_in_stream'] == 0,
        'kill_equal': res['kill']['verify']['state_equal'] and res['kill']['verify']['audit_txns_not_in_stream'] == 0,
        'purge_gap_resynced': res['purge']['states'].endswith('GAP,GAP_RESYNCED') and res['purge']['verify']['state_equal'],
        'idle_wait_reached': res['idle']['reached_s'] is not None,
    }
    res['pass'] = all(res['checks'].values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res['checks']), res['pass'])


if __name__ == '__main__':
    main()
