"""Shared harness pieces of the vertical slice (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md):
the intake collector on the MES source, the writer, cuts and their verification, and the controller.

Binaries: verdandi-cdc.exe from VERDANDI_CDC_BIN (default experiments/cdc/verdandi-cdc.exe); verdandi-fanout.exe,
duckdb.exe, sqlite3.dll and frozen-limits.json together in the --bin-dir folder.
"""
import json, os, re, sqlite3, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
sys.path.insert(0, str(HERE.parent / 'control'))
os.environ.setdefault('VERDANDI_CDC_BIN', str(HERE.parent / 'cdc' / 'verdandi-cdc.exe'))
import cdc_matrix as cm  # noqa: E402
from engine_pgmes import PGMES  # noqa: E402

SPEC = HERE / 'mes-cut.json'
CONSUMERS = json.loads((HERE / 'consumers.json').read_text())
CONTROL = 'http://127.0.0.1:58102'


def engine_arg(ap):
    """--engine of the check harnesses: pgmes (PostgreSQL MES, node primary), mysqlmes (MySQL MES, node source),
    oraclemes (Oracle MES, node source) or mssqlmes (SQL Server MES, node primary)."""
    ap.add_argument('--engine', choices=('pgmes', 'mysqlmes', 'oraclemes', 'mssqlmes'), default='pgmes')


def slice_for(engine, out, bin_dir, slot, **kw):
    if engine == 'mysqlmes':
        from engine_mysqlmes import MYSQLMES  # experiments/cdc, on the path once cdc_matrix is imported
        return Slice(out, bin_dir, slot, node=kw.pop('node', 'source'), engine=MYSQLMES(), **kw)
    if engine == 'oraclemes':
        from engine_oraclemes import ORACLEMES
        return Slice(out, bin_dir, slot, node=kw.pop('node', 'source'), engine=ORACLEMES(), **kw)
    if engine == 'mssqlmes':
        from engine_mssqlmes import MSSQLMES
        return Slice(out, bin_dir, slot, node=kw.pop('node', 'primary'), engine=MSSQLMES(), **kw)
    return Slice(out, bin_dir, slot, **kw)


class Slice:
    def __init__(self, out, bin_dir, slot, node='primary', job_mib=None, engine=None):
        """job_mib: run the collector inside a Local Executor Job of that memory limit (verdandi-fanout collector-job).
        engine: the source adapter (default PGMES; engine_mysqlmes.MYSQLMES for the MySQL MES source, node source)."""
        self.out, self.bin, self.slot, self.node, self.job_mib = Path(out), Path(bin_dir), slot, node, job_mib
        self.out.mkdir(parents=True, exist_ok=True)
        self.fanout = self.bin / 'verdandi-fanout.exe'
        self.store = self.out / 'store'
        self.engine = engine or PGMES()
        self.sink = cm.sink_dsn(self.engine)
        self.java = cm.java_exe()
        self.jopts = os.environ.get('VERDANDI_DBZ_JAVA_OPTS', '-Xmx256m').split()
        self.log = (self.out / 'collector.jsonl').open('a')
        self.err = (self.out / 'collector.err').open('a')
        self.config = cm.INTAKE / getattr(self.engine, 'intake_config', 'mes.properties')  # VERDANDI_INTAKE_CONFIG; schema-intake-config writes an approved one
        self.supervise = None
        self.p = None
        self.t0 = time.time()
        self.steps = []

    def note(self, kind, **kv):
        kv['step'] = kind
        kv['t'] = round(time.time() - self.t0, 1)
        self.steps.append(kv)
        print(json.dumps(kv), flush=True)
        (self.out / 'steps.json').write_text(json.dumps(self.steps, indent=1))

    # ---------------------------------------------------------------- source and collector

    def reset(self):
        self.engine.reset(self.node, self.slot)
        if not cm.psql('verdandi-cdc-sink', 'postgres', f"SELECT 1 FROM pg_database WHERE datname='{self.engine.sink_db}'"):
            cm.psql('verdandi-cdc-sink', 'postgres', f'CREATE DATABASE {self.engine.sink_db}')
        cm.psql('verdandi-cdc-sink', self.engine.sink_db,
                'DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage, sink_approval, raw_changes, state_rows, '
                'sink_reconcile, sink_reconcile_progress, sink_reconcile_tables, sink_resync_request')

    def source_counts(self):
        env = {'mysqlmes': 'mes_env_mysql.py', 'oraclemes': 'mes_env_oracle.py',
               'mssqlmes': 'mes_env_mssql.py'}.get(self.engine.name, 'mes_env.py')
        return cm.sh(sys.executable, str(HERE / env), 'status')

    def collector_cmd(self):
        t = cm.INTAKE / 'target'
        cmd = [self.java, *self.jopts, '-cp', f'{t / "classes"};{t / "lib" / "*"}',
               getattr(self.engine, 'collector_class', 'verdandi.intake.Main')] + \
            self.engine.capture_cmd(self.node, self.slot, self.sink)[1:]
        if self.supervise:  # (catalog, poll seconds): collector-supervise writes the configuration from self.config
            catalog, poll = self.supervise
            return [str(self.fanout), 'collector-supervise', str(self.job_mib or 768), str(catalog), str(self.config),
                    str(self.out / 'intake.properties'), str(poll)] + cmd
        return [str(self.fanout), 'collector-job', str(self.job_mib)] + cmd if self.job_mib else cmd

    def collector_env(self, fault=None):
        env = dict(os.environ, VERDANDI_DBZ_STATE=str(self.out / 'dbz-state'),
                   VERDANDI_INTAKE_CONFIG=str(self.config))
        env.pop('VERDANDI_CDC_FAULT', None)
        if fault:
            env['VERDANDI_CDC_FAULT'] = fault
        return env

    def started_count(self):
        return (self.out / 'collector.jsonl').read_text().count('"capture_started"')

    def start(self, fault=None):
        self.log.flush()
        self.starts_before = self.started_count()
        self.p = subprocess.Popen(self.collector_cmd(), stdout=self.log, stderr=self.err, env=self.collector_env(fault))
        return self.p

    def stop(self):
        """Hard kill; under collector-job the JVM dies with the Job, and is waited for so the slot is free."""
        if self.p and self.p.poll() is None:
            import psutil
            kids = []
            try:
                kids = psutil.Process(self.p.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                pass
            self.p.kill()
            self.p.wait()
            for k in kids:
                try:
                    k.kill()
                except psutil.NoSuchProcess:
                    pass
            psutil.wait_procs(kids, timeout=10)

    def wait_started(self, timeout=900):
        """Until the collector last started reports capture_started (initial sync or resync committed)."""
        t = time.time()
        while self.started_count() <= self.starts_before:
            if self.p.poll() is not None or time.time() - t > timeout:
                raise RuntimeError('collector did not start')
            if self.node == 'standby':
                self.engine.nudge(self.node)
            time.sleep(2)
        return round(time.time() - t, 1)

    def writer(self, seconds, rate=50, seed=7):
        return subprocess.Popen([str(cm.BIN), 'writer', self.engine.name, self.engine.writer_dsn, str(seconds), str(rate), '5', str(seed)],
                                stdout=subprocess.PIPE, text=True)

    @staticmethod
    def writer_result(w):
        return json.loads(w.communicate()[0].strip().splitlines()[-1])

    def verify(self):
        return cm.verify(self.engine, self.slot)

    def catch_up(self, resyncs=0, timeout=600):
        """Until the sink equals the source and every audited transaction streamed. With the writer stopped the
        state can match before a resync commits, so `resyncs` waits for that many closed GAPs as well."""
        t = time.time()
        while time.time() - t < timeout:
            time.sleep(3)
            if self.p is not None and self.p.poll() is not None:
                raise RuntimeError(f'collector exited {self.p.returncode}')
            v = self.verify()
            with (self.out / 'catchup.jsonl').open('a') as f:  # every poll, to explain long catch-ups
                f.write(json.dumps(dict(v, t=round(time.time() - self.t0, 1))) + '\n')
            if v['state_equal'] and v['audit_txns_not_in_stream'] == 0 and v['gap_resynced'] >= resyncs:
                return v, round(time.time() - t, 1)
        raise RuntimeError('sink did not catch up')

    def close(self):
        self.stop()
        self.log.close()
        self.err.close()
        self.engine.cleanup(self.node, self.slot)

    # ---------------------------------------------------------------- cuts

    def cut(self, spec=None):
        spec = spec or HERE / getattr(self.engine, 'cut_spec', SPEC.name)  # the engine's sink table names
        s = time.time()
        r = subprocess.run([str(self.fanout), 'cut', str(self.store), self.sink, self.slot, str(spec)], capture_output=True, text=True)
        lines = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        ev = lines[-1] if lines else {'type': 'error', 'stderr': r.stderr[-1500:]}
        ev['exit'] = r.returncode
        ev['seconds'] = round(time.time() - s, 2)
        return ev

    def verify_cut(self, manifest, with_source):
        cmd = [str(cm.BIN), 'verify-cut', manifest, self.sink] + ([self.engine.verify_dsn] if with_source else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if not r.stdout.strip():
            raise RuntimeError(f'verify-cut failed: {r.stderr[-1500:]}')
        return json.loads(r.stdout.strip().splitlines()[-1])

    def coverage(self):
        """The latest coverage record of the slot (INITIAL_SNAPSHOT, GAP, GAP_RESYNCED)."""
        return cm.psql('verdandi-cdc-sink', self.engine.sink_db,
                       f"SELECT state FROM sink_coverage WHERE slot='{self.slot}' ORDER BY seq DESC LIMIT 1")

    def catalog_count(self):
        c = sqlite3.connect(self.store / 'catalog.sqlite')
        try:
            return c.execute('SELECT count(*) FROM snapshots').fetchone()[0]
        finally:
            c.close()


# -------------------------------------------------------------------- controller and consumers

def api(path, data=None, timeout=5):
    payload = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(CONTROL + path, data=payload, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _bare(table):
    """Table name without its schema, lower case: consumers.json names PostgreSQL's public.*, a MySQL cut verdandimes.*,
    an Oracle cut VERDANDIMES.* (upper case)."""
    return table.split('.', 1)[-1].lower()


def consumer_work(consumer, manifest, directory, output_name='output.csv', sql=None):
    """Work spec of one consumer over one snapshot: the snapshot objects of its tables, one view each."""
    m = json.loads(Path(manifest).read_text())
    objs = {_bare(o['table']): o for o in m['objects']}
    views = CONSUMERS['views']
    return {'Mode': 'ref', 'Name': consumer['name'], 'SQL': sql or consumer['sql'], 'Output': str(Path(directory) / output_name),
            'Inputs': [{k: objs[_bare(t)][k] for k in ('Path', 'SHA', 'Bytes', 'Rows')} for t in consumer['tables']],
            'Views': [{'Name': views[t]['name'], 'Columns': views[t]['columns']} for t in consumer['tables']]}


def read_csv(path):
    import csv
    with open(path, newline='', encoding='utf-8') as f:
        return list(csv.reader(f))


def expected(consumer, manifest):
    """The consumer's result computed in Python from the snapshot files, independent of DuckDB."""
    m = json.loads(Path(manifest).read_text())
    files = {f'public.{_bare(o["table"])}': o['Path'] for o in m['objects']}  # by consumers.json's names
    lot = {r[0]: r for r in read_csv(files['public.lot'])}
    name = consumer['name']
    if name == 'yield':
        acc = {}
        for r in read_csv(files['public.inspection']):
            if r[1] not in lot:
                continue
            k = (lot[r[1]][2], lot[r[1]][1])
            a = acc.setdefault(k, [0, 0])
            a[0] += 1
            a[1] += r[5] == 'PASS'
        return [[k[0], k[1], str(v[0]), str(v[1])] for k, v in sorted(acc.items())]
    if name == 'defect_pareto':
        acc = {}
        for r in read_csv(files['public.defect']):
            a = acc.setdefault((r[2], r[3]), [0, 0])
            a[0] += int(r[4])
            a[1] += 1
        rows = sorted(acc.items(), key=lambda kv: (-kv[1][0], kv[0][0], kv[0][1]))
        return [[k[0], k[1], str(v[0]), str(v[1])] for k, v in rows]
    if name == 'lot_trace':
        target = 'L0000042'
        rows = [['lot', r[0], '', r[4]] for r in lot.values() if r[0] == target]
        rows += [['inspection', r[0], r[2], r[5]] for r in read_csv(files['public.inspection']) if r[1] == target]
        rows += [['defect', r[0], r[2], f'{r[3]}:{r[4]}'] for r in read_csv(files['public.defect']) if r[1] == target]
        return sorted(rows, key=lambda r: (r[0], r[1]))
    if name == 'station_yield':
        acc = {}
        for r in read_csv(files['public.inspection']):
            a = acc.setdefault(r[2], [0, 0])
            a[0] += 1
            a[1] += r[5] == 'PASS'
        return [[k, str(v[0]), str(v[1])] for k, v in sorted(acc.items())]
    if name == 'lot_state_mix':
        acc = {}
        for r in lot.values():
            acc[(r[2], r[4])] = acc.get((r[2], r[4]), 0) + 1
        return [[k[0], k[1], str(v)] for k, v in sorted(acc.items())]
    if name == 'defect_by_product':
        acc = {}
        for r in read_csv(files['public.defect']):
            if r[1] in lot:
                k = (lot[r[1]][1], r[3])
                acc[k] = acc.get(k, 0) + int(r[4])
        return [[k[0], k[1], str(v)] for k, v in sorted(acc.items())]
    raise KeyError(name)


def healthy_stats():
    limits = json.loads((Path(os.environ['VERDANDI_VS_BIN']) / 'frozen-limits.json').read_text())
    return {k: {'n': 180 if k.startswith('linux') else 20, 'tps': 180 if k.startswith('linux') else 20,
                'p99': 5, 'scheduled_p99': 5, 'errors': []} for k in limits}


class Controller:
    """verdandi-fanout control-only in an outer Job (as experiments/control/controller_recovery.py), with a
    metrics feeder: `metrics()` returns the body posted to /metrics every 0.2 s while feeding is on."""

    def __init__(self, root, bin_dir, metrics, workers=3, env=None):
        import threading
        from winjob import Child
        self.root = Path(root)
        self.metrics = metrics
        # VERDANDI_SOURCE_BUDGET: the rows/s a source-read permit grants (reconciler and snapshots); the harness default
        # keeps the vertical-slice runs short; a test may pass its own.
        env = dict(os.environ, VERDANDI_WORKER_LIMIT=str(workers), GOMAXPROCS='2', GOMEMLIMIT='128MiB',
                   **{'VERDANDI_SOURCE_BUDGET': '20000', **(env or {})})
        self.c = Child([str(Path(bin_dir) / 'verdandi-fanout.exe'), 'control-only', str(self.root)], env, True, 1024, 10000)
        self.ready = self.c.wait_event('controller_ready', 45)
        self.stop_feed = threading.Event()
        self.feeding = threading.Event()
        self.feeding.set()
        self.fed, self.feed_errors = 0, 0
        self.thread = threading.Thread(target=self._feed, daemon=True)
        self.thread.start()

    def _feed(self):
        while not self.stop_feed.wait(.2):
            if not self.feeding.is_set():
                continue
            try:
                api('/metrics', self.metrics(), 1)
                self.fed += 1
            except Exception:
                self.feed_errors += 1

    def wait_mode(self, mode, timeout=30):
        t = time.time()
        while time.time() - t < timeout:
            try:
                st = api('/status')
                if st['mode'] == mode:
                    return st
            except Exception:
                pass
            time.sleep(.2)
        raise TimeoutError(f'controller mode {mode}')

    def submit(self, task_id, work, resources=None):
        """POST /submit; returns (http status, body)."""
        import urllib.error
        d = self.root / task_id
        d.mkdir(parents=True, exist_ok=True)
        f = d / f'work-{len(list(d.glob("work-*.json")))}.json'
        f.write_text(json.dumps(work))
        payload = {'request': {'id': task_id, 'role': 'compute',
                               'resources': resources or {'memory_mib': 192, 'cpu_milli': 400, 'spill_mib': 2048, 'slots': 1}},
                   'work_file': str(f)}
        try:
            return 200, api('/submit', payload, 30)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors='replace').strip()

    RETRYABLE = ('START_RATE_LIMIT', 'RESOURCE_EXHAUSTED')

    def submit_admitted(self, task_id, work, timeout=180):
        """Submit until admitted, retrying the rejections Admission marks as temporary (start rate, capacity),
        as the internal reservation path does; returns (status, decision, rejected reasons seen)."""
        seen, t = [], time.time()
        while True:
            code, body = self.submit(task_id, work)
            if code != 200 or body.get('outcome') == 'ADMITTED' or body.get('reason') not in self.RETRYABLE or time.time() - t > timeout:
                return code, body, seen
            seen.append(body['reason'])
            time.sleep(.5)

    def task(self, task_id):
        return api('/tasks?id=' + task_id)

    def wait_task(self, task_id, timeout=300):
        t = time.time()
        while time.time() - t < timeout:
            st = self.task(task_id)
            if st['state'] in ('SUCCEEDED', 'FAILED'):
                return st, round(time.time() - t, 1)
            if self.c.p.poll() is not None:
                raise RuntimeError('controller exited: ' + ''.join(self.c.err)[-3000:])
            time.sleep(.2)
        raise TimeoutError(task_id)

    def events(self, kind, task_id=None):
        return [e for e in self.c.events if e['type'] == kind and (task_id is None or e.get('id') == task_id)]

    def close(self):
        self.stop_feed.set()
        self.c.close()
        with (self.root / 'controller-events.jsonl').open('a') as f:
            for e in self.c.events:
                f.write(json.dumps(e) + '\n')
        if self.c.err:
            (self.root / 'controller.err').write_text(''.join(self.c.err))


def healthy_metrics():
    stats = healthy_stats()
    return lambda: {'stats': stats, 'disk_free_mib': 100000, 'window_end': time.time() - .1, 'data_age_ms': 0,
                    'host_cpu': 10, 'host_memory': 50}


def publications(root):
    c = sqlite3.connect(Path(root) / 'tasks.sqlite')
    try:
        return c.execute('SELECT task_id, path, sha, bytes, rows, attempt FROM task_publications ORDER BY task_id').fetchall()
    finally:
        c.close()


def capture_env(s):
    """Controller environment that turns on the Go capture metrics for Slice s, on the source through the
    monitoring account (experiments/vslice/mes_env.py; MySQL: mes_env_mysql.py, src/capture_metrics_mysql.go)."""
    port = s.engine.nodes[s.node]
    source = (s.engine.monitor_dsn(s.node) if hasattr(s.engine, 'monitor_dsn')
              else f'postgres://verdandi_monitor:{cm.PW}@127.0.0.1:{port}/verdandimes')
    env = {'VERDANDI_CAPTURE_SLOT': s.slot, 'VERDANDI_CAPTURE_SINK': s.sink, 'VERDANDI_CAPTURE_SOURCE': source}
    if hasattr(s.engine, 'capture_instances'):  # SQL Server: only the collector's capture instances count
        env['VERDANDI_CAPTURE_INSTANCES'] = ','.join(s.engine.capture_instances)
    return env


def java_child(p):
    """The JVM under a collector-job wrapper (or p itself), as a psutil process."""
    import psutil
    proc = psutil.Process(p.pid)
    kids = [k for k in proc.children(recursive=True) if k.name().lower().startswith('java')]
    return kids[0] if kids else proc


class SourceLog:
    """Statement and connection logging on the source primary (design §4: log_statement=all), read back from
    the container's stderr and grouped by application_name and user. enable() changes the lab container's
    settings with ALTER SYSTEM; disable() resets them."""
    SETTINGS = {'log_statement': 'all', 'log_connections': 'on', 'log_replication_commands': 'on',
                'log_line_prefix': '%m [%p] app=%a user=%u db=%d '}
    TABLES = ('lot', 'inspection', 'defect', 'mes_audit')

    def __init__(self, container='verdandi-cdc-primary'):
        self.container = container

    def _sql(self, sql):
        return cm.sh('docker', 'exec', self.container, 'psql', '-U', 'postgres', '-d', 'postgres', '-tAc', sql)

    def enable(self):
        for k, v in self.SETTINGS.items():
            self._sql(f"ALTER SYSTEM SET {k} = '{v}'")
        self._sql('SELECT pg_reload_conf()')
        time.sleep(1)

    def disable(self):
        for k in self.SETTINGS:
            self._sql(f'ALTER SYSTEM RESET {k}')
        self._sql('SELECT pg_reload_conf()')

    def lines(self, since, until):
        r = subprocess.run(['docker', 'logs', '--since', f'{since:.3f}', '--until', f'{until:.3f}', self.container],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        return (r.stdout + r.stderr).splitlines()

    def summary(self, since, until):
        """Per (app, user): statements, connections, and statements that read an MES table (FROM/JOIN/COPY)."""
        import re
        pat = re.compile(r'app=(.*?) user=(\S*) db=(\S*) (LOG|ERROR|FATAL|STATEMENT):\s+(.*)')
        reads = re.compile(r'\b(from|join|copy)\s+("?public"?\.)?"?(' + '|'.join(self.TABLES) + r')\b', re.I)
        out = {}
        for line in self.lines(since, until):
            m = pat.search(line)
            if not m:
                continue
            app, user, db, level, msg = m.groups()
            k = f'{app or "-"}|{user or "-"}|{db or "-"}'
            e = out.setdefault(k, {'statements': 0, 'connections': 0, 'table_reads': 0, 'examples': []})
            if msg.startswith('statement:') or msg.startswith('execute ') or msg.startswith('received replication command'):
                e['statements'] += 1
                if reads.search(msg):
                    e['table_reads'] += 1
                if len(e['examples']) < 3 and msg not in e['examples']:
                    e['examples'].append(msg[:160])
            elif 'connection authorized' in msg:
                e['connections'] += 1
        return out


def activity(container='verdandi-cdc-primary'):
    """Source sessions now, grouped by application_name, user and backend type."""
    rows = cm.sh('docker', 'exec', container, 'psql', '-U', 'postgres', '-d', 'postgres', '-tAF', '|', '-c',
                 "SELECT coalesce(application_name,''), coalesce(usename,''), backend_type, count(*) FROM pg_stat_activity "
                 "WHERE backend_type IN ('client backend','walsender') AND pid <> pg_backend_pid() GROUP BY 1,2,3 ORDER BY 1,2,3")
    return [r.split('|') for r in rows.splitlines() if r]


def lsn_text(v):
    return f'{v >> 32:X}/{v & 0xFFFFFFFF:X}'


def lsn_int(x):
    hi, lo = x.split('/')
    return (int(hi, 16) << 32) + int(lo, 16)


def logical_senders(container='verdandi-cdc-primary'):
    """Active logical replication slots on the source: the collectors reading it."""
    return int(cm.psql(container, 'postgres', "SELECT count(*) FROM pg_replication_slots WHERE slot_type='logical' AND active"))


# -------------------------------------------------------------------- per source engine (Slice s)

def _oracle(s):
    return s.engine.name == 'oraclemes'


def _mysql(s):
    return hasattr(s.engine, 'source_containers') and not _oracle(s)


def _mssql(s):
    return s.engine.name == 'mssqlmes'


def mssql_rows(text, db='verdandimes'):
    """Rows of a query as sa on the SQL Server source, fields joined with '|' in the query (no header, no count)."""
    import mes_env_mssql as env
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, *env.SQLCMD, '-d', db], input='SET NOCOUNT ON; SET QUOTED_IDENTIFIER ON;\n' + text,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:  # an exception, not sys.exit: wait_source retries while the instance starts
        raise RuntimeError(f'{env.NAME}: {(r.stdout + r.stderr).strip()[-1000:]}')
    return [x.split('|') for x in r.stdout.splitlines() if x.strip()]


def _mysql_container(s):
    return s.engine.source_containers[s.node]


def mysql_sql(container, text):
    """Rows of a statement as root on a MySQL container (tab separated, no header)."""
    r = subprocess.run(['docker', 'exec', '-i', container, 'mysql', '-h127.0.0.1', '-uroot', f'-p{cm.PW}', '-N', '-B', '--raw'],
                       input=text, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:
        raise RuntimeError(f'{container}: {r.stderr.strip()[-500:]}')
    return [x.split('\t') for x in r.stdout.splitlines() if x]


def source_log(s):
    if _oracle(s):
        return OracleSourceLog()
    if _mssql(s):
        return MSSQLSourceLog()
    return MySqlSourceLog(_mysql_container(s)) if _mysql(s) else SourceLog()


def oracle_rows(text):
    """Rows of a query as SYS in the CDB root of the Oracle source, fields joined with '|' in the query."""
    import mes_env_oracle as env
    out = env.sysdba('SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 2000 TRIMSPOOL ON TRIMOUT ON\n' + text + '\nEXIT\n',
                     check=False)
    if re.search(r'^(ORA|SP2)-\d+', out, re.M):  # an exception, not sys.exit: wait_source retries while the instance starts
        raise RuntimeError(f'{env.NAME}: {out[-1000:]}')
    return [x.split('|') for x in out.splitlines() if x.strip()]


def source_sessions(s):
    """Source sessions now (PostgreSQL: by application, user and backend type; MySQL: by account and command; Oracle:
    user sessions by account and program; SQL Server: user sessions by login and program)."""
    if _mssql(s):
        return mssql_rows("SELECT '|' + login_name + '|' + ISNULL(program_name, '') + '|' + CONVERT(varchar(12), COUNT(*)) "
                          "FROM sys.dm_exec_sessions WHERE is_user_process = 1 AND session_id <> @@SPID "
                          "GROUP BY login_name, program_name ORDER BY login_name, program_name;")
    if _oracle(s):
        return oracle_rows("SELECT '|' || username || '|' || program || '|' || COUNT(*) FROM v$session WHERE type = 'USER' "
                           "AND username IS NOT NULL AND sid <> SYS_CONTEXT('USERENV', 'SID') GROUP BY username, program "
                           "ORDER BY username, program;")
    if not _mysql(s):
        return activity()
    return mysql_sql(_mysql_container(s), "SELECT '', user, command, count(*) FROM information_schema.PROCESSLIST "
                                          "WHERE id <> CONNECTION_ID() AND user NOT IN ('event_scheduler', 'system user') "
                                          "GROUP BY 1, 2, 3 ORDER BY 1, 2, 3")


def capture_senders(s):
    """Collectors reading the source now: active logical slots, or MySQL binlog dump threads of Verdandi's accounts
    (the replica's own replication reads the source as repl, as a standby's physical walsender does on PostgreSQL), or
    Oracle LogMiner sessions (v$logmnr_session: one per mining collector), or on SQL Server the collector account's
    sessions (CDC keeps no reader on the server: the collector polls the change functions over its own connection)."""
    if _mssql(s):
        return int(mssql_rows("SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE login_name = 'verdandi_capture';")[0][0])
    if _oracle(s):
        return int(oracle_rows('SELECT COUNT(*) FROM v$logmnr_session;')[0][0].strip())
    if not _mysql(s):
        return logical_senders()
    return int(mysql_sql(_mysql_container(s), "SELECT count(*) FROM information_schema.PROCESSLIST "
                                              "WHERE command LIKE 'Binlog Dump%' AND user LIKE 'verdandi%'")[0][0])


def position_after(p):
    """The source position just after p: an LSN + 1, an Oracle SCN + 1, a SQL Server LSN + 1 (0000002a:00000be8:004c,
    the collector's form), or a MySQL GTID set uuid:1-N extended to N + 1."""
    m = re.fullmatch(r'([0-9a-fA-F]{8}):([0-9a-fA-F]{8}):([0-9a-fA-F]{4})', p.strip())
    if m:
        v = int(''.join(m.groups()), 16) + 1
        h = f'{v:020x}'
        return f'{h[:8]}:{h[8:16]}:{h[16:]}'
    if '/' in p:
        return lsn_text(lsn_int(p) + 1)
    if p.strip().isdigit():
        return str(int(p) + 1)
    uuid, iv = p.split(':', 1)
    return f'{uuid}:1-{int(iv.split("-")[-1]) + 1}'


def wait_source(s, timeout=120):
    """Until the source node answers again after a container start (Oracle: up to 600 s, the instance opens slowly)."""
    if _oracle(s):
        timeout = max(timeout, 600)
    t = time.time()
    while time.time() - t < timeout:
        try:
            if _oracle(s):  # the PDB open read write and the TCPS listener address back (the collector connects there)
                import mes_env_oracle as env
                if oracle_rows("SELECT open_mode FROM v$pdbs WHERE name = 'FREEPDB1';") == [['READ WRITE']] and \
                        'tcps' in subprocess.run(['docker', 'exec', env.NAME, 'lsnrctl', 'status'], capture_output=True,
                                                 text=True).stdout.lower():
                    return
            elif _mssql(s):
                if mssql_rows("SELECT CONVERT(varchar(12), state) FROM sys.databases WHERE name = 'verdandimes';") == [['0']]:
                    return
            elif _mysql(s):
                if mysql_sql(_mysql_container(s), 'SELECT 1') == [['1']]:
                    return
            elif cm.psql('verdandi-cdc-primary', 'postgres', 'SELECT 1') == '1':
                return
        except Exception:
            pass
        time.sleep(1)


class OracleSourceLog:
    """The Oracle counterpart of SourceLog: Unified Auditing of every action of Verdandi's accounts, read back from
    CDB_UNIFIED_AUDIT_TRAIL in the CDB root (key '-|ACCOUNT|-', as MySQL). enable() creates and enables two policies
    (ACTIONS ALL): a common one for the collector's common user C##VERDANDI_CAPTURE (every container) and one in
    FREEPDB1 for the local accounts verdandi_reconcile and verdandi_monitor; disable() disables and drops them. The
    harness's own accounts (SYS, VERDANDIMES) are not audited. One statement leaves one record per object it touches:
    statements are counted per (session, statement id); a table read is a record on VERDANDIMES.<table> with action
    SELECT, refused ones included. Records are kept (the trail is not purged)."""
    TABLES = ('LOT', 'INSPECTION', 'DEFECT', 'MES_AUDIT')
    ACCOUNTS = ('C##VERDANDI_CAPTURE', 'VERDANDI_RECONCILE', 'VERDANDI_MONITOR')

    def _sql(self, text, pdb=False):
        import mes_env_oracle as env
        return env.sysdba(('ALTER SESSION SET CONTAINER = FREEPDB1;\n' if pdb else '') + text + '\nEXIT\n', check=False)

    def enable(self):
        self.disable()
        self._sql('CREATE AUDIT POLICY verdandi_vs_common ACTIONS ALL CONTAINER = ALL;\n'
                  'AUDIT POLICY verdandi_vs_common BY C##VERDANDI_CAPTURE;')
        self._sql('CREATE AUDIT POLICY verdandi_vs_local ACTIONS ALL;\n'
                  'AUDIT POLICY verdandi_vs_local BY verdandi_reconcile, verdandi_monitor;', pdb=True)
        q = "SELECT 'ON=' || COUNT(*) FROM audit_unified_enabled_policies WHERE policy_name LIKE 'VERDANDI_VS_%';"
        on = [self._sql('SET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + q, pdb=x) for x in (False, True)]
        if int(re.search(r'ON=(\d+)', on[0]).group(1)) < 1 or int(re.search(r'ON=(\d+)', on[1]).group(1)) < 2:
            raise RuntimeError(f'audit policies not enabled: {on}')

    def disable(self):
        self._sql('NOAUDIT POLICY verdandi_vs_local BY verdandi_reconcile, verdandi_monitor;\n'
                  'DROP AUDIT POLICY verdandi_vs_local;', pdb=True)
        self._sql('NOAUDIT POLICY verdandi_vs_common BY C##VERDANDI_CAPTURE;\nDROP AUDIT POLICY verdandi_vs_common;')

    @staticmethod
    def _utc(t):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')

    def lines(self, since, until):
        """(account, session, statement id, action, object owner, object, return code, statement text), oldest first."""
        acc = ', '.join(f"'{a}'" for a in self.ACCOUNTS)
        return [x[:7] + ['|'.join(x[7:])] for x in oracle_rows(
            "SELECT dbusername || '|' || sessionid || '|' || statement_id || '|' || action_name || '|' || object_schema || '|' "
            "|| object_name || '|' || return_code || '|' || REPLACE(REPLACE(DBMS_LOB.SUBSTR(sql_text, 300, 1), CHR(10), ' '), "
            f"CHR(13), ' ') FROM cdb_unified_audit_trail WHERE dbusername IN ({acc}) AND event_timestamp_utc BETWEEN "
            f"TO_TIMESTAMP('{self._utc(since)}', 'YYYY-MM-DD HH24:MI:SS.FF6') AND "
            f"TO_TIMESTAMP('{self._utc(until)}', 'YYYY-MM-DD HH24:MI:SS.FF6') ORDER BY event_timestamp_utc, entry_id;")
            if len(x) >= 8]

    def summary(self, since, until):
        """Per '-|account|-': statements, connections (LOGON), and statements that read an MES table."""
        out, seen, reads = {}, set(), set()
        for user, sess, stmt, action, owner, obj, code, text in self.lines(since, until):
            e = out.setdefault(f'-|{user}|-', {'statements': 0, 'connections': 0, 'table_reads': 0, 'examples': []})
            if action == 'LOGON':
                e['connections'] += 1
                continue
            if action.startswith('LOGOFF'):  # LOGOFF, LOGOFF BY CLEANUP
                continue
            if (sess, stmt) not in seen:
                seen.add((sess, stmt))
                e['statements'] += 1
                msg = f'{action}: {text}'[:160]
                if len(e['examples']) < 3 and msg not in e['examples']:
                    e['examples'].append(msg)
            if action == 'SELECT' and owner == 'VERDANDIMES' and obj in self.TABLES and (sess, stmt) not in reads:
                reads.add((sess, stmt))
                e['table_reads'] += 1
        return out


class MSSQLSourceLog:
    """The SQL Server counterpart of SourceLog: an Extended Events session (verdandi_vs) on the accounts of Verdandi
    (verdandi_capture, verdandi_reconcile, verdandi_monitor), to an event file in the container, read back with
    sys.fn_xe_file_target_read_file (key '-|login|-', as MySQL). Events: login (a new connection; a pooled
    connection's reset also fires login, with is_cached true: read back as login_cached and counted apart as
    pooled_resets, not as connections; its logout half, logout_cached, is counted as pooled_logouts, not as a statement
    or a disconnect), logout (a connection closed), sql_statement_completed (a statement of a batch), sp_statement_completed (a
    statement run through an RPC such as sp_executesql or sp_execute, whose own text names no table), and
    error_reported of severity 11 or more (a refused or failed statement; its message stands for the text) in a
    second session, verdandi_vs_err, whose file verdandi_vs_err*.xel the same read picks up. A table read is a statement whose
    text reads dbo.<table> (FROM/JOIN, optionally database- and schema-qualified, brackets allowed); the collector's
    change reads name cdc.fn_cdc_get_all_changes_dbo_<table> and are not table reads. enable() drops and creates the
    sessions; disable() stops and drops them. Event files are kept; reads filter by time. The harness's own login (sa)
    is not traced."""
    TABLES = SourceLog.TABLES
    ACCOUNTS = ('verdandi_capture', 'verdandi_reconcile', 'verdandi_monitor')
    FILE = '/var/opt/mssql/log/verdandi_vs'

    def _pred(self):
        return '(' + ' OR '.join(f"sqlserver.server_principal_name = N'{a}'" for a in self.ACCOUNTS) + ')'

    def enable(self):
        self.disable()
        act = 'ACTION (sqlserver.server_principal_name, sqlserver.session_id) WHERE ' + self._pred()
        mssql_rows("CREATE EVENT SESSION verdandi_vs ON SERVER "
                   f"ADD EVENT sqlserver.login ({act}), "
                   f"ADD EVENT sqlserver.logout ({act}), "
                   f"ADD EVENT sqlserver.sql_statement_completed (SET collect_statement = 1 {act}), "
                   f"ADD EVENT sqlserver.sp_statement_completed (SET collect_statement = 1 {act}) "
                   f"ADD TARGET package0.event_file (SET filename = N'{self.FILE}.xel', max_file_size = 256, max_rollover_files = 20) "
                   "WITH (MAX_DISPATCH_LATENCY = 1 SECONDS, EVENT_RETENTION_MODE = NO_EVENT_LOSS);\n"
                   "ALTER EVENT SESSION verdandi_vs ON SERVER STATE = START;\n"
                   # SQL Server refuses error_reported in a session with no event loss (Msg 25643): its own session
                   f"CREATE EVENT SESSION verdandi_vs_err ON SERVER ADD EVENT sqlserver.error_reported ({act} AND [severity] >= 11) "
                   f"ADD TARGET package0.event_file (SET filename = N'{self.FILE}_err.xel', max_file_size = 64, max_rollover_files = 5) "
                   "WITH (MAX_DISPATCH_LATENCY = 1 SECONDS);\n"
                   "ALTER EVENT SESSION verdandi_vs_err ON SERVER STATE = START;", db='master')
        on = mssql_rows("SELECT COUNT(*) FROM sys.dm_xe_sessions WHERE name IN ('verdandi_vs', 'verdandi_vs_err');", db='master')
        if on != [['2']]:
            raise RuntimeError(f'event sessions not running: {on}')

    def disable(self):
        mssql_rows(''.join(f"IF EXISTS (SELECT 1 FROM sys.dm_xe_sessions WHERE name = '{n}') "
                           f"ALTER EVENT SESSION {n} ON SERVER STATE = STOP;\n"
                           f"IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = '{n}') "
                           f"DROP EVENT SESSION {n} ON SERVER;\n" for n in ('verdandi_vs', 'verdandi_vs_err')), db='master')

    @staticmethod
    def _utc(t):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')

    def lines(self, since, until):
        """(login, session, event, statement text) between two epoch times, oldest first. The text is cut at 3500
        characters by a CONVERT to nvarchar(3500): sqlcmd cuts an nvarchar(max) column at 256 characters, and LEFT of
        nvarchar(max) stays nvarchar(max), which cut a reconciler read of dbo.defect before its FROM (observed
        2026-11-16)."""
        rows = mssql_rows(
            "SELECT x.v.value('(event/action[@name=\"server_principal_name\"]/value)[1]', 'nvarchar(128)') + '|' + "
            "x.v.value('(event/action[@name=\"session_id\"]/value)[1]', 'nvarchar(12)') + '|' + "
            "f.object_name + CASE WHEN x.v.value('(event/data[@name=\"is_cached\"]/value)[1]', 'varchar(5)') = 'true' "
            "THEN '_cached' ELSE '' END + '|' + "
            "REPLACE(REPLACE(REPLACE(CONVERT(nvarchar(3500), COALESCE(x.v.value('(event/data[@name=\"statement\"]/value)[1]', 'nvarchar(max)'), "
            "x.v.value('(event/data[@name=\"message\"]/value)[1]', 'nvarchar(max)'), '')), "
            "CHAR(10), ' '), CHAR(13), ' '), '|', '/') "
            f"FROM sys.fn_xe_file_target_read_file(N'{self.FILE}*.xel', NULL, NULL, NULL) f "
            "CROSS APPLY (SELECT CONVERT(xml, f.event_data)) x(v) "
            # CONVERT: a predicate on the bare timestamp_utc column is pushed into the file reader and matched nothing
            # here (SQL Server 2022, observed 2026-11-16); compared after CONVERT it filters the rows read.
            f"WHERE CONVERT(datetime2(7), f.timestamp_utc) BETWEEN CONVERT(datetime2(7), '{self._utc(since)}') "
            f"AND CONVERT(datetime2(7), '{self._utc(until)}') ORDER BY f.timestamp_utc;", db='master')
        return [(r[0], r[1], r[2], '|'.join(r[3:])) for r in rows if len(r) >= 4]

    def summary(self, since, until):
        """Per '-|login|-': statements, connections (login events), pooled resets, and statements that read an MES table."""
        reads = re.compile(r'\b(from|join)\s+(\[?\w+\]?\s*\.\s*){0,2}\[?(' + '|'.join(self.TABLES) + r')\]?(?![\w(])', re.I)
        out = {}
        for user, sess, event, text in self.lines(since, until):
            e = out.setdefault(f'-|{user}|-', {'statements': 0, 'connections': 0, 'pooled_resets': 0,
                                                       'disconnects': 0, 'table_reads': 0, 'examples': []})
            if event == 'login':
                e['connections'] += 1
                continue
            if event == 'login_cached':
                e['pooled_resets'] += 1
                continue
            if event == 'logout_cached':  # the logout half of a pooled reset: neither a statement nor a disconnect
                e['pooled_logouts'] = e.get('pooled_logouts', 0) + 1
                continue
            if event == 'logout':
                e['disconnects'] += 1
                continue
            if event == 'error_reported':
                e['errors'] = e.get('errors', 0) + 1
                continue
            e['statements'] += 1
            if reads.search(text):
                e['table_reads'] += 1
            msg = f'{event}: {text}'[:160]
            if len(e['examples']) < 3 and msg not in e['examples']:
                e['examples'].append(msg)
        return out


class MySqlSourceLog:
    """The MySQL counterpart of SourceLog: the general query log as a table (mysql.general_log), grouped by account
    (MySQL sessions carry no application name; key '-|user|-'). enable() empties it and turns it on with
    log_output=TABLE; disable() restores the earlier settings and empties it. event_time is the container's time,
    UTC."""
    TABLES = SourceLog.TABLES
    REPLICATION = ('Binlog Dump', 'Binlog Dump GTID', 'Register Replica', 'Register Slave')

    def __init__(self, container):
        self.container = container
        self.before = None

    def enable(self):
        self.before = mysql_sql(self.container, 'SELECT @@GLOBAL.general_log, @@GLOBAL.log_output')[0]
        mysql_sql(self.container, "SET SESSION sql_log_bin = 0; SET GLOBAL general_log = OFF; TRUNCATE TABLE mysql.general_log; "
                                  "SET GLOBAL log_output = 'TABLE'; SET GLOBAL general_log = ON;")

    def disable(self):
        on, out = self.before or ('0', 'FILE')
        mysql_sql(self.container, f"SET SESSION sql_log_bin = 0; SET GLOBAL general_log = OFF; SET GLOBAL log_output = '{out}'; "
                                  f"TRUNCATE TABLE mysql.general_log; SET GLOBAL general_log = {'ON' if on == '1' else 'OFF'};")

    @staticmethod
    def _utc(t):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')

    def lines(self, since, until):
        """(user, thread, command_type, argument) between two epoch times, oldest first."""
        rows = mysql_sql(self.container,
                         "SELECT user_host, thread_id, command_type, REPLACE(REPLACE(CONVERT(argument USING utf8mb4), "
                         f"'\\n', ' '), '\\t', ' ') FROM mysql.general_log WHERE event_time BETWEEN '{self._utc(since)}' "
                         f"AND '{self._utc(until)}' ORDER BY event_time")
        users, out = {}, []
        for r in rows:
            if len(r) < 4:
                continue
            host, thread, cmd, arg = r[0], r[1], r[2], '\t'.join(r[3:])
            # user_host is 'user[priv_user] @ host [ip]', on a Connect row '[priv_user] @ host [ip]'
            m = re.match(r'\s*(\w*)\[(\w*)\]', host)
            user = (m.group(1) or m.group(2)) if m else host.split('@', 1)[0].strip()
            if user:
                users[thread] = user
            out.append((users.get(thread, user) or '-', thread, cmd, arg))
        return out

    def summary(self, since, until):
        """Per '-|user|-': statements, connections, and statements that read an MES table (FROM/JOIN)."""
        import re
        reads = re.compile(r'\b(from|join)\s+(`?\w+`?\s*\.\s*)?`?(' + '|'.join(self.TABLES) + r')\b', re.I)
        out = {}
        for user, thread, cmd, arg in self.lines(since, until):
            e = out.setdefault(f'-|{user}|-', {'statements': 0, 'connections': 0, 'table_reads': 0, 'examples': []})
            if cmd == 'Connect':
                e['connections'] += 1
            elif cmd in ('Query', 'Execute', 'Prepare') or cmd in self.REPLICATION:
                e['statements'] += 1
                if cmd != 'Prepare' and reads.search(arg):
                    e['table_reads'] += 1
                msg = f'{cmd}: {arg}'[:160]
                if len(e['examples']) < 3 and msg not in e['examples']:
                    e['examples'].append(msg)
        return out


# -------------------------------------------------------------------- source-read lease order (R3)

def request_utc(request):
    """Epoch seconds of a resync request (the JSON line `verdandi-cdc reconcile-resync` prints), or None."""
    try:
        return json.loads(request.strip().splitlines()[-1])['utc'] / 1e9
    except Exception:  # noqa: BLE001
        return None


def permit_order(admission, ttl_s=10, slack_s=2, since=None):
    """Order of the source-read lease in the controller's audit (control/admission.jsonl), for runs where a snapshot
    and the reconciler contend (docs/R3-RERUN-PG-ORACLE-20261114.md). Per snapshot: from its first refusal to its
    grant no reconciler is granted, and the wait is at most one lease plus slack; from its grant to the end of its
    tenure no other holder is granted; after that end the reconciler is granted again. SNAPSHOT_WAITING is recorded
    as fired, or the lease lapsed on its own; it is not required.

    Two audit formats. Format 2 (rows carry "v": 2, docs/PERMIT-AUDIT-V2-20261114.md) ends every tenure with one
    RELEASED, REVOKED or EXPIRED row, audits refusals per holder, and states the TTL (lease_ms) in GRANTED; a tenure
    then ends at that row, and the last snapshot completed only if it was RELEASED. Format 1 (older runs) audits
    only GRANTED, RELEASED and refusals on a reason change shared by all holders, so a lease that lapsed is not
    visible: a tenure ends only at its release, as before, and the result says audit_format 1. A grant to another
    holder after such a lapse then counts as granted while held, so in format 1 a failed permit_no_grant_while_held
    (or permit_snapshot_not_passed) is listed in 'uncertain': the audit cannot tell an overlap from a lapse.

    since (epoch seconds, e.g. the R3 resync request): the last-snapshot check needs a snapshot that started at or
    after it, so the initial sync alone does not meet it."""
    ev = [json.loads(l) for l in Path(admission).read_text().splitlines() if l.strip()]
    ev = sorted((e for e in ev if e['type'].startswith('SOURCE_PERMIT')), key=lambda e: e['sequence'])
    v2 = any(e['data'].get('v') == 2 for e in ev)
    leases = [e['data']['lease_ms'] / 1000 for e in ev if e['type'] == 'SOURCE_PERMIT_GRANTED' and 'lease_ms' in e['data']]
    if leases:
        ttl_s = max(leases)
    ends = {'SOURCE_PERMIT_RELEASED', 'SOURCE_PERMIT_EXPIRED', 'SOURCE_PERMIT_REVOKED'} if v2 else {'SOURCE_PERMIT_RELEASED'}

    def snap(h, denied, granted):
        return {'holder': h, 'denied': denied, 'granted': granted, 'ended': None, 'ended_by': None, 'passed_by': 0,
                'grants_while_held': 0, 'snapshot_waiting': 0, 'resumed': None}
    snaps, cur = [], None
    for e in ev:
        d, t = e['data'], e['utc'] / 1e9
        h, kind = d.get('holder', ''), d.get('kind', '')
        if kind == 'snapshot' and e['type'] == 'SOURCE_PERMIT_DENIED' and d.get('reason') == 'SOURCE_READ_BUSY':
            if cur is None or cur.get('granted') is not None:
                cur = snap(h, t, None)
                snaps.append(cur)
        elif kind == 'snapshot' and e['type'] == 'SOURCE_PERMIT_GRANTED':
            if cur is None or cur['granted'] is not None:
                cur = snap(h, None, t)
                snaps.append(cur)
            else:
                cur['granted'] = t
        elif e['type'] in ends and cur and h == cur['holder'] and cur['granted'] is not None and cur['ended'] is None:
            cur['ended'] = d['expired_utc'] / 1e9 if 'expired_utc' in d else t
            cur['ended_by'] = e['type'].rsplit('_', 1)[1].lower()
        elif e['type'] == 'SOURCE_PERMIT_DENIED' and d.get('reason') == 'SNAPSHOT_WAITING' and cur:
            cur['snapshot_waiting'] += 1
        elif e['type'] == 'SOURCE_PERMIT_GRANTED' and cur and h != cur['holder']:
            if cur['granted'] is None:
                cur['passed_by'] += 1
            elif cur['ended'] is None:
                cur['grants_while_held'] += 1
            elif cur['resumed'] is None and kind == 'reconcile':
                cur['resumed'] = round(t - cur['ended'], 3)
    out = []
    for c in snaps:
        wait = round(c['granted'] - c['denied'], 3) if c['denied'] and c['granted'] else (0.0 if c['granted'] else None)
        out.append({'wait_s': wait, 'held_s': round(c['ended'] - c['granted'], 3) if c['ended'] and c['granted'] else None,
                    'ended_by': c['ended_by'], 'started': c['denied'] or c['granted'],
                    'passed_by': c['passed_by'], 'grants_while_held': c['grants_while_held'],
                    'resumed_s': c['resumed'], 'snapshot_waiting': c['snapshot_waiting'],
                    'priority': ('fired' if c['snapshot_waiting'] else 'lease_lapsed') if c['denied'] else 'no_contention'})
    contended = [o for o in out if o['priority'] != 'no_contention']
    phase = [o for o in out if since is None or (o['started'] or 0) >= since]
    last = phase[-1] if phase else {}
    checks = {'permit_snapshot_seen': bool(out),
              # the last snapshot (R3's, at or after since) ended its tenure by a release, so the order checks are not
              # met by the initial one alone or by a snapshot whose lease lapsed
              'permit_last_snapshot_completed': last.get('held_s') is not None and (not v2 or last.get('ended_by') == 'released'),
              'permit_snapshot_not_passed': all(o['passed_by'] == 0 for o in out),
              'permit_snapshot_wait_bounded': all(o['wait_s'] is not None and o['wait_s'] <= ttl_s + slack_s for o in out),
              'permit_no_grant_while_held': all(o['grants_while_held'] == 0 for o in out),
              'permit_reconciler_resumed': all(o['resumed_s'] is not None for o in contended)}
    for o in out:
        o.pop('started')
    uncertain = [] if v2 else [k for k in ('permit_no_grant_while_held', 'permit_snapshot_not_passed') if not checks[k]]
    return {'audit_format': 2 if v2 else 1, 'ttl_s': ttl_s, 'since': since, 'snapshots': out, 'checks': checks,
            'uncertain': uncertain}
