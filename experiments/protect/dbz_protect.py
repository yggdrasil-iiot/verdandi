"""Source protection of the Debezium Engine collector: a short paired comparison on the v3.5 harness
(docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md).

  python dbz_protect.py schedule SEED OUT.json          generate the schedule (done once, at freeze)
  python dbz_protect.py hash SCHEDULE.json              print the schedule's canonical hash
  python dbz_protect.py install                         copy the built collector into the frozen runtime
  python dbz_protect.py run SCHEDULE.json SESSION RUN [--units ID,ID]
  python dbz_protect.py shakedown RUN [COND,COND]       full-length unregistered blocks (default C2D), with preflight

Every block runs through main_test.run_block unchanged (reset, entry, warm-up, window, drain,
reconciliation, validity and axis-2 checks of plan v3.5). Three conditions on the primary:
  C1   logical WAL, no collector
  C2   the Go collector (src/cdc), as in v3.5
  C2D  Debezium Engine 3.7.0.Final with the Verdandi glue of the collector comparison (experiments/cdc/dbz,
       written for these cdc_src/cdc_audit tables, same sink tables as the Go collector), JVM heap
       -Xmx256m, in the same collector container slot (cpuset, 1 GiB memory limit) on an
       eclipse-temurin:25-jdk image
A C2D block runs main_test's C2 path with the collector start replaced; afterwards its block record is
relabelled C2D (field `collector` = debezium), so the frozen checks apply to it unchanged.
"""
import argparse, itertools, json, os, random, shutil, sys, time

import main_test as mt
import protect_env as pe

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
JDK_IMAGE = 'eclipse-temurin:25-jdk'  # local image, JDK 25.0.4.1; the digest is recorded at freeze
DBZ_RUNTIME = f'{pe.RUNTIME}/dbz'  # frozen copy of experiments/cdc/dbz/target (classes, lib)
JAVA_OPTS = ['-Xmx256m']
SETS, RATE = 12, 400
CONDS = ['C1', 'C2', 'C2D']
MINUTES_PER_SET = 47.0  # three blocks of about 15 min plus the Debezium initial sync [스모크에서 확인]
FREEZE = os.path.join(HERE, 'freeze-dbz-PG.json')  # written by dbz_campaign.py at the freeze
if mt.SHORT and os.environ.get('VERDANDI_DBZ_FREEZE'):
    FREEZE = os.environ['VERDANDI_DBZ_FREEZE']  # campaign rehearsal (self-test) only
FROZEN = json.load(open(FREEZE)) if os.path.exists(FREEZE) else {}
FROZEN_SCHEDULE_HASH = FROZEN.get('schedule_sha256')  # `run` refuses any other schedule outside short mode

VARIANT = {'kind': 'go'}
# Debezium poll.interval.ms: the frozen choice (plan §6), or VERDANDI_DBZ_POLL_MS for a shakedown; None = default.
POLL = {'ms': FROZEN.get('poll_interval_ms')}


# ---------------------------------------------------------------- schedule

def make_schedule(seed):
    """12 sets: each of the six orders of C1, C2, C2D twice, in a seeded random order."""
    rng = random.Random(seed)
    perms = [list(p) for p in itertools.permutations(CONDS)] * 2
    rng.shuffle(perms)
    units = [{'id': f'D{i:02d}', 'kind': 'set3', 'rate': RATE, 'blocks': p, 'restart': False,
              'load_seeds': [seed * 1000 + i * 10 + j for j in range(3)]} for i, p in enumerate(perms)]
    sessions, cur, mins = [], [], 0.0
    for u in units:
        if cur and mins + MINUTES_PER_SET > mt.SESSION_MAX_MIN:
            sessions.append(cur)
            cur, mins = [], 0.0
        cur.append(u['id'])
        mins += MINUTES_PER_SET
    sessions.append(cur)
    return {'plan': 'PROTECTION-TEST-PLAN-DBZ-PG-20261028', 'seed': seed, 'units': units, 'sessions': sessions,
            'session_minutes': [len(s) * MINUTES_PER_SET for s in sessions], 'minutes_total': len(units) * MINUTES_PER_SET}


# ---------------------------------------------------------------- Debezium collector

def dbz_collector_start(cond, out, timeout=900, trace=False):
    """pe.collector_start for the Debezium Engine: same container name, network, cpuset and memory
    limit; the same slot name and sink; ready at its capture_started event."""
    node = {'C2': 'primary', 'C3': 'standby'}[cond]
    host = pe.NODES[node]['name']
    out = pe.host_path(out)
    t0 = time.time()
    pe.sh('docker', 'rm', '-f', pe.COLLECTOR, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.COLLECTOR, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['collector'],
          '--memory', '1g', '--memory-swap', '1g',
          '-e', f'VERDANDI_CDC_LAGLOG=/out/lag-{cond}.csv', '-e', 'VERDANDI_DBZ_STATE=/out/dbz-state',
          *(['-e', f'VERDANDI_DBZ_POLL_MS={POLL["ms"]}'] if POLL['ms'] else []),
          '-v', f'{DBZ_RUNTIME}:/dbz:ro', '-v', f'{out}:/out', '--entrypoint', 'java', JDK_IMAGE,
          *JAVA_OPTS, '-cp', '/dbz/classes:/dbz/lib/*', 'verdandi.dbz.Main',
          f'postgres://repl:{pe.PW}@{host}:5432/verdandicdc?replication=database',
          f'postgres://postgres:{pe.PW}@{host}:5432/verdandicdc', pe.SINK_DSN, pe.SLOT, '0')
    pe.write_containers(out)
    while time.time() < t0 + timeout:
        logs = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
        if '"capture_started"' in logs.stdout + logs.stderr:
            took = time.time() - t0
            pe.event(action='collector_started', condition=cond, node=node, collector='debezium', poll_ms=POLL['ms'],
                     seconds=round(took, 1))
            return took
        if pe.sh('docker', 'inspect', '-f', '{{.State.Running}}', pe.COLLECTOR).stdout.strip() != 'true':
            raise RuntimeError(f'collector exited: {(logs.stdout + logs.stderr)[-2000:]}')
        if node == 'standby':
            pe.psql('primary', 'SELECT pg_log_standby_snapshot()', check=False)
        time.sleep(1)
    raise RuntimeError('collector did not start streaming in time')


GO_COLLECTOR_START = pe.collector_start


def collector_start(cond, out, timeout=900, trace=False):
    if VARIANT['kind'] == 'debezium':
        return dbz_collector_start(cond, out, timeout, trace)
    return GO_COLLECTOR_START(cond, out, timeout, trace)


pe.collector_start = collector_start

ORIG_RUN_BLOCK = mt.run_block
ORIG_CLASSIFY = mt.classify
BASE = {'C2D': 'C2'}


def relabel(d, cond):
    p = f'{d}/block.json'
    if os.path.exists(p):
        meta = json.load(open(p))
        meta['condition'], meta['collector'] = cond, 'debezium'
        mt.write_json(p, meta)


def run_block(d, cond, *a, **kw):
    if cond not in BASE:
        VARIANT['kind'] = 'go'
        return ORIG_RUN_BLOCK(d, cond, *a, **kw)
    VARIANT['kind'] = 'debezium'
    try:
        meta, s = ORIG_RUN_BLOCK(d, BASE[cond], *a, **kw)
        meta['condition'], meta['collector'] = cond, 'debezium'
        return meta, s
    finally:
        relabel(d, cond)
        VARIANT['kind'] = 'go'


def classify(cond, msg, d):
    return ORIG_CLASSIFY(BASE.get(cond, cond), msg, d)


mt.run_block = run_block
mt.classify = classify


# ---------------------------------------------------------------- install and run

def install():
    """Copies experiments/cdc/dbz/target (classes, lib) into the runtime the runs mount."""
    src = os.path.join(REPO, 'experiments', 'cdc', 'dbz', 'target')
    if os.path.exists(DBZ_RUNTIME):
        shutil.rmtree(DBZ_RUNTIME)
    shutil.copytree(os.path.join(src, 'classes'), f'{DBZ_RUNTIME}/classes')
    shutil.copytree(os.path.join(src, 'lib'), f'{DBZ_RUNTIME}/lib')
    print(json.dumps({'installed': DBZ_RUNTIME, 'lib_jars': len(os.listdir(f'{DBZ_RUNTIME}/lib'))}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('schedule')
    s.add_argument('seed', type=int)
    s.add_argument('out')
    h = sub.add_parser('hash')
    h.add_argument('schedule')
    sub.add_parser('install')
    r = sub.add_parser('run')
    r.add_argument('schedule')
    r.add_argument('session', type=int)
    r.add_argument('run')
    r.add_argument('--units')
    k = sub.add_parser('shakedown')
    k.add_argument('run')
    k.add_argument('conds', nargs='?', default='C2D')
    k.add_argument('--poll-ms', type=int)
    a = ap.parse_args()
    if a.cmd == 'schedule':
        sched = make_schedule(a.seed)
        mt.write_json(a.out, sched)
        print(mt.canonical_hash(sched))
    elif a.cmd == 'hash':
        print(mt.canonical_hash(json.load(open(a.schedule))))
    elif a.cmd == 'install':
        install()
    elif a.cmd == 'shakedown':
        POLL['ms'] = a.poll_ms
        blocks = a.conds.split(',')
        unit = {'id': 'K-D', 'kind': 'set3', 'rate': RATE, 'blocks': blocks, 'restart': False,
                'load_seeds': [97 + j for j in range(len(blocks))]}
        mt.with_host_probe(a.run, mt.shakedown, a.run, [unit])
    else:
        if not mt.SHORT and not FROZEN_SCHEDULE_HASH:
            sys.exit('no frozen schedule hash: registered runs start after the freeze')
        mt.FROZEN_SCHEDULE_HASH = FROZEN_SCHEDULE_HASH or mt.canonical_hash(json.load(open(a.schedule)))
        only = a.units.split(',') if a.units else None
        st = mt.with_host_probe(a.run, mt.run_session, a.schedule, a.session, a.run, only)
        print(json.dumps({k: st.get(k) for k in ('session', 'invalid_share', 'session_invalid', 'safety_stop')}))


if __name__ == '__main__':
    main()
