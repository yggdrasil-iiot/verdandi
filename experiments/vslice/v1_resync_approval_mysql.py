"""Operator re-collection and approval versions with changed columns on the MySQL MES source, under the real
collector-supervise: the MySQL counterpart of v1_supervise_oracle.py (step S3) and v1_approval_apply_oracle.py.
Unregistered short check (mes_env_mysql.py up first, node source). The collector (verdandi.intake.MySqlMain) runs under
verdandi-fanout collector-supervise, which writes its configuration from the catalog's latest approval (schema-approve
as verdandi_capture) and restarts it on exit 75 and when a newer version is recorded; the collector reads requested
tables and tables whose approved columns changed again with a Debezium blocking snapshot (in-process signal channel,
the offsets kept). Traffic: the root account updates named columns of lot and inspection (about 4 commits/s) in a
separate thread (the MES writer inserts lot rows without a column list, which a new column would break).

  baseline     approval version 1 (lot, inspection, defect); the sink records version 1; a cut is served
  resync       reconcile-resync of lot while the collector streams with traffic: it exits 75 (resync_restart),
               collector-supervise starts it again, the lot snapshot is applied, the request is done, sink = source
  idle_resync  traffic stopped: reconcile-resync of defect on an idle source; the snapshot starts and is applied
  added        lot gains a column v1new, filled in transactions of 10,000 rows: the collector keeps streaming (no exit)
               and no retained lot row carries v1new (the collector's column filter)
  approved     schema-approve version 2 with v1new: with the collector stopped a cut is refused (approval_not_applied);
               the first apply crashes inside the snapshot's sink transaction (VERDANDI_CDC_FAULT
               during_approval_resync:1, exit 77) and the next start requests the snapshot again; then every lot row
               carries v1new, the sink equals the source, a cut is served
  removed      v1new is dropped and version 3 approved while collector-supervise runs: the snapshot rewrites lot
               without it

Throughout: no GAP; collector exits only 75 or the injected 77.

  python v1_resync_approval_mysql.py <out> <bin-dir> [--budget 20000]
"""
import argparse, json, os, re, subprocess, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--budget', type=int, default=20000)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, slice_for  # noqa: E402
import mes_env_mysql as env  # noqa: E402

SLOT = 'vs_v1apply_my'
DB = env.DB
LOT, DEFECT = f'{DB}.lot', f'{DB}.defect'
TABLES = ','.join(f'{DB}.{t}' for t in ('lot', 'inspection', 'defect'))
CAPTURE = f'verdandi_capture:{env.PW}@tcp(127.0.0.1:{env.PORT})/{DB}'
s = slice_for('mysqlmes', a.out, a.bin_dir, SLOT)
catalog = s.store / 'catalog.sqlite'
res = {'budget': a.budget}


def app(text, timeout=600):
    """Statements as root on the source (autocommit), through the mysql client in the container."""
    r = subprocess.run(['docker', 'exec', '-i', env.SOURCE, 'mysql', '-h127.0.0.1', '-uroot', f'-p{env.PW}', '-N', '-B', DB],
                       input=text, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f'app sql: {r.stderr[-800:]}')
    return r.stdout.strip()


def approve(tables=TABLES):
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), CAPTURE, '-', 'v1-apply', tables], capture_output=True, text=True)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
    return {'exit': r.returncode, 'event': ev[-1] if ev else None, 'error': r.stderr[-400:] if r.returncode else ''}


def base_config():
    return preflight.collector_config(s.config, s.out / 'intake-base.properties', columns=None, approval_version=None)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def lines():
    p = s.out / 'collector.jsonl'
    return [json.loads(l) for l in p.read_text().splitlines() if l.startswith('{')] if p.exists() else []


def events(kind, since=0):
    return [e for e in lines()[since:] if e.get('type') == kind]


def mark():
    return len(lines())


def wait_for(what, check, timeout=900, alive=True):
    t = time.time()
    while time.time() - t < timeout:
        if alive and s.p.poll() is not None:
            raise RuntimeError(f'{what}: collector-supervise exited {s.p.returncode}')
        got = check()
        if got:
            return got
        time.sleep(1)
    raise RuntimeError(f'{what}: not seen in {timeout} s')


def sink_version():
    return sink(f"SELECT version FROM sink_approval WHERE slot='{SLOT}'")


def lot_keys():
    """(live lot rows carrying v1new, live lot rows) in the sink."""
    r = sink(f"SELECT count(*) FILTER (WHERE row ? 'v1new'), count(*) FROM state_rows WHERE tbl='{LOT}' AND NOT deleted")
    return tuple(int(x) for x in r.split('|'))


def consistent(version):
    """Whether the sink cursor reached sink_approval.consistent_pos of this version (with traffic the cursor passes it
    with an applied transaction, which emits no event; approval_consistent is the idle path only)."""
    return sink(f"SELECT c.src_pos >= a.consistent_pos FROM sink_approval a JOIN sink_cursor c USING (slot) "
                f"WHERE a.slot='{SLOT}' AND a.version={version}") == 't'


def pending():
    return sink(f"SELECT count(*) FROM sink_resync_request WHERE slot='{SLOT}' AND done_utc IS NULL")


def gaps():
    return int(sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'"))


def drop_v1new():
    if app(f"SELECT count(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='{DB}' AND TABLE_NAME='lot' AND COLUMN_NAME='v1new'") != '0':
        app('ALTER TABLE lot DROP COLUMN v1new')


def resync(table):
    r = subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, table], capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()[-300:]


stop_traffic = threading.Event()
traffic = {'rounds': 0, 'errors': []}


def traffic_loop():
    """About 4 commits/s on named columns of lot and inspection, in 60 s blocks of one client session."""
    k = 0
    while not stop_traffic.is_set():
        stmts = []
        for i in range(1, 121):
            n = 1000 + k + i
            stmts.append(f'UPDATE inspection SET value = value + 0.001 WHERE insp_id = {n};')
            stmts.append(f'UPDATE lot SET started_at = started_at + INTERVAL 1 MICROSECOND '
                         f'WHERE lot_id = (SELECT lot_id FROM (SELECT lot_id FROM inspection WHERE insp_id = {n}) x);')
            stmts.append('DO SLEEP(0.5);')
        try:
            app('\n'.join(stmts), timeout=300)
            traffic['rounds'] += 1
        except Exception as e:  # noqa: BLE001
            traffic['errors'].append(str(e)[-300:])
            time.sleep(2)
        k = (k + 120) % 50000


drop_v1new()  # a column a stopped earlier run left
s.store.mkdir(parents=True, exist_ok=True)
s.reset()
s.config = base_config()
s.supervise = (catalog, 5)
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
ctl = None
tr = threading.Thread(target=traffic_loop, daemon=True)
exits = []
try:
    res['baseline'] = {'approve': approve()}
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['baseline'].update({'initial_sync_s': s.wait_started(timeout=1800), 'sink_version': sink_version()})
    res['baseline']['cut'] = s.cut()
    s.note('baseline', cut=res['baseline']['cut'].get('exit'))
    tr.start()
    time.sleep(10)

    m, t = mark(), time.time()
    res['resync'] = {'request': resync(LOT)}
    wait_for('resync_restart', lambda: events('resync_restart', m), timeout=120)
    wait_for('lot applied', lambda: events('approval_applied', m), timeout=1800)
    wait_for('request done', lambda: pending() == '0', timeout=300)
    res['resync'].update({'seconds': round(time.time() - t, 1), 'restart': events('resync_restart', m),
                          'job_exit': events('collector_job_exit', m), 'backoff': events('collector_restart_backoff', m),
                          'requested': events('resync_requested', m), 'signaled': events('resync_snapshot_signaled', m),
                          'applied': events('approval_applied', m), 'pending': pending()})
    s.note('resync', pending=res['resync']['pending'], seconds=res['resync']['seconds'])

    stop_traffic.set()
    tr.join(timeout=120)
    res['resync']['verify'], res['resync']['catch_up_s'] = s.catch_up()
    time.sleep(20)  # the source idle before the request
    m, t = mark(), time.time()
    res['idle_resync'] = {'request': resync(DEFECT)}
    wait_for('defect applied', lambda: events('approval_applied', m), timeout=1800)
    wait_for('request done', lambda: pending() == '0', timeout=300)
    sig, app_ = events('resync_snapshot_signaled', m), events('approval_applied', m)
    res['idle_resync'].update({'seconds': round(time.time() - t, 1), 'restart': events('resync_restart', m),
                               'signaled': sig, 'applied': app_, 'pending': pending(),
                               'signal_to_applied_s': round((app_[0]['utc'] - sig[0]['utc']) / 1e9, 1) if sig and app_ else None})
    res['idle_resync']['verify'], res['idle_resync']['catch_up_s'] = s.catch_up()
    s.note('idle_resync', seconds=res['idle_resync']['seconds'], signal_to_applied_s=res['idle_resync']['signal_to_applied_s'])

    stop_traffic.clear()
    tr = threading.Thread(target=traffic_loop, daemon=True)
    tr.start()
    m = mark()
    n_lot = int(app('SELECT count(*) FROM lot'))
    # Filled in transactions of 10,000 rows, as a DBA backfills a column (one transaction of every row ran the Oracle
    # collector out of heap, docs/ORACLE-APPROVAL-APPLY-20261113.md §8).
    app('ALTER TABLE lot ADD COLUMN v1new varchar(16);\n' + '\n'.join(
        ["UPDATE lot SET v1new = CONCAT('n-', LEFT(lot_id, 12)) WHERE v1new IS NULL LIMIT 10000;"] * (n_lot // 10000 + 2)),
        timeout=1800)
    time.sleep(30)  # the update streams (filtered)
    res['added'] = {'source_lot_rows': n_lot, 'unfilled': app('SELECT count(*) FROM lot WHERE v1new IS NULL'),
                    'lot_keys': lot_keys(), 'supervise_running': s.p.poll() is None,
                    'job_exits': events('collector_job_exit', m)}
    s.note('added', lot_keys=res['added']['lot_keys'])

    s.stop()  # collector-supervise and its Job
    res['approved'] = {'approve': approve()}
    res['approved']['cut_before'] = s.cut()
    m = mark()
    s.start(fault='during_approval_resync:1')
    wait_for('fault exit', lambda: s.p.poll() is not None, timeout=1800, alive=False)
    res['approved'].update({'fault_exit': s.p.returncode, 'requested_1': events('approval_resync_requested', m),
                            'fault': events('fault_exit', m), 'sink_version_after_fault': sink_version()})
    m = mark()
    s.start()
    wait_for('approval_applied v2', lambda: [e for e in events('approval_applied', m) if e.get('version') == 2], timeout=1800)
    wait_for('cursor at consistent v2', lambda: consistent(2), timeout=900)
    res['approved'].update({'requested_2': events('approval_resync_requested', m), 'signaled': events('resync_snapshot_signaled', m),
                            'applied': events('approval_applied', m), 'sink_version': sink_version(), 'lot_keys': lot_keys()})
    stop_traffic.set()
    tr.join(timeout=120)
    res['approved']['verify'], res['approved']['catch_up_s'] = s.catch_up()
    res['approved']['cut'] = s.cut()
    s.note('approved', lot_keys=res['approved']['lot_keys'], cut=res['approved']['cut'].get('exit'))

    stop_traffic.clear()
    tr = threading.Thread(target=traffic_loop, daemon=True)
    tr.start()
    m = mark()
    drop_v1new()
    res['removed'] = {'approve': approve()}
    wait_for('approval_applied v3', lambda: [e for e in events('approval_applied', m) if e.get('version') == 3], timeout=1800)
    wait_for('cursor at consistent v3', lambda: consistent(3), timeout=900)
    stop_traffic.set()
    tr.join(timeout=120)
    res['removed'].update({'changed': events('approval_changed', m), 'requested': events('approval_resync_requested', m),
                           'applied': events('approval_applied', m), 'sink_version': sink_version(), 'lot_keys': lot_keys()})
    res['removed']['verify'], res['removed']['catch_up_s'] = s.catch_up()
    res['removed']['cut'] = s.cut()
    s.note('removed', lot_keys=res['removed']['lot_keys'], cut=res['removed']['cut'].get('exit'))
    res['gaps'] = gaps()
finally:
    stop_traffic.set()
    exits = [e.get('exit') for e in events('collector_job_exit')]
    if ctl:
        ctl.close()
    s.stop()
    s.close()
    drop_v1new()

res['traffic'] = traffic
res['job_exits'] = exits
B, S, I, A, P, R = (res.get(k, {}) for k in ('baseline', 'resync', 'idle_resync', 'added', 'approved', 'removed'))
n_lot = lambda x: x.get('lot_keys', (None, None))  # noqa: E731
res['checks'] = {
    'baseline_v1_and_cut': B.get('sink_version') == '1' and B.get('cut', {}).get('exit') == 0,
    'resync_exit_75_restarted_by_supervise': bool(S.get('restart')) and any(j.get('exit') == 75 for j in S.get('job_exit', [])),
    'resync_backoff_recorded': bool(S.get('backoff')),
    'resync_request_done': S.get('pending') == '0' and bool(S.get('applied')),
    'resync_sink_equals_source': bool(S.get('verify', {}).get('state_equal')),
    'idle_resync_applied': I.get('pending') == '0' and bool(I.get('applied')),
    'idle_resync_sink_equals_source': bool(I.get('verify', {}).get('state_equal')),
    'added_filtered': n_lot(A)[0] == 0 and (n_lot(A)[1] or 0) > 0 and A.get('unfilled') == '0',
    'added_collector_kept_streaming': A.get('supervise_running') is True and not A.get('job_exits'),
    'approved_v2_recorded': P.get('approve', {}).get('exit') == 0 and (P.get('approve', {}).get('event') or {}).get('version') == 2,
    'approved_cut_refused_before_apply': P.get('cut_before', {}).get('exit') not in (0, None)
                                         and 'approval_not_applied' in json.dumps(P.get('cut_before', {})),
    'approved_fault_exit_77_kept_v1': P.get('fault_exit') == 77 and P.get('sink_version_after_fault') == '1',
    'approved_snapshot_requested_again': bool(P.get('requested_1')) and bool(P.get('requested_2')),
    'approved_every_lot_row_has_v1new': P.get('sink_version') == '2' and n_lot(P)[0] == n_lot(P)[1] and (n_lot(P)[1] or 0) > 0,
    'approved_sink_equals_source': bool(P.get('verify', {}).get('state_equal')),
    'approved_cut_served': P.get('cut', {}).get('exit') == 0,
    'removed_v3_applied_by_supervise': bool(R.get('changed')) and R.get('sink_version') == '3',
    'removed_no_lot_row_has_v1new': n_lot(R)[0] == 0 and (n_lot(R)[1] or 0) > 0,
    'removed_sink_equals_source': bool(R.get('verify', {}).get('state_equal')),
    'removed_cut_served': R.get('cut', {}).get('exit') == 0,
    'no_gap': res.get('gaps') == 0,
    'only_75_or_77': all(x in (75, 77) for x in exits),
    'traffic_ran': traffic['rounds'] >= 1 and not traffic['errors'],
}
res['passed'] = all(res['checks'].values())
out = Path(__file__).resolve().parent / 'results' / 'v1-resync-approval-mysql.json'
out.write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(res['checks'], indent=1), '\npassed', res['passed'])
