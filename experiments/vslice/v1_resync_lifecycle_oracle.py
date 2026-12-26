"""Operator re-collection lifecycle on the Oracle MES source (verdandi.intake.OracleMain): a request is marked done only
with the sink commit that finishes it, and a re-collection snapshot that sends no record does not hold the collector.
Unregistered short check (mes_env_oracle.py up and tls first). A probe table VERDANDIMES.RESYNC_PROBE (approved,
supplemental logging, SELECT for the capture account) is created for the check and dropped after it. The harness
starts the collector again on exit 75, as collector-supervise does (whose backoff is unit-tested in Go).

  A mixed request  LOT (rows) and RESYNC_PROBE (empty) asked together; the collector is stopped by the fault
                   during_approval_resync (exit 77) after the empty table's tombstones committed and before the LOT
                   snapshot's sink commit: the request must stay pending; the next start does it and marks it done
  B stalled        RESYNC_PROBE holds one row; the row is deleted right after the start's row check, so the blocking
                   snapshot sends no record: with VERDANDI_SNAPSHOT_STALL_S=60 the collector reports snapshot_stalled
                   and exits 75; the next start finds the table empty, tombstones the sink row and marks the request done

  python v1_resync_lifecycle_oracle.py <out> <bin-dir> [--budget 20000] [--stall 60]
"""
import argparse, json, os, re, subprocess, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--budget', type=int, default=20000)
ap.add_argument('--stall', type=int, default=60)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, slice_for, oracle_rows  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW  # noqa: E402

SLOT = 'vs_resync_life'
SCHEMA, PDB = env.SCHEMA, env.PDB
PROBE = f'{SCHEMA}.RESYNC_PROBE'
s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
res = {'node': 'source', 'budget': a.budget, 'stall_s': a.stall}

PROBE_SQL = f"""
WHENEVER SQLERROR EXIT FAILURE
ALTER SESSION SET CONTAINER = {PDB};
DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_tables WHERE owner = '{SCHEMA}' AND table_name = 'RESYNC_PROBE';
  IF n = 0 THEN
    EXECUTE IMMEDIATE 'CREATE TABLE {PROBE}(id NUMBER(10) PRIMARY KEY, v VARCHAR2(16) NOT NULL)';
    EXECUTE IMMEDIATE 'ALTER TABLE {PROBE} ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS';
  END IF;
END;
/
DELETE FROM {PROBE};
COMMIT;
GRANT SELECT, FLASHBACK ON {PROBE} TO {env.CAPTURE.lower()};
EXIT
"""


def approved_config():
    """Every column of LOT, INSPECTION, DEFECT and RESYNC_PROBE approved (approval_version 1)."""
    cols = [f'{SCHEMA}.{t}.{c[0]}' for t in ('LOT', 'INSPECTION', 'DEFECT', 'RESYNC_PROBE') for c in oracle_rows(
        f"ALTER SESSION SET CONTAINER = {PDB};\nSELECT column_name FROM dba_tab_columns WHERE owner = '{SCHEMA}' "
        f"AND table_name = '{t}' ORDER BY column_id;")]
    tables = f"{preflight.read_config(s.config)['tables'].strip()},{PROBE}"  # the probe is captured too
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1, tables=tables)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def app(sql):
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{SCHEMA.lower()}/{PW}@//localhost:1521/{PDB}'],
                       input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql + '\nEXIT\n',
                       capture_output=True, text=True, timeout=600)
    if r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M):
        raise RuntimeError(f'app sql: {r.stdout[-1500:]} {r.stderr[-300:]}')
    return r.stdout.strip()


def cevents(kind, since=0):
    lines = (s.out / 'collector.jsonl').read_text().splitlines()
    return [json.loads(l) for l in lines[since:] if l.startswith('{') and json.loads(l).get('type') == kind]


def mark():
    return len((s.out / 'collector.jsonl').read_text().splitlines())


exits, next_fault, extra_env = [], [], {}
supervising = threading.Event()


def wait_for(what, check, timeout=900):
    t = time.time()
    while time.time() - t < timeout:
        got = check()
        if got:
            return got
        time.sleep(.5)
    raise RuntimeError(f'{what}: not seen in {timeout} s')


def supervise():
    """Starts the collector again on exit 75 (with the next queued fault, if any); other exits are recorded and wait
    for the step to start the collector."""
    while supervising.is_set():
        p = s.p
        if p is not None and p.poll() is not None and supervising.is_set() and not (exits and exits[-1][1] is p):
            exits.append((p.returncode, p, round(time.time() - s.t0, 1)))
            s.note('collector_exit', exit=p.returncode)
            if p.returncode == 75:
                s.start(fault=next_fault.pop(0) if next_fault else None)
        time.sleep(.3)


def pending():
    return int(sink(f"SELECT count(*) FROM sink_resync_request WHERE slot='{SLOT}' AND done_utc IS NULL"))


def request(tables):
    r = subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, tables], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f'reconcile-resync: {r.stdout} {r.stderr}')
    return r.stdout.strip()


def probe_live():
    return int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='{PROBE}' AND NOT deleted"))


def step_a():
    mc, n = mark(), len(exits)
    next_fault.append('during_approval_resync:1')
    req = request(f'{SCHEMA}.LOT,{PROBE}')
    wait_for('fault exit 77', lambda: [e for e in exits[n:] if e[0] == 77])
    after_crash = {'pending': pending(), 'resync_empty': cevents('resync_empty', mc),
                   'approval_applied': cevents('approval_applied', mc)}
    m2 = mark()
    s.start()
    wait_for('approval_applied', lambda: cevents('approval_applied', m2), timeout=1800)
    v, catch = s.catch_up()
    res['A'] = {'request': req, 'exits': [e[0] for e in exits[n:]], 'after_crash': after_crash,
                'restart': {'requested': cevents('resync_requested', m2), 'resync_empty': cevents('resync_empty', m2),
                            'applied': cevents('approval_applied', m2)},
                'pending_after': pending(), 'verify': v, 'catch_up_s': catch}


def step_b():
    app(f"INSERT INTO {PROBE} VALUES (1, 'probe');\nCOMMIT;")
    wait_for('probe row in the sink', lambda: probe_live() == 1, timeout=300)
    extra_env['VERDANDI_SNAPSHOT_STALL_S'] = str(a.stall)
    mc, n = mark(), len(exits)
    req = request(PROBE)
    wait_for('resync_requested', lambda: cevents('resync_requested', mc), timeout=300)
    t_req = time.time()
    app(f'DELETE FROM {PROBE};\nCOMMIT;')  # after the start's row check, before the signal (5 s after the task starts)
    t_del = round(time.time() - t_req, 1)
    stalled = wait_for('snapshot_stalled', lambda: cevents('snapshot_stalled', mc), timeout=a.stall + 600)
    wait_for('restart after the stall', lambda: len([e for e in exits[n:] if e[0] == 75]) >= 2, timeout=120)
    m2 = mark()
    wait_for('resync_empty', lambda: cevents('resync_empty', m2), timeout=600)
    wait_for('request done', lambda: pending() == 0, timeout=120)
    extra_env.pop('VERDANDI_SNAPSHOT_STALL_S')
    v, catch = s.catch_up()
    res['B'] = {'request': req, 'delete_after_requested_s': t_del, 'exits': [e[0] for e in exits[n:]],
                'signaled': cevents('resync_snapshot_signaled', mc), 'stalled': stalled,
                'applied': cevents('approval_applied', mc),
                'restart': {'requested': cevents('resync_requested', m2), 'resync_empty': cevents('resync_empty', m2)},
                'pending_after': pending(), 'probe_live_after': probe_live(),
                'probe_tombstoned': int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='{PROBE}' AND deleted")),
                'verify': v, 'catch_up_s': catch}


env.sysdba(PROBE_SQL)
s.config = approved_config()
s.reset()
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL, **extra_env}
ctl = None
sup = threading.Thread(target=supervise, daemon=True)
try:
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['initial_sync_s'] = s.wait_started(timeout=1800)
    supervising.set()
    sup.start()
    step_a()
    s.note('A', pending_after_crash=res['A']['after_crash']['pending'], pending_after=res['A']['pending_after'])
    step_b()
    s.note('B', stalled=len(res['B']['stalled']), pending_after=res['B']['pending_after'])
finally:
    supervising.clear()
    if ctl:
        ctl.close()
    s.stop()
    s.close()
    env.sysdba(f"ALTER SESSION SET CONTAINER = {PDB};\nDROP TABLE {PROBE} PURGE;\nEXIT\n", check=False)

A, B = res.get('A', {}), res.get('B', {})
res['checks'] = {
    'A_fault_exit_77': 77 in A.get('exits', []),
    'A_empty_table_tombstoned_before_crash': bool(A.get('after_crash', {}).get('resync_empty')),
    'A_not_applied_before_crash': not A.get('after_crash', {}).get('approval_applied'),
    'A_request_pending_after_crash': A.get('after_crash', {}).get('pending') == 1,
    'A_request_done_after_restart': A.get('pending_after') == 0 and bool(A.get('restart', {}).get('applied')),
    'A_sink_equals_source': bool(A.get('verify', {}).get('state_equal')),
    'B_signaled': bool(B.get('signaled')),
    'B_snapshot_stalled': bool(B.get('stalled')),
    'B_exit_75_after_stall': B.get('exits', []).count(75) >= 2,
    'B_request_done_after_restart': B.get('pending_after') == 0 and bool(B.get('restart', {}).get('resync_empty')),
    'B_probe_tombstoned': B.get('probe_live_after') == 0 and B.get('probe_tombstoned', 0) >= 1,
    'B_sink_equals_source': bool(B.get('verify', {}).get('state_equal')),
    'no_other_exit': all(e[0] in (75, 77) for e in exits),
}
res['passed'] = all(res['checks'].values())
res['exits'] = [(e[0], e[2]) for e in exits]
out = Path(__file__).resolve().parent / 'results' / 'v1-resync-lifecycle-oracle.json'
out.write_text(json.dumps(res, indent=1, default=str))
print(json.dumps(res['checks'], indent=1), '\npassed', res['passed'])
