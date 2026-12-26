"""PostgreSQL pilot (plan v2.1 §10, P1-P11). Every measurement is a block:

  reset (between_blocks) -> condition entry (collector start / sham start) -> load start
  -> warm-up -> 'measure' marker -> measurement window -> 'stop' marker -> drain

Each block writes to its own directory with block.json (condition, load, timing), the load
generator's files, the sampler's samples and the collector's lag log; blockstats.py summarises
the measurement window. Items:

  python pilot.py p1 RUN | p2 RUN | p3 RUN | p5 RUN | p4 RUN [PAIRS] | p6 RUN | p7 RUN | p9 RUN
"""
import json, os, random, sys, threading, time, urllib.request

import blockstats
import protect_env as pe

MARK_PORT = 57070
CONNS = 16  # [제안값] fixed for the pilot and the main test
BASE_LOAD = {'engine': 'pg', 'dsn': f"postgres://postgres:{pe.PW}@{pe.NODES['primary']['name']}:5432/verdandicdc", 'conns': CONNS, 'write_frac': 0.6, 'max_ops': 5, 'reins_frac': 0.3, 'id_space': pe.ROWS,
             'queue_cap': 1000, 'timeout': 5_000_000_000, 'drain': 30_000_000_000, 'heartbeat': 50_000_000,
             'marker_addr': ':7070'}


def mark(label):
    urllib.request.urlopen(f'http://127.0.0.1:{MARK_PORT}/mark?label={label}', timeout=5).read()


def log(**kw):
    pe.event(**kw)


def block(run, name, cond, rate, warmup, length, seed, sampler=True, trace=False, sham_trace=None, before_load=None,
          during=None):
    """Run one block and return its summary. cond: C0/C1 (no collector), C2/C3 (collector), C2s."""
    d = f'{pe.host_path(run)}/{name}'
    os.makedirs(d, exist_ok=True)
    pe.between_blocks()
    if cond in ('C2', 'C3'):
        pe.collector_start(cond, d, trace=trace)
    elif cond == 'C2s':
        pe.sham_start(sham_trace, d)
        end = time.time() + 300
        while '"replay_seeded"' not in pe.sh('docker', 'logs', pe.COLLECTOR, check=False).stdout:
            if time.time() > end:
                raise RuntimeError('sham did not seed')
            time.sleep(1)
    if sampler:
        pe.sampler_start(d)
    if before_load:
        before_load()
    load = dict(BASE_LOAD, rate=rate, seed=seed, out='/out', duration=int((warmup + length + 5) * 1e9))
    meta = {'condition': cond, 'load': load, 'warmup_s': warmup, 'length_s': length, 'sampler': sampler,
            'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    with open(f'{d}/load.json', 'w') as f:
        json.dump(load, f)
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.LOAD, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['load'],
          '-p', f'127.0.0.1:{MARK_PORT}:7070', '-v', f'{pe.RUNTIME}/bin:/app:ro', '-v', f'{d}:/out',
          '--entrypoint', '/app/verdandi-load', pe.PG_IMAGE, '-config', '/out/load.json')
    pe.write_containers(d)
    try:
        for attempt in range(100):  # the generator's marker endpoint comes up after its DB ping
            try:
                mark('warmup')
                break
            except OSError:
                if attempt == 99:
                    raise
                time.sleep(0.1)
        t0 = time.time()
        th = threading.Thread(target=during, args=(d,), daemon=True) if during else None
        if th:
            th.start()  # an event inside the block (C4/C5); it marks its own phases
        time.sleep(warmup)
        mark('measure')
        time.sleep(max(0, t0 + warmup + length - time.time()))
        mark('stop')
        if th:
            th.join()
    finally:
        pe.sh('docker', 'wait', pe.LOAD, check=False)
        lg = pe.sh('docker', 'logs', pe.LOAD, check=False)
        with open(f'{d}/load.log', 'w') as f:
            f.write(lg.stdout + lg.stderr)
        pe.sh('docker', 'rm', pe.LOAD, check=False)
        cl = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
        if cl.returncode == 0:
            with open(f'{d}/collector.log', 'w') as f:
                f.write(cl.stdout + cl.stderr)
        if sampler:
            pe.sampler_stop()
    meta['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    with open(f'{d}/block.json', 'w') as f:
        json.dump(meta, f, indent=1)
    s = blockstats.summarize(d)
    with open(f'{d}/summary.json', 'w') as f:
        json.dump(s, f, indent=1)
    with open(f'{pe.host_path(run)}/blocks.jsonl', 'a') as f:
        f.write(json.dumps(s) + '\n')
    log(action='block_done', block=name, condition=cond, rate=rate, write_p99_ms=s['write_p99_ms'],
        write_fail_rate=s['write_fail_rate'], hb_late_max_ms=s['hb_late_max_ms'], lag_p99_ms=s['lag_p99_ms'])
    return s


def ensure(level):
    if pe.psql('primary', 'SHOW wal_level') != level:
        pe.condition({'replica': 'C0', 'logical': 'C1'}[level])


# P1: harness validation. A trigger on cdc_audit (one row per write transaction) sleeps a known
# time, so each write takes that much longer; reads are untouched. The overload step makes the
# connections' queues grow until requests expire, to check that every scheduled request is
# accounted for (ok + timeout + dropped + incomplete = scheduled).
DELAY_FN = """CREATE OR REPLACE FUNCTION verdandi_delay() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM pg_sleep(coalesce(current_setting('verdandi.delay_ms', true), '0')::numeric / 1000); RETURN NEW; END $$;
DROP TRIGGER IF EXISTS verdandi_delay ON cdc_audit;
CREATE TRIGGER verdandi_delay BEFORE INSERT ON cdc_audit FOR EACH ROW EXECUTE FUNCTION verdandi_delay();"""


def p1(run):
    ensure('logical')
    pe.psql('primary', DELAY_FN)
    try:
        for i, (delay, rate) in enumerate([(0, 100), (10, 100), (50, 100), (0, 100), (400, 100)]):
            pe.psql('primary', f"ALTER DATABASE verdandicdc SET verdandi.delay_ms = '{delay}'")  # new sessions only
            s = block(run, f'p1-{i}-d{delay}', 'C1', rate, 20, 90, seed=100 + i)
            log(action='p1_step', delay_ms=delay, write_p50_ms=s['write_p50_ms'], read_p50_ms=s['read_p50_ms'],
                outcomes_w=s['outcomes_w'], rows_per_write=s['rows_per_write_mean'])
    finally:
        pe.psql('primary', 'ALTER DATABASE verdandicdc RESET verdandi.delay_ms')
        pe.psql('primary', 'DROP TRIGGER IF EXISTS verdandi_delay ON cdc_audit; DROP FUNCTION IF EXISTS verdandi_delay()')


# P2: heartbeat sensitivity. Controlled interference: busy loops on the load generator's own
# CPUs (what the heartbeat is meant to detect), on the source's CPUs (it should not), and
# direct-I/O writes to the shared virtual disk.
HOG = 'verdandi-prot-hog'


def hog_start(kind, n):
    pe.sh('docker', 'rm', '-f', HOG, check=False)
    if kind == 'none':
        return
    if kind in ('cpu-load', 'cpu-source'):
        cpus = pe.CPUSET['load'] if kind == 'cpu-load' else pe.CPUSET['source']
        cmd = f'for i in $(seq {n}); do (while :; do :; done) & done; wait'
        pe.sh('docker', 'run', '-d', '--name', HOG, '--cpuset-cpus', cpus, pe.PG_IMAGE, 'sh', '-c', cmd)
    elif kind == 'io':
        cmd = (f'for i in $(seq {n}); do (while :; do dd if=/dev/zero of=/data/f$i bs=1M count=256 oflag=direct '
               f'conv=fsync 2>/dev/null; done) & done; wait')
        pe.sh('docker', 'run', '-d', '--name', HOG, '--cpuset-cpus', '11', '-v', 'verdandi-prot-hog:/data', pe.PG_IMAGE,
              'sh', '-c', cmd)


def p2(run):
    ensure('logical')
    try:
        for i, (kind, n) in enumerate([('none', 0), ('cpu-load', 1), ('cpu-load', 2), ('cpu-load', 4), ('none', 0),
                                       ('cpu-source', 2), ('cpu-source', 4), ('io', 1), ('io', 2), ('none', 0)]):
            s = block(run, f'p2-{i}-{kind}{n}', 'C1', 100, 20, 100, seed=200 + i, before_load=lambda: hog_start(kind, n))
            pe.sh('docker', 'rm', '-f', HOG, check=False)
            log(action='p2_step', kind=kind, n=n, hb_late_p99_ms=s['hb_late_p99_ms'], hb_late_max_ms=s['hb_late_max_ms'],
                hb_over=s['hb_late_over_ms'], write_p99_ms=s['write_p99_ms'])
    finally:
        pe.sh('docker', 'rm', '-f', HOG, check=False)
        pe.sh('docker', 'volume', 'rm', 'verdandi-prot-hog', check=False)


# P3: C0 capacity ramp. Increasing open-loop rates after one discarded warm-up block (the first
# block after the C0 restart runs on a cold cache). The criterion uses write p95, not p99: in the
# first ramps 2-minute p99 was set by a few host stalls (9-35 ms at the same 100/s base, 12 vs 317
# ms at 200/s), not by load. The base is the mean p95 of two 100/s blocks; the sustainable capacity
# is the last step with p95 <= 2x base and every request succeeding. The ramp stops after two
# consecutive steps over it.
def p3(run, tag='c', rates=(400, 800, 1200, 1600, 2400, 3200, 4800, 6400)):
    ensure('replica')
    block(run, f'p3{tag}-warm', 'C0', 100, 30, 120, seed=399)
    bases = [block(run, f'p3{tag}-base{i}', 'C0', 100, 30, 120, seed=390 + i)['write_p95_ms'] for i in range(2)]
    base = sum(bases) / len(bases)
    over = 0
    for i, rate in enumerate(rates):
        s = block(run, f'p3{tag}-{i}-r{rate}', 'C0', rate, 30, 120, seed=300 + i)
        ok = s['write_fail_rate'] == 0 and s['write_p95_ms'] <= 2 * base
        log(action='p3_step', rate=rate, write_p50_ms=s['write_p50_ms'], write_p95_ms=s['write_p95_ms'],
            write_p99_ms=s['write_p99_ms'], base_p95_ms=base, within=ok, outcomes_w=s['outcomes_w'],
            cpu=(s['sampler'] or {}).get('cpu_cores'), disk=(s['sampler'] or {}).get('disk'))
        over = 0 if ok else over + 1
        if over == 2:
            break
    ensure('logical')


def p5(run, rate, minutes_c1=60, minutes_c2=30):
    """P5: one long C1 and one long C2 block at the primary load, for checkpoint, autovacuum and
    WAL-recycling periods, and for warm-up (the first minutes) in both."""
    ensure('logical')
    block(run, 'p5-C1-long', 'C1', rate, 0, minutes_c1 * 60, seed=500)
    block(run, 'p5-C2-long', 'C2', rate, 0, minutes_c2 * 60, seed=501)


def p4(run, rate, pairs=15, warmup=180, length=600, prefix='p4'):
    """P4: A/A pairs at the primary load. Both blocks of a pair are C1 with the same reset, so the
    pair difference is pure noise; its spread sets the sample size (plan v2.1 §3)."""
    ensure('logical')
    for i in range(pairs):
        for side in ('a', 'b'):
            block(run, f'{prefix}-{i:02d}{side}', 'C1', rate, warmup, length, seed=4000 + 2 * i + (side == 'b'))


def p6(run, rate, pairs=3, warmup=180, length=600):
    """P6: observer effect. The same condition with the sampler on and off, order randomised per
    pair, in C0 and in C2."""
    rng = random.Random(6)
    for cond, level in (('C0', 'replica'), ('C2', 'logical')):
        ensure(level)
        for i in range(pairs):
            order = [True, False]
            rng.shuffle(order)
            for on in order:
                block(run, f'p6-{cond}-{i}-{"on" if on else "off"}', cond, rate, warmup, length, seed=6000 + i, sampler=on)
    ensure('logical')


def p7(run, rate, sets=4, warmup=180, length=600):
    """P7: sink and memory. Sets of C1, C2 (trace recorded) and C2s (replay of that set's C2 trace);
    C1 and C2 order randomised, C2s always after its C2."""
    ensure('logical')
    rng = random.Random(7)
    for i in range(sets):
        order = ['C1', 'C2']
        rng.shuffle(order)
        for cond in order + ['C2s']:
            name = f'p7-{i}-{cond}'
            trace = f'{pe.host_path(run)}/p7-{i}-C2/trace-C2.jsonl'
            block(run, name, cond, rate, warmup, length, seed=7000 + i, trace=(cond == 'C2'),
                  sham_trace=trace if cond == 'C2s' else None)


def p9(run, rate, repeats=2, before=600, after=1200, pause_s=300):
    """P9: C4 forced resync and C5 pause/resume under the primary load, each with a fixed window
    before and after the event (plan v2.1 §7). The pause is bounded by slot retention: at the
    measured WAL rate, max_slot_wal_keep_size (2 GB) must outlast it with margin."""
    ensure('logical')
    for i in range(repeats):
        for ev in ('C4', 'C5'):
            def event(d, ev=ev):
                time.sleep(before)
                mark(f'{ev}-begin')
                if ev == 'C4':
                    pe.force_resync(d)
                else:
                    pe.pause(pause_s)
                mark(f'{ev}-end')
            block(run, f'p9-{i}-{ev}', 'C2', rate, 0, before + after + (pause_s if ev == 'C5' else 0),
                  seed=9000 + 2 * i + (ev == 'C5'), during=event)


def p4extra(run, rate, start=15, count=1):
    """More A/A pairs numbered after the existing ones, to replace pairs lost to an invalid host."""
    ensure('logical')
    for i in range(start, start + count):
        for side in ('a', 'b'):
            block(run, f'p4-{i:02d}{side}', 'C1', rate, 180, 600, seed=4000 + 2 * i + (side == 'b'))


def p4c(run, rate, pairs=6):
    """P4 repeated after between_blocks gained VACUUM + CHECKPOINT, to see what it does to the noise."""
    p4(run, rate, pairs, prefix='p4c')


def p6c2(run, rate, pairs=3):
    """P6 rerun for C2 only (pilot decision A, after the harness fixes)."""
    rng = random.Random(66)
    ensure('logical')
    for i in range(pairs):
        order = [True, False]
        rng.shuffle(order)
        for on in order:
            block(run, f'p6r-C2-{i}-{"on" if on else "off"}', 'C2', rate, 180, 600, seed=6600 + i, sampler=on)


if __name__ == '__main__':
    item, run, *rest = sys.argv[1:]
    fn = globals()[item]
    # Controlled host (pilot decision A): refuse to start unless the preflight passes, and record
    # host state for the whole item so each block can be checked against it.
    if os.environ.get('VERDANDI_SKIP_PREFLIGHT') != '1':
        pf = pe.sh(sys.executable, 'preflight.py', '--wait', '30', check=False)  # ride out short spikes
        print(pf.stdout.strip(), flush=True)
        if pf.returncode:
            sys.exit('preflight failed; see the line above')
    os.makedirs(pe.host_path(run), exist_ok=True)
    import subprocess
    probe = subprocess.Popen([sys.executable, 'host_probe.py', f'{pe.host_path(run)}/host.jsonl'])
    try:
        fn(run, *(int(x) for x in rest))
    finally:
        pe.collector_stop(drop=True)  # the last block's collector would otherwise keep running
        probe.kill()
