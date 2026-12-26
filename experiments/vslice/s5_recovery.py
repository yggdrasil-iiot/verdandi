"""S5 of the vertical slice: recovery, source-offline calculation and source-read evidence
(docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §1 criteria 1-3, §3.6, §3.7, §4).

  python s5_recovery.py <out-dir> --bin-dir <dir> [--writer-seconds 150]
                         [--engine pgmes|mysqlmes|oraclemes|mssqlmes]

The whole flow runs on the primary (MySQL: the source node): collector in a Local Executor Job, controller with Go
capture metrics, statement logging on the source (PostgreSQL log_statement=all, MySQL the general query log as a
table, Oracle Unified Auditing of Verdandi's accounts, vslice.OracleSourceLog, SQL Server an Extended Events session
on Verdandi's logins, vslice.MSSQLSourceLog; reset at the end).
  K  kills while the writer runs at 50 tx/s: the collector three times (hard kill, restart from the replication
     slot), a worker during a consumer attempt, and the controller during a consumer attempt (restart on the
     same run folder). Afterwards the sink must equal the source with no second snapshot, and each consumer
     must be published once.
  M  with the writer stopped, three windows of fixed length with 1, 3 and 6 consumers over one copy; per
     window the source's own statement log counts statements, connections and MES table reads by application
     (MySQL, Oracle, SQL Server: by account).
  R  reconciliation before the source stops: a final copy checked against the source, every copy rechecked.
  O  collector stopped, the source containers stopped (primary and standby; MySQL source and replica; Oracle the
     database container, the TLS relay stays up; SQL Server its one container); a new
     consumer request over the final copy must succeed; a request for data newer than the last retained position
     must be refused with NOT_YET_RETAINED, and one over an older copy with SNAPSHOT_OLDER_THAN_REQUIRED. The
     containers restart.
"""
import argparse, json, sys, time
from pathlib import Path

import psutil

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Controller, CONSUMERS, api, engine_arg, slice_for

JOB_MIB = 768  # 512 MiB: the JVM (-Xmx256m) exceeded the Job commit limit during an initial sync (s4-governor-20261028-job512)
APP = '?application_name='


def harness(k):
    """Harness sessions in the source log: its writer and verifier, and its psql probes (docker exec, database
    postgres). On MySQL the harness uses root for all of them (Verdandi's accounts are verdandi_*)."""
    app, user, db = k.split('|')
    return app.startswith('verdandi-test-') or db == 'postgres' and app in ('psql', '[unknown]') or user == 'root'


def snap_lsn(snap):
    """Source LSN of a cut, from its manifest (a cut_exists answer carries no position)."""
    return json.loads(Path(snap['manifest']).read_text())['source_lsn']


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=150)
    ap.add_argument('--window-seconds', type=int, default=40)
    engine_arg(ap)
    a = ap.parse_args()
    s = slice_for(a.engine, a.out, a.bin_dir, 'vs_s5', job_mib=JOB_MIB)
    if a.engine == 'pgmes':
        # Name the harness's own source connections so the statement log tells them apart (MySQL: by account).
        s.engine.writer_dsn = s.engine.writer_dsn + APP + 'verdandi-test-writer'
        s.engine.verify_dsn = s.engine.verify_dsn + APP + 'verdandi-test-verifier'
    srclog = vslice.source_log(s)
    s.reset()
    s.note('source_before', counts=s.source_counts())
    all_consumers = CONSUMERS['consumers'] + CONSUMERS['extra_consumers']
    by_name = {c['name']: c for c in all_consumers}
    res = {}
    ctl = None
    containers_stopped = False
    snaps, stale_retries = [], []
    run_root = s.out / 'control'
    cenv = vslice.capture_env(s)

    def controller():
        c = Controller(run_root, a.bin_dir, vslice.healthy_metrics(), env=cenv)
        c.wait_mode('NORMAL', 60)
        return c

    def run_consumer(c, consumer, snap, tag, **extra):
        tid = f"{consumer['name']}-{tag}"
        work = vslice.consumer_work(consumer, snap['manifest'], run_root / tid)
        work.update(extra)
        # Stale capture metrics refuse a request (visible, CAPTURE_METRICS_STALE); with a source that has grown over
        # runs, a cut right after the collector kills can delay the sink query past the stale limit. Retried here
        # like the temporary rejections, and counted in stale_retries.
        t = time.time()
        while True:
            code, body, retried = c.submit_admitted(tid, work)
            if code != 200 or body.get('reason') != 'CAPTURE_METRICS_STALE' or time.time() - t > 120:
                break
            stale_retries.append(tid)
            time.sleep(1)
        return tid, work, code, body, retried

    def finish(c, tid, consumer, snap):
        st, _ = c.wait_task(tid)
        out = st.get('output') or {}
        ok = st['state'] == 'SUCCEEDED' and vslice.read_csv(out['Path']) == vslice.expected(consumer, snap['manifest'])
        return st, ok

    def wait_event(c, kind, tid, timeout=60):
        t = time.time()
        while time.time() - t < timeout:
            ev = c.events(kind, tid)
            if ev:
                return ev[-1]
            time.sleep(.02)
        raise TimeoutError(f'{kind} {tid}')

    try:
        srclog.enable()
        s.start()
        s.note('initial_sync_done', seconds=s.wait_started())
        ctl = controller()
        s.note('controller_ready', **ctl.ready)

        # ---------------------------------------------------------------- K: kills under the writer
        w = s.writer(a.writer_seconds)
        t_k = time.time()
        kills = []
        for i in range(3):
            time.sleep(12)
            s.stop()
            s.start()
            kills.append(round(time.time() - s.t0, 1))
        s.note('collector_killed', at=kills)
        snap = s.cut()
        snaps.append(snap)
        s.note('cut', **snap)

        # worker kill during an attempt
        cons = by_name['lot_trace']
        # Fault = Name makes attempt 1 wait 3 s after staging its output (main.go worker), a fixed window for the kill.
        tid, work, code, body, _ = run_consumer(ctl, cons, snap, 'worker-kill', Fault=cons['name'])
        ev = wait_event(ctl, 'task_attempt_started', tid)
        try:
            p = psutil.Process(ev['worker_pid'])
            for k in p.children(recursive=True) + [p]:
                k.kill()
        except psutil.NoSuchProcess:
            pass
        st, ok = finish(ctl, tid, cons, snap)
        res['worker_kill'] = {'id': tid, 'state': st['state'], 'attempts': st['attempt'], 'equal_to_python': ok}
        s.note('worker_kill', **res['worker_kill'])

        # controller kill during an attempt, restart on the same run folder
        cons = by_name['yield']
        tid, work, code, body, _ = run_consumer(ctl, cons, snap, 'controller-kill', Fault=cons['name'])
        wait_event(ctl, 'task_attempt_started', tid)
        ctl.close()
        ctl = controller()
        st, ok = finish(ctl, tid, cons, snap)
        code, again, _ = ctl.submit_admitted(tid, work)
        res['controller_kill'] = {'id': tid, 'state': st['state'], 'attempts': st['attempt'], 'equal_to_python': ok,
                                  'resubmit': again.get('reason') if isinstance(again, dict) else again}
        s.note('controller_kill', **res['controller_kill'])

        s.note('writer_done', writer=s.writer_result(w))
        v, sec = s.catch_up()
        log = (s.out / 'collector.jsonl').read_text().splitlines()
        resyncs = [json.loads(l) for l in log if '"type":"resync"' in l]
        reads_k = srclog.summary(t_k, time.time())
        res['kills'] = {'collector_kills': len(kills), 'verify': v, 'catch_up_seconds': sec,
                        'snapshots_taken_by_collector': len(resyncs), 'snapshot_states': [r.get('state') for r in resyncs],
                        'duplicates_skipped': sum('"duplicate_skipped"' in l for l in log),
                        'source_reads_after_initial_sync': {k: x for k, x in reads_k.items() if x['table_reads'] and not harness(k)},
                        'source_log': reads_k}
        s.note('kills', **res['kills'])

        # ---------------------------------------------------------------- M: 1, 3, 6 consumers
        snap = s.cut()
        snap['verify'] = s.verify_cut(snap['manifest'], True)
        snaps.append(snap)
        s.note('cut', **snap)
        windows = {}
        for n in (1, 3, 6):
            t0 = time.time()
            started = []
            for c in all_consumers[:n]:
                tid, work, code, body, _ = run_consumer(ctl, c, snap, f'm{n}')
                started.append((tid, c))
            outcome = {tid: finish(ctl, tid, c, snap) for tid, c in started}
            act = vslice.source_sessions(s)
            logical = vslice.capture_senders(s)
            time.sleep(max(0, a.window_seconds - (time.time() - t0)))
            t1 = time.time()
            summ = srclog.summary(t0, t1)
            windows[n] = {'seconds': round(t1 - t0, 1), 'consumers': n,
                          'all_succeeded_and_equal': all(st['state'] == 'SUCCEEDED' and ok for st, ok in outcome.values()),
                          'source_log': summ, 'source_sessions': act, 'logical_replication_senders': logical}
            s.note('window', **windows[n])
        res['windows'] = windows

        # ---------------------------------------------------------------- R: reconciliation before the stop
        final = s.cut()
        final['verify'] = s.verify_cut(final['manifest'], True)
        snaps.append(final)
        recheck = [s.verify_cut(x['manifest'], False) for x in snaps]
        res['reconciliation'] = {'final': final['verify'], 'recheck_equal': all(r['equal'] for r in recheck), 'snapshots': len(snaps)}
        s.note('reconciliation', **res['reconciliation'])

        # ---------------------------------------------------------------- O: source offline
        s.stop()
        cm.sh('docker', 'stop', *getattr(s.engine, 'stop_args', ()), *s.engine.containers, timeout=300)
        containers_stopped = True
        t = time.time()
        while time.time() - t < 30:
            cs = api('/status').get('capture_state') or {}
            if not (cs.get('metrics') or {}).get('source_ok', True):
                break
            time.sleep(1)
        st0 = api('/status')
        retained = (st0.get('capture_state') or {}).get('metrics', {}).get('sink_position')
        cons = by_name['defect_pareto']
        tid, work, code, body, _ = run_consumer(ctl, cons, final, 'offline', SourceLSN=snap_lsn(final), MinSourceLSN=snap_lsn(final))
        st, ok = finish(ctl, tid, cons, final) if body.get('outcome') == 'ADMITTED' else ({'state': body.get('reason')}, False)
        newer = vslice.position_after(retained)
        _, _, _, too_new, _ = run_consumer(ctl, cons, final, 'offline-newer', SourceLSN=snap_lsn(final), MinSourceLSN=newer)
        old = snaps[0]
        _, _, _, too_old, _ = run_consumer(ctl, cons, old, 'offline-older', SourceLSN=snap_lsn(old), MinSourceLSN=snap_lsn(final))
        res['offline'] = {'source_ok': (st0.get('capture_state') or {}).get('metrics', {}).get('source_ok'),
                          'mode': st0.get('mode'), 'retained_position': retained,
                          'consumer': {'id': tid, 'decision': body.get('reason'), 'state': st['state'], 'equal_to_python': ok},
                          'newer_than_retained': {'required': newer, 'outcome': too_new.get('outcome'), 'reason': too_new.get('reason'), 'detail': too_new.get('detail')},
                          'older_snapshot': {'required': snap_lsn(final), 'snapshot': snap_lsn(old), 'outcome': too_old.get('outcome'),
                                             'reason': too_old.get('reason'), 'detail': too_old.get('detail')}}
        s.note('offline', **res['offline'])
    finally:
        if containers_stopped:
            for c in reversed(s.engine.containers):
                cm.sh('docker', 'start', c, timeout=120)
            vslice.wait_source(s)
        if ctl:
            ctl.close()
        try:
            srclog.disable()
        except Exception as e:
            s.note('log_reset_failed', error=str(e))
        s.close()
    s.note('source_after', counts=s.source_counts())

    w = res['windows']
    verdandi_apps = lambda summ: {k: x for k, x in summ.items() if not harness(k)}
    # Sources that issued statements; a log line without app, user or db (a background process) counts none.
    stmt = {n: {k: x['statements'] for k, x in verdandi_apps(w[n]['source_log']).items() if x['statements']} for n in w}
    reads = {n: sum(x['table_reads'] for x in verdandi_apps(w[n]['source_log']).values()) for n in w}
    conns = {n: sum(x['connections'] for x in verdandi_apps(w[n]['source_log']).values()) for n in w}
    walsenders = {n: w[n]['logical_replication_senders'] for n in w}
    checks = {
        'C1_no_table_reads_by_verdandi': all(v == 0 for v in reads.values()),
        'C1_no_new_connections': all(v == 0 for v in conns.values()),
        **({'C1_one_replication_connection': all(v == 1 for v in walsenders.values())} if a.engine != 'mssqlmes' else
           # SQL Server keeps no reader on the server: the collector's own sessions (Debezium's data and metadata
           # connections and its own reads, 3 in the core check of 2026-11-16) must stay as they were whatever the
           # number of consumers. The one-connection check above is the other engines' replication connection.
           {'C1_capture_sessions_constant': len(set(walsenders.values())) == 1 and min(walsenders.values()) >= 1}),
        'C1_same_sources_for_1_3_6': len({tuple(sorted(stmt[n])) for n in w}) == 1,
        'C1_consumers_ok': all(w[n]['all_succeeded_and_equal'] for n in w),
        'C2_offline_consumer_succeeded': res['offline']['consumer']['state'] == 'SUCCEEDED' and res['offline']['consumer']['equal_to_python'],
        'C2_newer_refused': res['offline']['newer_than_retained']['reason'] == 'NOT_YET_RETAINED',
        'C2_older_snapshot_refused': res['offline']['older_snapshot']['reason'] == 'SNAPSHOT_OLDER_THAN_REQUIRED',
        'C3_sink_equal_after_kills': res['kills']['verify']['state_equal'] and res['kills']['verify']['audit_txns_not_in_stream'] == 0,
        'C3_one_snapshot_only': res['kills']['snapshots_taken_by_collector'] == 1,
        'C3_no_table_reads_after_initial_sync': not res['kills']['source_reads_after_initial_sync'],
        'C3_worker_kill_published_once': res['worker_kill']['state'] == 'SUCCEEDED' and res['worker_kill']['attempts'] == 2 and res['worker_kill']['equal_to_python'],
        'C3_controller_kill_published_once': res['controller_kill']['state'] == 'SUCCEEDED' and res['controller_kill']['equal_to_python']
                                             and res['controller_kill']['resubmit'] == 'IDEMPOTENT',
        'reconciliation': res['reconciliation']['final']['equal'] and res['reconciliation']['recheck_equal'],
    }
    pubs = vslice.publications(run_root)
    ids = [p[0] for p in pubs]
    checks['C3_each_task_published_once'] = len(ids) == len(set(ids))
    out = {'checks': checks, 'statements_by_app': stmt, 'table_reads': reads, 'new_connections': conns,
           'walsenders': walsenders, 'stale_retries': stale_retries, 'publications': len(pubs), 'pass': all(checks.values())}
    (s.out / 'result.json').write_text(json.dumps(out, indent=1))
    (s.out / 'details.json').write_text(json.dumps(res, indent=1, default=str))
    s.note('result', **out)
    sys.exit(0 if out['pass'] else 1)


if __name__ == '__main__':
    main()
