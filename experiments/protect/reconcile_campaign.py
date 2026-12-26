"""Unattended campaign of the reconciler source-protection comparison (plan §3, §6, §7), started by the owner while
the host is left alone. VERDANDI_PROT_RECONCILE_PLAN picks the plan (reconcile_protect.PLANS: main, the default, or B);
its freeze file, schedule seed and results folder follow.

  python reconcile_campaign.py OUT_DIR
  python reconcile_campaign.py OUT_DIR --rehearsal    the same chain as a self-test: short mode, no preflight, other
                                                      containers left running, one set of session 0, the freeze and the
                                                      analysis written into OUT_DIR (not registered data)

1. Stops every running container except the three protection PostgreSQL containers (the list is kept and the
   same containers are started again at the end, whatever happens; the harness's own transient containers are
   stopped but not started again).
2. Checks that the load generator's marker port is outside every Windows excluded port range, builds verdandi-cdc
   (reconcile-source) into the runtime and creates or re-asserts the reconciler account.
3. Entry check: full-length C2DR shakedown blocks; the first block that is valid and meets the reconciler
   requirement (reconcile_protect.reconciler_facts 'ok') passes. At most 3 tries; otherwise the campaign stops
   before the freeze.
4. Freeze: schedule (the plan's seed), its hash, the Debezium poll interval of freeze-dbz-PG.json, the reconciler
   settings and account, binary and image hashes, the commit, in the plan's freeze file.
5. Sessions 0 and 1, each invoked again until closed (480-minute overflow); a failed preflight waits 10 minutes
   and retries, at most 6 times per invocation.
6. Analysis into experiments/protect/results/<plan results folder>/analysis.json.
Every step is logged to OUT_DIR/campaign.jsonl, and each harness invocation's output to OUT_DIR/logs/.
"""
import glob, hashlib, json, os, subprocess, sys, time

import protect_env as pe
import reconcile_protect as rp  # sets pe.RECONCILE_ENV to the plan's settings

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
KEEP = ('verdandi-prot-pg-primary', 'verdandi-prot-pg-standby', 'verdandi-prot-sink')
TRANSIENT = ('verdandi-prot-collector', 'verdandi-prot-sampler', 'verdandi-prot-load', 'verdandi-prot-hog', 'verdandi-prot-reconciler')
SEED = rp.P['seed']
SHAKE_TRIES = 3
PREFLIGHT_RETRIES, PREFLIGHT_WAIT_S = 6, 600
RUNTIME = 'D:/Eidos-Reference-Archive/working/runtime/protect'
MARK_PORT = 57070  # pilot.MARK_PORT

REHEARSAL = '--rehearsal' in sys.argv[2:]
out = os.path.abspath(sys.argv[1])
os.makedirs(out, exist_ok=True)
LOG = os.path.join(out, 'campaign.jsonl')
FREEZE = os.path.join(out, 'freeze-rehearsal.json') if REHEARSAL else rp.FREEZE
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
    """Runs a harness script; its full output is appended to OUT_DIR/logs/<name>.log."""
    env = {k: v for k, v in os.environ.items() if k not in ('VERDANDI_SHORT', 'VERDANDI_SKIP_PREFLIGHT', 'VERDANDI_RECONCILE_FREEZE')}
    if REHEARSAL:
        env.update(VERDANDI_SHORT='1', VERDANDI_SKIP_PREFLIGHT='1', VERDANDI_RECONCILE_FREEZE=FREEZE)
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


def port_excluded(port):
    """The Windows excluded TCP port range that holds `port`, or None (seen 2026-11-11: 57027-57126 held 57070)."""
    r = subprocess.run(['netsh', 'interface', 'ipv4', 'show', 'excludedportrange', 'protocol=tcp'],
                       capture_output=True, text=True, errors='replace')  # Korean headers in the OEM code page
    for line in (r.stdout or '').splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit() and int(parts[0]) <= port <= int(parts[1]):
            return f'{parts[0]}-{parts[1]}'
    return None


def shakedown():
    """Up to SHAKE_TRIES full-length C2DR blocks; returns the first passing one, or None. A rehearsal takes its
    first block whatever its result, since short blocks on a busy host are not judged."""
    for k in range(SHAKE_TRIES):
        d = os.path.join(out, f'shakedown-{k}')
        r = py('reconcile_protect.py', 'shakedown', d, 'C2DR', name=os.path.basename(d))
        if r.returncode:
            log('shakedown_failed', try_=k, tail=(r.stdout + r.stderr)[-800:])
            time.sleep(PREFLIGHT_WAIT_S)
            continue
        found = glob.glob(f'{d}/K-R-try0/0-C2DR/summary.json')
        if not found:
            sd = os.path.join(d, 'shakedown.json')
            rec = json.load(open(sd)).get('K-R') if os.path.exists(sd) else None
            log('shakedown_block_error', try_=k, record=rec, tail=(r.stdout + r.stderr)[-800:])
            continue
        s = json.load(open(found[0]))
        rf = json.load(open(os.path.join(os.path.dirname(found[0]), 'block.json'))).get('reconciler') or {}
        res = {'dir': d, 'valid': s['validity']['valid'], 'host_ok': s['validity'].get('host_ok'),
               'lag_p50_ms': s.get('lag_p50_ms'), 'lag_p99_ms': s.get('lag_p99_ms'), 'write_p50_ms': s.get('write_p50_ms'),
               'reconciler_ok': rf.get('ok'), 'passes_complete_in_window': rf.get('passes_complete_in_window'),
               'passes_ending_in_window': rf.get('passes_ending_in_window'),
               'max_pass_s_ending_in_window': rf.get('max_pass_s_ending_in_window'),
               'statements_ok': (rf.get('statement_check') or {}).get('ok')}
        log('shakedown', try_=k, **res)
        if (res['valid'] and res['reconciler_ok']) or REHEARSAL:
            return res
    return None


def run_session(sched, n, run_dir):
    only = ['--units', json.load(open(sched))['sessions'][n][0]] if REHEARSAL else []
    for _ in range(20):
        for attempt in range(PREFLIGHT_RETRIES):
            held = port_excluded(MARK_PORT)
            if held:
                log('marker_port_excluded', session=n, attempt=attempt, range=held)
                time.sleep(PREFLIGHT_WAIT_S)
                continue
            r = py('reconcile_protect.py', 'run', sched, str(n), run_dir, *only, name=f'session{n}')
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
    held = port_excluded(MARK_PORT)
    if held:
        log('abort', why=f'marker port {MARK_PORT} is in the excluded range {held}; restart winnat (admin)')
        sys.exit(1)
    r = py('reconcile_protect.py', 'install', name='install')
    a = py('reconcile_protect.py', 'account', name='account')
    if r.returncode or a.returncode:
        log('abort', why='install or account failed', tail=(r.stdout + r.stderr + a.stdout + a.stderr)[-800:])
        sys.exit(1)
    if not REHEARSAL:
        time.sleep(60)  # let the host settle after the stops

    first = shakedown()
    if first is None:
        log('abort', why='no passing C2DR shakedown block')
        sys.exit(1)

    sched = os.path.join(out, 'schedule.json')
    r = py('reconcile_protect.py', 'schedule', str(SEED), sched, name='schedule')
    head = sh('git', '-C', REPO, 'rev-parse', 'HEAD').stdout.strip()
    dirty = sh('git', '-C', REPO, 'status', '--porcelain').stdout.strip()
    img = sh('docker', 'image', 'inspect', '-f', '{{.Id}}', 'eclipse-temurin:25-jdk').stdout.strip()
    dbz = json.load(open(os.path.join(HERE, 'freeze-dbz-PG.json')))
    freeze = {'rehearsal': REHEARSAL, 'plan': rp.P['doc'], 'plan_id': rp.PLAN_ID, 'cycle_s': rp.P['cycle_s'],
              'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'commit': head, 'worktree_clean': not dirty, 'worktree_status': dirty.splitlines(),
              'schedule': sched, 'schedule_seed': SEED, 'schedule_sha256': r.stdout.strip().splitlines()[-1],
              'poll_interval_ms': dbz.get('poll_interval_ms'), 'reconciler_settings': pe.RECONCILE_ENV,
              'reconciler_columns': pe.RECONCILE_COLUMNS, 'reconciler_account': pe.reconciler_account_state(),
              'shakedown': first, 'jdk_image': img,
              'bin_sha256': {os.path.basename(p): sha_file(p) for p in sorted(glob.glob(f'{RUNTIME}/bin/*'))},
              'reconcile_bin_sha256': sha_file(f'{RUNTIME}/reconcile/verdandi-cdc'),
              'dbz_runtime_sha256': sha_tree(f'{RUNTIME}/dbz')}
    with open(FREEZE, 'w') as f:
        json.dump(freeze, f, indent=1)
    log('freeze', **{k: freeze[k] for k in ('schedule_sha256', 'poll_interval_ms', 'commit', 'worktree_clean')})

    run_dir = os.path.join(out, 'run')
    ok = all(run_session(sched, n, run_dir) for n in ((0,) if REHEARSAL else (0, 1)))
    log('sessions_done', ok=ok)
    res = out if REHEARSAL else os.path.join(REPO, 'experiments', 'protect', 'results', rp.P['results'])
    os.makedirs(res, exist_ok=True)
    a = py('analyze_reconcile.py', os.path.join(res, 'analysis.json'), sched, run_dir, *(['--selftest'] if REHEARSAL else []),
           name='analysis')
    log('analysis', returncode=a.returncode, stdout=a.stdout[-3000:], stderr=a.stderr[-1500:])
finally:
    for n in stopped:
        r = sh('docker', 'start', n, timeout=300)
        log('container_started', name=n, ok=r.returncode == 0)
    log('campaign_end')
