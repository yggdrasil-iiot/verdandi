"""Unattended campaign of the Debezium source-protection comparison (docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md
§6-§8), started by the owner while the host is left alone.

  python dbz_campaign.py OUT_DIR
  python dbz_campaign.py OUT_DIR --rehearsal    the same chain as a self-test: short mode, no preflight, other
                                                containers left running, one set of session 0, the freeze and
                                                the analysis written into OUT_DIR (not registered data)

1. Stops every running container except the three protection PostgreSQL containers (the list is kept and
   the same containers are started again at the end, whatever happens; the harness's own transient
   containers are stopped but not started again).
2. Pre-run check (plan §6): full-length C2D shakedown blocks with Debezium's default poll interval; the
   first valid block decides. Lag p99 at most 1,000 ms keeps the default; otherwise poll.interval.ms 100 is
   chosen. At most 3 tries; without a valid block the campaign stops before the freeze.
3. Freeze: schedule (seed 20261028), its hash, the poll choice, binary and image hashes, the commit, in
   experiments/protect/freeze-dbz-PG.json.
4. Sessions 0 and 1, each invoked again until closed (480-minute overflow); a failed preflight waits 10
   minutes and retries, at most 6 times per invocation.
5. Analysis into experiments/protect/results/dbz-main/analysis.json.
Every step is logged to OUT_DIR/campaign.jsonl, and each harness invocation's output to OUT_DIR/logs/.
"""
import glob, hashlib, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
KEEP = ('verdandi-prot-pg-primary', 'verdandi-prot-pg-standby', 'verdandi-prot-sink')
TRANSIENT = ('verdandi-prot-collector', 'verdandi-prot-sampler', 'verdandi-prot-load', 'verdandi-prot-hog')  # made per block
SEED = 20261028
LAG_OK_MS, FALLBACK_POLL_MS, SHAKE_TRIES = 1000.0, 100, 3
PREFLIGHT_RETRIES, PREFLIGHT_WAIT_S = 6, 600
RUNTIME = 'D:/Eidos-Reference-Archive/working/runtime/protect'

REHEARSAL = '--rehearsal' in sys.argv[2:]
out = os.path.abspath(sys.argv[1])
os.makedirs(out, exist_ok=True)
LOG = os.path.join(out, 'campaign.jsonl')
FREEZE = os.path.join(out, 'freeze-rehearsal.json') if REHEARSAL else os.path.join(HERE, 'freeze-dbz-PG.json')
if REHEARSAL:
    PREFLIGHT_WAIT_S = 30


def log(step, **kv):
    kv.update(step=step, rehearsal=REHEARSAL, utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    with open(LOG, 'a') as f:
        f.write(json.dumps(kv) + '\n')
    print(json.dumps(kv), flush=True)


def sh(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def py(*args, name):
    """Runs a harness script; its full output (harness events such as collector_started, preflight lines)
    is appended to OUT_DIR/logs/<name>.log."""
    env = {k: v for k, v in os.environ.items() if k not in ('VERDANDI_SHORT', 'VERDANDI_SKIP_PREFLIGHT', 'VERDANDI_DBZ_FREEZE')}
    if REHEARSAL:
        env.update(VERDANDI_SHORT='1', VERDANDI_SKIP_PREFLIGHT='1', VERDANDI_DBZ_FREEZE=FREEZE)
    r = subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True, env=env)
    os.makedirs(os.path.join(out, 'logs'), exist_ok=True)
    with open(os.path.join(out, 'logs', f'{name}.log'), 'a', encoding='utf-8') as f:
        f.write(f'### {time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())} {" ".join(args)} -> {r.returncode}\n')
        f.write(r.stdout + r.stderr)
    return r


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sha_tree(root):
    h = hashlib.sha256()
    for p in sorted(glob.glob(f'{root}/**/*', recursive=True)):
        if os.path.isfile(p):
            h.update(os.path.relpath(p, root).replace('\\', '/').encode())
            h.update(sha_file(p).encode())
    return h.hexdigest()


def shakedown(poll):
    """Up to SHAKE_TRIES full-length C2D blocks; returns the first valid one's summary, or None. A block that
    ended in an error (no summary.json) counts as a try. A rehearsal takes its first block whatever its
    validity, since short blocks on a busy host are not judged."""
    for k in range(SHAKE_TRIES):
        d = os.path.join(out, f'shakedown-poll{poll or "default"}-{k}')
        args = ['dbz_protect.py', 'shakedown', d, 'C2D'] + (['--poll-ms', str(poll)] if poll else [])
        r = py(*args, name=os.path.basename(d))
        if r.returncode:
            log('shakedown_failed', poll_ms=poll, try_=k, tail=(r.stdout + r.stderr)[-800:])
            time.sleep(PREFLIGHT_WAIT_S)
            continue
        found = glob.glob(f'{d}/K-D-try0/0-C2D/summary.json')
        if not found:
            sd = os.path.join(d, 'shakedown.json')
            rec = json.load(open(sd)).get('K-D') if os.path.exists(sd) else None
            log('shakedown_block_error', poll_ms=poll, try_=k, record=rec, tail=(r.stdout + r.stderr)[-800:])
            continue
        s = json.load(open(found[0]))
        res = {'dir': d, 'valid': s['validity']['valid'], 'lag_p50_ms': s.get('lag_p50_ms'), 'lag_p99_ms': s.get('lag_p99_ms'),
               'write_p50_ms': s.get('write_p50_ms'), 'host_ok': s['validity'].get('host_ok')}
        log('shakedown', poll_ms=poll, try_=k, **res)
        if res['valid'] or REHEARSAL:
            return res
    return None


def run_session(sched, n, run_dir):
    only = ['--units', json.load(open(sched))['sessions'][n][0]] if REHEARSAL else []
    for _ in range(20):
        for attempt in range(PREFLIGHT_RETRIES):
            r = py('dbz_protect.py', 'run', sched, str(n), run_dir, *only, name=f'session{n}')
            if r.returncode == 0:
                break
            log('session_invocation_failed', session=n, attempt=attempt, tail=(r.stdout + r.stderr)[-800:])
            time.sleep(PREFLIGHT_WAIT_S)
        else:
            return False
        st = json.load(open(f'{run_dir}/session{n}.json'))
        log('session_invocation', session=n, queue=st.get('queue'), invalid_share=st.get('invalid_share'),
            session_invalid=st.get('session_invalid'), safety_stop=st.get('safety_stop'))
        if st.get('safety_stop') or not st.get('queue'):
            return not st.get('safety_stop')
    return False


stopped = []
try:
    running = sh('docker', 'ps', '--format', '{{.Names}}').stdout.split()
    others = [] if REHEARSAL else [n for n in running if n not in KEEP]
    log('containers_stop', names=others, rehearsal_left_running=[n for n in running if n not in KEEP] if REHEARSAL else [])
    for n in others:
        r = sh('docker', 'stop', n, timeout=300)
        log('container_stopped', name=n, ok=r.returncode == 0)
        if n not in TRANSIENT:
            stopped.append(n)
    if not REHEARSAL:
        time.sleep(60)  # let the host settle after the stops

    first = shakedown(None)
    if first is None:
        log('abort', why='no valid default shakedown block')
        sys.exit(1)
    poll, second = None, None
    if first['lag_p99_ms'] is None or first['lag_p99_ms'] > LAG_OK_MS:
        poll = FALLBACK_POLL_MS
        second = shakedown(poll)
    log('poll_choice', poll_interval_ms=poll, default_block=first, fallback_block=second)

    sched = os.path.join(out, 'schedule.json')
    r = py('dbz_protect.py', 'schedule', str(SEED), sched, name='schedule')
    head = sh('git', '-C', REPO, 'rev-parse', 'HEAD').stdout.strip()
    dirty = sh('git', '-C', REPO, 'status', '--porcelain').stdout.strip()
    img = sh('docker', 'image', 'inspect', '-f', '{{.Id}}', 'eclipse-temurin:25-jdk').stdout.strip()
    freeze = {'rehearsal': REHEARSAL, 'plan': 'docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md', 'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'commit': head, 'worktree_clean': not dirty, 'worktree_status': dirty.splitlines(),
              'schedule': sched, 'schedule_seed': SEED, 'schedule_sha256': r.stdout.strip().splitlines()[-1],
              'poll_interval_ms': poll, 'shakedown': {'default': first, 'fallback': second},
              'jdk_image': img, 'bin_sha256': {os.path.basename(p): sha_file(p) for p in sorted(glob.glob(f'{RUNTIME}/bin/*'))},
              'dbz_runtime_sha256': sha_tree(f'{RUNTIME}/dbz')}
    with open(FREEZE, 'w') as f:
        json.dump(freeze, f, indent=1)
    log('freeze', **{k: freeze[k] for k in ('schedule_sha256', 'poll_interval_ms', 'commit', 'worktree_clean')})

    run_dir = os.path.join(out, 'run')
    ok = all(run_session(sched, n, run_dir) for n in ((0,) if REHEARSAL else (0, 1)))
    log('sessions_done', ok=ok)
    res = out if REHEARSAL else os.path.join(REPO, 'experiments', 'protect', 'results', 'dbz-main')
    os.makedirs(res, exist_ok=True)
    a = py('analyze_dbz.py', os.path.join(res, 'analysis.json'), sched, run_dir, *(['--selftest'] if REHEARSAL else []), name='analysis')
    log('analysis', returncode=a.returncode, stdout=a.stdout[-3000:], stderr=a.stderr[-1500:])
finally:
    for n in stopped:
        r = sh('docker', 'start', n, timeout=300)
        log('container_started', name=n, ok=r.returncode == 0)
    log('campaign_end')
