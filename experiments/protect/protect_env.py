"""Source-protection test environment (plan v2 / v2.1), PostgreSQL first.

  python protect_env.py up | down | status | condition C0|C1
  python protect_env.py collector-start C2|C3 OUT | collector-stop | between-blocks
  python protect_env.py force-resync OUT | pause SECONDS | sampler-start OUT | sampler-stop
  python protect_env.py sham-start TRACE OUT        (C2s replay of a C2 sink trace)
  python protect_env.py reconciler-account | reconciler-start OUT | reconciler-stop OUT

Separate from the CDC correctness harness (experiments/cdc), whose containers and results
stay unchanged. Rules from the plan:
- CPU placement with --cpuset-cpus only, never --cpus (CFS quota adds artificial stalls).
- Image digests pinned.
- Settings that conditions toggle (wal_level, max_slot_wal_keep_size) are NOT postgres -c
  options: a command-line option silently overrides ALTER SYSTEM (seen 2026-10-20).
- The standby runs in every condition, C0 included.
- The sink keeps its data directory on a fixed-size tmpfs with synchronous_commit=off, so
  sink fsyncs do not contend with the source on the shared VHD.
- cdc_src is preloaded with a fixed id space; the load generator keeps its size constant.
"""
import argparse, json, os, subprocess, sys, time

NET = 'verdandi-prot'
PG_IMAGE = 'postgres:16@sha256:f1c3376c26f2609ab9f29f71f824103fe2fcd8ee0346485cb6122a4f93df6f94'
PW = 'verdandi-prot-only'  # local test fixture
ROWS = 1_000_000  # [제안값] preloaded ids; rows of about 200 bytes
CPUSET = {'source': '2,3', 'replica': '4,5', 'collector': '6', 'sink': '7', 'load': '8,9'}  # [제안값]
NODES = {
    'primary': {'name': 'verdandi-prot-pg-primary', 'port': 58210, 'cpus': CPUSET['source'], 'mem': '2g'},
    'standby': {'name': 'verdandi-prot-pg-standby', 'port': 58211, 'cpus': CPUSET['replica'], 'mem': '2g'},
    'sink': {'name': 'verdandi-prot-sink', 'port': 58212, 'cpus': CPUSET['sink'], 'mem': '3g'},
}
SINK_TMPFS_BYTES = 2 * 1024**3  # [제안값: 2GB]
RUNTIME = 'D:/Eidos-Reference-Archive/working/runtime/protect'  # bin/verdandi-cdc, bin/verdandi-load, run outputs
COLLECTOR, SAMPLER, LOAD = 'verdandi-prot-collector', 'verdandi-prot-sampler', 'verdandi-prot-load'
RECONCILER = 'verdandi-prot-reconciler'  # reconciler source-only mode (docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md)
RECONCILE_BIN = f'{RUNTIME}/reconcile'  # verdandi-cdc with reconcile-source; bin/ stays the frozen v3.5 build
RECONCILE_ROLE = 'verdandi_reconcile'
RECONCILE_COLUMNS = 'public.cdc_src.id,public.cdc_src.val,public.cdc_src.note,public.cdc_src.ver'
RECONCILE_ENV = {'VERDANDI_RECONCILE_CHUNK': '5000', 'VERDANDI_RECONCILE_GAP_MS': '200', 'VERDANDI_RECONCILE_TIMEOUT_MS': '2000',
                 'VERDANDI_ALLOW_UNBUDGETED': '1'}  # plan main; reconcile_protect.py sets its plan's (PLANS)
# Unregistered shakedown sweeps only (reconcile_sweep.py): VERDANDI_PROT_RECONCILE_ENV replaces the settings above;
# reconcile_protect.py refuses it for registered runs.
if os.environ.get('VERDANDI_PROT_RECONCILE_ENV'):
    RECONCILE_ENV = json.loads(os.environ['VERDANDI_PROT_RECONCILE_ENV'])
SAMPLER_CPUS = '10'  # [제안값] outside every measured cpuset
SLOT = 'prot'  # one logical slot name for C2 (on the primary) and C3 (on the standby)
SINK_DSN = f'postgres://postgres:{PW}@verdandi-prot-sink:5432/verdandisink'
# Statistics the sampler reads over one persistent session per node. LSNs, intervals and
# numerics are cast to text so the JSON keeps exact values.
LSN_NOW = 'CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END'
SAMPLE_QUERIES = {
    'wal': 'SELECT wal_records, wal_fpi, wal_bytes::text, wal_buffers_full, wal_write, wal_sync, wal_write_time, '
           'wal_sync_time FROM pg_stat_wal',
    'io': 'SELECT backend_type, object, context, reads, read_time, writes, write_time, writebacks, extends, fsyncs, '
          'fsync_time, hits, evictions FROM pg_stat_io WHERE coalesce(reads,0)+coalesce(writes,0)+coalesce(extends,0)'
          '+coalesce(fsyncs,0)+coalesce(hits,0) > 0',
    'bgwriter': 'SELECT checkpoints_timed, checkpoints_req, checkpoint_write_time, checkpoint_sync_time, '
                'buffers_checkpoint, buffers_clean, maxwritten_clean, buffers_backend, buffers_backend_fsync, '
                'buffers_alloc FROM pg_stat_bgwriter',
    'slots': 'SELECT slot_name, slot_type, active, restart_lsn::text, confirmed_flush_lsn::text, catalog_xmin::text, '
             f'xmin::text, wal_status, safe_wal_size, pg_wal_lsn_diff({LSN_NOW}, restart_lsn)::bigint AS retained_bytes '
             'FROM pg_replication_slots',
    'slot_stats': 'SELECT slot_name, spill_txns, spill_count, spill_bytes, stream_txns, stream_bytes, total_txns, '
                  'total_bytes FROM pg_stat_replication_slots',
    'replication': 'SELECT application_name, state, sent_lsn::text, write_lsn::text, flush_lsn::text, replay_lsn::text, '
                   'write_lag::text, flush_lag::text, replay_lag::text FROM pg_stat_replication',
    'tables': 'SELECT relname, n_live_tup, n_dead_tup, n_tup_ins, n_tup_upd, n_tup_hot_upd, n_tup_del, autovacuum_count, '
              "autoanalyze_count, last_autovacuum::text FROM pg_stat_user_tables WHERE relname IN ('cdc_src','cdc_audit')",
    'database': 'SELECT xact_commit, xact_rollback, deadlocks, conflicts, temp_bytes, blks_read, blks_hit, '
                "age(datfrozenxid) AS xid_age FROM pg_stat_database JOIN pg_database USING (datname) WHERE datname = 'verdandicdc'",
    'conflicts': 'SELECT confl_tablespace, confl_lock, confl_snapshot, confl_bufferpin, confl_deadlock, '
                 "confl_active_logicalslot FROM pg_stat_database_conflicts WHERE datname = 'verdandicdc'",
    'waldir': 'SELECT count(*) AS files, sum(size)::bigint AS bytes FROM pg_ls_waldir()',
    'position': f'SELECT pg_is_in_recovery() AS recovery, ({LSN_NOW})::text AS lsn, '
                'extract(epoch FROM now() - pg_last_xact_replay_timestamp())::float8 AS replay_age_s',
    'vacuum': 'SELECT relid::regclass::text AS rel, phase, heap_blks_total, heap_blks_scanned, heap_blks_vacuumed '
              'FROM pg_stat_progress_vacuum',
}
# Wait-event snapshots on the fast period; the sampler's own session is excluded.
SAMPLE_FAST = {
    'waits': 'SELECT backend_type, state, wait_event_type, wait_event, count(*) AS n FROM pg_stat_activity '
             'WHERE pid <> pg_backend_pid() GROUP BY 1, 2, 3, 4',
}
# Fixed for every condition; recorded by status(). Toggled settings live in postgresql.auto.conf.
STATIC = ['max_wal_senders=10', 'max_replication_slots=10', 'hot_standby=on', 'track_io_timing=on',
          'track_wal_io_timing=on', 'checkpoint_timeout=5min', 'max_wal_size=1GB', 'shared_buffers=256MB',
          'synchronous_commit=on']
INIT = f"""
echo "host replication all all scram-sha-256" >> "$PGDATA/pg_hba.conf"
psql -v ON_ERROR_STOP=1 -U postgres -d verdandicdc <<'SQL'
ALTER SYSTEM SET wal_level = 'replica';
ALTER SYSTEM SET max_slot_wal_keep_size = '2GB';
CREATE ROLE repl WITH LOGIN REPLICATION PASSWORD '{PW}';
CREATE TABLE cdc_src(id bigint PRIMARY KEY, val bigint NOT NULL, note text NOT NULL, ver bigint NOT NULL);
INSERT INTO cdc_src SELECT g, (g::bigint * 7919) % 1000000007, 'p' || lpad(g::text, 190, '0'), 1 FROM generate_series(1, {ROWS}) g;
CREATE TABLE cdc_audit(token text PRIMARY KEY, ops int NOT NULL, created timestamptz NOT NULL DEFAULT now());
GRANT SELECT ON cdc_src, cdc_audit TO repl;
CREATE PUBLICATION verdandi_pub FOR TABLE cdc_src, cdc_audit;
VACUUM ANALYZE cdc_src;
SQL
"""


def sh(*cmd, check=True):
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def exists(name):
    return sh('docker', 'inspect', name, check=False).returncode == 0


def psql(node, sql, db='verdandicdc', check=True):
    r = sh('docker', 'exec', NODES[node]['name'], 'psql', '-U', 'postgres', '-d', db, '-tAc', sql, check=False)
    if check and r.returncode:
        raise RuntimeError(f"{node}: {r.stderr.strip()}")
    return r.stdout.strip()


def wait(node, sql='SELECT 1', db='verdandicdc', timeout=600):
    end = time.time() + timeout
    while time.time() < end:
        r = sh('docker', 'exec', NODES[node]['name'], 'psql', '-U', 'postgres', '-d', db, '-tAc', sql, check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
        time.sleep(2)
    raise RuntimeError(f'{node} not ready: {sql}')


def run(node, *extra):
    n = NODES[node]
    sh('docker', 'run', '-d', '--name', n['name'], '--network', NET, '-p', f"127.0.0.1:{n['port']}:5432",
       '--cpuset-cpus', n['cpus'], '--memory', n['mem'], '--memory-swap', n['mem'], *extra)


def up():
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    p = NODES['primary']
    if not exists(p['name']):
        sh('docker', 'volume', 'create', p['name'] + '-data')
        run('primary', '-e', f'POSTGRES_PASSWORD={PW}', '-e', 'POSTGRES_DB=verdandicdc',
            '-v', p['name'] + '-data:/var/lib/postgresql/data', PG_IMAGE, 'bash', '-c',
            f"mkdir -p /docker-entrypoint-initdb.d && cat > /docker-entrypoint-initdb.d/10-prot.sh <<'EOF'\n{INIT}\nEOF\n"
            'exec docker-entrypoint.sh postgres ' + ' '.join('-c ' + s for s in STATIC))
    wait('primary', "SELECT 1 FROM pg_publication WHERE pubname='verdandi_pub'")
    s = NODES['standby']
    if not exists(s['name']):
        sh('docker', 'volume', 'create', s['name'] + '-data')
        boot = ('set -e; if [ ! -s "$PGDATA/PG_VERSION" ]; then '
                f"gosu postgres pg_basebackup -h {p['name']} -U repl -D \"$PGDATA\" -R -X stream -C -S standby1; fi; "
                'chmod 700 "$PGDATA"; exec gosu postgres postgres -c hot_standby_feedback=on -c wal_level=logical '
                + ' '.join('-c ' + x for x in STATIC))
        run('standby', '-e', f'PGPASSWORD={PW}', '-e', 'PGDATA=/var/lib/postgresql/data/pgdata',
            '-v', s['name'] + '-data:/var/lib/postgresql/data', PG_IMAGE, 'bash', '-c', boot)
    wait('standby', 'SELECT pg_is_in_recovery()')
    sink_up()
    status()


def sink_up():
    """The network and the engine-neutral sink, shared by every engine's protection environment."""
    if sh('docker', 'network', 'inspect', NET, check=False).returncode:
        sh('docker', 'network', 'create', NET)
    k = NODES['sink']
    if not exists(k['name']):
        run('sink', '-e', f'POSTGRES_PASSWORD={PW}', '-e', 'POSTGRES_DB=verdandisink',
            '--mount', f'type=tmpfs,destination=/var/lib/postgresql/data,tmpfs-size={SINK_TMPFS_BYTES}',
            PG_IMAGE, 'postgres', '-c', 'synchronous_commit=off', '-c', 'shared_buffers=256MB')
    elif sh('docker', 'inspect', '-f', '{{.State.Running}}', k['name']).stdout.strip() != 'true':
        sh('docker', 'start', k['name'])
    wait('sink', db='verdandisink')


def down():
    for n in NODES.values():
        sh('docker', 'rm', '-f', '-v', n['name'], check=False)
        sh('docker', 'volume', 'rm', n['name'] + '-data', check=False)
    sh('docker', 'network', 'rm', NET, check=False)


def settings(node):
    return json.loads(psql(node, "SELECT json_object_agg(name, setting||' ['||source||']') FROM pg_settings "
                                 "WHERE name IN ('wal_level','max_slot_wal_keep_size','hot_standby_feedback','track_io_timing',"
                                 "'track_wal_io_timing','checkpoint_timeout','max_wal_size','shared_buffers','synchronous_commit')"))


def status():
    out = {}
    for node, n in NODES.items():
        if not exists(n['name']):
            continue
        info = json.loads(sh('docker', 'inspect', n['name']).stdout)[0]
        db = 'verdandisink' if node == 'sink' else 'verdandicdc'
        out[node] = {'cpuset': info['HostConfig']['CpusetCpus'], 'nano_cpus': info['HostConfig']['NanoCpus'],
                     'memory': info['HostConfig']['Memory'], 'image': info['Config']['Image'],
                     'settings': settings(node) if node != 'sink' else psql(node, 'SHOW synchronous_commit', db=db)}
        if node == 'primary':
            out[node]['rows'] = psql(node, 'SELECT count(*) FROM cdc_src')
            out[node]['slots'] = psql(node, "SELECT coalesce(string_agg(slot_name||':'||slot_type, ','), '') FROM pg_replication_slots")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return out


def condition(name):
    """C0: wal_level=replica; C1: wal_level=logical (no logical slot). Both restart the
    primary so the two conditions get the same restart and warm-up (plan v2 §5.2)."""
    level = {'C0': 'replica', 'C1': 'logical'}[name]
    for node in ('primary', 'standby'):
        logical = psql(node, "SELECT count(*) FROM pg_replication_slots WHERE slot_type='logical'")
        if logical != '0':
            raise RuntimeError(f'{node} still has logical slots; drop them before {name} (lowering wal_level invalidates them)')
    psql('primary', f"ALTER SYSTEM SET wal_level = '{level}'")
    # 60 s for the shutdown checkpoint: the 10 s default can SIGKILL it and force crash recovery,
    # a hidden difference between restart-pair blocks (review round 3).
    sh('docker', 'restart', '-t', '60', NODES['primary']['name'])
    got = wait('primary', 'SHOW wal_level')
    if got != level:
        raise RuntimeError(f'wal_level is {got}, expected {level}')
    wait('standby', 'SELECT pg_is_in_recovery()')
    print(json.dumps({'condition': name, 'wal_level': got}))


def cid(name):
    r = sh('docker', 'inspect', '-f', '{{.Id}}', name, check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def host_path(out):
    """A bare run name is taken relative to RUNTIME."""
    return out if ('/' in out or '\\' in out) else f'{RUNTIME}/{out}'


def write_containers(out, nodes=None):
    """Name -> id of every protection container that exists now; the sampler re-reads it.
    nodes: the engine's {role: {'name': ...}} (default PostgreSQL); the sink is always included."""
    names = {k: n['name'] for k, n in (nodes or NODES).items()} | {'sink': NODES['sink']['name'],
                                                                   'collector': COLLECTOR, 'load': LOAD,
                                                                   'reconciler': RECONCILER}
    ids = {k: i for k, v in names.items() if (i := cid(v))}
    with open(f'{host_path(out)}/containers.json', 'w') as f:
        json.dump(ids, f)


def event(**kw):
    """Harness events on the host wall clock; monotonic stamps come from the tools themselves."""
    print(json.dumps({'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), **kw}), flush=True)


def sampler_start(out, targets=None, nodes=None):
    """targets: the sampler's per-node {name, driver, dsn, queries, fast}; default PostgreSQL."""
    out = host_path(out)
    os.makedirs(out, exist_ok=True)
    write_containers(out, nodes)
    if targets is None:
        targets = [{'name': node, 'driver': 'pgx', 'queries': SAMPLE_QUERIES, 'fast': SAMPLE_FAST,
                    'dsn': f"postgres://postgres:{PW}@{NODES[node]['name']}:5432/verdandicdc"}
                   for node in ('primary', 'standby')]
    cfg = {'period': 5_000_000_000, 'fast_period': 1_000_000_000,  # [제안값: 5s, 대기 이벤트 1s]
           'targets': targets, 'containers_file': '/out/containers.json', 'cgroup_root': '/hostcg', 'out': '/out'}
    with open(f'{out}/sample.json', 'w') as f:
        json.dump(cfg, f, indent=1)
    sh('docker', 'rm', '-f', SAMPLER, check=False)
    sh('docker', 'run', '-d', '--name', SAMPLER, '--network', NET, '--cpuset-cpus', SAMPLER_CPUS,
       '--memory', '256m', '--memory-swap', '256m', '-v', f'{RUNTIME}/bin:/app:ro', '-v', f'{out}:/out',
       '-v', '/sys/fs/cgroup:/hostcg:ro', '--entrypoint', '/app/verdandi-load', PG_IMAGE,
       '-mode', 'sample', '-config', '/out/sample.json')
    event(action='sampler_start', out=out)


def sampler_stop():
    sh('docker', 'stop', '-t', '15', SAMPLER, check=False)  # SIGTERM: the sampler closes its gzip stream
    sh('docker', 'rm', SAMPLER, check=False)
    event(action='sampler_stop')


def collector_start(cond, out, timeout=900, trace=False):
    """C2 decodes on the primary, C3 on the standby, with the same slot name and sink, so the two
    differ only in where decoding runs. Returns once streaming has started (initial sync included)."""
    node = {'C2': 'primary', 'C3': 'standby'}[cond]
    host = NODES[node]['name']
    out = host_path(out)
    t0 = time.time()
    sh('docker', 'rm', '-f', COLLECTOR, check=False)
    sh('docker', 'run', '-d', '--name', COLLECTOR, '--network', NET, '--cpuset-cpus', CPUSET['collector'],
       '--memory', '1g', '--memory-swap', '1g', '-e', f'VERDANDI_CDC_LAGLOG=/out/lag-{cond}.csv',
       *(['-e', f'VERDANDI_CDC_TRACE=/out/trace-{cond}.jsonl'] if trace else []),
       '-v', f'{RUNTIME}/bin:/app:ro', '-v', f'{out}:/out', '--entrypoint', '/app/verdandi-cdc', PG_IMAGE,
       'capture-pg', f'postgres://repl:{PW}@{host}:5432/verdandicdc?replication=database',
       f'postgres://postgres:{PW}@{host}:5432/verdandicdc', SINK_DSN, SLOT, '0')
    write_containers(out)
    while time.time() < t0 + timeout:
        logs = sh('docker', 'logs', COLLECTOR, check=False)
        if '"capture_started"' in logs.stdout + logs.stderr:
            took = time.time() - t0
            event(action='collector_started', condition=cond, node=node, seconds=round(took, 1))
            return took
        if sh('docker', 'inspect', '-f', '{{.State.Running}}', COLLECTOR).stdout.strip() != 'true':
            raise RuntimeError(f'collector exited: {(logs.stdout + logs.stderr)[-2000:]}')
        if node == 'standby':
            # A slot on a standby waits for a running-transactions record from the primary; on an idle
            # primary (right after the reset, before the load starts) none may come. PG16 logs one on demand.
            psql('primary', 'SELECT pg_log_standby_snapshot()', check=False)
        time.sleep(1)
    raise RuntimeError('collector did not start streaming in time')


def sham_start(trace, out, origin_ns=None):
    """C2s (plan v2.1 §8): replay a recorded C2 sink trace from the collector's cpuset, through the
    same sink code, without any source connection. The sink must be empty (between_blocks)."""
    out = host_path(out)
    sh('docker', 'rm', '-f', COLLECTOR, check=False)
    sh('docker', 'run', '-d', '--name', COLLECTOR, '--network', NET, '--cpuset-cpus', CPUSET['collector'],
       '--memory', '1g', '--memory-swap', '1g', '-e', 'VERDANDI_CDC_LAGLOG=/out/lag-C2s.csv', '-e', f'VERDANDI_REPLAY_SEED_ROWS={ROWS}',
       *(['-e', f'VERDANDI_REPLAY_ORIGIN_NS={origin_ns}', '-e', 'VERDANDI_REPLAY_START_FILE=/out/replay-start'] if origin_ns else []),
       '-v', f'{RUNTIME}/bin:/app:ro', '-v', f'{out}:/out', '-v', f'{host_path(trace)}:/trace.jsonl:ro',
       '--entrypoint', '/app/verdandi-cdc', PG_IMAGE, 'replay', '/trace.jsonl', SINK_DSN, SLOT)
    write_containers(out)
    event(action='sham_started', trace=trace)


def drop_slots():
    for node in ('primary', 'standby'):
        active = f"SELECT count(*) FROM pg_replication_slots WHERE slot_name='{SLOT}' AND active"
        end = time.time() + 60
        while psql(node, active) != '0':  # the walsender exits shortly after its client is gone
            if time.time() > end:
                raise RuntimeError(f'{node}: slot {SLOT} still active')
            time.sleep(1)
        psql(node, f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name='{SLOT}'")


def collector_stop(drop=True):
    sh('docker', 'rm', '-f', COLLECTOR, check=False)
    if drop:
        drop_slots()
    event(action='collector_stop', slot_dropped=drop)


def collector_run(cmd, out, lag_name, env=(), nodes=None, ready='"capture_started"', timeout=900):
    """Start the collector container from the collector cpuset with `cmd` (verdandi-cdc arguments) and
    wait until it logs `ready`. Shared by every engine; returns the seconds to streaming."""
    out = host_path(out)
    t0 = time.time()
    sh('docker', 'rm', '-f', COLLECTOR, check=False)
    sh('docker', 'run', '-d', '--name', COLLECTOR, '--network', NET, '--cpuset-cpus', CPUSET['collector'],
       '--memory', '1g', '--memory-swap', '1g', '-e', f'VERDANDI_CDC_LAGLOG=/out/lag-{lag_name}.csv',
       *[x for e in env for x in ('-e', e)], '-v', f'{RUNTIME}/bin:/app:ro', '-v', f'{out}:/out',
       '--entrypoint', '/app/verdandi-cdc', PG_IMAGE, *cmd)
    write_containers(out, nodes)
    while time.time() < t0 + timeout:
        logs = sh('docker', 'logs', COLLECTOR, check=False)
        if ready in logs.stdout + logs.stderr:
            took = time.time() - t0
            event(action='collector_started', condition=lag_name, seconds=round(took, 1))
            return took
        if sh('docker', 'inspect', '-f', '{{.State.Running}}', COLLECTOR).stdout.strip() != 'true':
            raise RuntimeError(f'collector exited: {(logs.stdout + logs.stderr)[-2000:]}')
        time.sleep(1)
    raise RuntimeError('collector did not start streaming in time')


def sink_reset():
    """Sink contents are not part of the protection verdict (plan v2.1 §3): every block starts empty."""
    psql('sink', 'DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage', db='verdandisink')


def between_blocks():
    """The same reset after every block, whatever its condition: no collector, no slot, empty sink,
    empty cdc_audit; cdc_src keeps its fixed id space. [파일럿에서 확정: cdc_audit 정리 방식]"""
    collector_stop(drop=True)
    sink_reset()
    n = psql('primary', 'SELECT count(*) FROM cdc_audit')
    psql('primary', 'TRUNCATE cdc_audit')
    # Every block starts from the same table and checkpoint state. Pilot P4 saw cdc_src dead tuples
    # grow from 118k to 211k over 30 blocks and a long autovacuum raise block p99 to 0.6-2 s.
    t0 = time.time()
    psql('primary', 'VACUUM (ANALYZE) cdc_src')
    psql('primary', 'CHECKPOINT')
    took = round(time.time() - t0, 1)
    # Replayed on the standby: compare positions, since writers may refill cdc_audit at once.
    lsn = psql('primary', 'SELECT pg_current_wal_lsn()')
    wait('standby', f"SELECT 1 WHERE pg_last_wal_replay_lsn() >= '{lsn}'")
    event(action='between_blocks', audit_rows_removed=int(n), vacuum_checkpoint_s=took)


def force_resync(out, cond='C2'):
    """C4 (plan v2.1 §7): discard the collector's position and rerun the initial-sync path, i.e.
    stop, drop the slot and the sink cursor, restart."""
    t0 = time.time()
    # Keep the first collector's log: its capture_started and any GAP before the resync are evidence
    # the replacement container's log does not have (review round 4).
    # Stopped first, so the saved log is complete up to the container's end (review round 5).
    sh('docker', 'stop', '-t', '10', COLLECTOR, check=False)
    pre = sh('docker', 'logs', COLLECTOR, check=False)
    with open(f'{host_path(out)}/collector-pre-resync.log', 'w') as f:
        f.write(pre.stdout + pre.stderr)
    collector_stop(drop=True)
    psql('sink', f"DELETE FROM sink_cursor WHERE slot='{SLOT}'", db='verdandisink')
    event(action='force_resync_begin')
    took = collector_start(cond, out)
    event(action='force_resync_streaming', seconds=round(time.time() - t0, 1), start_seconds=round(took, 1))


# The reconciler account of docs/SOURCE-DBA-CHECKLIST-PG.md §4, on cdc_src only (cdc_audit is the audit table).
# log_statement=all for this role only: the source's own log is the evidence of which statements it sent.
RECONCILE_ACCOUNT = f"""
DO $$BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RECONCILE_ROLE}') THEN
    CREATE ROLE {RECONCILE_ROLE} LOGIN;
  END IF;
END$$;
ALTER ROLE {RECONCILE_ROLE} LOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS CONNECTION LIMIT 1
  PASSWORD '{PW}';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {RECONCILE_ROLE};
GRANT SELECT ON cdc_src TO {RECONCILE_ROLE};
ALTER ROLE {RECONCILE_ROLE} SET log_statement = 'all';
"""
RECONCILE_ACCOUNT_STATE = (
    "SELECT json_build_object('replication', rolreplication, 'superuser', rolsuper, 'createdb', rolcreatedb, "
    "'createrole', rolcreaterole, 'bypassrls', rolbypassrls, 'connection_limit', rolconnlimit, 'config', rolconfig, "
    "'tables', (SELECT json_agg(table_name || ':' || privilege_type ORDER BY table_name, privilege_type) "
    f"FROM information_schema.role_table_grants WHERE grantee = '{RECONCILE_ROLE}')) "
    f"FROM pg_roles WHERE rolname = '{RECONCILE_ROLE}'")
RECONCILE_ACCOUNT_WANT = {'replication': False, 'superuser': False, 'createdb': False, 'createrole': False,
                          'bypassrls': False, 'connection_limit': 1, 'config': ['log_statement=all'],
                          'tables': ['cdc_src:SELECT']}


def reconciler_account():
    """Creates or re-asserts the reconciler account on the primary (replicated to the standby)."""
    r = sh('docker', 'exec', NODES['primary']['name'], 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'verdandicdc',
           '-c', RECONCILE_ACCOUNT, check=False)
    if r.returncode:
        raise RuntimeError(f'reconciler account: {r.stderr.strip()}')
    state = reconciler_account_state()
    if state != RECONCILE_ACCOUNT_WANT:
        raise RuntimeError(f'reconciler account is {state}')
    print(json.dumps({'reconciler_account': state}))
    return state


def reconciler_account_state():
    v = psql('primary', RECONCILE_ACCOUNT_STATE, check=False)
    return json.loads(v) if v else None


def reconciler_start(out, timeout=120):
    """C2DR: the reconciler's source-only mode on the collector's cpuset, reading the primary over the network
    under its own account. Ready at its reconcile_source_started event; returns the start record."""
    out = host_path(out)
    state = reconciler_account_state()
    if state != RECONCILE_ACCOUNT_WANT:
        raise RuntimeError(f'reconciler account is {state}; run reconciler-account first')
    sh('docker', 'rm', '-f', RECONCILER, check=False)
    t0 = time.time()
    since = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t0 - 5))  # for the source's statement log
    host = NODES['primary']['name']
    sh('docker', 'run', '-d', '--name', RECONCILER, '--network', NET, '--cpuset-cpus', CPUSET['collector'],
       '--memory', '256m', '--memory-swap', '256m', *[x for k, v in RECONCILE_ENV.items() for x in ('-e', f'{k}={v}')],
       '-v', f'{RECONCILE_BIN}:/app:ro', '--entrypoint', '/app/verdandi-cdc', PG_IMAGE,
       'reconcile-source', f'postgres://{RECONCILE_ROLE}:{PW}@{host}:5432/verdandicdc', RECONCILE_COLUMNS, 'primary')
    write_containers(out)
    while time.time() < t0 + timeout:
        logs = sh('docker', 'logs', RECONCILER, check=False)
        if '"reconcile_source_started"' in logs.stdout + logs.stderr:
            took = time.time() - t0
            event(action='reconciler_started', seconds=round(took, 1))
            return {'since': since, 'seconds': round(took, 1), 'account': state, 'settings': RECONCILE_ENV}
        if sh('docker', 'inspect', '-f', '{{.State.Running}}', RECONCILER).stdout.strip() != 'true':
            raise RuntimeError(f'reconciler exited: {(logs.stdout + logs.stderr)[-2000:]}')
        time.sleep(1)
    raise RuntimeError('reconciler did not start in time')


def reconciler_stop(out, since=None):
    """Stops the reconciler and keeps its log (reconciler.log) and the primary's log lines from `since` on
    (reconciler-source.log, the role's logged statements among them). Returns the container state at stop."""
    out = host_path(out)
    if cid(RECONCILER) is None:
        return None
    st = sh('docker', 'inspect', '-f', '{{.State.Running}} {{.State.OOMKilled}} {{.State.ExitCode}}', RECONCILER,
            check=False).stdout.split()
    sh('docker', 'stop', '-t', '5', RECONCILER, check=False)
    until = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 1))
    lg = sh('docker', 'logs', RECONCILER, check=False)
    with open(f'{out}/reconciler.log', 'w') as f:
        f.write(lg.stdout + lg.stderr)
    if since:
        sl = sh('docker', 'logs', '--since', since, '--until', until, NODES['primary']['name'], check=False)
        with open(f'{out}/reconciler-source.log', 'w') as f:
            f.write(sl.stdout + sl.stderr)
    sh('docker', 'rm', '-f', RECONCILER, check=False)
    event(action='reconciler_stop')
    return {'running_at_stop': st[0] == 'true' if st else None,
            'oom_killed': st[1] == 'true' if len(st) > 1 else None,
            'exit_code': int(st[2]) if len(st) > 2 else None}


def pause(seconds):
    """C5: stop the collector container with its slot kept (the source retains WAL), then resume."""
    sh('docker', 'stop', '-t', '0', COLLECTOR)
    event(action='pause_begin', seconds=float(seconds))
    time.sleep(float(seconds))
    sh('docker', 'start', COLLECTOR)
    event(action='pause_end')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = {'up': up, 'down': down, 'status': status, 'condition': condition,
               'collector-start': collector_start, 'collector-stop': collector_stop, 'between-blocks': between_blocks,
               'force-resync': force_resync, 'sham-start': sham_start, 'pause': pause, 'sampler-start': sampler_start, 'sampler-stop': sampler_stop,
               'reconciler-account': reconciler_account, 'reconciler-start': reconciler_start, 'reconciler-stop': reconciler_stop}
    ap.add_argument('action', choices=list(actions))
    ap.add_argument('args', nargs='*')
    a = ap.parse_args()
    actions[a.action](*a.args)
