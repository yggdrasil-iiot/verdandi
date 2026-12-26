"""Chunk reconciliation on the SQL Server MES source: the SQL Server counterpart of v1_reconcile_oracle.py and
v1_reconcile_mysql.py (docs/RECONCILIATION-DESIGN-20261030.md, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §2 step
7). Unregistered short check (engine_mssql.py and mes_env_mssql.py up first, node primary). The collector is
verdandi.intake.SqlServerMain with every column approved (approval_version 1) and the controller's URL
(VERDANDI_CONTROL_URL), so its snapshots and the reconciler share the one source-read lease
(docs/RECONCILE-READ-LEASE-20261114.md); the controller starts before it. The harness starts the collector again when it
exits with 75 (an operator re-collection request taken at the next start), the part of collector-supervise this
check needs.

  R4 idle       no writer: chunks complete, their waits ending through quiet_pos. The wait position is the last
                transaction's LSN (src/cdc/reconcile_mssql.go maxTxLSN): sys.fn_cdc_get_max_lsn() also counts the
                entries without a transaction the capture job adds on an idle database, which the stream never reaches
  R2 inject     (1) sink state_rows values changed in inspection: once it is DIVERGED a cut of lot and defect is served
                and a cut with inspection refused; then (2) sink rows deleted in lot, (3) three rows inserted into
                defect that CDC never records (the capture job stopped, the rows inserted, the log marked as read with
                sp_repldone @reset = 1, the job started again): each table DIVERGED with those keys only; a cut refused
  R3 repair     verdandi-cdc reconcile-resync: the collector exits 75, starts again and reads the tables by a blocking
                snapshot; a later pass releases them; the sink equals the source and a cut is served. The source-read
                lease order is checked from the controller's audit trail (vslice.permit_order): SQL Server's idle
                source gives the reconciler no wait to end, so a snapshot that finds the lease held is expected to
                take the priority branch (SNAPSHOT_WAITING, "fired"); recorded either way, not required

  python v1_reconcile_mssql.py <out> <bin-dir> [--chunk N] [--steps R4,R2,R3] [--budget 20000]

verdandi-cdc.exe comes from VERDANDI_CDC_BIN (default: verdandi-cdc.exe in <bin-dir>).
"""
import argparse, json, os, re, subprocess, sys, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--chunk', default='5000')
ap.add_argument('--steps', default='R4,R2,R3')
ap.add_argument('--budget', type=int, default=20000)
a = ap.parse_args()
import preflight  # noqa: E402  (refuse to start on a leftover load: docs/MEASUREMENT-PREFLIGHT-20261114.md)
PREFLIGHT = preflight.require(a.out, collector=('verdandi.intake.SqlServerMain', 'mes-mssql.properties'))  # before the set-up and any process of the run
STEPS = set(a.steps.split(','))
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
from vslice import Controller, slice_for  # noqa: E402
import mes_env_mssql as env  # noqa: E402
from engine_mssqlmes import PW, PORT  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_reconcile'
NAMES = ('defect', 'inspection', 'lot')
TABLES = ','.join(f'dbo.{t}' for t in NAMES)
s = slice_for('mssqlmes', a.out, a.bin_dir, SLOT)
SRC = f'sqlserver://verdandi_reconcile:{PW}@127.0.0.1:{PORT}?database={env.DB}&encrypt=disable'
RLOG = s.out / 'reconcile.jsonl'
PART_SPEC = s.out / 'cut-lot-defect.json'  # R2: a cut without the diverged inspection
PART_SPEC.write_text(json.dumps({'tables': [t for t in json.loads((HERE / s.engine.cut_spec).read_text())['tables']
                                            if t['name'] != 'dbo.inspection']}))
res = {'node': 'primary', 'chunk': a.chunk, 'steps': a.steps, 'budget': a.budget, 'cdc_bin': str(cm.BIN)}
res['preflight'] = preflight.summary(PREFLIGHT)


def q(text):
    """T-SQL as sa in the MES database."""
    return env.sql('SET NOCOUNT ON;\n' + text, db=env.DB)


def approved_config():
    """The collector's configuration with every column of the three tables approved (as v1_reconcile_oracle.py)."""
    cols = [f'dbo.{t}.{c}' for t in ('lot', 'inspection', 'defect') for c in q(
        f"SELECT name FROM sys.columns WHERE object_id = OBJECT_ID('dbo.{t}') ORDER BY column_id").split()]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(sql):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, sql)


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


def lsns():
    """The source's maximum LSN (entries without a transaction included) and its last transaction's LSN, hex."""
    return q("SELECT CONVERT(varchar(22), sys.fn_cdc_get_max_lsn(), 2) + ' ' + "
             "CONVERT(varchar(22), (SELECT MAX(start_lsn) FROM cdc.lsn_time_mapping WHERE tran_id <> 0x00), 2)").lower().split()


class Reconciler:
    def __init__(self):
        e = dict(os.environ, VERDANDI_RECONCILE_CHUNK=a.chunk, VERDANDI_RECONCILE_GAP_MS='200',
                 VERDANDI_CONTROL_URL=vslice.CONTROL)
        e.pop('VERDANDI_RECONCILE_RATE', None)
        e.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        self.p = subprocess.Popen([str(cm.BIN), 'reconcile', SRC, s.sink, SLOT, 'primary'],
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


def r4():
    before, m, mc, t, l0 = cursor(), mark(), mark(s.out / 'collector.jsonl'), time.time(), lsns()
    seen = chunks_advance(5)
    res['R4'] = {'chunks': len(seen) - 1, 'seconds': round(time.time() - t, 1), 'cursor_before': before,
                 'cursor_after': cursor(), 'lsns_before': l0, 'lsns_after': lsns(),
                 'wait_timeouts': len(revents('reconcile_wait_timeout', m)),
                 'quiet_events': len(cevents('reconcile_quiet', mc)), 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m)}
    s.note('R4', **{k: v for k, v in res['R4'].items() if not isinstance(v, (list, dict))})


# Inserts of the R2-NOLOG keys now at the source in the defect change table (a reset source's deletes of earlier runs'
# keys are change rows too, with __$operation 1).
NOLOG_CT = ("SELECT COUNT(*) FROM cdc.dbo_defect_CT c WHERE c.__$operation = 2 AND c.defect_id IN "
            "(SELECT defect_id FROM dbo.defect WHERE station = 'R2-NOLOG')")


def r2():
    first = lambda tbl: f"SELECT pk FROM state_rows WHERE tbl='{tbl}' AND NOT deleted ORDER BY pk LIMIT 3"  # noqa: E731
    m, t = mark(), time.time()
    sink("UPDATE state_rows SET row = row || '{\"station\": \"R2-INJ\"}' "
         f"WHERE tbl='dbo.inspection' AND pk IN ({first('dbo.inspection')})")
    tables = lambda: {e['table'] for e in revents('reconcile_diverged', m)}  # noqa: E731
    wait_for('inspection DIVERGED', lambda: 'dbo.inspection' in tables() or None, timeout=3600)
    partial = {'seconds': round(time.time() - t, 1), 'cut_without': s.cut(PART_SPEC), 'cut_with': s.cut()}
    s.note('R2a', without=partial['cut_without'].get('type'), with_=partial['cut_with'].get('reason'))
    sink(f"DELETE FROM state_rows WHERE tbl='dbo.lot' AND pk IN ({first('dbo.lot')})")
    # Three defect rows the stream never carries: the capture job stopped, the rows committed, the log up to now
    # marked as read (sp_repldone @reset = 1: the capture job resumes after them), the job started again. No other
    # writer runs. New keys each run.
    mc = mark(s.out / 'collector.jsonl')
    q("EXEC sys.sp_cdc_stop_job @job_type = N'capture';")
    time.sleep(3)
    try:
        q("""DECLARE @b bigint = (SELECT CASE WHEN MAX(defect_id) > 900000000 THEN MAX(defect_id) ELSE 900000000 END + 1000 FROM dbo.defect);
DECLARE @l varchar(16) = (SELECT MIN(lot_id) FROM dbo.lot);
INSERT INTO dbo.defect(defect_id, lot_id, station, code, qty) VALUES (@b + 1, @l, 'R2-NOLOG', 'R2', 1), (@b + 2, @l, 'R2-NOLOG', 'R2', 2), (@b + 3, @l, 'R2-NOLOG', 'R2', 3);
EXEC sp_repldone @xactid = NULL, @xact_segno = NULL, @numtrans = 0, @time = 0, @reset = 1;""")
    finally:
        q("EXEC sys.sp_cdc_start_job @job_type = N'capture';")
    nolog = {'inserted': q("SELECT COUNT(*) FROM dbo.defect WHERE station = 'R2-NOLOG'"),
             'in_change_table': q(NOLOG_CT)}
    wait_for('three tables DIVERGED', lambda: len(tables()) >= 3 or None, timeout=3600)
    nolog['collector_errors'] = [e for e in jsonl(s.out / 'collector.jsonl', mc) if e.get('type') in ('sink_error', 'engine_stopped')]
    nolog['in_change_table_after'] = q(NOLOG_CT)
    kinds = sink(f"SELECT tbl || ':' || kind || ':' || count(*) FROM sink_reconcile WHERE slot='{SLOT}' "
                 "GROUP BY tbl, kind ORDER BY 1").splitlines()
    cut = s.cut()
    res['R2'] = {'seconds': round(time.time() - t, 1), 'partial': partial, 'nolog': nolog,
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
q("DELETE FROM dbo.defect WHERE station = 'R2-NOLOG'")  # rows an earlier run left
s.reset()
res['source'] = s.source_counts()
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
rec = ctl = None
sup = threading.Thread(target=supervise, daemon=True)
try:
    # As v1_reconcile_oracle.py: the controller without capture metrics, so the reconciler's permit follows the
    # metric age; it starts before the collector, whose initial snapshot asks it for the source-read lease.
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['initial_sync_s'] = s.wait_started(timeout=1800)
    supervising.set()
    sup.start()
    rec = Reconciler()
    for name, step in (('R4', r4), ('R2', r2), ('R3', r3)):
        if name in STEPS:
            step()
finally:
    supervising.clear()
    if rec:
        rec.kill()
    if ctl:
        ctl.close()
    s.stop()
    s.close()
    res['preflight']['host_after'] = preflight.after(s.out)  # after the run's processes stopped, also when it failed
    res['preflight']['host_run'] = preflight.host_run(s.out)  # the run-wide host sampler, stopped by after()

res['gaps'] = sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'")
res['collector_fatal'] = fatal
res['reconcile_errors'] = (s.out / 'reconcile.err').read_text()[-2000:] if (s.out / 'reconcile.err').exists() else ''
checks = {
    'R4': lambda r: {'R4_chunks_on_idle': r['chunks'] >= 5 and r['wait_timeouts'] == 0},
    'R2': lambda r: {'R2_three_tables': {e['table'] for e in r['diverged']} == set(TABLES.split(',')),
                     'R2_three_keys_each': all(e['keys'] == 3 for e in r['diverged']),
                     'R2_nolog_not_captured': r['nolog']['inserted'] == '3' and r['nolog']['in_change_table_after'] == '0',
                     'R2_other_tables_served': r['partial']['cut_without'].get('exit') == 0,
                     'R2_partial_refused': r['partial']['cut_with'].get('reason') == 'reconcile_diverged',
                     'R2_cut_refused': r['coverage'] == 'GAP' or r['cut'].get('reason') == 'reconcile_diverged'},
    'R3': lambda r: {'R3_collector_restarted': r['restarts'] >= 1 and bool(r['signaled']),
                     'R3_released': len({e['table'] for e in r['released']}) == 3 and r['pending_requests'] == '0',
                     'R3_sink_equals_source': r['verify']['state_equal'], 'R3_cut_served': r['cut'].get('exit') == 0},
}
res['checks'] = {'no_gap': res['gaps'] == '0', 'collector_ok': not fatal}
for name, f in checks.items():
    if name in STEPS:
        res['checks'].update(f(res[name]) if name in res else {f'{name}_ran': False})
if 'R3' in STEPS:  # the snapshot of R3 and the reconciler contend for the source-read lease
    r3_at = vslice.request_utc(res.get('R3', {}).get('request'))  # the resync request: R3 starts
    res['permit_order'] = vslice.permit_order(s.out / 'control' / 'admission.jsonl', since=r3_at)
    res['checks'].update(res['permit_order']['checks'])
    # a reconciler read that ended past its lease, or was cancelled there (reconcile_pace.go)
    res['reads_overran_lease'] = revents('reconcile_read_overran_lease')
    res['checks']['no_read_overran_lease'] = not res['reads_overran_lease']
    res['reads_cut_at_lease'] = revents('reconcile_read_cut_at_lease')
res['passed'] = all(res['checks'].values())
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({'checks': res['checks'], 'passed': res['passed']}, indent=1))
sys.exit(0 if res['passed'] else 1)
