"""How the SQL Server collector holds its source connections while it streams (I-05, 2026-11-16): the inventory run
logged 119 login events of verdandi_capture on four session ids in 6 minutes, with is_cached false (not a pooled
reset), most on one session id within milliseconds of the previous statement. This probe tells a reconnect from a
login event on a held connection: it starts the collector (a new run folder: initial sync first), waits until it
streams, lets it stream with no writer (or, with --writer, with the writer at 50 tx/s), and every 0.25 s samples the
collector login's sessions with their login_time and the connections' connect_time (sys.dm_exec_sessions, sys.dm_exec_connections), while the Extended Events session records login and
logout events. A connection held across the window keeps one connect_time; a reconnect shows a new one.

  python probe_mssql_connections.py <out-dir> --bin-dir <dir> [--slot vs_inventory] [--seconds 40] [--writer]
"""
import argparse, json, os, sys, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402
from vslice import Controller, slice_for, mssql_rows  # noqa: E402


def sample():
    return mssql_rows("SELECT CONVERT(varchar(12), s.session_id) + '|' + CONVERT(varchar(30), s.login_time, 126) + '|' + "
                      "ISNULL(CONVERT(varchar(30), c.connect_time, 126), '') + '|' + s.status COLLATE DATABASE_DEFAULT "
                      "FROM sys.dm_exec_sessions s LEFT JOIN sys.dm_exec_connections c ON c.session_id = s.session_id "
                      "WHERE s.login_name = 'verdandi_capture' ORDER BY s.session_id;")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--slot', default='vs_inventory')
    ap.add_argument('--seconds', type=int, default=40)
    ap.add_argument('--writer', action='store_true', help='run the writer (50 tx/s) over the sampled window')
    a = ap.parse_args()
    s = slice_for('mssqlmes', a.out, a.bin_dir, a.slot)
    xlog = vslice.MSSQLSourceLog()
    xlog.enable()
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
    ctl = None
    res = {}
    try:
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=vslice.capture_env(s))
        time.sleep(3)
        s.start()
        res['initial_sync_s'] = s.wait_started()  # a new run folder starts with an initial sync: sample the streaming
        time.sleep(5)
        w = s.writer(a.seconds) if a.writer else None
        t0 = time.time()
        seen, samples = {}, 0
        while time.time() - t0 < a.seconds:
            for sid, login, conn, status in sample():
                seen.setdefault((sid, login, conn), [round(time.time() - t0, 2), 0])[1] += 1
            samples += 1
            time.sleep(.25)
        t1 = time.time()
        if w:
            res['writer'] = s.writer_result(w)
        ev = [x for x in xlog.lines(t0, t1) if x[0] == 'verdandi_capture']
        res = {**res, 'writer_on': a.writer, 'seconds': round(t1 - t0, 1), 'samples': samples,
               'distinct_connections': [{'session_id': k[0], 'login_time': k[1], 'connect_time': k[2],
                                         'first_seen_s': v[0], 'times_seen': v[1]} for k, v in seen.items()],
               'xe': {e: sum(1 for x in ev if x[2] == e) for e in ('login', 'login_cached', 'logout')},
               'xe_login_sessions': sorted({x[1] for x in ev if x[2] == 'login'}),
               'statements': sum(1 for x in ev if x[2].endswith('statement_completed'))}
    finally:
        s.stop()
        if ctl:
            ctl.close()
        s.close()
        xlog.disable()
    (Path(a.out) / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
