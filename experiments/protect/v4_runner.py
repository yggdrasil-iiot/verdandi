"""Runner of the v4 fast design (plan v4 draft) for MySQL, SQL Server and Oracle.

  python v4_runner.py run SCHEDULE.json RUN       main test: continue the run (one invocation)
  python v4_runner.py pilot SCHEDULE.json RUN     pilot: every unit once, no looks

One state file (RUN/state.json) holds every invocation. Each invocation runs at most 480 minutes and
continues the schedule in order. A unit that fails is re-run at once, up to three attempts in the
invocation (v4 runs units in schedule order so that every look is position-balanced); after three
failed attempts it is lost. An invocation whose invalid share exceeds 0.25 is invalid: its attempts
and the looks it took are voided and its units run again in the next invocation (v3.5 §6.1 rule, per
invocation instead of per session).

After each completed set the runner counts the completed sets at the head of the schedule; at a look
it decides the still-open comparisons (v4_rules.sequential); when every comparison is decided, or one
is NOT_PROTECTED, or a set is lost, the remaining sets are skipped and the event blocks run. The
registered analysis (analyze_v4.py) recomputes every decision from the raw records.

A block (v3.5 §3.2 without the PostgreSQL steps): stop the collector; reset (between_blocks: empty
sink and cdc_audit); record reset covariates and the condition assertion; enter the condition (the
logging state, and the collector for C2/C3); sampler and load; warm-up; 'measure'; the window;
'stop'; drain; reconcile (C2/C3); treatment facts; summary and validity.

Warm-up (plan v4 draft §2): at least warmup_min_s for every condition. For C2/C3 the capture backlog
(source cdc_audit rows minus sink sink_audit rows) is sampled every 5 s over the last 60 s of the
minimum and of each further 60 s step; the warm-up ends at the first step whose largest backlog is at
most BACKLOG_S seconds of writes, or at 900 s (not converged). A failed count is an unbounded
backlog. This replaces the PostgreSQL slot-lag bytes, which other engines do not have.
"""
import json, os, shutil, subprocess, sys, time

import blockstats
import protect_env as pe
import v4_engines as eng
from main_test import (SafetyStop, write_json, container_state, collector_events, acked_tokens, save_tokens, audit_tokens,
                       classify, session_share, kill_tree, kill_stale_probes, canonical_hash, DISK_FREE_MIN, MAX_ATTEMPTS,
                       SESSION_INVALID_SHARE, SESSION_MAX_MIN, LOG_FLUSH_S, DRAIN_S, LAG_CHECK_S, WARMUP_MAX_S, PAUSE_S,
                       EVENT_BEFORE_S, EVENT_AFTER_S, source_disturbed)
from pilot import BASE_LOAD, MARK_PORT, mark
from v4_rules import validity, look_verdict

HERE = os.path.dirname(os.path.abspath(__file__))
BACKLOG_S = 12  # [파일럿 후 확정] backlog limit in seconds of writes, the counterpart of PostgreSQL's 16 MiB (about 12 s of WAL)
SHORT = os.environ.get('VERDANDI_SHORT') == '1'  # harness self-test only; never for registered runs
if SHORT:
    LAG_CHECK_S, WARMUP_MAX_S, EVENT_BEFORE_S, EVENT_AFTER_S, PAUSE_S = 15, 150, 20, 40, 20


def warm_up(engine, cond, minimum, rate, log):
    t0 = time.monotonic()
    if cond not in eng.COLLECTOR_CONDS:
        time.sleep(minimum)
        return round(time.monotonic() - t0), True
    limit = BACKLOG_S * rate * BASE_LOAD['write_frac']
    time.sleep(max(0.0, t0 + minimum - LAG_CHECK_S - time.monotonic()))
    step_end = t0 + minimum
    while True:
        worst, samples = 0.0, []
        while time.monotonic() < step_end - 0.5:
            ts = time.monotonic()
            src, snk = eng.audit_count(engine, min(4.0, step_end - ts)), eng.sink_count(min(4.0, step_end - ts))
            v = None if src is None or snk is None else max(0, src - snk)
            samples.append([round(ts - t0, 1), v])
            worst = max(worst, float('inf') if v is None else v)
            time.sleep(max(0.0, min(ts + 5, step_end) - time.monotonic()))
        time.sleep(max(0.0, step_end - time.monotonic()))
        if not samples:
            worst = float('inf')
        log.append({'t': round(time.monotonic() - t0, 1), 'backlog_tokens_max': worst, 'limit': limit, 'n': len(samples),
                    'samples': samples})
        if worst <= limit:
            return round(time.monotonic() - t0), True
        if step_end - t0 >= WARMUP_MAX_S - 0.5:
            return round(time.monotonic() - t0), False
        step_end = min(step_end + LAG_CHECK_S, t0 + WARMUP_MAX_S)


def reconcile(engine, d, drained_at):
    """main_test.reconcile with the engine's source tokens (v3.5 §6.7 rules unchanged)."""
    src = eng.audit_tokens(engine)
    if src is None:
        return {'error': 'source token query failed'}
    deadline = drained_at + DRAIN_S
    have, last_ok, sink_fail, seen_at, straddle = set(), False, 0, None, 0.0
    while True:
        start = time.monotonic()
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


def treatment_facts(engine, d, cond, meta):
    """main_test.treatment_facts with the engine's source containers."""
    t = {'source_state': {n: container_state(name) for n, name in eng.source_names(engine).items()}}
    if cond in eng.COLLECTOR_CONDS:
        t['collector_state'] = container_state(pe.COLLECTOR)
        cl = pe.sh('docker', 'logs', pe.COLLECTOR, check=False)
        if cl.returncode == 0:
            with open(f'{d}/collector.log', 'w') as f:
                f.write(cl.stdout + cl.stderr)
        t['collector_events'] = collector_events(d)
    before = meta.get('source_started_at') or {}
    t['source_restarted_in_block'] = {n: (before.get(n) is not None and s['started_at'] is not None
                                          and s['started_at'] != before.get(n)) for n, s in t['source_state'].items()}
    oom = [s['oom_killed'] for s in t['source_state'].values()] + [(t.get('collector_state') or {}).get('oom_killed')] \
        if cond in eng.COLLECTOR_CONDS else [s['oom_killed'] for s in t['source_state'].values()]
    t['oom'] = True if any(x is True for x in oom) else (None if any(x is None for x in oom) else False)
    t['oom_inspected'] = all(x is not None for x in oom)
    t['source_disturbed'] = source_disturbed(t)
    t['collector_dead'] = cond in eng.COLLECTOR_CONDS and not t['source_disturbed'] and \
        (meta.get('collector_alive_at_stop') is False or (t.get('collector_state') or {}).get('running') is False)
    return t


def run_block(engine, d, cond, rate, seed, warmup_min, window_s, event=None, aa_sign=None):
    free = shutil.disk_usage(os.environ.get('VERDANDI_DOCKER_DRIVE', 'C:\\')).free
    if free < DISK_FREE_MIN:
        raise SafetyStop(f'free disk {free} bytes below {DISK_FREE_MIN:.0f}')
    if os.path.exists(d):
        raise SafetyStop(f'block directory already exists: {d}')
    os.makedirs(d)
    meta = {'engine': engine, 'condition': cond, 'event': event, 'rate': rate, 'seed': seed, 'restart_scheduled': False,
            'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    if aa_sign is not None:
        meta['aa_sign'] = aa_sign
    try:
        return _run_block(engine, d, cond, rate, seed, warmup_min, window_s, event, meta)
    except SafetyStop:
        raise
    except Exception:
        try:
            meta['treatment'] = treatment_facts(engine, d, cond, meta)
            meta['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            write_json(f'{d}/block.json', meta)
        except Exception:
            pass
        raise


def _run_block(engine, d, cond, rate, seed, warmup_min, window_s, event, meta):
    m = eng.env(engine)
    eng.between_blocks(engine)  # stops the collector, empties the sink and cdc_audit
    meta['restarted'] = False
    meta['reset_covariates'] = eng.reset_covariates(engine)
    meta['source_started_at'] = {n: container_state(name)['started_at'] for n, name in eng.source_names(engine).items()}
    write_json(f'{d}/block.json', meta)  # partial record, kept if entry fails
    eng.enter(engine, cond, d)
    state = eng.condition_state(engine)
    collector_up = pe.cid(pe.COLLECTOR) is not None
    audit = eng.audit_count(engine, 30)  # reconciliation counts every cdc_audit row: none may precede the load
    meta['assert'] = {'state': state, 'collector_running': collector_up, 'audit_rows_before_load': audit,
                      'ok': eng.condition_ok(engine, cond, state) and collector_up == (cond in eng.COLLECTOR_CONDS)
                      and audit == 0}
    m.sampler_start(d)
    load = dict(BASE_LOAD, engine=engine, dsn=m.load_dsn(), rate=rate, seed=seed, out='/out', duration=0)
    meta['load'] = load
    with open(f'{d}/load.json', 'w') as f:
        json.dump(load, f)
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sh('docker', 'run', '-d', '--name', pe.LOAD, '--network', pe.NET, '--cpuset-cpus', pe.CPUSET['load'],
          '-p', f'127.0.0.1:{MARK_PORT}:7070', '-v', f'{pe.RUNTIME}/bin:/app:ro', '-v', f'{d}:/out',
          '--entrypoint', '/app/verdandi-load', pe.PG_IMAGE, '-config', '/out/load.json')
    pe.write_containers(d, m.NODES)
    try:
        for attempt in range(100):
            try:
                mark('warmup')
                break
            except OSError:
                if attempt == 99:
                    raise
                time.sleep(0.1)
        wlog = []
        meta['warmup_s'], meta['warmup_converged'] = warm_up(engine, cond, warmup_min, rate, wlog)
        meta['warmup_checks'] = wlog
        mark('measure')
        if event:
            time.sleep(EVENT_BEFORE_S)
            mark(f'{event}-begin')
            eng.force_resync(engine, d) if event == 'C4' else pe.pause(PAUSE_S)
            mark(f'{event}-end')
            time.sleep(EVENT_AFTER_S)
        else:
            time.sleep(window_s)
        mark('stop')
        meta['collector_alive_at_stop'] = (pe.sh('docker', 'inspect', '-f', '{{.State.Running}}', pe.COLLECTOR,
                                                 check=False).stdout.strip() == 'true') if cond in eng.COLLECTOR_CONDS else None
    finally:
        pe.sh('docker', 'stop', '-t', '45', pe.LOAD, check=False)  # SIGTERM: arrivals stop, queue drains
        pe.sh('docker', 'wait', pe.LOAD, check=False)
        drained_at = time.monotonic()
        lg = pe.sh('docker', 'logs', pe.LOAD, check=False)
        with open(f'{d}/load.log', 'w') as f:
            f.write(lg.stdout + lg.stderr)
        pe.sh('docker', 'rm', pe.LOAD, check=False)
    if cond in eng.COLLECTOR_CONDS:
        meta['capture'] = reconcile(engine, d, drained_at)
        time.sleep(LOG_FLUSH_S)
    meta['treatment'] = treatment_facts(engine, d, cond, meta)
    meta['collector_events'] = meta['treatment'].get('collector_events')
    meta['source_state'] = meta['treatment']['source_state']
    pe.sampler_stop()
    meta['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    write_json(f'{d}/block.json', meta)
    s = blockstats.summarize(d)
    s['validity'] = validity(meta, s, d)
    write_json(f'{d}/summary.json', s)
    return meta, s


def salvage(engine, block):
    """Close a block left 'running' by an interrupted invocation (main_test.salvage for any engine)."""
    d, cond = block['dir'], block['condition']
    pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
    pe.sampler_stop()
    if os.path.exists(f'{d}/block.json'):
        try:
            meta = json.load(open(f'{d}/block.json'))
            meta['treatment'] = treatment_facts(engine, d, cond, meta)
            meta['interrupted'] = True
            write_json(f'{d}/block.json', meta)
        except (OSError, ValueError):
            pass
    cls = classify(cond, 'interrupted', d)
    return {'dir': d, 'condition': cond, 'valid': False, 'error': 'interrupted', 'failure': cls, 'entry_failure': False}


def run_unit(sched, u, root, tag, record):
    engine = sched['engine']
    d0 = f'{root}/{u["id"]}-{tag}'
    for j, cond in enumerate(u['blocks']):
        name = f'{d0}/{j}-{cond}'
        record({'dir': name, 'condition': cond, 'status': 'running', 'valid': False}, False)
        try:
            meta, s = run_block(engine, name, cond, u['rate'], u['load_seeds'][j], 30 if SHORT else sched['warmup_min_s'],
                                40 if SHORT else sched['window_s'],
                                event=u['kind'] if u['kind'] in ('C4', 'C5') else None, aa_sign=u.get('aa_sign'))
        except SafetyStop:
            raise
        except Exception as e:  # the block is invalid and the unit is re-run
            pe.sh('docker', 'rm', '-f', pe.LOAD, check=False)
            pe.sampler_stop()
            msg = f'{type(e).__name__}: {e}'[:500]
            cls = classify(cond, msg, name)
            record({'dir': name, 'condition': cond, 'valid': False, 'error': msg, 'failure': cls,
                    'entry_failure': cls == 'entry_failure'}, True)
            pe.event(action='block_error', unit=u['id'], block=j, condition=cond, error=msg, failure=cls)
            return
        record({'dir': name, 'condition': cond, 'valid': s['validity']['valid'],
                'write_p50_ms': s['write_p50_ms'], 'write_p99_ms': s['write_p99_ms']}, True)
        pe.event(action='block_done', unit=u['id'], block=j, condition=cond, valid=s['validity']['valid'],
                 write_p50_ms=s['write_p50_ms'], write_p99_ms=s['write_p99_ms'])


def complete(a):
    return a.get('status') == 'complete' and bool(a['blocks']) and all(b.get('valid') for b in a['blocks'])


def usable(state, a):
    """An attempt that counts: complete, and not from an invocation found invalid."""
    return complete(a) and not state['invocations'][a['invocation']].get('invalid')


def head_sets(sched, state):
    """Completed sets at the head of the schedule, in schedule order, with their per-block values."""
    out = []
    for u in sched['units']:
        if u['kind'] != 'set':
            continue
        st = state['units'].get(u['id']) or {}
        if not st.get('done') or st.get('lost'):
            break
        a = next((a for a in st['attempts'] if usable(state, a)), None)
        if a is None:
            break
        out.append({b['condition']: b for b in a['blocks']})
    return out


def interim(sched, state):
    """Decide the open comparisons at the current look, if one is reached (operational; the analysis
    recomputes it from the raw records)."""
    sets = head_sets(sched, state)
    if len(sets) not in sched['looks'] or str(len(sets)) in state['looks']:
        return
    out = {}
    for a, b in eng.comparisons(sched['engine']):
        key = f'{b}-{a}'
        if key in state['decided']:
            continue
        rows = [(s[b]['write_p50_ms'] - s[a]['write_p50_ms'], s[b]['write_p99_ms'] - s[a]['write_p99_ms']) for s in sets]
        v = look_verdict(rows, sched['delta'], sched['alpha_look'])['verdict']
        if v is None and len(sets) == sched['looks'][-1]:
            v = 'UNKNOWN'  # undecided at the last look
        out[key] = v
        if v:
            state['decided'][key] = {'verdict': v, 'look': len(sets), 'invocation': state['invocation']}
    state['looks'][str(len(sets))] = {'decisions': out, 'invocation': state['invocation']}
    pe.event(action='look', n=len(sets), decisions=out)
    comps = [f'{b}-{a}' for a, b in eng.comparisons(sched['engine'])]
    if all(k in state['decided'] for k in comps) or any(v['verdict'] == 'NOT_PROTECTED' for v in state['decided'].values()):
        state['sets_stopped'] = {'look': len(sets), 'invocation': state['invocation']}


def void_invocation(state, inv):
    """An invalid invocation's attempts and looks do not count: its units run again."""
    for st in state['units'].values():
        if any(a.get('invocation') == inv for a in st['attempts']):
            if not any(complete(a) for a in st['attempts'] if a.get('invocation') != inv and
                       not state['invocations'][a['invocation']].get('invalid')):
                st['done'], st['lost'] = False, False
    state['looks'] = {k: v for k, v in state['looks'].items() if v['invocation'] != inv}
    state['decided'] = {k: v for k, v in state['decided'].items() if v['invocation'] != inv}
    if state.get('sets_stopped') and state['sets_stopped']['invocation'] == inv:
        state['sets_stopped'] = None


def close_interrupted(sched, state):
    for st in state['units'].values():
        for a in st['attempts']:
            if a.get('status') == 'running':
                a['status'] = 'interrupted'
                if a['blocks'] and a['blocks'][-1].get('status') == 'running':
                    a['blocks'][-1] = salvage(sched['engine'], a['blocks'][-1])


def invocation_share(state, inv):
    return session_share({'units': {uid: {'attempts': [a for a in st['attempts'] if a.get('invocation') == inv]}
                                    for uid, st in state['units'].items()}})


def run(schedule_path, root, flags, pilot=False):
    sched = json.load(open(schedule_path))
    h = canonical_hash(sched)
    if not pilot and not SHORT:  # a registered run uses the frozen schedule only
        freeze = f"{HERE}/freeze-v4-{sched['engine']}.json"
        if not os.path.exists(freeze) or json.load(open(freeze)).get('schedule_canonical_sha256') != h:
            sys.exit(f'the schedule is not the frozen one ({freeze})')
    os.makedirs(root, exist_ok=True)
    state_p = f'{root}/state.json'
    state = json.load(open(state_p)) if os.path.exists(state_p) else \
        {'schedule_hash': h, 'engine': sched['engine'], 'kind': 'pilot' if pilot else 'main', 'units': {}, 'invocations': [],
         'looks': {}, 'decided': {}, 'sets_stopped': None}
    if state['schedule_hash'] != h:
        sys.exit('this run directory was run with another schedule')
    close_interrupted(sched, state)
    for k, old in enumerate(state['invocations']):
        if 'utc_end' not in old:  # ended without finishing (crash, reboot): finish it now
            old['invalid_share'] = invocation_share(state, k)
            old['invalid'] = old['invalid_share'] > SESSION_INVALID_SHARE
            old['utc_end'] = 'interrupted'
            if old['invalid']:
                void_invocation(state, k)
    inv = len(state['invocations'])
    state['invocation'] = inv
    rec = {'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'flags': flags}
    state['invocations'].append(rec)
    write_json(state_p, state)
    t0 = time.monotonic()
    try:
        for u in sched['units']:
            st = state['units'].setdefault(u['id'], {'attempts': []})
            if st.get('done') and not (u['kind'] == 'aa' and st.get('lost')
                                       and not any(a.get('invocation') == inv for a in st['attempts'])):
                continue
            st['done'], st['lost'] = False, False
            if u['kind'] == 'set' and not pilot and (state.get('sets_stopped') or
                                                      any(x.get('lost') for k, x in state['units'].items() if k.startswith('S'))):
                continue
            if (time.monotonic() - t0) / 60 >= SESSION_MAX_MIN:
                rec['overflow'] = True
                break
            tries = sum(1 for a in st['attempts'] if a.get('invocation') == inv)
            while tries < MAX_ATTEMPTS and not st.get('done'):
                attempt = {'tag': f'i{inv}-try{tries}', 'invocation': inv, 'status': 'running', 'blocks': [],
                           'utc_start': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
                st['attempts'].append(attempt)
                write_json(state_p, state)

                def record(res, replace, attempt=attempt):
                    if replace and attempt['blocks'] and attempt['blocks'][-1].get('status') == 'running':
                        attempt['blocks'][-1] = res
                    else:
                        attempt['blocks'].append(res)
                    write_json(state_p, state)

                run_unit(sched, u, root, attempt['tag'], record)
                attempt['status'] = 'complete' if len(attempt['blocks']) == len(u['blocks']) and \
                    not any('error' in b for b in attempt['blocks']) else 'failed'
                attempt['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                tries += 1
                if complete(attempt):
                    st['done'] = True
                elif tries >= MAX_ATTEMPTS:
                    st['done'], st['lost'] = True, True
                write_json(state_p, state)
            if u['kind'] == 'set' and not pilot:
                interim(sched, state)
                write_json(state_p, state)
    except SafetyStop as e:
        rec['safety_stop'] = str(e)
        close_interrupted(sched, state)
    rec['invalid_share'] = invocation_share(state, inv)
    rec['invalid'] = rec['invalid_share'] > SESSION_INVALID_SHARE
    if rec['invalid']:
        void_invocation(state, inv)
    rec['utc_end'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    write_json(state_p, state)
    eng.env(sched['engine']).collector_stop()
    return state


def with_host_probe(root, fn, *a):
    """Preflight, then the host probe for the whole invocation (main_test.with_host_probe)."""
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
        return fn(*a, flags)
    finally:
        kill_tree(probe.pid)


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('run', 'pilot'):
        sys.exit(__doc__)
    root = pe.host_path(sys.argv[3])
    with_host_probe(root, lambda flags: run(sys.argv[2], root, flags, pilot=sys.argv[1] == 'pilot'))
