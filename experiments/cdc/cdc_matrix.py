"""Crash/ACK fault matrix for verdandi-cdc, per source engine and node.

Each scenario: fresh capture position + empty sink, continuous writer on the source, the
capturer is killed repeatedly (hard kill or at a fault point), restarted at once, then
allowed to catch up and verified against the source state and the captured audit tokens.

  python cdc_matrix.py <out-dir> --engine pg|pgmes|mysql|mssql|oracle [--nodes ...] [--kinds ...] [--collector go|dbz|intake]

--collector dbz runs the Debezium Engine counterpart (experiments/cdc/dbz, PostgreSQL only) under the
same scenarios, writer and verifier (docs/CDC-DEBEZIUM-COMPARISON-PLAN-20261027.md). --collector intake runs the
vertical slice collector (src/intake-pg) on the MES source (--engine pgmes, engine_pgmes.py). For PostgreSQL
every run also samples the ACK invariant about once per second: the slot's confirmed_flush_lsn must never
be ahead of the position the sink has committed (sink_cursor.resume); one violation fails the run. Samples
taken while a GAP is open (recorded, resync not yet committed) are counted apart and not judged.
"""
import argparse, json, os, random, subprocess, sys, threading, time
from pathlib import Path

BIN = Path(os.environ.get('VERDANDI_CDC_BIN') or Path(sys.argv[0]).resolve().parent / 'verdandi-cdc.exe')
DBZ = Path(__file__).resolve().parent / 'dbz' / 'target'
INTAKE = Path(__file__).resolve().parents[2] / 'src' / 'intake-pg'


def java_exe():
    """The JDK's own java.exe. The PATH entry on Windows is often a launcher stub that starts the JVM as a
    child process, so killing it would leave a second collector running."""
    if os.environ.get('VERDANDI_JAVA'):
        return os.environ['VERDANDI_JAVA']
    out = subprocess.run(['java', '-XshowSettings:properties', '-version'], capture_output=True, text=True).stderr
    home = next(l.split('=', 1)[1].strip() for l in out.splitlines() if l.strip().startswith('java.home'))
    return str(Path(home) / 'bin' / ('java.exe' if os.name == 'nt' else 'java'))


COLLECTOR = 'go'
JAVA_OPTS = os.environ.get('VERDANDI_DBZ_JAVA_OPTS', '').split()  # e.g. -Xmx256m; recorded in each result
PW = 'verdandi-cdc-only'  # local test fixture, not a production credential
SINK = f'postgres://postgres:{PW}@127.0.0.1:58112/verdandisink'


def sink_dsn(engine):
    # One sink database per engine so engines can be tested side by side.
    return f'postgres://postgres:{PW}@127.0.0.1:58112/{engine.sink_db}'
ALL_KINDS = 'hard_kill,before_sink_commit,after_sink_commit_before_ack,redeliver,stall_gap,resync_crash'


def sh(*cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()


def psql(container, db, sql):
    return sh('docker', 'exec', container, 'psql', '-U', 'postgres', '-d', db, '-tAc', sql)


class PG:
    """PostgreSQL 16 logical decoding from the primary or the physical standby."""
    name, nodes, sink_db = 'pg', {'primary': 58110, 'standby': 58111}, 'verdandisink'
    writer_dsn = verify_dsn = f'postgres://postgres:{PW}@127.0.0.1:58110/verdandicdc'

    def capture_cmd(self, node, slot, sink):
        port = self.nodes[node]
        return ['capture-pg', f'postgres://repl:{PW}@127.0.0.1:{port}/verdandicdc?replication=database',
                f'postgres://postgres:{PW}@127.0.0.1:{port}/verdandicdc', sink, slot, '0']

    def reset(self, node, slot):
        # A collector left running by an earlier run would hold its slot and write into the shared sink.
        for n in self.nodes:
            held = psql('verdandi-cdc-' + n, 'verdandicdc', "SELECT string_agg(slot_name, ',') FROM pg_replication_slots WHERE active AND slot_type='logical'")
            if held:
                raise RuntimeError(f'{n}: slots still in use by another collector: {held}')
        self.cleanup(node, slot)

    def nudge(self, node):
        # A logical slot on a standby waits for a running-transactions record from the primary, which an
        # idle primary does not write; a live plant primary always has traffic.
        if node == 'standby':
            psql('verdandi-cdc-primary', 'verdandicdc', 'SELECT pg_log_standby_snapshot()')

    def cleanup(self, node, slot):
        psql('verdandi-cdc-' + node, 'verdandicdc', f"SELECT pg_drop_replication_slot('{slot}') FROM pg_replication_slots WHERE slot_name='{slot}'")

    def ack_sample(self, node, slot):
        """(slot confirmed_flush_lsn, sink-committed resume LSN) as integers; the slot is read first, so a
        cursor that advances in between can only hide a violation, never invent one. 'open_gap' while the
        sink's latest coverage record is GAP: the replacement slot starts at its consistent point, ahead of
        the old cursor, until the resync snapshot commits (seen with both collectors in the smoke runs)."""
        if psql('verdandi-cdc-sink', self.sink_db,
                f"SELECT state FROM sink_coverage WHERE slot='{slot}' ORDER BY seq DESC LIMIT 1") == 'GAP':
            return 'open_gap'
        slot_lsn = psql('verdandi-cdc-' + node, 'verdandicdc', f"SELECT confirmed_flush_lsn FROM pg_replication_slots WHERE slot_name='{slot}'")
        resume = psql('verdandi-cdc-sink', self.sink_db, f"SELECT resume FROM sink_cursor WHERE slot='{slot}'")
        if not slot_lsn or not resume or '/' not in resume:
            return None
        lsn = lambda s: (int(s.split('/')[0], 16) << 32) + int(s.split('/')[1], 16)
        return lsn(slot_lsn), lsn(resume)

    def lag(self, node, slot):
        head = 'pg_current_wal_lsn()' if node == 'primary' else 'pg_last_wal_replay_lsn()'
        v = psql('verdandi-cdc-' + node, 'verdandicdc', f"SELECT pg_wal_lsn_diff({head},confirmed_flush_lsn) FROM pg_replication_slots WHERE slot_name='{slot}'")
        try:
            return float(v)
        except ValueError:
            return None

    def stall_until_lost(self, node, slot, lags):
        # The slot retains WAL until max_slot_wal_keep_size invalidates it at a checkpoint.
        container = 'verdandi-cdc-' + node
        cap_mb = int(psql(container, 'verdandicdc', "SELECT setting FROM pg_settings WHERE name='max_slot_wal_keep_size'"))
        t0, status, trail = time.time(), None, []
        while time.time() - t0 < 300:
            psql('verdandi-cdc-primary', 'verdandicdc', "INSERT INTO wal_filler SELECT g, repeat(md5(g::text), 30) FROM generate_series(1,20000) g")
            psql('verdandi-cdc-primary', 'verdandicdc', 'CHECKPOINT')
            time.sleep(1)
            psql(container, 'verdandicdc', 'CHECKPOINT')  # a restartpoint on the standby
            lag = self.lag(node, slot)
            lags.append(lag)
            trail.append(None if lag is None else round(lag / 2**20, 1))
            status = psql(container, 'verdandicdc', f"SELECT wal_status FROM pg_replication_slots WHERE slot_name='{slot}'")
            if status == 'lost':
                break
        psql('verdandi-cdc-primary', 'verdandicdc', 'TRUNCATE wal_filler')
        return {'retention_status': status, 'seconds_to_lost': time.time() - t0, 'cap_mb': cap_mb, 'retained_mib_trail': trail}


ENGINES = {'pg': PG}


def verify(engine, slot):
    out = subprocess.run([str(BIN), 'verify', engine.name, engine.verify_dsn, sink_dsn(engine), slot], capture_output=True, text=True)
    lines = out.stdout.strip().splitlines()
    if not lines:
        raise RuntimeError(f'verify failed: {out.stderr[-1500:]}')
    return json.loads(lines[-1])


def run(engine, out, name, node, kind, writer_s, rate, kills, seed):
    rng = random.Random(seed)
    slot = f'm_{name}'.replace('-', '_')
    engine.reset(node, slot)
    if not psql('verdandi-cdc-sink', 'postgres', f"SELECT 1 FROM pg_database WHERE datname='{engine.sink_db}'"):
        psql('verdandi-cdc-sink', 'postgres', f'CREATE DATABASE {engine.sink_db}')
    psql('verdandi-cdc-sink', engine.sink_db, 'DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage, sink_approval, raw_changes, state_rows')
    logpath = out / f'{name}.capture.jsonl'
    log = logpath.open('w')
    err = (out / f'{name}.capture.err').open('w')
    events = {'starts': 0, 'kills': 0, 'fault_exits': 0, 'panics': 0}
    point = 'after_sink_commit_before_ack' if kind == 'redeliver' else kind

    def start(env_fault=None):
        env = dict(os.environ)
        env.pop('VERDANDI_CDC_FAULT', None)
        if env_fault:
            env['VERDANDI_CDC_FAULT'] = env_fault
        if kind == 'redeliver':
            env['VERDANDI_CDC_START'] = 'slot'
        events['starts'] += 1
        cmd = engine.capture_cmd(node, slot, sink_dsn(engine))
        if COLLECTOR == 'dbz':
            env['VERDANDI_DBZ_STATE'] = str(out / 'dbz-state')
            cmd = [JAVA, *JAVA_OPTS, '-cp', f'{DBZ / "classes"};{DBZ / "lib" / "*"}', 'verdandi.dbz.Main'] + cmd[1:]
        elif COLLECTOR == 'intake':
            env['VERDANDI_DBZ_STATE'] = str(out / 'dbz-state')
            env.setdefault('VERDANDI_INTAKE_CONFIG', str(INTAKE / 'mes.properties'))
            t = INTAKE / 'target'
            cmd = [JAVA, *JAVA_OPTS, '-cp', f'{t / "classes"};{t / "lib" / "*"}', 'verdandi.intake.Main'] + cmd[1:]
        else:
            cmd = [str(BIN)] + cmd
        return subprocess.Popen(cmd, stdout=log, stderr=err, env=env)

    # Initial snapshot before the writer starts so every audited transaction must stream.
    p = start()
    t0 = time.time()
    while '"capture_started"' not in logpath.read_text():
        if p.poll() is not None or time.time() - t0 > 900:
            p.kill()
            p.wait()
            raise RuntimeError(f'{name}: initial sync did not finish; see {name}.capture.err')
        if hasattr(engine, 'nudge'):
            engine.nudge(node)
        time.sleep(2)
    slot_ready_s = time.time() - t0
    w = subprocess.Popen([str(BIN), 'writer', engine.name, engine.writer_dsn, str(writer_s), str(rate), '5', str(seed)],
                         stdout=subprocess.PIPE, text=True)
    end = time.time() + writer_s
    lags, gap = [], None
    ack = {'samples': 0, 'violations': 0, 'worst_ahead_bytes': 0, 'skipped_open_gap': 0}

    def sample_ack():
        s = engine.ack_sample(node, slot) if hasattr(engine, 'ack_sample') else None
        if s == 'open_gap':
            ack['skipped_open_gap'] += 1
        elif s:
            ack['samples'] += 1
            if s[0] > s[1]:
                ack['violations'] += 1
                ack['worst_ahead_bytes'] = max(ack['worst_ahead_bytes'], s[0] - s[1])

    sampling = threading.Event()

    def ack_sampler():  # about once per second for the whole run, independent of the fault loop
        while not sampling.wait(1.0):
            try:
                sample_ack()
            except Exception:
                pass

    sampler = threading.Thread(target=ack_sampler, daemon=True)
    sampler.start()
    while time.time() < end:
        if kind == 'hard_kill' and events['kills'] < kills:
            time.sleep(rng.uniform(3, writer_s / kills))
            if p.poll() is None:
                p.kill()
                p.wait()
                events['kills'] += 1
            p = start()
        elif kind in ('stall_gap', 'resync_crash') and gap is None:
            time.sleep(5)
            p.kill()
            p.wait()
            gap = engine.stall_until_lost(node, slot, lags)
            # resync_crash: the first restart dies after the gap resync is written, before its sink commit.
            p = start('during_resync:1' if kind == 'resync_crash' else None)
        elif kind in ('before_sink_commit', 'after_sink_commit_before_ack', 'redeliver') and events['fault_exits'] < kills:
            if p.poll() is not None:
                if p.returncode == 77:
                    events['fault_exits'] += 1
                else:
                    events['panics'] += 1
                p = start(f'{point}:{rng.randint(20, 120)}' if events['fault_exits'] < kills else None)
            elif events['starts'] == 1:
                p.kill()
                p.wait()
                p = start(f'{point}:{rng.randint(20, 120)}')
            time.sleep(.2)
        else:
            if p.poll() is not None:
                if p.returncode == 77:
                    events['fault_exits'] += 1
                else:
                    events['panics'] += 1
                p = start()
            time.sleep(.5)
        lags.append(engine.lag(node, slot))
    writer_result = json.loads(w.communicate()[0].strip().splitlines()[-1])
    if p.poll() is not None:
        events['panics'] += p.returncode != 77
        p = start()
    # Catch up: poll the verifier until the sink matches, bounded (standby replay included).
    t1, v = time.time(), None
    while time.time() - t1 < 300:
        time.sleep(3)
        if p.poll() is not None:
            events['panics'] += 1
            p = start()
        v = verify(engine, slot)
        if v['state_equal'] and v['audit_txns_not_in_stream'] == 0:
            break
    catch_up_s = time.time() - t1
    sampling.set()
    sampler.join()
    p.kill()
    p.wait()
    log.close()
    err.close()
    v = verify(engine, slot)
    dups = sum('"duplicate_skipped"' in line for line in logpath.open())
    res = {'engine': engine.name, 'collector': COLLECTOR, 'java_opts': JAVA_OPTS, 'ack': ack, 'name': name, 'node': node, 'kind': kind, 'slot_ready_seconds': slot_ready_s,
           'catch_up_seconds': catch_up_s, 'writer': writer_result, 'gap': gap, 'events': events, 'duplicates_skipped': dups,
           'max_lag_bytes': max([x for x in lags if x is not None], default=None), 'verify': v,
           'pass': v['state_equal'] and v['audit_txns_not_in_stream'] == 0 and v['audit_txns'] > 0 and
                   (v['gaps'] >= 1 and v['gap_resynced'] >= 1 if kind in ('stall_gap', 'resync_crash') else v['gaps'] == 0) and
                   (events['fault_exits'] >= 1 if kind == 'resync_crash' else True) and
                   (dups > 0 if kind == 'redeliver' else True) and ack['violations'] == 0}
    print(json.dumps({k: res[k] for k in ['name', 'pass', 'events', 'duplicates_skipped', 'ack']} |
                     {'verify': {k: v[k] for k in ['state_equal', 'audit_txns', 'audit_txns_not_in_stream', 'missing', 'extra', 'differ', 'gaps', 'gap_resynced']}}), flush=True)
    engine.cleanup(node, slot)
    return res


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    for module in ('engine_mysql', 'engine_mssql', 'engine_oracle', 'engine_pgmes'):
        try:
            m = __import__(module)
        except ModuleNotFoundError:
            continue
        ENGINES[m.ENGINE.name] = m.ENGINE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--engine', default='pg')
    ap.add_argument('--writer-seconds', type=int, default=120)
    ap.add_argument('--rate', type=float, default=50)
    ap.add_argument('--kills', type=int, default=10)
    ap.add_argument('--nodes', default=None)
    ap.add_argument('--kinds', default=ALL_KINDS)
    ap.add_argument('--collector', choices=('go', 'dbz', 'intake'), default='go')
    a = ap.parse_args()
    COLLECTOR = a.collector
    JAVA = java_exe() if COLLECTOR in ('dbz', 'intake') else None
    if COLLECTOR == 'dbz' and a.engine != 'pg':
        sys.exit('--collector dbz supports PostgreSQL only')
    if (COLLECTOR == 'intake') != (a.engine == 'pgmes'):
        sys.exit('--engine pgmes runs with --collector intake only, and the other way round')
    engine = ENGINES[a.engine]()
    out = Path(a.out)
    out.mkdir(parents=True)
    results, seed = [], 1
    for node in (a.nodes.split(',') if a.nodes else list(engine.nodes)):
        for kind in a.kinds.split(','):
            results.append(run(engine, out, f'{engine.name}-{node}-{kind}', node, kind, a.writer_seconds, a.rate, a.kills, seed))
            seed += 1
            (out / 'results.json').write_text(json.dumps(results, indent=2))
    print('MATRIX', json.dumps({r['name']: r['pass'] for r in results}), flush=True)
