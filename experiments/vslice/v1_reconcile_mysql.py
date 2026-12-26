"""Chunk reconciliation on the MySQL MES source: the MySQL counterpart of v1_reconcile.py and v1_reconcile_oracle.py
(docs/RECONCILIATION-DESIGN-20261030.md, docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3). Unregistered short
check (mes_env_mysql.py up first). The collector (verdandi.intake.MySqlMain) and the reconciler (verdandi-cdc
reconcile as verdandi_reconcile) both read the node given by --node (source or replica); every column of the three
tables is approved (approval_version 1); the harness starts the collector again when it exits with 75 (an operator
re-collection request taken at the next start), the part of collector-supervise this check needs.

  R1 normal     writer (50 tx/s) on the source and hot keys through one full pass: no finding, no reconcile_transient.
                Hot keys: single updates (five inspection values), multi-statement transactions (five lot rows and an
                inspection row in one transaction), rollback (a defect update rolled back), and a delete committed
                before its row is inserted again (one defect row)
  R4 idle       no writer: chunks complete, their waits ending through quiet_pos
  R8 unapproved commits only on a table outside the capture (verdandimes.r8_scratch): chunks complete with no wait
                timeout. Unlike PG and Oracle the cursor moves too: with transaction metadata Debezium emits BEGIN/END
                for a transaction without captured changes (MySqlMain), so the cursor reaches those GTIDs. The step ends with DROP TABLE r8_scratch and one INSERT into r8_tail (also
                outside the capture), so the source's last transaction is a DML (see R9)
  R9 trailing DDL  a DDL as the source's last transaction (CREATE TABLE r9_ddl), no writer: Debezium's offset does
                not include a DDL's GTID until the next transaction (the DDL path does not complete a transaction), so
                the idle proof cannot reach it and the reconciler waits; one INSERT into r8_tail releases it
  R5 controller metrics stop for 20 s (PAUSED by metric age): no reconciler statement in the general log meanwhile
  R6 restart    reconciler killed mid-pass and started again: it resumes from sink_reconcile_progress
  R2 inject     (1) sink state_rows values changed in inspection: once it is DIVERGED a cut of lot and defect is served
                and a cut with inspection refused; then (2) sink rows deleted in lot, (3) three rows inserted into
                defect on the read node in a session with sql_log_bin=0 (no binlog event, so the collector never sees
                them): each table DIVERGED with those keys only; a cut refused
  R3 repair     verdandi-cdc reconcile-resync: the collector exits 75, starts again and reads the tables by a blocking
                snapshot; a later pass releases them; the sink equals the source and a cut is served
  R7 replica    (--node replica) a source transaction open across chunk reads, committed after: no finding

  python v1_reconcile_mysql.py <out> <bin-dir> [--node source|replica] [--chunk N] [--steps R1,R4,...] [--budget 20000]
"""
import argparse, json, os, re, subprocess, sys, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--node', choices=('source', 'replica'), default='source')  # changes are made on the source
ap.add_argument('--chunk', default='5000')
ap.add_argument('--steps', default='R1,R4,R8,R9,R5,R6,R2,R3,R7')
ap.add_argument('--budget', type=int, default=20000)
ap.add_argument('--result', help='results/ file name (default v1-reconcile-mysql-<node>.json)')
a = ap.parse_args()
import preflight  # noqa: E402  (refuse to start on a leftover load: docs/MEASUREMENT-PREFLIGHT-20261114.md)
PREFLIGHT = preflight.require(a.out, collector=('verdandi.intake.MySqlMain', 'mes-mysql.properties'))  # before the set-up and any process of the run
STEPS = set(a.steps.split(','))
if a.node != 'replica':
    STEPS.discard('R7')
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
from vslice import Controller, slice_for, mysql_sql  # noqa: E402
import mes_env_mysql as env  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_reconcile_my'
DB = env.DB
NAMES = ('defect', 'inspection', 'lot')
TABLES = ','.join(f'{DB}.{t}' for t in NAMES)
s = slice_for('mysqlmes', a.out, a.bin_dir, SLOT, node=a.node)
NODE_CONTAINER = s.engine.source_containers[a.node]
SRC = f'verdandi_reconcile:{env.PW}@tcp(127.0.0.1:{s.engine.nodes[a.node]})/{DB}'
RLOG = s.out / 'reconcile.jsonl'
PART_SPEC = s.out / 'cut-lot-defect.json'  # R2: a cut without the diverged inspection
PART_SPEC.write_text(json.dumps({'tables': [t for t in json.loads((HERE / s.engine.cut_spec).read_text())['tables']
                                            if t['name'] != f'{DB}.inspection']}))
WRITE = re.compile(r'^\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|TRUNCATE|ALTER|GRANT|REVOKE|RENAME|LOCK|LOAD|CALL|'
                   r'HANDLER|IMPORT|SELECT\b.*\bINTO\s+(OUTFILE|DUMPFILE))', re.I | re.S)
res = {'node': a.node, 'chunk': a.chunk, 'steps': ','.join(x for x in a.steps.split(',') if x in STEPS), 'budget': a.budget}
res['preflight'] = preflight.summary(PREFLIGHT)


def app(text, container=env.SOURCE, timeout=600):
    """Statements as root in verdandimes (autocommit), through the mysql client in the container."""
    r = subprocess.run(['docker', 'exec', '-i', container, 'mysql', '-h127.0.0.1', '-uroot', f'-p{env.PW}', '-N', '-B', DB],
                       input=text, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f'app sql: {r.stderr[-800:]}')
    return r.stdout.strip()


def approved_config():
    """The collector's configuration with every column of the three tables approved (as v2_inventory_withdraw_mysql)."""
    cols = [f'{DB}.{t}.{c}' for t in ('lot', 'inspection', 'defect') for c in app(
        f"SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '{DB}' AND TABLE_NAME = '{t}' "
        "ORDER BY ORDINAL_POSITION").splitlines()]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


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


# One round of R1's hot keys, as root on the source in one client session (autocommit): per iteration a
# single-statement update (5 inspection values), a multi-statement transaction (5 lot rows and the first inspection's
# value), a rolled-back defect update, and the second defect row deleted (commit) and inserted again (commit):
# 4 commits and 1 rollback. MySQL logs no row event for an UPDATE that leaves a row as it is, so every update changes
# a value.
HOT = ("SELECT MIN(defect_id) INTO @k1 FROM defect;\nSELECT MIN(defect_id) INTO @k2 FROM defect WHERE defect_id > @k1;\n" + """
UPDATE inspection SET value = value + 1 WHERE insp_id IN (SELECT insp_id FROM (SELECT insp_id FROM inspection ORDER BY insp_id LIMIT 5) x);
START TRANSACTION;
UPDATE lot SET started_at = started_at + INTERVAL 1 MICROSECOND WHERE lot_id IN (SELECT lot_id FROM (SELECT lot_id FROM lot ORDER BY lot_id LIMIT 5) x);
UPDATE inspection SET value = value + 0.5 WHERE insp_id = (SELECT m FROM (SELECT MIN(insp_id) m FROM inspection) x);
COMMIT;
START TRANSACTION;
UPDATE defect SET qty = qty + 1 WHERE defect_id = @k1;
ROLLBACK;
SELECT defect_id, lot_id, station, code, qty INTO @d, @l, @s, @c, @q FROM defect WHERE defect_id = @k2;
DELETE FROM defect WHERE defect_id = @k2;
INSERT INTO defect(defect_id, lot_id, station, code, qty) VALUES (@d, @l, @s, @c, @q);
DO SLEEP(0.3);
""" * 10)


def hot_keys(stop, done):
    n, errors = 0, []
    while not stop.is_set():
        try:
            app(HOT)
            n += 1
        except RuntimeError as e:  # a deadlock with the writer (ERROR 1213) ends the round; recorded
            errors.append(str(e)[-300:])
    done.update(rounds=n, commits=n * 40, rollbacks=n * 10, errors=errors)


class Reconciler:
    def __init__(self):
        e = dict(os.environ, VERDANDI_RECONCILE_CHUNK=a.chunk, VERDANDI_RECONCILE_GAP_MS='200',
                 VERDANDI_CONTROL_URL=vslice.CONTROL)
        e.pop('VERDANDI_RECONCILE_RATE', None)
        e.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        self.p = subprocess.Popen([str(cm.BIN), 'reconcile', SRC, s.sink, SLOT, a.node],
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


class ReconcilerLog:
    """verdandi_reconcile's statements on the read node from the general query log (mysql.general_log, log_output
    TABLE): enable() empties it and turns it on, disable() restores the earlier settings and empties it."""

    def __init__(self, container):
        self.container, self.before = container, None

    def enable(self):
        self.before = mysql_sql(self.container, 'SELECT @@GLOBAL.general_log, @@GLOBAL.log_output')[0]
        mysql_sql(self.container, "SET SESSION sql_log_bin = 0; SET GLOBAL general_log = OFF; TRUNCATE TABLE mysql.general_log; "
                                  "SET GLOBAL log_output = 'TABLE'; SET GLOBAL general_log = ON;")

    def disable(self):
        on, out = self.before or ('0', 'FILE')
        mysql_sql(self.container, f"SET SESSION sql_log_bin = 0; SET GLOBAL general_log = OFF; SET GLOBAL log_output = '{out}'; "
                                  f"TRUNCATE TABLE mysql.general_log; SET GLOBAL general_log = {'ON' if on == '1' else 'OFF'};")

    def lines(self, since, until):
        """(thread, command, argument) of verdandi_reconcile's Query and Execute rows between two epoch times."""
        u = vslice.MySqlSourceLog._utc
        rows = mysql_sql(self.container,
                         "SELECT thread_id, command_type, REPLACE(REPLACE(CONVERT(argument USING utf8mb4), '\\n', ' '), '\\t', ' ') "
                         "FROM mysql.general_log WHERE user_host LIKE 'verdandi\\_reconcile[%' AND command_type IN ('Query', 'Execute') "
                         f"AND event_time BETWEEN '{u(since)}' AND '{u(until)}' ORDER BY event_time")
        return [(r[0], r[1], '\t'.join(r[2:])) for r in rows if len(r) >= 3]


def statements(lines):
    return [f'{cmd}: {arg}' for thread, cmd, arg in lines]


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
    s.note('R1', **{k: v for k, v in res['R1'].items() if not isinstance(v, (list, dict))}, hot_rounds=hot.get('rounds'))
    res['catch_up_after_R1'], res['catch_up_after_R1_s'] = s.catch_up()


def r4_r8(name, scratch):
    if scratch:
        app('CREATE TABLE r8_scratch(t datetime(6));\nCREATE TABLE r8_tail(t datetime(6));')
    stop, done = threading.Event(), []
    if scratch:

        def run():
            while not stop.wait(1):
                app('INSERT INTO r8_scratch(t) VALUES (NOW(6));')
                done.append(1)
        th = threading.Thread(target=run, daemon=True)
        th.start()
    before, m, mc, t = cursor(), mark(), mark(s.out / 'collector.jsonl'), time.time()
    seen = chunks_advance(5)
    after = cursor()
    if scratch:
        stop.set()
        th.join()
        app('DROP TABLE r8_scratch;\nINSERT INTO r8_tail(t) VALUES (NOW(6));')
    res[name] = {'chunks': len(seen) - 1, 'seconds': round(time.time() - t, 1), 'cursor_before': before,
                 'cursor_after': after, 'wait_timeouts': len(revents('reconcile_wait_timeout', m)),
                 'quiet_events': len(cevents('reconcile_quiet', mc)), 'times': chunk_times(m),
                 'diverged': revents('reconcile_diverged', m), 'scratch_commits': len(done)}
    s.note(name, **{k: v for k, v in res[name].items() if not isinstance(v, (list, dict))})


def source_gno():
    return int(re.search(r':1-(\d+)', app('SELECT @@GLOBAL.gtid_executed;').replace('\n', '')).group(1))


def wait_pos():
    r = sink(f"SELECT coalesce(('x'||encode(wait_pos,'hex'))::bit(64)::bigint, -1) FROM sink_reconcile_progress WHERE slot='{SLOT}'")
    return int(r) if r else -1


def r9(hold=150):
    m = mark()
    app('CREATE TABLE r9_ddl(i int);')
    ddl = source_gno()
    reached = wait_for('wait on the DDL', lambda: wait_pos() == ddl or None, timeout=300)
    t, key = time.time(), tuple((progress() or [])[:3])
    stalled = True
    while time.time() - t < hold:  # longer than two collector heartbeats (about 60 s apart on an idle source)
        if tuple((progress() or [])[:3]) != key or cursor()[1] and int(cursor()[1], 16) >= ddl:
            stalled = False
            break
        time.sleep(1)
    held = round(time.time() - t, 1)
    t = time.time()
    app('INSERT INTO r8_tail(t) VALUES (NOW(6));')
    chunks_advance(1, timeout=300)
    res['R9'] = {'ddl_gno': ddl, 'wait_reached': bool(reached), 'stalled': stalled, 'held_s': held,
                 'released_s': round(time.time() - t, 1), 'wait_timeouts': len(revents('reconcile_wait_timeout', m)),
                 'diverged': revents('reconcile_diverged', m)}
    s.note('R9', **{k: v for k, v in res['R9'].items() if not isinstance(v, (list, dict))})


def r5():
    ctl.feeding.clear()
    time.sleep(3)
    t0 = time.time()
    time.sleep(20)
    t1 = time.time()
    ctl.feeding.set()
    ctl.wait_mode('NORMAL')
    seen = chunks_advance(2)
    time.sleep(5)
    res['R5'] = {'paused_statements': statements(glog.lines(t0, t1))[:10],
                 'statements_after': len(statements(glog.lines(t1, time.time()))), 'resumed_chunks': len(seen) - 1}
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
    first = lambda tbl: f"SELECT pk FROM state_rows WHERE tbl='{tbl}' AND NOT deleted ORDER BY pk LIMIT 3"  # noqa: E731
    m, t = mark(), time.time()
    sink("UPDATE state_rows SET row = row || '{\"station\": \"R2-INJ\"}' "
         f"WHERE tbl='{DB}.inspection' AND pk IN ({first(f'{DB}.inspection')})")
    tables = lambda: {e['table'] for e in revents('reconcile_diverged', m)}  # noqa: E731
    wait_for('inspection DIVERGED', lambda: f'{DB}.inspection' in tables() or None, timeout=3600)
    partial = {'seconds': round(time.time() - t, 1), 'cut_without': s.cut(PART_SPEC), 'cut_with': s.cut()}
    s.note('R2a', without=partial['cut_without'].get('type'), with_=partial['cut_with'].get('reason'))
    sink(f"DELETE FROM state_rows WHERE tbl='{DB}.lot' AND pk IN ({first(f'{DB}.lot')})")
    # Three defect rows the stream never carries: inserted on the read node in a session that writes no binlog
    # (sql_log_bin=0), so neither the collector nor (on the source) the replica sees them. New keys each run.
    mc = mark(s.out / 'collector.jsonl')
    app("""SET SESSION sql_log_bin = 0;
SELECT GREATEST(MAX(defect_id), 900000000) + 1000 INTO @b FROM defect;
SELECT MIN(lot_id) INTO @l FROM lot;
INSERT INTO defect(defect_id, lot_id, station, code, qty) VALUES (@b + 1, @l, 'R2-NOLOG', 'R2', 1), (@b + 2, @l, 'R2-NOLOG', 'R2', 2), (@b + 3, @l, 'R2-NOLOG', 'R2', 3);""",
        container=NODE_CONTAINER)
    nolog = {'inserted': app("SELECT COUNT(*) FROM defect WHERE station = 'R2-NOLOG';", container=NODE_CONTAINER),
             'node': a.node}
    wait_for('three tables DIVERGED', lambda: len(tables()) >= 3 or None, timeout=3600)
    nolog['collector_errors'] = [e for e in jsonl(s.out / 'collector.jsonl', mc) if e.get('type') in ('sink_error', 'engine_stopped')]
    kinds = sink(f"SELECT tbl || ':' || kind || ':' || count(*) FROM sink_reconcile WHERE slot='{SLOT}' "
                 "GROUP BY tbl, kind ORDER BY 1").splitlines()
    cut = s.cut()
    res['R2'] = {'seconds': round(time.time() - t, 1), 'partial': partial, 'nolog': nolog,
                 'diverged': revents('reconcile_diverged', m), 'kinds': kinds, 'coverage': s.coverage(), 'cut': cut,
                 'states': sink(f"SELECT tbl || ':' || state || ':' || keys FROM sink_reconcile_tables WHERE slot='{SLOT}' "
                                "ORDER BY 1").splitlines()}
    s.note('R2', kinds=kinds, cut=cut.get('reason'), coverage=res['R2']['coverage'])


def r3():
    if a.node == 'replica':
        # The rows R2 put on the replica alone are not on the source, which the verifier reads: removed (without
        # binlog) before the repair, so the resync reads a replica that equals the source.
        app("SET SESSION sql_log_bin = 0;\nDELETE FROM defect WHERE station = 'R2-NOLOG';", container=NODE_CONTAINER)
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


def r7():
    """Replica: a source transaction open across chunk reads."""
    m = mark()
    th = threading.Thread(target=lambda: app(
        'START TRANSACTION;\nUPDATE lot SET started_at = started_at + INTERVAL 1 MICROSECOND '
        'WHERE lot_id = (SELECT m FROM (SELECT MIN(lot_id) m FROM lot) x);\nDO SLEEP(20);\nCOMMIT;'), daemon=True)
    th.start()
    seen = chunks_advance(3)
    th.join()
    seen += chunks_advance(2)
    res['R7'] = {'chunks': len(seen), 'diverged': revents('reconcile_diverged', m),
                 'transient': revents('reconcile_transient', m), 'undecided': revents('reconcile_undecided', m)}
    s.note('R7', diverged=len(res['R7']['diverged']), transient=len(res['R7']['transient']))


def cleanup_rows():
    for c in dict.fromkeys((env.SOURCE, NODE_CONTAINER)):  # rows a stopped earlier run left, on each node without binlog
        app("SET SESSION sql_log_bin = 0;\nDELETE FROM defect WHERE station = 'R2-NOLOG';", container=c)
    app('DROP TABLE IF EXISTS r8_scratch;\nDROP TABLE IF EXISTS r8_tail;\nDROP TABLE IF EXISTS r9_ddl;')


s.config = approved_config()
s.reset()
cleanup_rows()
res['source'] = s.source_counts()
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
glog = ReconcilerLog(NODE_CONTAINER)
glog.enable()
t_log = time.time()
rec = ctl = None
lines = []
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
    for name, step in (('R1', r1), ('R4', lambda: r4_r8('R4', False)), ('R8', lambda: r4_r8('R8', True)), ('R9', r9), ('R5', r5),
                       ('R6', r6), ('R2', r2), ('R3', r3), ('R7', r7)):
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
        cleanup_rows()
    finally:
        time.sleep(3)
        lines = glog.lines(t_log, time.time())
        glog.disable()
    res['preflight']['host_after'] = preflight.after(s.out)  # after the run's processes stopped, also when it failed
    res['preflight']['host_run'] = preflight.host_run(s.out)  # the run-wide host sampler, stopped by after()

stmts = statements(lines)
res['reconciler_statements'] = len(stmts)
res['reconciler_shapes'] = sorted({re.sub(r"\b\d+\b|'[^']*'", '?', x)[:200] for x in stmts})[:30]
res['reconciler_writes'] = sorted({x[:200] for x in stmts if WRITE.search(x.split(': ', 1)[1])})
res['gaps'] = sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'")
res['collector_fatal'] = fatal
checks = {
    'R1': lambda r: {'R1_no_finding': not r['diverged'] and not r['transient'],
                     'R1_hot_cases_ran': r['hot'].get('rounds', 0) >= 1},
    'R4': lambda r: {'R4_chunks_on_idle': r['chunks'] >= 5 and r['wait_timeouts'] == 0},
    'R8': lambda r: {'R8_scratch_commits': r['scratch_commits'] >= 3, 'R8_cursor_follows': r['cursor_after'][0] > r['cursor_before'][0],
                     'R8_quiet_moved': r['cursor_after'][1] > r['cursor_before'][1] and r['wait_timeouts'] == 0},
    'R9': lambda r: {'R9_waits_on_trailing_ddl': r['wait_reached'] and r['stalled'] and r['wait_timeouts'] >= 1,
                     'R9_one_write_releases': r['released_s'] < 120 and not r['diverged']},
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
res['checks'] = {'no_reconciler_writes': not res['reconciler_writes'], 'reconciler_statements_logged': res['reconciler_statements'] > 0,
                 'no_gap': res['gaps'] == '0', 'collector_ok': not fatal}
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
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str), newline='\n')
out = HERE / 'results' / (a.result or f'v1-reconcile-mysql-{a.node}.json')
out.write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps({'checks': res['checks'], 'passed': res['passed']}, indent=1))
sys.exit(0 if res['passed'] else 1)
