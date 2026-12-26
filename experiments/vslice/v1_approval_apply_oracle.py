"""Applying a new approval version with changed columns on the Oracle MES source: the Oracle counterpart of
v1_approval_apply.py (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4.5). Unregistered short check
(mes_env_oracle.py up and tls first). The collector (verdandi.intake.OracleMain) runs under verdandi-fanout
collector-supervise, which writes its configuration from the catalog's latest approval (schema-approve as the capture
account) and restarts it when a newer version is recorded; the restarted collector reads the tables whose approved
columns changed again with a Debezium blocking snapshot (in-process signal channel, the offsets kept) and records the
version in sink_approval. Traffic: a PL/SQL loop of the application account updates named columns of LOT and
INSPECTION (about 4 commits/s) through every step (the MES writer inserts LOT rows without a column list, which a
new column would break).

  baseline  approval version 1 (LOT, INSPECTION, DEFECT); the sink records version 1; a cut is served
  added     LOT gains a column V1NEW with a value in every row while the collector streams: it keeps streaming (no
            exit; with log.mining.strategy online_catalog it stopped here) and no retained LOT row carries V1NEW (the
            collector's column filter); the drift check is PostgreSQL-only, so no fence here
  approved  schema-approve version 2 with V1NEW: with the collector stopped a cut is refused (approval_not_applied);
            the first apply crashes inside the snapshot's sink transaction (VERDANDI_CDC_FAULT during_approval_resync:1,
            exit 77) and the next start requests the snapshot again; then every LOT row carries V1NEW, the sink
            equals the source, a cut is served
  removed   V1NEW is dropped and version 3 approved while collector-supervise runs: the snapshot rewrites LOT without it

Throughout: no GAP; collector exits only 75 or the injected 77.

  python v1_approval_apply_oracle.py <out> <bin-dir> [--budget 20000]
"""
import argparse, json, os, re, sqlite3, subprocess, threading, time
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
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW  # noqa: E402

SLOT = 'vs_v1apply_ora'
SCHEMA, PDB = env.SCHEMA, env.PDB
LOT = f'{SCHEMA}.LOT'
TABLES = ','.join(f'{SCHEMA}.{t}' for t in ('LOT', 'INSPECTION', 'DEFECT'))
CAPTURE = f'oracle://{env.CAPTURE.lower().replace("#", "%23")}:{PW}@127.0.0.1:{env.PORT}/{PDB}'
s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
catalog = s.store / 'catalog.sqlite'
res = {'budget': a.budget}


def app(sql, check=True, timeout=600):
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{SCHEMA.lower()}/{PW}@//localhost:1521/{PDB}'],
                       input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql + '\nEXIT\n',
                       capture_output=True, text=True, timeout=timeout)
    if check and (r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M)):
        raise RuntimeError(f'app sql: {r.stdout[-1500:]} {r.stderr[-300:]}')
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
    """(live LOT rows carrying V1NEW, live LOT rows) in the sink."""
    r = sink(f"SELECT count(*) FILTER (WHERE row ? 'V1NEW'), count(*) FROM state_rows WHERE tbl='{LOT}' AND NOT deleted")
    return tuple(int(x) for x in r.split('|'))


def consistent(version):
    """Whether the sink cursor reached sink_approval.consistent_pos of this version. With traffic the cursor passes it
    with an applied transaction, which emits no event (as in Main); approval_consistent is the idle path only (run
    oracle-approval-apply-5 waited for that event and stopped)."""
    return sink(f"SELECT c.src_pos >= a.consistent_pos FROM sink_approval a JOIN sink_cursor c USING (slot) "
                f"WHERE a.slot='{SLOT}' AND a.version={version}") == 't'


def gaps():
    return int(sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'"))


def drop_v1new():
    app(f"BEGIN EXECUTE IMMEDIATE 'ALTER TABLE {SCHEMA}.lot DROP COLUMN v1new'; EXCEPTION WHEN OTHERS THEN "
        f"IF SQLCODE != -904 THEN RAISE; END IF; END;\n/")


stop_traffic = threading.Event()
traffic = {'rounds': 0, 'errors': []}


def traffic_loop():
    """About 4 commits/s on named columns of LOT and INSPECTION, in 60 s PL/SQL blocks."""
    k = 0
    while not stop_traffic.is_set():
        try:
            app(f"""DECLARE n NUMBER := 0;
BEGIN
  FOR i IN 1..120 LOOP
    UPDATE {SCHEMA}.inspection SET value = value WHERE insp_id = {1000 + k} + i;
    COMMIT;
    UPDATE {SCHEMA}.lot SET state = state WHERE lot_id = (SELECT lot_id FROM {SCHEMA}.inspection WHERE insp_id = {1000 + k} + i);
    COMMIT;
    DBMS_SESSION.SLEEP(0.5);
  END LOOP;
END;
/""", timeout=300)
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
try:
    res['baseline'] = {'approve': approve()}
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['baseline'].update({'initial_sync_s': s.wait_started(timeout=1800), 'sink_version': sink_version()})
    res['baseline']['cut'] = s.cut()
    s.note('baseline', cut=res['baseline']['cut'].get('exit'))
    tr.start()

    m = mark()
    # The value is filled in transactions of 10,000 rows, as a DBA backfills a column. One UPDATE of every LOT row
    # (126,785 rows in one transaction, runs oracle-approval-apply-2 and -3) was mined again next to the blocking
    # snapshot after a restart and ran the collector out of its 256 MiB heap (R22, large transactions).
    app(f"ALTER TABLE {SCHEMA}.lot ADD (v1new VARCHAR2(16));\nBEGIN\n  LOOP\n    UPDATE {SCHEMA}.lot SET v1new = 'n-' || substr(lot_id, 1, 12)"
        f" WHERE v1new IS NULL AND ROWNUM <= 10000;\n    EXIT WHEN SQL%ROWCOUNT = 0;\n    COMMIT;\n  END LOOP;\n  COMMIT;\nEND;\n/", timeout=1800)
    time.sleep(30)  # the update streams (filtered)
    res['added'] = {'lot_keys': lot_keys(), 'supervise_running': s.p.poll() is None, 'job_exits': events('collector_job_exit', m),
                    'cursor_moved': bool(events('heartbeat_scn', m)), 'errors': events('capture_error', m)}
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
                            'applied': events('approval_applied', m), 'consistent': events('approval_consistent', m),
                            'sink_version': sink_version(), 'lot_keys': lot_keys()})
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
finally:
    stop_traffic.set()
    if ctl:
        ctl.close()
    exits = [e.get('exit') for e in events('collector_job_exit')]
    res['gaps'] = gaps() if s.engine else None
    s.stop()
    s.close()
    drop_v1new()

res['traffic'] = traffic
res['job_exits'] = exits
B, A, P, R = (res.get(k, {}) for k in ('baseline', 'added', 'approved', 'removed'))
n_lot = lambda x: x.get('lot_keys', (None, None))  # noqa: E731
res['checks'] = {
    'baseline_v1_and_cut': B.get('sink_version') == '1' and B.get('cut', {}).get('exit') == 0,
    'added_filtered': n_lot(A)[0] == 0 and (n_lot(A)[1] or 0) > 0,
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
    'traffic_ran': traffic['rounds'] >= 1 and not traffic['errors'],
}
res['passed'] = all(res['checks'].values())
out = Path(__file__).resolve().parent / 'results' / 'v1-approval-apply-oracle.json'
out.write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(res['checks'], indent=1), '\npassed', res['passed'])
