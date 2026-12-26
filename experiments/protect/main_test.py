"""PostgreSQL main test (plan v3.4): frozen schedule and block runner.

  python main_test.py schedule SEED OUT.json        generate the full schedule (done once, at freeze)
  python main_test.py hash SCHEDULE.json            print the schedule's canonical hash
  python main_test.py run SCHEDULE.json SESSION RUN [--units ID,ID]   run one session (or listed units);
                                                    SESSION >= 6 is a make-up session (v3.4 §6.1)
  python main_test.py shakedown RUN [--c2s]         C3 and restart-pair shakedown, or one full C2+C2s unit

Schedule (v3.4 §4): at 400/s, 16 C1-C0 restart pairs (8 C0-first, 8 C1-first) and 20 multi-condition
sets of C1/C2/C3 followed by C2s in slot 4 (each of the six C1/C2/C3 orders three times, plus C1-C2-C3
and C3-C2-C1, so every condition's mean slot is 2); the 36 units are interleaved in a seeded random
order with one embedded A/A pair after every sixth unit (6 pairs: restart-type and set-type
alternating, orientation three each way); then C4 and C5 events (5 each, alternating); then the
200/s exploratory level (6 pairs and 6 sets, no C2s). Sessions are packed to at most 8 hours with the
block durations measured in the shakedown.

A block (v3.4 §3.2): stop the collector and drop slots; for restart blocks restart the primary into
the block's wal_level (always, also when it is unchanged; any other restart is recorded as
unscheduled); reset; record reset covariates and the condition assertion; enter the condition;
start the sampler and the load (no fixed duration); warm-up; 'measure'; the window; 'stop'; stop
the load with SIGTERM (it drains up to 30 s); for C2/C3 reconcile the source's cdc_audit tokens
against the sink's sink_audit; let the collector flush its logs; save logs.
"""
import argparse, hashlib, itertools, json, os, random, shutil, subprocess, sys, time

import blockstats
import protect_env as pe
from pilot import BASE_LOAD, MARK_PORT, mark

HERE = os.path.dirname(os.path.abspath(__file__))
WARMUP_MIN_S, WINDOW_S = 240, 600  # every condition gets the same minimum warm-up (review round 4)
LAG_CHECK_S = 60  # C2/C3: slot lag sampled over the last minute of each warm-up step
WARMUP_MAX_S = 900  # v2.1 §1: at most 15 minutes of preparation
LAG_BYTES_OK = 16 * 2 ** 20  # slot lag counted as caught up (about 12 s of WAL at 400/s)
DRAIN_S = 60  # capture drain after the load stops
LOG_FLUSH_S = 7  # the collector flushes its lag log and trace on its 5 s status tick when idle
EVENT_BEFORE_S, EVENT_AFTER_S, PAUSE_S = 600, 1200, 600
SESSION_MAX_MIN = 480
MAX_ATTEMPTS = 3  # the first run plus two replacements, per unit and session (v3.4 §6.1)
SESSION_INVALID_SHARE = 0.25
DISK_FREE_MIN = 20e9  # bytes; below this no block starts (safety stop, v3.4 §6.1)
SAMPLER_EDGE_S = 6  # first and last sampler sample at most this far inside 'measure'..'stop' (5 s period)
FROZEN_SCHEDULE_HASH = '066108a425d29048043b20cac35453a32695cc4779b4582536705c943ae18ad5'  # `run` refuses any other schedule
PERMS = [list(p) for p in itertools.permutations(['C1', 'C2', 'C3'])]
# Minutes per unit from the shakedown: about 14.5 min for a C0/C1 block and 15 min for a C2/C3/C2s block
# (reset, entry, 240 s warm-up, 600 s window, drain, reconciliation), plus a 35/45 min event block.
MINUTES = {'pair': 29.0, 'set': 59.5, 'set3': 44.5, 'aa': 29.0, 'C4': 36.0, 'C5': 46.0}
SHORT = os.environ.get('VERDANDI_SHORT') == '1'  # harness self-test only; never for registered runs
if SHORT:
    WARMUP_MIN_S, WINDOW_S, WARMUP_MAX_S, EVENT_BEFORE_S, EVENT_AFTER_S, PAUSE_S = 30, 40, 150, 20, 40, 20
    LAG_CHECK_S = 15


class SafetyStop(Exception):
    """A condition under which no further block may start (not a treatment outcome)."""


# ---------------------------------------------------------------- schedule

def canonical_hash(sched):
    """SHA-256 of the schedule's canonical JSON, independent of line endings and formatting."""
    return hashlib.sha256(json.dumps(sched, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def make_schedule(seed):
    rng = random.Random(seed)

    def pairs(n, rate, prefix):
        orders = [['C0', 'C1']] * (n // 2) + [['C1', 'C0']] * (n // 2)
        rng.shuffle(orders)
        return [{'id': f'{prefix}{i:02d}', 'kind': 'pair', 'rate': rate, 'blocks': o, 'restart': True}
                for i, o in enumerate(orders)]

    def sets(perms, rate, prefix, sham):
        rng.shuffle(perms)
        return [{'id': f'{prefix}{i:02d}', 'kind': 'set' if sham else 'set3', 'rate': rate,
                 'blocks': p + (['C2s'] if sham else []), 'restart': False} for i, p in enumerate(perms)]

    # A/A orientation: which block counts as "B" is fixed here, three pairs each way, so the position
    # effect is noise in the A/A gate rather than a bias it tests (v3.4 §6.5).
    signs = [1, 1, 1, -1, -1, -1]
    rng.shuffle(signs)
    main = pairs(16, 400, 'P') + sets(PERMS * 3 + [['C1', 'C2', 'C3'], ['C3', 'C2', 'C1']], 400, 'S', True)
    rng.shuffle(main)
    units = []
    for i, u in enumerate(main, 1):
        units.append(u)
        if i % 6 == 0:
            k = i // 6 - 1
            kind = 'restart' if k % 2 == 0 else 'set'
            units.append({'id': f'A{k:02d}', 'kind': 'aa', 'aa_type': kind, 'rate': 400, 'blocks': ['C1', 'C1'],
                          'restart': kind == 'restart', 'aa_sign': signs[k]})
    units += [{'id': f'E{i:02d}', 'kind': ev, 'rate': 400, 'blocks': ['C2'], 'restart': False}
              for i, ev in enumerate(['C4', 'C5'] * 5)]
    low = pairs(6, 200, 'p') + sets([list(p) for p in PERMS], 200, 's', False)
    rng.shuffle(low)
    units += low
    sessions, cur, mins = [], [], 0
    for u in units:
        m = MINUTES[u['kind']]
        if cur and mins + m > SESSION_MAX_MIN:
            sessions.append(cur)
            cur, mins = [], 0
        cur.append(u['id'])
        mins += m
    sessions.append(cur)
    for n, u in enumerate(units):
        u['load_seeds'] = [seed * 1000 + n * 10 + j for j in range(len(u['blocks']))]
    return {'plan': 'PROTECTION-TEST-PLAN-v3.2-PG', 'seed': seed, 'units': units, 'sessions': sessions,
            'session_minutes': [sum(MINUTES[next(x for x in units if x['id'] == i)['kind']] for i in s) for s in sessions],
            'minutes_total': sum(MINUTES[u['kind']] for u in units)}


# ---------------------------------------------------------------- one block

def psql_timed(node, sql, timeout):
    """One psql query bounded by `timeout` seconds; None on error or timeout."""
    try:
        r = subprocess.run(['docker', 'exec', pe.NODES[node]['name'], 'psql', '-U', 'postgres', '-d', 'verdandicdc', '-tAc', sql],
                           capture_output=True, text=True, timeout=max(0.5, timeout))
    except subprocess.TimeoutExpired:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def lag_bytes(cond, timeout):
    if cond == 'C2':
        q, node = "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn) FROM pg_replication_slots WHERE slot_name='prot'", 'primary'
    else:
        q, node = "SELECT pg_wal_lsn_diff(pg_last_wal_replay_lsn(), confirmed_flush_lsn) FROM pg_replication_slots WHERE slot_name='prot'", 'standby'
    v = psql_timed(node, q, timeout)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def warm_up(cond, log):
    """v3.4 §3.3. Every condition: at least WARMUP_MIN_S. C2/C3: slot lag sampled every 5 s over the
    last LAG_CHECK_S of the minimum and of each further step; the warm-up ends at the first step whose
    largest lag is at most LAG_BYTES_OK, or at WARMUP_MAX_S (not converged). Deadlines are absolute on
    the monotonic clock and every query is bounded by the time left in its step, so the warm-up never
    exceeds WARMUP_MAX_S; a query that fails or times out counts as an unbounded lag. Every sample is
    recorded. Returns (seconds, converged)."""
    t0 = time.monotonic()
    first_check = WARMUP_MIN_S - LAG_CHECK_S if cond in ('C2', 'C3') else WARMUP_MIN_S
    time.sleep(max(0.0, t0 + first_check - time.monotonic()))
    if cond not in ('C2', 'C3'):
        return round(time.monotonic() - t0), True
    step_end = t0 + WARMUP_MIN_S
    while True:
        worst, samples = 0.0, []
        while time.monotonic() < step_end - 0.5:
            ts = time.monotonic()
            v = lag_bytes(cond, min(5.0, step_end - ts))
            samples.append([round(ts - t0, 1), v])
            worst = max(worst, float('inf') if v is None else v)
            time.sleep(max(0.0, min(ts + 5, step_end) - time.monotonic()))
        time.sleep(max(0.0, step_end - time.monotonic()))
        if not samples:
            worst = float('inf')
        log.append({'t': round(time.monotonic() - t0, 1), 'lag_bytes_max': worst, 'n': len(samples), 'samples': samples})
        if worst <= LAG_BYTES_OK:
            return round(time.monotonic() - t0), True
        if step_end - t0 >= WARMUP_MAX_S - 0.5:
            return round(time.monotonic() - t0), False
        step_end = min(step_end + LAG_CHECK_S, t0 + WARMUP_MAX_S)


def audit_tokens(node, db, table, timeout=60.0):
    """Token set of an audit table, or None when the query fails or exceeds `timeout` seconds."""
    try:
        out = subprocess.run(['docker', 'exec', pe.NODES[node]['name'], 'psql', '-U', 'postgres', '-d', db, '-tAc',
                              f'SELECT token FROM {table}'], capture_output=True, text=True, timeout=max(1.0, timeout))
    except subprocess.TimeoutExpired:
        return None
    return set(out.stdout.split()) if out.returncode == 0 else None


def acked_tokens(d):
    import csv, gzip
    return {r['token'] for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt'))
            if r['kind'] == 'w' and r['outcome'] == 'ok' and r['token']}


def save_tokens(path, tokens):
    import gzip
    with gzip.open(path, 'wt') as f:
        f.write('\n'.join(sorted(tokens)))


def reconcile(d, drained_at):
    """Authoritative capture check (v3.4 §6.7): cdc_audit is emptied by the reset, so after the load
    drains it holds exactly the tokens this block committed on the source. Every one must be in the
    sink's sink_audit by drained_at + DRAIN_S (drained_at = monotonic time the load generator exited).
    Sink queries repeat until the deadline; the last one is the first that starts at or after it (at
    the deadline, or as soon after it as the sleep returns). It may see tokens that arrived after the
    deadline, at most its start lateness plus its duration, recorded as straddle_s. The verdict uses
    that last query, which must have succeeded: a failed last query is an observation failure (block
    invalid), not a capture loss.
    Acknowledged tokens missing from the source are a harness fault (block invalid). Both token sets
    are kept with the block."""
    src = audit_tokens('primary', 'verdandicdc', 'cdc_audit')
    if src is None:
        return {'error': 'source token query failed'}
    deadline = drained_at + DRAIN_S
    have, last_ok, sink_fail, seen_at, straddle = set(), False, 0, None, 0.0
    while True:
        start = time.monotonic()
        # The first query that starts at or after the deadline is always made and is the last one, so
        # a sleep that overshoots the deadline cannot skip the final observation (review round 8).
        final = start >= deadline
        got = audit_tokens('sink', 'verdandisink', 'sink_audit', timeout=10.0)
        now = time.monotonic()
        if got is None:
            sink_fail += 1
            last_ok = False
        else:
            have, last_ok, seen_at, straddle = got, True, now, max(0.0, now - deadline)
            if not src - have:
                break
        if final:
            break
        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
    save_tokens(f'{d}/source_tokens.txt.gz', src)
    save_tokens(f'{d}/sink_tokens.txt.gz', have)
    if not last_ok and (src - have or seen_at is None):
        return {'error': 'sink token query failed', 'source_tokens': len(src), 'sink_query_failures': sink_fail}
    acked = acked_tokens(d)
    missing = sorted(src - have)
    with open(f'{d}/unmatched_tokens.txt', 'w') as f:
        f.write('\n'.join(missing))
    return {'source_tokens': len(src), 'acked_tokens': len(acked), 'sink_tokens': len(have),
            'unmatched': len(missing), 'acked_not_in_source': len(acked - src),
            'committed_without_ack': len(src - acked), 'sink_not_in_source': len(have - src),
            'sink_query_failures': sink_fail, 'observed_s_after_drain': round(seen_at - drained_at, 1),
            'straddle_s': round(straddle, 2)}


def collector_events(d):
    """capture_started, then GAP and resync events after the block's first capture_started, over every
    collector log of the block in order (the pre-resync log of a C4 block first): the boundary is not
    reset for a replacement collector, so its resync counts. The initial snapshot precedes the first
    capture_started. C2s replay events keep their own clocks (utc, mono_ns)."""
    logs = [p for p in (f'{d}/collector-pre-resync.log', f'{d}/collector.log') if os.path.exists(p)]
    if not logs:
        return None
    starts, gaps, resyncs, started = 0, 0, 0, False
    replay = {}
    for p in logs:
        for line in open(p, errors='replace'):
            if '"capture_started"' in line:
                started, starts = True, starts + 1
            elif started and '"gap_detected"' in line:
                gaps += 1
            elif started and '"type":"resync"' in line:
                resyncs += 1
            elif '"replay_done"' in line or '"replay_started"' in line:
                try:
                    ev = json.loads(line)
                    replay[ev['type']] = ev
                except (ValueError, KeyError):
                    pass
    return {'capture_starts': starts, 'capture_started': starts > 0, 'gaps_after_start': gaps,
            'resyncs_after_start': resyncs, 'replay': replay or None}


def container_state(name):
    """Running state, OOM flag, exit code and start time; every field None when the inspection fails
    (unknown is never reported as 'no OOM')."""
    r = pe.sh('docker', 'inspect', '-f', '{{.State.OOMKilled}} {{.State.Running}} {{.State.ExitCode}} {{.State.StartedAt}}',
              name, check=False)
    parts = r.stdout.split()
    if r.returncode or len(parts) < 4:
        return {'oom_killed': None, 'running': None, 'exit_code': None, 'started_at': None}
    return {'oom_killed': parts[0] == 'true', 'running': parts[1] == 'true', 'exit_code': int(parts[2]),
            'started_at': parts[3]}


def reset_covariates():
    q = ("SELECT pg_relation_size('cdc_src'), pg_indexes_size('cdc_src'), n_live_tup, n_dead_tup "
         "FROM pg_stat_user_tables WHERE relname = 'cdc_src'")
    v = pe.psql('primary', q, check=False).split('|')
    keys = ('heap_bytes', 'index_bytes', 'n_live_tup', 'n_dead_tup')
    out = dict(zip(keys, (int(x) if x.strip().isdigit() else None for x in v))) if len(v) == 4 else {}
    out['rows'] = int(pe.psql('primary', 'SELECT count(*) FROM cdc_src', check=False) or -1)
    return out


def write_json(path, obj):
    """Atomic write: a crash leaves the old or the new file, never a partial one."""
    tmp = f'{path}.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def treatment_facts(d, cond, meta):
    """Treatment evidence collected on every path, also after an exception or an interruption (v3.4
    §6.1), in one schema that the analysis reads: source and collector container state, source
    restart during the block, OOM (None when an inspection failed), collector death, collector logs
    and their GAP/resync events. Written into block.json under 'treatment'."""
    t = {'source_state': {n: container_state(pe.NODES[n]['name']) for n in ('primary', 'standby')}}
    if cond in ('C2', 'C3', 'C2s'):
        t['collector_state'] = container_state(pe.COLLECTOR)
        cl = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
        if cl.returncode == 0:
            with open(f'{d}/collector.log', 'w') as f:
                f.write(cl.stdout + cl.stderr)
        t['collector_events'] = collector_events(d)
    before = meta.get('source_started_at') or {}
    t['source_restarted_in_block'] = {n: (before.get(n) is not None and s['started_at'] is not None
                                          and s['started_at'] != before.get(n))
                                      for n, s in t['source_state'].items()}
    oom = [s['oom_killed'] for s in t['source_state'].values()] + [(t.get('collector_state') or {}).get('oom_killed')]
    t['oom'] = True if any(x is True for x in oom) else (None if any(x is None for x in oom) else False)
    # Every required inspection must have succeeded (owner decision 13); a confirmed OOM elsewhere does not
    # stand in for a failed one (review round 7).
    t['oom_inspected'] = all(x is not None for x in oom)
    # A C2/C3 collector that is not running when the facts are taken died during the block, whatever
    # its exit code (the harness stops it only after this point).
    # A source container restarted or stopped without an OOM kill is an outside disturbance (owner
    # decision 15): a host-wide stop (reboot, Docker restart) also ends the collector, and that is not
    # counted as collector death (review round 7).
    t['source_disturbed'] = source_disturbed(t)
    t['collector_dead'] = cond in ('C2', 'C3') and not t['source_disturbed'] and         (meta.get('collector_alive_at_stop') is False or (t.get('collector_state') or {}).get('running') is False)
    return t


def source_disturbed(t):
    """A source container restarted during the block, or not running, without a recorded OOM."""
    if t.get('oom') is True:
        return False
    stopped = any(s.get('running') is False for s in (t.get('source_state') or {}).values())
    return stopped or any((t.get('source_restarted_in_block') or {}).values())


def run_block(d, cond, rate, seed, restart, trace=False, sham_trace=None, sham_warmup=None, sham_origin=None,
              sham_calls=None, event=None, aa_sign=None):
    free = shutil.disk_usage(os.environ.get('VERDANDI_DOCKER_DRIVE', 'C:\\')).free
    if free < DISK_FREE_MIN:
        raise SafetyStop(f'free disk {free} bytes below {DISK_FREE_MIN:.0f}')
    if os.path.exists(d):
        raise SafetyStop(f'block directory already exists: {d}')  # never overwrite an earlier attempt
    os.makedirs(d)
    meta = {'condition': cond, 'event': event, 'rate': rate, 'seed': seed, 'restart_scheduled': restart,
            'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    if aa_sign is not None:
        meta['aa_sign'] = aa_sign
    if sham_calls is not None:
        meta['sham_trace_calls'] = sham_calls
    try:
        return _run_block(d, cond, rate, seed, restart, meta, trace, sham_trace, sham_warmup, sham_origin, event)
    except SafetyStop:
        raise
    except Exception:
        try:
            meta['treatment'] = treatment_facts(d, cond, meta)
            meta['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            write_json(f'{d}/block.json', meta)
        except Exception:
            pass
        raise


def _run_block(d, cond, rate, seed, restart, meta, trace, sham_trace, sham_warmup, sham_origin, event):
    pe.collector_stop(drop=True)
    want_level = 'replica' if cond == 'C0' else 'logical'
    level_before = pe.psql('primary', 'SHOW wal_level', check=False)
    meta['restarted'] = bool(restart) or level_before != want_level
    # A harness restart the schedule did not ask for: needed because the previous unit left the primary
    # at another wal_level (determined by the schedule order; listed in v3.4 §3.2); sensitivity (d).
    meta['restart_unscheduled'] = (not restart) and level_before != want_level
    if meta['restarted']:
        pe.condition('C0' if cond == 'C0' else 'C1')
    pe.between_blocks()
    meta['reset_covariates'] = reset_covariates()
    level = pe.psql('primary', 'SHOW wal_level')
    slots = pe.psql('primary', "SELECT count(*) FROM pg_replication_slots WHERE slot_type='logical'") + '/' + \
        pe.psql('standby', "SELECT count(*) FROM pg_replication_slots WHERE slot_type='logical'")
    meta['assert'] = {'wal_level': level, 'logical_slots': slots, 'collector_absent': pe.cid(pe.COLLECTOR) is None,
                      'ok': level == want_level and slots == '0/0' and pe.cid(pe.COLLECTOR) is None}
    # Source incarnations at the start of the measured part: a change by the end is an unexpected restart.
    meta['source_started_at'] = {n: container_state(pe.NODES[n]['name'])['started_at'] for n in ('primary', 'standby')}
    write_json(f'{d}/block.json', meta)  # partial record, kept if entry fails
    if cond in ('C2', 'C3'):
        pe.collector_start(cond, d, trace=trace)
    elif cond == 'C2s':
        pe.sham_start(sham_trace, d, sham_origin)
        end = time.monotonic() + 300
        while '"replay_seeded"' not in pe.sh('docker', 'logs', pe.COLLECTOR, check=False).stdout:
            if time.monotonic() > end:
                raise RuntimeError('sham did not seed')
            time.sleep(1)
    pe.sampler_start(d)
    load = dict(BASE_LOAD, rate=rate, seed=seed, out='/out', duration=0)
    meta['load'] = load
    with open(f'{d}/load.json', 'w') as f:
        json.dump(load, f)
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.LOAD, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['load'],
          '-p', f'127.0.0.1:{MARK_PORT}:7070', '-v', f'{pe.RUNTIME}/bin:/app:ro', '-v', f'{d}:/out',
          '--entrypoint', '/app/verdandi-load', pe.PG_IMAGE, '-config', '/out/load.json')
    pe.write_containers(d)
    try:
        for attempt in range(100):
            try:
                mark('warmup')
                if cond == 'C2s':
                    open(f'{d}/replay-start', 'w').close()  # the replay starts on this block's load clock
                break
            except OSError:
                if attempt == 99:
                    raise
                time.sleep(0.1)
        wlog = []
        if cond == 'C2s':
            time.sleep(sham_warmup)
            meta['warmup_s'], meta['warmup_converged'] = sham_warmup, True
        else:
            meta['warmup_s'], meta['warmup_converged'] = warm_up(cond, wlog)
        meta['warmup_checks'] = wlog
        mark('measure')
        if event:
            time.sleep(EVENT_BEFORE_S)
            mark(f'{event}-begin')
            pe.force_resync(d) if event == 'C4' else pe.pause(PAUSE_S)
            mark(f'{event}-end')
            time.sleep(EVENT_AFTER_S)
        else:
            time.sleep(WINDOW_S)
        mark('stop')
        meta['collector_alive_at_stop'] = (pe.sh('docker', 'inspect', '-f', '{{.State.Running}}', pe.COLLECTOR,
                                                 check=False).stdout.strip() == 'true') if cond not in ('C0', 'C1') else None
    finally:
        pe.sh('docker', 'stop', '-t', '45', pe.LOAD, check=False)  # SIGTERM: arrivals stop, queue drains
        pe.sh('docker', 'wait', pe.LOAD, check=False)
        drained_at = time.monotonic()  # the load generator has exited: the capture deadline starts here
        lg = pe.sh('docker', 'logs', pe.LOAD, check=False)
        with open(f'{d}/load.log', 'w') as f:
            f.write(lg.stdout + lg.stderr)
        pe.sh('docker', 'rm', pe.LOAD, check=False)
    if cond in ('C2', 'C3'):
        meta['capture'] = reconcile(d, drained_at)
    if cond in ('C2', 'C3', 'C2s'):
        time.sleep(LOG_FLUSH_S)  # let the idle collector flush the tail of its lag log and trace
    meta['treatment'] = treatment_facts(d, cond, meta)
    meta['collector_events'] = meta['treatment'].get('collector_events')
    meta['source_state'] = meta['treatment']['source_state']
    pe.sampler_stop()
    meta['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    write_json(f'{d}/block.json', meta)
    s = blockstats.summarize(d)
    s['validity'] = validity(meta, s, d)
    write_json(f'{d}/summary.json', s)
    return meta, s


def stop_mono(d):
    try:
        return next(m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl')) if m['label'] == 'stop')
    except (OSError, StopIteration, ValueError):
        return None


def collector_died(meta):
    t = meta.get('treatment') or {}
    if source_disturbed(t):
        return False
    return meta['condition'] in ('C2', 'C3') and (meta.get('collector_alive_at_stop') is False or bool(t.get('collector_dead')))


def validity(meta, s, d=None):
    """Instrument validity of one block (v3.4 §6.1); the same function the analysis uses. Treatment
    outcomes (collector death, lag, missing captures, GAP, resource breaches, OOM) never make a block
    invalid; evidence lost because of such an outcome is not an instrument failure. An OOM state that
    could not be inspected, and a source restart without OOM, are instrument failures (owner,
    2026-10-24)."""
    h, sm, sc = s.get('host') or {}, s.get('sampler') or {}, s.get('schedule') or {}
    raw = sm.get('raw') or {}
    obs = raw.get('obs') or {}
    cond = meta['condition']
    checks = {'assert': meta['assert']['ok'], 'host_ok': bool(h.get('host_ok')),
              'sampler_gap': sm.get('gap_max_s', 99) <= 5 and (raw.get('boundary_gap_s') or 99) <= SAMPLER_EDGE_S,
              'scheduled': bool(sc.get('scheduled_ok')), 'request_ids': bool(sc.get('ids_complete')),
              'waldir_obs': min(obs.get('primary_waldir', 0), obs.get('standby_waldir', 0)) >= 0.9,
              'disk_obs': h.get('disk_free_bytes_min') is not None}
    t = meta.get('treatment') or {}
    restarted = any((t.get('source_restarted_in_block') or {}).values())
    # A source restart is an outside disturbance unless an OOM kill explains it (then C2/C3 treatment).
    checks['source_stable'] = not source_disturbed(t) and (not restarted or (cond in ('C2', 'C3') and t.get('oom') is True))
    if cond in ('C2', 'C3'):
        died = collector_died(meta)
        node = 'primary' if cond == 'C2' else 'standby'
        checks['oom_known'] = 'treatment' not in meta or t.get('oom_inspected', t.get('oom') is not None)
        # Retained WAL of the collector's slot observed in 90% of the expected samples (non-null values).
        checks['retained_obs'] = died or obs.get(f'{node}_retained', 0) >= 0.9
        cap = meta.get('capture') or {}
        checks['reconcile_obs'] = 'error' not in cap and 'unmatched' in cap
        checks['acked_in_source'] = cap.get('acked_not_in_source', 1) == 0
        # Every token the sink holds must have its lag record while the collector lived to 'stop'; with
        # a dead collector, or in an event block (C4 and C5 stop the collector), a lost tail belongs to
        # the treatment outcome.
        checks['lag_log_complete'] = bool(meta.get('event')) or died or cap.get('unmatched', 1) > 0 \
            or s.get('lag_unmatched') == 0
        checks['collector_log'] = (meta.get('collector_events') or t.get('collector_events') or {}).get('capture_started') is True
        # A warm-up whose last step got no numeric lag sample observed nothing (query failures).
        wc = meta.get('warmup_checks') or []
        checks['warmup_observed'] = bool(meta.get('warmup_converged')) or \
            any(v is not None for _, v in (wc[-1].get('samples') or [])) if wc else bool(meta.get('warmup_converged'))
    if cond == 'C2s':
        # The sham is a harness tool (v3.4 §6.1): it must have finished replaying the whole trace at or
        # after 'stop' on the shared CLOCK_MONOTONIC.
        rp = (meta.get('collector_events') or t.get('collector_events') or {}).get('replay') or {}
        done, st = rp.get('replay_done'), stop_mono(d) if d else None
        checks['replay_covers_window'] = 'replay_started' in rp and done is not None and st is not None and \
            done.get('mono_ns') is not None and done['mono_ns'] >= st and \
            (meta.get('sham_trace_calls') is None or done.get('calls') == meta['sham_trace_calls'])
    return {'valid': all(checks.values()), **checks}


# ---------------------------------------------------------------- units and sessions

ENTRY_FAILURES = ('collector did not start', 'collector exited')


def classify(cond, msg, d):
    """Failure class of a block that raised or was interrupted (v3.4 §6.1): 'entry_failure' (a C2/C3
    collector that could not start), 'treatment' (C2/C3 only: the collector died, or an OOM kill),
    else 'instrument' (C0, C1 and C2s are always instrument; so is a source restart without OOM)."""
    if cond not in ('C2', 'C3'):
        return 'instrument'
    if any(t in msg for t in ENTRY_FAILURES):
        return 'entry_failure'
    try:
        meta = json.load(open(f'{d}/block.json'))
    except (OSError, ValueError):
        return 'instrument'
    t = meta.get('treatment') or {}
    if source_disturbed(t):
        return 'instrument'  # outside disturbance takes precedence over a collector that stopped with it
    if t.get('oom') is True or collector_died(meta):
        return 'treatment'
    return 'instrument'


def run_unit(u, root, tag, record):
    """Runs one attempt of a unit. record(entry, replace) journals each block: an entry with status
    'running' before the block starts, replaced by its result when it ends, so an interruption leaves
    a record of the block that was running (v3.4 §7.2)."""
    d0 = f'{root}/{u["id"]}-{tag}'
    c2 = None
    for j, cond in enumerate(u['blocks']):
        name = f'{d0}/{j}-{cond}'
        kw = {'aa_sign': u.get('aa_sign')}
        if u['kind'] in ('set', 'set3') and cond == 'C2':
            kw['trace'] = u['kind'] == 'set'
        if cond == 'C2s':
            kw['sham_trace'] = f'{c2}/trace-C2.jsonl'
            kw['sham_warmup'] = json.load(open(f'{c2}/block.json'))['warmup_s']
            kw['sham_origin'] = next(m['mono_ns'] for m in map(json.loads, open(f'{c2}/markers.jsonl')) if m['label'] == 'warmup')
            kw['sham_calls'] = sum(1 for _ in open(kw['sham_trace']))
        if u['kind'] in ('C4', 'C5'):
            kw['event'] = u['kind']
        record({'dir': name, 'condition': cond, 'status': 'running', 'valid': False}, False)
        try:
            meta, s = run_block(name, cond, u['rate'], u['load_seeds'][j], u['restart'], **kw)
        except SafetyStop:
            raise
        except Exception as e:  # the block is invalid and the unit is re-run (v3.4 §6.1)
            pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
            pe.sampler_stop()
            msg = f'{type(e).__name__}: {e}'[:500]
            cls = classify(cond, msg, name)
            record({'dir': name, 'condition': cond, 'valid': False, 'error': msg, 'failure': cls,
                    'entry_failure': cls == 'entry_failure'}, True)
            pe.event(action='block_error', unit=u['id'], block=j, condition=cond, error=msg, failure=cls)
            return
        if cond == 'C2':
            c2 = name
        record({'dir': name, 'condition': cond, 'valid': s['validity']['valid']}, True)
        pe.event(action='block_done', unit=u['id'], block=j, condition=cond, valid=s['validity']['valid'],
                 write_p50_ms=s['write_p50_ms'], write_p99_ms=s['write_p99_ms'])


def salvage(block):
    """Close a block left 'running' by an interrupted invocation (v3.4 §7.2): take its treatment facts
    from the containers that are still there, before anything is removed, and record it as an error
    of the right class."""
    d, cond = block['dir'], block['condition']
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sampler_stop()
    if os.path.exists(f'{d}/block.json'):
        try:
            meta = json.load(open(f'{d}/block.json'))
            meta['treatment'] = treatment_facts(d, cond, meta)
            meta['interrupted'] = True
            write_json(f'{d}/block.json', meta)
        except (OSError, ValueError):
            pass
    cls = classify(cond, 'interrupted', d)
    return {'dir': d, 'condition': cond, 'valid': False, 'error': 'interrupted', 'failure': cls,
            'entry_failure': False}


def load_schedule(path):
    sched = json.load(open(path))
    h = canonical_hash(sched)
    if not SHORT and h != FROZEN_SCHEDULE_HASH:
        sys.exit(f'schedule hash {h} is not the frozen one ({FROZEN_SCHEDULE_HASH})')
    return sched, h


def all_states(root, skip=None):
    out = {}
    for f in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if f.startswith('session') and f.endswith('.json') and f != skip:
            out[f] = json.load(open(f'{root}/{f}'))
    return out


def attempt_complete(a):
    return a.get('status') == 'complete' and bool(a['blocks']) and all(b.get('valid') for b in a['blocks'])


def session_closed(st):
    return not st.get('queue') and not any(a.get('status') == 'running' for u in st['units'].values() for a in u['attempts'])


def makeup_allowed(uid, states, invalid=lambda st: bool(st.get('session_invalid')), complete=attempt_complete):
    """Make-up rule (v3.4 §6.1, owner 2026-10-24), shared by the runner and the analysis. `states`
    are the session state files that came before; `invalid` says whether a session is invalid. A unit
    may run in a make-up session only when every session that tried it is closed, it has no complete
    attempt in a valid session, and either it is an embedded A/A pair, or it has not been lost in a
    valid session and all its earlier attempts were in invalid sessions. A set or restart pair lost
    in any valid session (scheduled or make-up) stays lost."""
    seen = [st for st in states.values() if uid in st.get('units', {})]
    if not seen or not all(session_closed(st) for st in seen):
        return False
    if any(not invalid(st) and any(complete(a) for a in st['units'][uid]['attempts']) for st in seen):
        return False
    if uid.startswith('A'):
        return True
    if any(not invalid(st) and st['units'][uid].get('lost') for st in seen):
        return False
    return all(invalid(st) for st in seen)


def session_share(state, valid=None):
    """Invalid share (v3.4 §6.1): invalid blocks / attempted blocks, both without collector entry
    failures and C2/C3 treatment failures; an interrupted attempt with no block record adds one
    invalid block. Zero attempted blocks give 0. valid(block) overrides the stored flags (the
    analysis passes the validity it recomputed)."""
    num = den = 0
    for u in state['units'].values():
        for a in u['attempts']:
            for b in a['blocks']:
                if b.get('failure') in ('entry_failure', 'treatment'):
                    continue
                den += 1
                num += not (valid(b) if valid else b.get('valid'))
            if a.get('status') == 'interrupted' and not any(b.get('error') == 'interrupted' for b in a['blocks']):
                den += 1
                num += 1
    return (num / den) if den else 0.0


def close_interrupted(state):
    """Close attempts and blocks an interrupted invocation left 'running' (v3.4 §7.2)."""
    for u in state['units'].values():
        for a in u['attempts']:
            if a.get('status') == 'running':
                a['status'] = 'interrupted'
                if a['blocks'] and a['blocks'][-1].get('status') == 'running':
                    a['blocks'][-1] = salvage(a['blocks'][-1])
        if u['attempts'] and u['attempts'][-1].get('status') == 'interrupted' and not u.get('done') \
                and len(u['attempts']) >= MAX_ATTEMPTS:
            u['done'], u['lost'] = True, True


def run_session(schedule_path, session, root, only=None, flags=None):
    sched, h = load_schedule(schedule_path)
    units = {u['id']: u for u in sched['units']}
    scheduled = session < len(sched['sessions'])
    os.makedirs(root, exist_ok=True)
    state_p = f'{root}/session{session}.json'
    state = json.load(open(state_p)) if os.path.exists(state_p) else \
        {'schedule_hash': h, 'session': session, 'kind': 'scheduled' if scheduled else 'make-up', 'units': {}, 'runs': []}
    if state['schedule_hash'] != h:
        sys.exit('this session directory was run with another schedule')
    if scheduled:
        ids = sched['sessions'][session]
        if only and not set(only) <= set(ids):
            sys.exit(f'--units of a scheduled session must belong to it ({session})')
        ids = [i for i in ids if not only or i in only]
    else:
        # Make-up session (index beyond the schedule): only units allowed by makeup_allowed().
        if not only:
            sys.exit('a make-up session needs --units')
        others = all_states(root, skip=f'session{session}.json')
        bad = [i for i in only if i not in state['units'] and not makeup_allowed(i, others)]
        if bad:
            sys.exit(f'units not allowed in a make-up session: {bad}')
        ids = list(only)
    close_interrupted(state)
    run = {'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'units': ids, 'flags': flags or {}}
    state['runs'].append(run)
    # The queue persists across invocations: replacements keep their place at the end (v3.4 §7.2).
    queue = [i for i in (state.get('queue') or ids) if not state['units'].get(i, {}).get('done')]
    queue += [i for i in ids if i not in queue and not state['units'].get(i, {}).get('done')]
    state['queue'] = queue
    write_json(state_p, state)
    t0 = time.monotonic()
    try:
        while state['queue']:
            if (time.monotonic() - t0) / 60 >= SESSION_MAX_MIN:
                # Overflow (v3.4 §7.2): no unit starts 480 minutes or later into an invocation; the queue
                # is kept and the next invocation of this session continues it after a new preflight.
                run['overflow_pending'] = list(state['queue'])
                break
            uid = state['queue'][0]
            st = state['units'].setdefault(uid, {'attempts': []})
            attempt = {'tag': f's{session}-try{len(st["attempts"])}', 'status': 'running', 'blocks': [],
                       'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
            st['attempts'].append(attempt)
            write_json(state_p, state)

            def record(res, replace, attempt=attempt):
                if replace and attempt['blocks'] and attempt['blocks'][-1].get('status') == 'running':
                    attempt['blocks'][-1] = res
                else:
                    attempt['blocks'].append(res)
                write_json(state_p, state)

            run_unit(units[uid], root, attempt['tag'], record)
            attempt['status'] = 'complete' if len(attempt['blocks']) == len(units[uid]['blocks']) and \
                not any('error' in b for b in attempt['blocks']) else 'failed'
            attempt['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            state['queue'].pop(0)
            if attempt_complete(attempt):
                st['done'] = True
            elif len(st['attempts']) < MAX_ATTEMPTS:
                state['queue'].append(uid)  # replacement at the end of the session, same order and seeds
            else:
                st['done'], st['lost'] = True, True
            write_json(state_p, state)
    except SafetyStop as e:
        state['safety_stop'] = str(e)
        close_interrupted(state)
    state['invalid_share'] = session_share(state)
    state['session_invalid'] = state['invalid_share'] > SESSION_INVALID_SHARE  # v3.4 §6.1, unrounded
    run['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    write_json(state_p, state)
    pe.collector_stop(drop=True)
    return state


def shakedown(root, units=None):
    """Shakedown: by default two C3 blocks (warm-up, retention, axis-2 checks on the standby) and two
    restart-type C1-C1 pairs (noise across a primary restart). `units` replaces the default list."""
    os.makedirs(root, exist_ok=True)
    units = units or [
        {'id': 'K-C3', 'kind': 'set3', 'rate': 400, 'blocks': ['C3', 'C3'], 'restart': False, 'load_seeds': [91, 92]},
        {'id': 'K-R0', 'kind': 'aa', 'rate': 400, 'blocks': ['C1', 'C1'], 'restart': True, 'load_seeds': [93, 94]},
        {'id': 'K-R1', 'kind': 'aa', 'rate': 400, 'blocks': ['C1', 'C1'], 'restart': True, 'load_seeds': [95, 96]}]
    out = {}
    for u in units:
        out[u['id']] = []

        def record(res, replace, blocks=out[u['id']]):
            if replace and blocks and blocks[-1].get('status') == 'running':
                blocks[-1] = res
            else:
                blocks.append(res)

        run_unit(u, root, 'try0', record)
    pe.collector_stop(drop=True)
    write_json(f'{root}/shakedown.json', out)


def with_host_probe(root, fn, *a):
    flags = {'skip_preflight': os.environ.get('VERDANDI_SKIP_PREFLIGHT') == '1', 'short': SHORT}
    if flags['skip_preflight'] and not SHORT:
        sys.exit('VERDANDI_SKIP_PREFLIGHT is allowed only with VERDANDI_SHORT=1 (self-test)')
    if not flags['skip_preflight']:
        pf = pe.sh(sys.executable, os.path.join(HERE, 'preflight.py'), '--wait', '30', check=False)
        print(pf.stdout.strip(), flush=True)
        if pf.returncode:
            sys.exit('preflight failed; see the line above')
        flags['preflight'] = pf.stdout.strip().splitlines()[-1] if pf.stdout.strip() else None
    os.makedirs(root, exist_ok=True)
    flags['stale_probes_killed'] = kill_stale_probes()
    probe = subprocess.Popen([sys.executable, os.path.join(HERE, 'host_probe.py'), f'{root}/host.jsonl'])
    try:
        return fn(*a, flags) if fn is run_session else fn(*a)
    finally:
        pe.collector_stop(drop=True)
        kill_tree(probe.pid)


def kill_tree(pid):
    """Kill a process and all its descendants: the probe's PowerShell loop outlives a plain kill of
    the probe on Windows, keeps polling, and counts as foreign CPU (found in the v3.3 self-test)."""
    import psutil
    try:
        p = psutil.Process(pid)
        procs = p.children(recursive=True) + [p]
    except psutil.Error:
        return
    for c in procs:
        try:
            c.kill()
        except psutil.Error:
            pass


def kill_stale_probes():
    """Probes and their PowerShell loops left by an earlier invocation that did not end normally."""
    import psutil
    n = 0
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        name, args = (p.info['name'] or '').lower(), p.info['cmdline'] or []
        probe = name.startswith('python') and any(x.endswith('host_probe.py') for x in args)
        loop = name.startswith('powershell') and any('PercentProcessorPerformance' in x for x in args)
        if p.info['pid'] != os.getpid() and (probe or loop):
            kill_tree(p.info['pid'])
            n += 1
    return n


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('schedule'); s.add_argument('seed', type=int); s.add_argument('out')
    h = sub.add_parser('hash'); h.add_argument('schedule')
    r = sub.add_parser('run'); r.add_argument('schedule'); r.add_argument('session', type=int); r.add_argument('run')
    r.add_argument('--units')
    k = sub.add_parser('shakedown'); k.add_argument('run'); k.add_argument('--c2s', action='store_true')
    a = ap.parse_args()
    if a.cmd == 'schedule':
        sch = make_schedule(a.seed)
        with open(a.out, 'w', newline='\n') as f:
            json.dump(sch, f, indent=1)
        print(json.dumps({'units': len(sch['units']), 'sessions': [len(x) for x in sch['sessions']],
                          'session_hours': [round(m / 60, 1) for m in sch['session_minutes']],
                          'hours': round(sch['minutes_total'] / 60, 1), 'canonical_sha256': canonical_hash(sch)}))
    elif a.cmd == 'hash':
        print(canonical_hash(json.load(open(a.schedule))))
    elif a.cmd == 'run':
        load_schedule(a.schedule)  # refuse a non-frozen schedule before the preflight wait
        root = pe.host_path(a.run)
        with_host_probe(root, run_session, a.schedule, a.session, root, a.units.split(',') if a.units else None)
    else:
        root = pe.host_path(a.run)
        c2s = [{'id': 'K-C2s', 'kind': 'set', 'rate': 400, 'blocks': ['C2', 'C2s'], 'restart': False,
                'load_seeds': [97, 98]}] if a.c2s else None
        with_host_probe(root, shakedown, root, c2s)
