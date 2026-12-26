"""SQL Server collector: the window between a gap check and the next (issue I-01, docs/MSSQL-COLLECTOR-20261114.md §5).

  python m2_mssql_gap_window.py <out-dir> --bin-dir <dir with verdandi-fanout.exe> [--trials 6]

SqlServerMain checks every captured table's low-water mark every 5 s while streaming, against the position the previous
check passed (Handler.gapCheck). Debezium reads a change table from its own position or the low-water mark, whichever
is later, so after a CDC cleanup past unread changes it skips them silently. A transaction applied after the skip moves
the sink cursor; if the process dies before the next check, the next start compares the low-water mark with that
cursor. Each trial aims at that window: during MES load it waits for a `heartbeat_lsn` event (written right after a
passing check), runs the CDC cleanup up to the current maximum LSN (mes_env_mssql.cleanup_now), waits `--settle`
seconds so that Debezium reads past it and applies a transaction, and hard-kills the collector, all before the next
check is due (`kill_after_check_s` < 5 s). With `--pause` the collector's process is suspended from right after the
event until the cleanup returns, so that changes Debezium has not read are there when the cleanup removes them (the
suspension stays well under 5 s, so the next check is still not due at the kill). Then it starts the collector again and waits up to 240 s for the sink to equal
the source. Outcome per trial:
  gap_while_streaming  the next check ran before the kill (the trial missed the window)
  gap_at_start         the start found the low-water mark past the cursor: GAP, then resync
  silent_loss          no new GAP and the sink still differs from the source after 240 s (what the window allows)
  no_gap_equal         no new GAP and the sink equals the source (no unread change was removed)
A silent_loss trial is repaired before the next one: offsets removed, the start records GAP and resyncs.
Results: <out-dir>/result.json. Unregistered.
"""
import argparse, json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
from vslice import Slice  # noqa: E402
from engine_mssqlmes import MSSQLMES  # noqa: E402
import mes_env_mssql as env  # noqa: E402
from m2_mssql_collector import load, sink, events, mark, suspend  # noqa: E402

SLOT = 'mssqlmes_gapwin'


def cursor():
    return sink(f"SELECT encode(src_pos,'hex') || ',' || resume FROM sink_cursor WHERE slot='{SLOT}'").split(',')


def gaps():
    return int(sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'"))


def wait_event(s, kind, since, timeout):
    t = time.time()
    while time.time() - t < timeout:
        e = events(s, (kind,), since)
        if e:
            return e[0], time.time()
        time.sleep(.05)
    return None, None


def settle(s, timeout=240, exits=None):
    """Polls verify until the sink equals the source (or the timeout); returns (last verify, seconds or None). A
    collector that exits (a GAP Debezium's own start check found, exit code 75) is started again, as collector-supervise
    does; its exit codes go to `exits`."""
    t, v = time.time(), None
    while time.time() - t < timeout:
        time.sleep(3)
        if s.p.poll() is not None:
            if exits is not None:
                exits.append(s.p.returncode)
            if len(exits or []) > 3:
                return v, None
            s.start()
            continue
        v = s.verify()
        if v['state_equal'] and v['audit_txns_not_in_stream'] == 0:
            return v, round(time.time() - t, 1)
    return v, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--trials', type=int, default=6)
    ap.add_argument('--settle', type=float, default=1.5)
    ap.add_argument('--rate', type=int, default=60)
    ap.add_argument('--pause', type=float, default=0.0)
    a = ap.parse_args()
    s = Slice(a.out, a.bin_dir, SLOT, node='primary', engine=MSSQLMES())
    res = {'source': s.source_counts(), 'settle_s': a.settle, 'rate': a.rate, 'pause_s': a.pause, 'trials': []}
    s.reset()
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started(timeout=1800)
        v, t = s.catch_up()
        res['initial_catch_up_s'] = t
        for i in range(a.trials):
            tr = {'trial': i}
            g0, m = gaps(), mark(s)
            w = load(s, f'trial{i}', 25, rate=a.rate)
            time.sleep(6)  # the stream under load, Debezium a poll behind the capture job
            hb, t_hb = wait_event(s, 'heartbeat_lsn', mark(s), 30)
            if hb is None:
                tr['outcome'] = 'no_heartbeat'
                w.wait()
                res['trials'].append(tr)
                continue
            tr['checked'] = hb.get('proven')
            if a.pause:  # changes the capture job records while Debezium does not read them
                suspend(s.p.pid, True)
                time.sleep(a.pause)
            t0 = time.time()
            tr['min_lsn'] = env.cleanup_now()
            tr['cleanup_s'] = round(time.time() - t0, 2)
            if a.pause:
                suspend(s.p.pid, False)
            time.sleep(a.settle)
            alive = s.p.poll() is None
            s.stop()
            tr['kill_after_check_s'] = round(time.time() - t_hb, 2)
            tr['alive_at_kill'] = alive
            tr['cursor_at_kill'] = cursor()
            w.wait()
            time.sleep(3)
            streamed = [e['type'] for e in events(s, ('gap_while_streaming', 'engine_stopped', 'sink_error'), m)]
            g1 = gaps()
            m2 = mark(s)
            s.start()
            exits = []
            v, t = settle(s, exits=exits)
            g2 = gaps()
            tr.update({'exits_after_start': exits, 'streamed_events': streamed, 'gaps_before': g0, 'gaps_after_kill': g1, 'gaps_after_start': g2,
                       'start_events': [e['type'] for e in events(s, ('resync', 'unfinished_resync_restarted', 'engine_stopped'), m2)],
                       'verify': v, 'equal_after_s': t})
            if 'gap_while_streaming' in streamed:
                tr['outcome'] = 'gap_while_streaming'
            elif g2 > g1:
                tr['outcome'] = 'gap_at_start'
            elif t is None:
                tr['outcome'] = 'silent_loss'
            else:
                tr['outcome'] = 'no_gap_equal'
            if tr['outcome'] == 'silent_loss':  # repair: without offsets the start records GAP and resyncs
                s.stop()
                for f in (s.out / 'dbz-state').glob(f'offsets-{SLOT}.dat'):
                    f.unlink()
                s.start()
                s.wait_started(timeout=1800)
                rv, rt = s.catch_up(resyncs=1)
                tr['repaired_s'] = rt
            s.note('trial', **{k: x for k, x in tr.items() if k != 'verify'})
            res['trials'].append(tr)
    finally:
        s.close()
    res['outcomes'] = {o: sum(1 for t in res['trials'] if t.get('outcome') == o)
                       for o in ('gap_while_streaming', 'gap_at_start', 'silent_loss', 'no_gap_equal', 'no_heartbeat')}
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res['outcomes']))


if __name__ == '__main__':
    main()
