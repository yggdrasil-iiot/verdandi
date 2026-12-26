"""Chunk reconciliation on the Oracle MES source: the Oracle counterpart of v1_reconcile.py
(docs/RECONCILIATION-DESIGN-20261030.md, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §2 step 7). Unregistered short
check (mes_env_oracle.py up and tls first, node source). The collector is verdandi.intake.OracleMain with every column
approved (approval_version 1); the harness starts it again when it exits with 75 (an operator re-collection request
taken at the next start), the part of collector-supervise this check needs (collector-supervise writes its
configuration from a PostgreSQL schema catalog).

  R1 normal     writer (50 tx/s) and hot keys through one full pass: no finding, no reconcile_transient. The hot keys
                cover the O1 rule's open cases (docs/O1-ORACLE-SCN-VISIBILITY-20261113.md, research item R21): single
                updates (five inspection values), multi-statement transactions (five lot rows and an inspection row in
                one transaction), rollback (a defect update rolled back), and a delete committed before its row is
                inserted again (one defect row), about 12 commits/s next to the writer
  R4 idle       no writer: chunks complete, their waits ending through quiet_pos
  R8 unapproved commits only on a table outside the capture (VERDANDIMES.R8_SCRATCH): the cursor stays, quiet_pos
                moves, chunks complete
  R5 controller metrics stop for 20 s (PAUSED by metric age): no reconciler statement in the audit trail meanwhile
  R6 restart    reconciler killed mid-pass and started again: it resumes from sink_reconcile_progress
  R2 inject     (1) sink state_rows values changed in INSPECTION: once it is DIVERGED a cut of LOT and DEFECT is served
                and a cut with INSPECTION refused; then (2) sink rows deleted in LOT, (3) three rows inserted into
                DEFECT by a direct-path insert while the table is NOLOGGING (no redo for the rows, so LogMiner never
                sees them; LOGGING again right after): each table DIVERGED with those keys only; a cut refused
  R3 repair     verdandi-cdc reconcile-resync: the collector exits 75, starts again and reads the tables by a blocking
                snapshot; a later pass releases them; the sink equals the source and a cut is served
  R7 standby    not applicable: the Oracle MES source has no standby

  python v1_reconcile_oracle.py <out> <bin-dir> [--chunk N] [--steps R1,R4,...] [--budget 20000]
"""
import argparse, json, os, re, subprocess, sys, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--chunk', default='5000')
ap.add_argument('--steps', default='R1,R4,R8,R5,R6,R2,R3')
ap.add_argument('--budget', type=int, default=20000)
a = ap.parse_args()
import preflight  # noqa: E402  (refuse to start on a leftover load: docs/MEASUREMENT-PREFLIGHT-20261114.md)
PREFLIGHT = preflight.require(a.out, oracle=True, collector=('verdandi.intake.OracleMain', 'mes-oracle.properties'))  # before the set-up and any process of the run; with the RMAN archive cleanup
STEPS = set(a.steps.split(','))
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
from vslice import Controller, slice_for, oracle_rows  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW, PORT  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_reconcile'
SCHEMA, PDB = env.SCHEMA, env.PDB
NAMES = ('DEFECT', 'INSPECTION', 'LOT')
TABLES = ','.join(f'{SCHEMA}.{t}' for t in NAMES)
s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
SRC = f'oracle://verdandi_reconcile:{PW}@127.0.0.1:{PORT}/{PDB}'
RLOG = s.out / 'reconcile.jsonl'
PART_SPEC = s.out / 'cut-lot-defect.json'  # R2: a cut without the diverged INSPECTION
PART_SPEC.write_text(json.dumps({'tables': [t for t in json.loads((HERE / s.engine.cut_spec).read_text())['tables']
                                            if t['name'] != f'{SCHEMA}.INSPECTION']}))
WRITE = re.compile(r'^(INSERT|UPDATE|DELETE|MERGE|UPSERT|CREATE|DROP|TRUNCATE|GRANT|REVOKE|LOCK|RENAME|COMMENT|'
                   r'FLASHBACK TABLE|PURGE|ALTER (?!SESSION))', re.I)
res = {'node': 'source', 'chunk': a.chunk, 'steps': a.steps, 'budget': a.budget}
res['preflight'] = preflight.summary(PREFLIGHT)


def approved_config():
    """The collector's configuration with every column of the three tables approved (as v2_inventory_withdraw_oracle)."""
    cols = [f'{SCHEMA}.{t}.{c[0]}' for t in ('LOT', 'INSPECTION', 'DEFECT') for c in oracle_rows(
        f"ALTER SESSION SET CONTAINER = {PDB};\nSELECT column_name FROM dba_tab_columns WHERE owner = '{SCHEMA}' "
        f"AND table_name = '{t}' ORDER BY column_id;")]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def app(plsql, check=True):
    """A PL/SQL block or statements as the MES application account (VERDANDIMES) in FREEPDB1."""
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{SCHEMA.lower()}/{PW}@//localhost:1521/{PDB}'],
                       input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + plsql + '\nEXIT\n',
                       capture_output=True, text=True, timeout=600)
    if check and (r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M)):
        raise RuntimeError(f'app sql: {r.stdout[-1500:]} {r.stderr[-300:]}')
    return r.stdout.strip()


def jsonl(path, since=0):
    lines = path.read_text().splitlines() if path.exists() else []
    return [json.loads(l) for l in lines[since:] if l.startswith('{')]


def revents(kind, since=0):
    return [e for e in jsonl(RLOG, since) if e.get('type') == kind]


def cevents(kind, since=0):
    return [e for e in jsonl(s.out / 'collector.jsonl', since) if e.get('type') == kind]


def mark(path=RLOG):
    return len(path.read_text().splitlines()) if path.exists() else 0


def wait_for(what, check, timeout=1800):
    t = time.time()
    while time.time() - t < timeout:
        got = check()
        if got:
            return got
        if fatal:
            raise RuntimeError(f'{what}: collector exited {fatal[0]}')
        time.sleep(1)
    raise RuntimeError(f'{what}: not seen in {timeout} s')


def wait_event(kind, since, n=1, timeout=1800):
    return wait_for(f'{kind} x{n}', lambda: (lambda g: g if len(g) >= n else None)(revents(kind, since)), timeout)


def progress():
    r = sink(f"SELECT pass, tbl, coalesce(last_key, ''), encode(wait_pos, 'hex') FROM sink_reconcile_progress "
             f"WHERE slot='{SLOT}'")
    return r.split('|') if r else None


def cursor():
    r = sink(f"SELECT encode(src_pos, 'hex'), coalesce(encode(quiet_pos, 'hex'), '') FROM sink_cursor WHERE slot='{SLOT}'")
    return r.split('|')


def chunks_advance(n, timeout=900):
    """Until the reconciler's saved position moved n times (each save starts a chunk)."""
    seen, t = [], time.time()
    while time.time() - t < timeout:
        p = progress()
        key = tuple(p[:3]) if p else None
        if key and (not seen or seen[-1] != key):
            seen.append(key)
            if len(seen) > n:
                return seen
        time.sleep(.5)
    raise RuntimeError(f'reconciler did not advance {n} chunks in {timeout} s: {seen}')


def chunk_times(since):
    ev = revents('reconcile_chunk', since)
    out = {'chunks': len(ev), 'via': {v: sum(e['via'] == v for e in ev) for v in sorted({e['via'] for e in ev})}}
    for k in ('read_ms', 'wait_ms', 'judge_ms', 'behind'):
        xs = sorted(e[k] for e in ev)
        if xs:
            out[k] = {'median': xs[len(xs) // 2], 'max': xs[-1], 'sum': sum(xs)}
    return out


# One round of R1's hot keys: per iteration a single-statement update (5 inspection values), a multi-statement
# transaction (5 lot rows, same values, and the first inspection's result, same value), a rolled-back defect update,
# and the second defect row deleted (commit) and inserted again (commit): 4 commits and 1 rollback.
HOT = f"""
DECLARE
  d {SCHEMA}.defect%ROWTYPE;
  k1 NUMBER; k2 NUMBER;
BEGIN
  SELECT MIN(defect_id) INTO k1 FROM {SCHEMA}.defect;
  SELECT MIN(defect_id) INTO k2 FROM {SCHEMA}.defect WHERE defect_id > k1;
  FOR i IN 1..10 LOOP
    UPDATE {SCHEMA}.inspection SET value = value + 1 WHERE insp_id IN
      (SELECT insp_id FROM (SELECT insp_id FROM {SCHEMA}.inspection ORDER BY insp_id) WHERE ROWNUM <= 5);
    COMMIT;
    UPDATE {SCHEMA}.lot SET line = line WHERE lot_id IN
      (SELECT lot_id FROM (SELECT lot_id FROM {SCHEMA}.lot ORDER BY lot_id) WHERE ROWNUM <= 5);
    UPDATE {SCHEMA}.inspection SET result = result WHERE insp_id = (SELECT MIN(insp_id) FROM {SCHEMA}.inspection);
    COMMIT;
    UPDATE {SCHEMA}.defect SET qty = qty + 1 WHERE defect_id = k1;
    ROLLBACK;
    SELECT * INTO d FROM {SCHEMA}.defect WHERE defect_id = k2;
    DELETE FROM {SCHEMA}.defect WHERE defect_id = k2;
    COMMIT;
    INSERT INTO {SCHEMA}.defect VALUES d;
    COMMIT;
    DBMS_SESSION.SLEEP(0.3);
  END LOOP;
END;
/
"""


def hot_keys(stop, done):
    n, errors = 0, []
    while not stop.is_set():
        try:
            app(HOT)
            n += 1
        except RuntimeError as e:  # a deadlock with the writer (ORA-00060) ends the round; recorded
            errors.append(str(e)[-300:])
    done.update(rounds=n, commits=n * 40, rollbacks=n * 10, errors=errors)


class Reconciler:
    def __init__(self):
        e = dict(os.environ, VERDANDI_RECONCILE_CHUNK=a.chunk, VERDANDI_RECONCILE_GAP_MS='200',
                 VERDANDI_CONTROL_URL=vslice.CONTROL)
        e.pop('VERDANDI_RECONCILE_RATE', None)
        e.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        self.p = subprocess.Popen([str(cm.BIN), 'reconcile', SRC, s.sink, SLOT, 'source'],
                                  stdout=RLOG.open('a'), stderr=(s.out / 'reconcile.err').open('a'), env=e)

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()


fatal, restarts = [], []
supervising = threading.Event()


def supervise():
    """Starts the collector again on exit 75 (resync_restart); any other exit is fatal."""
    while supervising.is_set():
        p = s.p
        if p is not None and p.poll() is not None and supervising.is_set():
            if p.returncode == 75:
                restarts.append(time.time())
                s.note('collector_restart', exit=75)
                s.start()
            else:
                fatal.append(p.returncode)
                return
        time.sleep(.5)


def statements(lines):
    """The reconciler's statements (one per session and statement id) in OracleSourceLog lines, without LOGON/LOGOFF."""
    out, seen = [], set()
    for user, sess, stmt, action, owner, obj, code, text in lines:
        if user != 'VERDANDI_RECONCILE' or action == 'LOGON' or action.startswith('LOGOFF') or (sess, stmt) in seen:
            continue
        seen.add((sess, stmt))
        out.append(f'{action}: {text}')
    return out


def r1():
    m, t = mark(), time.time()
    w = s.writer(3600)
    stop, hot = threading.Event(), {}
    th = threading.Thread(target=hot_keys, args=(stop, hot), daemon=True)
    th.start()
    wait_event('reconcile_pass', m, timeout=3600)
    stop.set()
    th.join()
    w.terminate()
    w.wait()
    res['R1'] = {'pass_s': round(time.time() - t, 1), 'hot': hot, 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m), 'transient': revents('reconcile_transient', m),
                 'undecided': len(revents('reconcile_undecided', m)),
                 'wait_timeouts': revents('reconcile_wait_timeout', m),
                 'chunk_retries': len(revents('reconcile_chunk_retry', m)), 'stalled': revents('reconcile_stalled', m)}
    s.note('R1', **{k: v for k, v in res['R1'].items() if not isinstance(v, (list, dict))}, hot=hot)
    res['catch_up_after_R1'], res['catch_up_after_R1_s'] = s.catch_up()


def r4_r8(name, scratch):
    if scratch:
        app(f'CREATE TABLE {SCHEMA}.r8_scratch(t TIMESTAMP);')
    stop, done = threading.Event(), []
    if scratch:

        def run():
            while not stop.wait(1):
                app(f'INSERT INTO {SCHEMA}.r8_scratch(t) VALUES (SYSTIMESTAMP);\nCOMMIT;')
                done.append(1)
        th = threading.Thread(target=run, daemon=True)
        th.start()
    before, m, mc, t = cursor(), mark(), mark(s.out / 'collector.jsonl'), time.time()
    seen = chunks_advance(5)
    after = cursor()
    if scratch:
        stop.set()
        th.join()
        app(f'DROP TABLE {SCHEMA}.r8_scratch PURGE;')
    res[name] = {'chunks': len(seen) - 1, 'seconds': round(time.time() - t, 1), 'cursor_before': before,
                 'cursor_after': after, 'wait_timeouts': len(revents('reconcile_wait_timeout', m)),
                 'quiet_events': len(cevents('reconcile_quiet', mc)), 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m), 'scratch_commits': len(done)}
    s.note(name, **{k: v for k, v in res[name].items() if not isinstance(v, (list, dict))})


def r5():
    ctl.feeding.clear()
    time.sleep(3)
    t0 = time.time()
    time.sleep(20)
    t1 = time.time()
    ctl.feeding.set()
    ctl.wait_mode('NORMAL')
    seen = chunks_advance(2)
    time.sleep(5)  # the audit records of the resumed chunks
    res['R5'] = {'paused_statements': statements(alog.lines(t0, t1))[:10],
                 'statements_after': len(statements(alog.lines(t1, time.time()))), 'resumed_chunks': len(seen) - 1}
    s.note('R5', paused=len(res['R5']['paused_statements']), after=res['R5']['statements_after'])


def r6():
    global rec
    wait_for('a saved key', lambda: (lambda p: p if p and p[2] else None)(progress()))
    rec.kill()
    saved = progress()
    m = mark()
    rec = Reconciler()
    resumed = wait_event('reconcile_resumed', m, timeout=180)[0]
    res['R6'] = {'saved': saved, 'resumed': resumed}
    s.note('R6', saved=saved, resumed=resumed)


def r2():
    first = lambda tbl: f"SELECT pk FROM state_rows WHERE tbl='{tbl}' AND NOT deleted ORDER BY pk LIMIT 3"
    m, t = mark(), time.time()
    sink("UPDATE state_rows SET row = row || '{\"STATION\": \"R2-INJ\"}' "
         f"WHERE tbl='{SCHEMA}.INSPECTION' AND pk IN ({first(f'{SCHEMA}.INSPECTION')})")
    tables = lambda: {e['table'] for e in revents('reconcile_diverged', m)}
    wait_for('INSPECTION DIVERGED', lambda: f'{SCHEMA}.INSPECTION' in tables() or None, timeout=3600)
    partial = {'seconds': round(time.time() - t, 1), 'cut_without': s.cut(PART_SPEC), 'cut_with': s.cut()}
    s.note('R2a', without=partial['cut_without'].get('type'), with_=partial['cut_with'].get('reason'))
    sink(f"DELETE FROM state_rows WHERE tbl='{SCHEMA}.LOT' AND pk IN ({first(f'{SCHEMA}.LOT')})")
    # Three DEFECT rows the stream never carries: a direct-path insert into a NOLOGGING table writes no redo for the
    # rows (force logging is off on this source), so LogMiner has nothing to mine. New keys each run.
    mc = mark(s.out / 'collector.jsonl')
    app(f"""ALTER TABLE {SCHEMA}.defect NOLOGGING;
INSERT /*+ APPEND */ INTO {SCHEMA}.defect(defect_id, lot_id, station, code, qty)
  SELECT m.base + LEVEL, (SELECT MIN(lot_id) FROM {SCHEMA}.lot), 'R2-NOLOG', 'R2', LEVEL
  FROM (SELECT GREATEST(MAX(defect_id), 900000000) + 1000 AS base FROM {SCHEMA}.defect) m CONNECT BY LEVEL <= 3;
COMMIT;
ALTER TABLE {SCHEMA}.defect LOGGING;""")
    nolog = {'defect_logging': oracle_rows(f"ALTER SESSION SET CONTAINER = {PDB};\nSELECT logging FROM dba_tables "
                                           f"WHERE owner = '{SCHEMA}' AND table_name = 'DEFECT';"),
             'force_logging': oracle_rows("SELECT force_logging FROM v$database;"),
             'inserted': app(f"SELECT COUNT(*) FROM {SCHEMA}.defect WHERE station = 'R2-NOLOG';")}
    wait_for('three tables DIVERGED', lambda: len(tables()) >= 3 or None, timeout=3600)
    nolog['collector_errors'] = [e for e in jsonl(s.out / 'collector.jsonl', mc) if e.get('type') in ('sink_error', 'engine_stopped')]
    kinds = sink(f"SELECT tbl || ':' || kind || ':' || count(*) FROM sink_reconcile WHERE slot='{SLOT}' "
                 "GROUP BY tbl, kind ORDER BY 1").splitlines()
    cut = s.cut()
    res['R2'] = {'seconds': round(time.time() - t, 1), 'partial': partial, 'nologging': nolog,
                 'diverged': revents('reconcile_diverged', m), 'kinds': kinds, 'coverage': s.coverage(), 'cut': cut,
                 'states': sink(f"SELECT tbl || ':' || state || ':' || keys FROM sink_reconcile_tables WHERE slot='{SLOT}' "
                                "ORDER BY 1").splitlines()}
    s.note('R2', kinds=kinds, cut=cut.get('reason'), coverage=res['R2']['coverage'])


def r3():
    mc, m, t = mark(s.out / 'collector.jsonl'), mark(), time.time()
    r = subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, TABLES], capture_output=True, text=True)
    wait_for('resync_restart', lambda: cevents('resync_restart', mc), timeout=120)
    wait_for('approval_applied', lambda: cevents('approval_applied', mc), timeout=3600)
    released = wait_for('three tables released', lambda: (lambda g: g if len({e['table'] for e in g}) >= 3 else None)(
        revents('reconcile_released', m)), timeout=7200)
    res['R3'] = {'seconds': round(time.time() - t, 1), 'request': r.stdout.strip(), 'restarts': len(restarts),
                 'restart': cevents('resync_restart', mc), 'requested': cevents('resync_requested', mc),
                 'signaled': cevents('resync_snapshot_signaled', mc), 'applied': cevents('approval_applied', mc),
                 'consistent': cevents('approval_consistent', mc), 'released': released, 'times': chunk_times(m),
                 'pending_requests': sink(f"SELECT count(*) FROM sink_resync_request WHERE slot='{SLOT}' AND done_utc IS NULL"),
                 'coverage': sink(f"SELECT state || ':' || detail FROM sink_coverage WHERE slot='{SLOT}' ORDER BY seq"),
                 'diverged_after': revents('reconcile_diverged', m)}
    res['R3']['verify'], res['R3']['catch_up_s'] = s.catch_up()
    res['R3']['cut'] = s.cut()
    s.note('R3', seconds=res['R3']['seconds'], cut=res['R3']['cut'].get('exit'))


s.config = approved_config()
s.reset()
app(f"BEGIN EXECUTE IMMEDIATE 'DROP TABLE {SCHEMA}.r8_scratch PURGE'; EXCEPTION WHEN OTHERS THEN NULL; END;\n/")
app(f"DELETE FROM {SCHEMA}.defect WHERE station = 'R2-NOLOG';\nCOMMIT;")  # rows a stopped earlier run left
res['source'] = s.source_counts()
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
alog = vslice.OracleSourceLog()
alog.enable()
alog.ACCOUNTS = ('VERDANDI_RECONCILE',)  # read back only the reconciler's records (the capture account's are many)
t_log = time.time()
rec = ctl = None
sup = threading.Thread(target=supervise, daemon=True)
try:
    # As v1_reconcile.py: the controller without capture metrics, so the reconciler's permit follows the metric
    # age R5 stops (with capture metrics on it follows the capture verdict instead, source_permit.go).
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['initial_sync_s'] = s.wait_started(timeout=1800)
    supervising.set()
    sup.start()
    rec = Reconciler()
    for name, step in (('R1', r1), ('R4', lambda: r4_r8('R4', False)), ('R8', lambda: r4_r8('R8', True)), ('R5', r5),
                       ('R6', r6), ('R2', r2), ('R3', r3)):
        if name in STEPS:
            step()
finally:
    t_end = time.time()
    supervising.clear()
    if rec:
        rec.kill()
    if ctl:
        ctl.close()
    s.stop()
    s.close()
    try:
        app(f'ALTER TABLE {SCHEMA}.defect LOGGING;', check=False)
        app(f"BEGIN EXECUTE IMMEDIATE 'DROP TABLE {SCHEMA}.r8_scratch PURGE'; EXCEPTION WHEN OTHERS THEN NULL; END;\n/", check=False)
    finally:
        time.sleep(3)
        lines = alog.lines(t_log, time.time())
        alog.disable()
    res['preflight']['host_after'] = preflight.after(s.out)  # after the run's processes stopped, also when it failed
    res['preflight']['host_run'] = preflight.host_run(s.out)  # the run-wide host sampler, stopped by after()

stmts = statements(lines)
res['reconciler_statements'] = len(stmts)
res['reconciler_shapes'] = sorted({re.sub(r'\b\d+\b', '?', x)[:200] for x in stmts})[:30]
res['reconciler_writes'] = sorted({x[:200] for x in stmts if WRITE.search(x.split(': ', 1)[0])})
res['gaps'] = sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'")
res['collector_fatal'] = fatal
checks = {
    'R1': lambda r: {'R1_no_finding': not r['diverged'] and not r['transient'],
                     'R1_hot_cases_ran': r['hot'].get('rounds', 0) >= 1},
    'R4': lambda r: {'R4_chunks_on_idle': r['chunks'] >= 5 and r['wait_timeouts'] == 0},
    'R8': lambda r: {'R8_scratch_commits': r['scratch_commits'] >= 3, 'R8_cursor_still': r['cursor_before'][0] == r['cursor_after'][0],
                     'R8_quiet_moved': r['cursor_after'][1] > r['cursor_before'][1] and r['wait_timeouts'] == 0},
    'R5': lambda r: {'R5_no_read_paused': not r['paused_statements'] and r['statements_after'] > 0},
    'R6': lambda r: {'R6_resumed': r['resumed'].get('pass') == int(r['saved'][0])
                     and r['resumed'].get('table') == r['saved'][1]},
    'R2': lambda r: {'R2_three_tables': {e['table'] for e in r['diverged']} == set(TABLES.split(',')),
                     'R2_three_keys_each': all(e['keys'] == 3 for e in r['diverged']),
                     'R2_other_tables_served': r['partial']['cut_without'].get('exit') == 0,
                     'R2_partial_refused': r['partial']['cut_with'].get('reason') == 'reconcile_diverged',
                     'R2_cut_refused': r['coverage'] == 'GAP' or r['cut'].get('reason') == 'reconcile_diverged'},
    'R3': lambda r: {'R3_released': len({e['table'] for e in r['released']}) == 3 and r['pending_requests'] == '0',
                     'R3_sink_equals_source': r['verify']['state_equal'], 'R3_cut_served': r['cut'].get('exit') == 0},
}
res['checks'] = {'no_reconciler_writes': not res['reconciler_writes'], 'no_gap': res['gaps'] == '0', 'collector_ok': not fatal}
# a reconciler read that ended past its lease (reconcile_pace.go); an older binary emits none
res['reads_overran_lease'] = revents('reconcile_read_overran_lease')
res['checks']['no_read_overran_lease'] = not res['reads_overran_lease']
res['reads_cut_at_lease'] = revents('reconcile_read_cut_at_lease')  # cancelled at the lease end; also counted above
for name, f in checks.items():
    if name in STEPS:
        res['checks'].update(f(res[name]) if name in res else {f'{name}_ran': False})
if 'R3' in STEPS:  # the snapshot of R3 and the reconciler contend for the source-read lease
    r3_at = vslice.request_utc(res.get('R3', {}).get('request'))  # the resync request: R3 starts
    res['permit_order'] = vslice.permit_order(s.out / 'control' / 'admission.jsonl', since=r3_at)
    res['checks'].update(res['permit_order']['checks'])
res['passed'] = all(res['checks'].values())
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({'checks': res['checks'], 'passed': res['passed']}, indent=1))
sys.exit(0 if res['passed'] else 1)
