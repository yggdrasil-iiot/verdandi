"""SQL Server collector check (step 3 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3): verdandi.intake.SqlServerMain
on the SQL Server MES source keeps the retained sink's contract. Unregistered.

  python m2_mssql_collector.py <out-dir> --bin-dir <dir with verdandi-fanout.exe> [--steps initial,kill,cleanup,stream,idle]

verdandi-cdc.exe comes from VERDANDI_CDC_BIN (default: verdandi-cdc.exe in --bin-dir). Steps (engine_mssql.py up,
mes_env_mssql.py up first; src/intake-pg built):
  initial  initial sync under the budget, then 30 s of MES load; the sink equals the source and every audit token
           streamed (verdandi-cdc verify mssqlmes)
  kill     hard kill during load, start again: the stream resumes from the offsets, the sink equals the source again
  cleanup  collector stopped, 15 s of load, then the CDC cleanup up to the current maximum LSN
           (mes_env_mssql.cleanup_now): the start finds a capture instance's low-water mark past the cursor, records
           GAP and resyncs (GAP_RESYNCED); the sink equals the source again
  stream   the same cleanup while the collector runs but is behind: its process is suspended during 15 s of load, the
           cleanup runs, the process resumes. Debezium checks the low-water mark only at start; the collector's own
           check (every 5 s) or the change function's refusal of a range below it stops it, and the next start records
           or keeps the GAP and resyncs. `how` records which (gap_while_streaming, engine_stopped, or the start check)
  idle     the reconciler's wait position set to the last transaction LSN after a transaction on a CDC table outside
           the collector's tables (dbo.m2_idle, CDC enabled for the check): the sink reaches it within 60 s through
           sink_cursor.quiet_pos (no captured change). Also recorded: the cursor's resume text passing
           sys.fn_cdc_get_max_lsn() (the entries without a transaction) within 30 s once the collector is caught up
Every run records the objects the collector's account owns (none: no signal table, no heartbeat writes) and whether
it holds VIEW SERVER STATE (no: the Agent status goes through the DBA's signed function).
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
from vslice import Slice, cm  # noqa: E402
from engine_mssqlmes import MSSQLMES  # noqa: E402
import mes_env_mssql as env  # noqa: E402

SLOT = 'mssqlmes_m2'


def load(s, name, seconds, rate=30):
    prof = {'dsn': s.engine.writer_dsn, 'conns': 4, 'max_ops': 5, 'seed': 7, 'queue_cap': 4000, 'timeout_ms': 10000,
            'phases': [{'name': name, 'seconds': seconds, 'rate': rate, 'read_frac': 0.0}], 'out': str(s.out / f'load-{name}')}
    p = s.out / f'profile-{name}.json'
    p.write_text(json.dumps(prof))
    return subprocess.Popen([str(cm.BIN), 'mes-load', str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def q(text):
    return env.sql('SET NOCOUNT ON;\n' + text, db=env.DB)


def sink(sql):
    return cm.psql('verdandi-cdc-sink', MSSQLMES.sink_db, sql)


def account():
    """What the collector's account owns in the database, and whether it holds VIEW SERVER STATE."""
    return {'owned': int(q("SELECT count(*) FROM sys.objects o JOIN sys.schemas sc ON sc.schema_id = o.schema_id "
                           "WHERE sc.principal_id = DATABASE_PRINCIPAL_ID('verdandi_capture') "
                           "OR o.principal_id = DATABASE_PRINCIPAL_ID('verdandi_capture')")),
            'view_server_state': q("EXECUTE AS LOGIN = 'verdandi_capture'; SELECT HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE'); REVERT;")}


def lsn_hex(expr):
    return q(f"SELECT CONVERT(varchar(22), {expr}, 2)").lower()


def cursor():
    r = sink(f"SELECT encode(src_pos,'hex') || ',' || coalesce(encode(quiet_pos,'hex'), '') || ',' || resume "
             f"FROM sink_cursor WHERE slot='{SLOT}'")
    return r.split(',')


def events(s, kinds, since=0):
    lines = (s.out / 'collector.jsonl').read_text().splitlines()[since:]
    return [json.loads(l) for l in lines if l.startswith('{') and json.loads(l).get('type') in kinds]


def mark(s):
    return len((s.out / 'collector.jsonl').read_text().splitlines())


def resume_hex(r):
    return r.replace(':', '').lower()


def suspend(pid, on):
    import psutil
    p = psutil.Process(pid)
    p.suspend() if on else p.resume()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--steps', default='initial,kill,cleanup,stream,idle')
    a = ap.parse_args()
    steps = a.steps.split(',')
    s = Slice(a.out, a.bin_dir, SLOT, node='primary', engine=MSSQLMES())
    res = {'source': s.source_counts(), 'account_before': account()}
    s.reset()
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started(timeout=1800)
        if 'initial' in steps:
            w = load(s, 'initial', 30)
            w.wait()
            v, t = s.catch_up()
            res['initial'] = {'verify': v, 'catch_up_s': t}
            s.note('initial', **res['initial'])

        if 'kill' in steps:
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

        if 'cleanup' in steps:
            s.stop()
            w = load(s, 'cleanup', 15)
            w.wait()
            time.sleep(3)  # the capture job (1 s polling) records the last transactions
            before = cursor()
            mins = env.cleanup_now()
            m = mark(s)
            s.start()
            s.wait_started(timeout=1800)
            v, t = s.catch_up(resyncs=1)
            res['cleanup'] = {'cursor_before': before, 'min_lsn': mins, 'verify': v, 'catch_up_s': t, 'coverage': s.coverage(),
                              'resync': events(s, ('resync',), m),
                              'states': sink(f"SELECT string_agg(state, ',' ORDER BY seq) FROM sink_coverage WHERE slot='{SLOT}'"),
                              'gap_detail': sink(f"SELECT detail FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP' ORDER BY seq DESC LIMIT 1")}
            s.note('cleanup', **{k: v for k, v in res['cleanup'].items() if k != 'verify'})

        if 'stream' in steps:
            m = mark(s)
            gaps_before = int(sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'"))
            suspend(s.p.pid, True)
            w = load(s, 'stream', 15)
            w.wait()
            time.sleep(3)
            mins = env.cleanup_now()
            suspend(s.p.pid, False)
            t0 = time.time()
            try:
                s.p.wait(timeout=120)
                exit_code = s.p.returncode
            except subprocess.TimeoutExpired:  # kept streaming past the removed rows: recorded, then stopped
                exit_code = 'kept_running'
                s.stop()
            seen = events(s, ('gap_while_streaming', 'engine_stopped', 'sink_error'), m)
            m2 = mark(s)
            s.start()
            s.wait_started(timeout=1800)
            v, t = s.catch_up(resyncs=1)
            gaps = sink(f"SELECT detail FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP' ORDER BY seq")
            res['stream'] = {'min_lsn': mins, 'exit': exit_code, 'stopped_after_s': round(time.time() - t0, 1),
                             'events': seen, 'start_events': events(s, ('resync', 'unfinished_resync_restarted'), m2),
                             'gaps_before': gaps_before, 'gaps': gaps.splitlines(),
                             'how': 'gap_while_streaming' if any(e['type'] == 'gap_while_streaming' for e in seen)
                             else 'engine_stopped' if any(e['type'] == 'engine_stopped' for e in seen)
                             else 'kept_running' if exit_code == 'kept_running' else 'start_check',
                             'verify': v, 'catch_up_s': t,
                             'states': sink(f"SELECT string_agg(state, ',' ORDER BY seq) FROM sink_coverage WHERE slot='{SLOT}'")}
            s.note('stream', **{k: v for k, v in res['stream'].items() if k not in ('verify', 'events')})

        if 'idle' in steps:
            q("IF OBJECT_ID('dbo.m2_idle') IS NULL BEGIN CREATE TABLE dbo.m2_idle(n int IDENTITY PRIMARY KEY, t datetime2 NOT NULL); "
              "EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'm2_idle', @role_name = NULL; END")
            time.sleep(15)  # the collector is caught up
            res0 = cursor()
            q("INSERT INTO dbo.m2_idle(t) VALUES (SYSUTCDATETIME())")
            t0 = time.time()
            head = None
            while time.time() - t0 < 30 and not head:
                x = lsn_hex("(SELECT MAX(start_lsn) FROM cdc.lsn_time_mapping WHERE tran_id <> 0x00)")
                if x > res0[0]:
                    head = x
                time.sleep(.5)
            sink("CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL, "
                 "tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now())")
            sink(f"INSERT INTO sink_reconcile_progress(slot,version,pass,tbl,wait_pos) VALUES('{SLOT}',0,0,'',"
                 f"decode('{head}','hex')) ON CONFLICT (slot) DO UPDATE SET wait_pos=EXCLUDED.wait_pos")
            reached, via = None, None
            while time.time() - t0 < 60:
                c, qp, _ = cursor()
                if c >= head or (qp and qp >= head):
                    reached, via = round(time.time() - t0, 1), 'cursor' if c >= head else 'quiet'
                    break
                time.sleep(1)
            sink(f"DELETE FROM sink_reconcile_progress WHERE slot='{SLOT}'")
            mx, t1, past = lsn_hex('sys.fn_cdc_get_max_lsn()'), time.time(), None
            while time.time() - t1 < 30:
                if resume_hex(cursor()[2]) >= mx:
                    past = round(time.time() - t1, 1)
                    break
                time.sleep(1)
            res['idle'] = {'cursor_before': res0, 'head': head, 'reached_s': reached, 'via': via, 'cursor_after': cursor(),
                           'max_lsn': mx, 'resume_past_max_lsn_s': past}
            s.note('idle', **res['idle'])
            q("EXEC sys.sp_cdc_disable_table @source_schema = N'dbo', @source_name = N'm2_idle', @capture_instance = N'all'; "
              "DROP TABLE dbo.m2_idle;")
    finally:
        s.close()
        res['account_after'] = account()
        res['collector_events'] = {k: len(events(s, (k,))) for k in ('agent_status', 'source_tls', 'snapshot_permit_wait',
                                                                     'capture_started', 'resync', 'engine_stopped', 'sink_error')}
    res['checks'] = {'read_only': res['account_before']['owned'] == res['account_after']['owned'] == 0,
                     'no_view_server_state': res['account_before']['view_server_state'] == '0'}
    for k in ('initial', 'kill'):
        if k in res:
            res['checks'][f'{k}_equal'] = res[k]['verify']['state_equal'] and res[k]['verify']['audit_txns_not_in_stream'] == 0
    for k in ('cleanup', 'stream'):
        if k in res:
            res['checks'][f'{k}_gap_resynced'] = res[k]['states'].endswith('GAP,GAP_RESYNCED') and res[k]['verify']['state_equal'] \
                and res[k]['verify']['audit_txns_not_in_stream'] == 0
    if 'idle' in res:
        res['checks']['idle_wait_reached'] = res['idle']['reached_s'] is not None and res['idle']['via'] == 'quiet'
    res['pass'] = all(res['checks'].values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res['checks']), res['pass'])


if __name__ == '__main__':
    main()
