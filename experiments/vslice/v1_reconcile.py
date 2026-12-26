"""Test: chunk reconciliation (docs/RECONCILIATION-DESIGN-20261030.md) next to the collector under collector-supervise.

  R1 normal     writer (50 tx/s) and hot keys (five inspection values and five lot rows, about 10 commits/s)
                through one full pass: no finding, no reconcile_transient
  R4 idle       no writer: chunks complete, their waits ending through quiet_pos
  R8 unapproved commits only on a table outside the publication: the cursor stays, quiet_pos moves, chunks complete
  R5 governor   metrics stop for 20 s (PAUSED by metric age): no reconciler statement in the source log meanwhile
  R6 restart    reconciler killed mid-pass and started again: it resumes from sink_reconcile_progress
  R2 inject     (1) sink state_rows values changed in inspection: once it is DIVERGED a cut of lot and defect is
                served and a cut with inspection refused; then (2) sink rows deleted in lot, (3) public.defect out of
                the publication while it is updated: each table DIVERGED with those keys only; a cut refused
  R3 repair     verdandi-cdc reconcile-resync: the collector restarts (exit 75) and reads the tables again; a later
                pass releases them; the sink equals the source and a cut is served
  R7 standby    (--node standby) a transaction open on the primary across chunk reads, committed after: no finding

  python v1_reconcile.py <out> <bin-dir> [--node primary|standby] [--chunk N] [--steps R1,R4,...] [--status-ms MS]
--steps runs only those steps, in the order above (R3 needs R2). --status-ms sets the collector's Debezium
status.update.interval.ms (VERDANDI_DBZ_STATUS_MS). Each chunk's read, wait and judge times are in reconcile.jsonl
(reconcile_chunk) and summarized per step in summary.json.
"""
import argparse, json, os, re, subprocess, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
ap.add_argument('--chunk', default='5000')
ap.add_argument('--steps', default='R1,R4,R8,R5,R6,R2,R3,R7')
ap.add_argument('--status-ms')
a = ap.parse_args()
import preflight  # noqa: E402  (refuse to start on a leftover load: docs/MEASUREMENT-PREFLIGHT-20261114.md)
PREFLIGHT = preflight.require(a.out, collector=('verdandi.intake.Main', 'mes.properties'))  # before the set-up and any process of the run
STEPS = set(a.steps.split(','))
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))
if a.status_ms:
    os.environ['VERDANDI_DBZ_STATUS_MS'] = a.status_ms

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
from vslice import Slice, SourceLog, Controller  # noqa: E402
from s6_least_privilege import JOB_MIB  # noqa: E402
from v1_schema import PUB, sql  # noqa: E402

SLOT, TABLES = 'vs_reconcile', 'public.defect,public.inspection,public.lot'
s = Slice(Path(a.out), a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
catalog = s.store / 'catalog.sqlite'
s.store.mkdir(parents=True, exist_ok=True)
s.supervise = (catalog, 5)
s.reset()
sql('DROP TABLE IF EXISTS public.r8_scratch')
SRC = f'postgres://verdandi_reconcile:{cm.PW}@127.0.0.1:{s.engine.nodes[a.node]}/verdandimes?application_name=verdandi-reconcile'
APP = 'app=verdandi-reconcile user=verdandi_reconcile '
RLOG = s.out / 'reconcile.jsonl'
PART_SPEC = s.out / 'cut-lot-defect.json'  # R2: a cut without the diverged inspection
PART_SPEC.write_text(json.dumps({'tables': [t for t in json.loads(vslice.SPEC.read_text())['tables']
                                            if t['name'] != 'public.inspection']}))
res = {'node': a.node, 'chunk': a.chunk, 'steps': a.steps, 'status_ms': a.status_ms}
res['preflight'] = preflight.summary(PREFLIGHT)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def approve(note):  # as spike_quiet.py
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'reconcile', TABLES],
                       capture_output=True, text=True)
    s.note('approved', note=note, out=r.stdout[-300:])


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
        if a.node == 'standby':
            s.engine.nudge(a.node)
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
        if a.node == 'standby':
            s.engine.nudge(a.node)
        time.sleep(.5)
    raise RuntimeError(f'reconciler did not advance {n} chunks in {timeout} s: {seen}')


def chunk_times(since):
    """reconcile_chunk events since a mark: chunks, how their waits ended, median/max/sum of each time."""
    ev = revents('reconcile_chunk', since)
    out = {'chunks': len(ev), 'via': {v: sum(e['via'] == v for e in ev) for v in sorted({e['via'] for e in ev})}}
    for k in ('read_ms', 'wait_ms', 'judge_ms', 'behind'):
        xs = sorted(e[k] for e in ev)
        if xs:
            out[k] = {'median': xs[len(xs) // 2], 'max': xs[-1], 'sum': sum(xs)}
    return out


def hot_keys(stop, done):
    """R1's concentrated updates on the first five keys of inspection (value changes) and lot (same values),
    about 10 commits/s next to the 50 tx/s writer."""
    n = 0
    while not stop.is_set():
        sql("DO $$ BEGIN FOR i IN 1..10 LOOP "
            "UPDATE public.inspection SET value = value + 1 WHERE insp_id IN "
            "(SELECT insp_id FROM public.inspection ORDER BY insp_id LIMIT 5); COMMIT; "
            "UPDATE public.lot SET line = line WHERE lot_id IN (SELECT lot_id FROM public.lot ORDER BY lot_id LIMIT 5); "
            "COMMIT; PERFORM pg_sleep(0.2); END LOOP; END $$")
        n += 20
    done['commits'] = n


class Reconciler:
    def __init__(self):
        env = dict(os.environ, VERDANDI_RECONCILE_CHUNK=a.chunk, VERDANDI_RECONCILE_GAP_MS='200',
                   VERDANDI_CONTROL_URL=vslice.CONTROL)
        self.p = subprocess.Popen([str(cm.BIN), 'reconcile', SRC, s.sink, SLOT, a.node],
                                  stdout=RLOG.open('a'), stderr=(s.out / 'reconcile.err').open('a'), env=env)

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()


def statements(lines):
    stmt = re.compile(r'(?:LOG|ERROR):\s+(?:statement|execute [^:]*):\s*(.*)')
    return [m.group(1) for l in lines if APP in l for m in [stmt.search(l)] if m]


def r1():
    """One full pass while the writer runs and a few keys are hot."""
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
    res['R1'] = {'pass_s': round(time.time() - t, 1), 'hot_commits': hot.get('commits'), 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m), 'transient': revents('reconcile_transient', m),
                 'undecided': len(revents('reconcile_undecided', m)),
                 'wait_timeouts': revents('reconcile_wait_timeout', m),
                 'chunk_retries': len(revents('reconcile_chunk_retry', m)), 'stalled': revents('reconcile_stalled', m)}
    s.note('R1', **{k: v for k, v in res['R1'].items() if not isinstance(v, (list, dict))})
    res['catch_up_after_R1'], res['catch_up_after_R1_s'] = s.catch_up()


def r4_r8(name, writer):
    """R4: idle source; R8: commits only outside the publication."""
    if writer:
        sql('CREATE TABLE public.r8_scratch(id bigserial PRIMARY KEY, t timestamptz)')
        stop = threading.Event()

        def scratch():
            while not stop.wait(1):
                sql('INSERT INTO public.r8_scratch(t) VALUES (now())')
        th = threading.Thread(target=scratch, daemon=True)
        th.start()
    before, m, mc, t = cursor(), mark(), mark(s.out / 'collector.jsonl'), time.time()
    seen = chunks_advance(5)
    after = cursor()
    if writer:
        stop.set()
        th.join()
        sql('DROP TABLE public.r8_scratch')
    res[name] = {'chunks': len(seen) - 1, 'seconds': round(time.time() - t, 1), 'cursor_before': before,
                 'cursor_after': after, 'wait_timeouts': len(revents('reconcile_wait_timeout', m)),
                 'quiet_events': len(cevents('reconcile_quiet', mc)), 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m)}
    s.note(name, **{k: v for k, v in res[name].items() if not isinstance(v, (list, dict))})


def r5():
    """No metrics for 20 s -> the reconciler finds PAUSED (metric age) and reads nothing."""
    ctl.feeding.clear()
    time.sleep(3)
    t0 = time.time()
    time.sleep(20)
    t1 = time.time()
    ctl.feeding.set()
    ctl.wait_mode('NORMAL')
    seen = chunks_advance(2)
    time.sleep(2)  # the log lines of the resumed chunks
    res['R5'] = {'paused_statements': statements(srclog.lines(t0, t1))[:10],
                 'statements_after': len(statements(srclog.lines(t1, time.time()))), 'resumed_chunks': len(seen) - 1}
    s.note('R5', paused=len(res['R5']['paused_statements']), after=res['R5']['statements_after'])


def r6():
    """Killed mid-table, resumed from the saved position."""
    global rec
    wait_for('a saved key', lambda: (lambda p: p if p and p[2] else None)(progress()))
    rec.kill()
    saved = progress()
    m = mark()
    rec = Reconciler()
    resumed = wait_event('reconcile_resumed', m, timeout=120)[0]
    res['R6'] = {'saved': saved, 'resumed': resumed}
    s.note('R6', saved=saved, resumed=resumed)


def r2():
    """Inject divergence (writer stopped): inspection first, cuts with and without it; then lot and defect."""
    first = lambda tbl: f"SELECT pk FROM state_rows WHERE tbl='{tbl}' AND NOT deleted ORDER BY pk LIMIT 3"
    m, t = mark(), time.time()
    sink("UPDATE state_rows SET row = row || '{\"station\": \"R2-INJ\"}' "
         f"WHERE tbl='public.inspection' AND pk IN ({first('public.inspection')})")
    tables = lambda: {e['table'] for e in revents('reconcile_diverged', m)}
    wait_for('inspection DIVERGED', lambda: 'public.inspection' in tables() or None, timeout=3600)
    partial = {'seconds': round(time.time() - t, 1), 'cut_without': s.cut(PART_SPEC), 'cut_with': s.cut()}
    s.note('R2a', without=partial['cut_without'].get('type'), with_=partial['cut_with'].get('reason'))
    sink(f"DELETE FROM state_rows WHERE tbl='public.lot' AND pk IN ({first('public.lot')})")
    sql(f'ALTER PUBLICATION {PUB} DROP TABLE public.defect')
    sql("UPDATE public.defect SET station = 'R2-' || defect_id || '-' || extract(epoch FROM now())::bigint "  # new each run
        "WHERE defect_id IN (SELECT defect_id FROM public.defect ORDER BY 1 LIMIT 3)")
    sql(f'ALTER PUBLICATION {PUB} ADD TABLE public.defect')
    wait_for('three tables DIVERGED', lambda: len(tables()) >= 3 or None, timeout=3600)
    kinds = sink(f"SELECT tbl || ':' || kind || ':' || count(*) FROM sink_reconcile WHERE slot='{SLOT}' "
                 "GROUP BY tbl, kind ORDER BY 1").splitlines()
    cut = s.cut()
    res['R2'] = {'seconds': round(time.time() - t, 1), 'partial': partial, 'diverged': revents('reconcile_diverged', m),
                 'kinds': kinds, 'coverage': s.coverage(), 'cut': cut, 'states': sink(
                     f"SELECT tbl || ':' || state || ':' || keys FROM sink_reconcile_tables WHERE slot='{SLOT}' ORDER BY 1"
                 ).splitlines()}
    s.note('R2', kinds=kinds, cut=cut.get('reason'), coverage=res['R2']['coverage'])


def r3():
    """Operator re-collection of the three tables, then release by a later pass."""
    mc, m, t = mark(s.out / 'collector.jsonl'), mark(), time.time()
    r = subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, TABLES], capture_output=True, text=True)
    wait_for('resync_restart', lambda: cevents('resync_restart', mc), timeout=120)
    wait_for('approval_applied', lambda: cevents('approval_applied', mc), timeout=1800)
    released = wait_for('three tables released', lambda: (lambda g: g if len({e['table'] for e in g}) >= 3 else None)(
        revents('reconcile_released', m)), timeout=7200)
    res['R3'] = {'seconds': round(time.time() - t, 1), 'request': r.stdout.strip(),
                 'restart': cevents('resync_restart', mc), 'applied': cevents('approval_applied', mc),
                 'released': released, 'times': chunk_times(m), 'pending_requests': sink(
                     f"SELECT count(*) FROM sink_resync_request WHERE slot='{SLOT}' AND done_utc IS NULL"),
                 'diverged_after': revents('reconcile_diverged', m)}
    res['R3']['verify'], res['R3']['catch_up_s'] = s.catch_up()
    res['R3']['cut'] = s.cut()
    s.note('R3', seconds=res['R3']['seconds'], cut=res['R3']['cut'].get('exit'))


def r7():
    """Standby: a primary transaction open across chunk reads."""
    m = mark()
    th = threading.Thread(target=lambda: sql(
        "BEGIN; UPDATE public.lot SET line = line WHERE lot_id = (SELECT min(lot_id) FROM public.lot); "
        "SELECT pg_sleep(20); COMMIT"), daemon=True)
    th.start()
    seen = chunks_advance(3)
    th.join()
    seen += chunks_advance(2)
    res['R7'] = {'chunks': len(seen), 'diverged': revents('reconcile_diverged', m),
                 'transient': revents('reconcile_transient', m), 'undecided': revents('reconcile_undecided', m)}
    s.note('R7', diverged=len(res['R7']['diverged']), transient=len(res['R7']['transient']))


# The collector asks the controller for its snapshot permit, as in the MySQL and Oracle harnesses and in production
# wiring, so R3's snapshot contends with the reconciler for the source-read lease (docs/R3-RERUN-PG-ORACLE-20261114.md).
orig_env = s.collector_env
s.collector_env = lambda fault=None: {**orig_env(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
srclog = SourceLog(f'verdandi-cdc-{a.node}')
srclog.enable()
t_log = time.time()
rec = ctl = None
try:
    approve('initial')
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics())  # before the collector: it asks at start
    ctl.wait_mode('NORMAL')
    s.start()
    res['initial_sync_s'] = s.wait_started()
    rec = Reconciler()
    for name, step in (('R1', r1), ('R4', lambda: r4_r8('R4', None)), ('R8', lambda: r4_r8('R8', 'r8')), ('R5', r5),
                       ('R6', r6), ('R2', r2), ('R3', r3), ('R7', r7)):
        if name in STEPS and (name != 'R7' or a.node == 'standby'):
            step()
finally:
    t_end = time.time()
    if rec:
        rec.kill()
    if ctl:
        ctl.close()
    srclog.disable()
    s.stop()
    s.close()
    sql('DROP TABLE IF EXISTS public.r8_scratch')
    res['preflight']['host_after'] = preflight.after(s.out)  # after the run's processes stopped, also when it failed
    res['preflight']['host_run'] = preflight.host_run(s.out)  # the run-wide host sampler, stopped by after()

stmts = statements(srclog.lines(t_log, t_end))
res['reconciler_statements'] = len(stmts)
res['reconciler_writes'] = sorted({x[:160] for x in stmts
                                   if re.match(r'(?i)\s*(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|GRANT|LOCK)\b', x)})
res['gaps'] = sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'")
checks = {
    'R1': lambda r: {'R1_no_finding': not r['diverged'] and not r['transient']},
    'R4': lambda r: {'R4_chunks_on_idle': r['chunks'] >= 5 and r['wait_timeouts'] == 0},
    'R8': lambda r: {'R8_cursor_still': r['cursor_before'][0] == r['cursor_after'][0],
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
    'R7': lambda r: {'R7_no_finding': not r['diverged'] and not r['transient']},
}
res['checks'] = {'no_reconciler_writes': not res['reconciler_writes']}
# a reconciler read that ended past its lease (reconcile_pace.go); an older binary emits none
res['reads_overran_lease'] = revents('reconcile_read_overran_lease')
res['checks']['no_read_overran_lease'] = not res['reads_overran_lease']
res['reads_cut_at_lease'] = revents('reconcile_read_cut_at_lease')  # cancelled at the lease end; also counted above
for name, f in checks.items():
    if name in STEPS and (name != 'R7' or a.node == 'standby'):
        res['checks'].update(f(res[name]) if name in res else {f'{name}_ran': False})
if 'R3' in STEPS:  # the snapshot of R3 and the reconciler contend for the source-read lease
    r3_at = vslice.request_utc(res.get('R3', {}).get('request'))  # the resync request: R3 starts
    res['permit_order'] = vslice.permit_order(s.out / 'control' / 'admission.jsonl', since=r3_at)
    res['checks'].update(res['permit_order']['checks'])
res['passed'] = all(res['checks'].values())
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({'checks': res['checks'], 'passed': res['passed']}, indent=1))
