"""Source protection of the reconciler next to the Debezium collector: a short paired comparison on the v3.5
harness. VERDANDI_PROT_RECONCILE_PLAN picks the registered plan (PLANS below): main (the default,
docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md, run 2026-11-10) or B (the read-rate budget,
docs/PROTECTION-TEST-PLAN-RECONCILE-B-PG-20261112.md).

  python reconcile_protect.py schedule SEED OUT.json     generate the schedule (done once, at freeze)
  python reconcile_protect.py hash SCHEDULE.json         print the schedule's canonical hash
  python reconcile_protect.py install                    build verdandi-cdc (reconcile-source) into the runtime
  python reconcile_protect.py account                    create or re-assert the reconciler account
  python reconcile_protect.py run SCHEDULE.json SESSION RUN [--units ID,ID]
  python reconcile_protect.py shakedown RUN [COND,COND]  unregistered blocks (default C1,C2D,C2DR), with preflight

Three conditions on the primary, every block through main_test.run_block unchanged:
  C1    logical WAL, no collector
  C2D   the Debezium Engine collector exactly as in dbz_protect.py (poll.interval.ms from freeze-dbz-PG.json)
  C2DR  C2D plus the reconciler's source-only mode (verdandi-cdc reconcile-source: the source statements of each
        reconcile chunk, no sink reads) under its own account verdandi_reconcile, on the collector's cpuset
A C2DR block runs the C2D path; the reconciler starts once the collector streams and stops right after the
'stop' marker. Its facts (chunks, passes, the primary's log of its statements) go into block.json under
'reconciler', and the block is labelled C2DR.
"""
import argparse, json, os, re, subprocess, sys

import main_test as mt
import protect_env as pe
import dbz_protect as dp

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SETS, RATE = 12, 400
CONDS = ['C1', 'C2D', 'C2DR']
MINUTES_PER_SET = 47.0  # three blocks of about 15 min plus the Debezium initial sync (plan §3)
# Per registered plan: document, freeze file, schedule seed, unit prefix, results folder, reconciler settings and
# the C2DR pass requirement (cycle_s None: at least one pass that begins and ends in the window, plan main §4;
# a number: at least one pass ends in the window and every pass ending in it took at most cycle_s, plan B §4).
PLANS = {
    'main': {'doc': 'docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md', 'freeze': 'freeze-reconcile-PG.json',
             'seed': 20261030, 'prefix': 'R', 'results': 'reconcile-main', 'cycle_s': None,
             # VERDANDI_ALLOW_UNBUDGETED: since the source-read permit (2026-11-12) an unbudgeted reconciler must be
             # asked for explicitly; the plan's reconciler behaves as it did in its registered run.
             'env': {'VERDANDI_RECONCILE_CHUNK': '5000', 'VERDANDI_RECONCILE_GAP_MS': '200', 'VERDANDI_RECONCILE_TIMEOUT_MS': '2000',
                     'VERDANDI_ALLOW_UNBUDGETED': '1'}},
    'B': {'doc': 'docs/PROTECTION-TEST-PLAN-RECONCILE-B-PG-20261112.md', 'freeze': 'freeze-reconcile-B-PG.json',
          'seed': 20261112, 'prefix': 'B', 'results': 'reconcile-b', 'cycle_s': 360,
          'env': {'VERDANDI_RECONCILE_RATE': '3000', 'VERDANDI_RECONCILE_CHUNK': '1000', 'VERDANDI_RECONCILE_GAP_MS': '1',
                  'VERDANDI_RECONCILE_TIMEOUT_MS': '2000'}},
}
PLAN_ID = os.environ.get('VERDANDI_PROT_RECONCILE_PLAN', 'main')
P = PLANS[PLAN_ID]
if not os.environ.get('VERDANDI_PROT_RECONCILE_ENV'):  # a shakedown sweep's own settings win (protect_env)
    pe.RECONCILE_ENV = P['env']
FREEZE = os.path.join(HERE, P['freeze'])  # written at the freeze
if mt.SHORT and os.environ.get('VERDANDI_RECONCILE_FREEZE'):
    FREEZE = os.environ['VERDANDI_RECONCILE_FREEZE']  # campaign rehearsal (self-test) only
FROZEN = json.load(open(FREEZE)) if os.path.exists(FREEZE) else {}
FROZEN_SCHEDULE_HASH = FROZEN.get('schedule_sha256')

dp.BASE['C2DR'] = 'C2'  # the Debezium collector path of dbz_protect (and its validity and classify mapping)
R = {'on': False, 'dir': None, 'start': None, 'stop': None}


# ---------------------------------------------------------------- schedule

def make_schedule(seed):
    """12 sets: each of the six orders of C1, C2D, C2DR twice, in a seeded random order (as dbz_protect)."""
    s = dp_schedule(seed)
    s['plan'] = os.path.splitext(os.path.basename(P['doc']))[0]
    for u in s['units']:
        u['id'] = P['prefix'] + u['id'][1:]
    s['sessions'] = [[P['prefix'] + x[1:] for x in ses] for ses in s['sessions']]
    return s


def dp_schedule(seed):
    conds, mins = dp.CONDS, dp.MINUTES_PER_SET
    dp.CONDS, dp.MINUTES_PER_SET = CONDS, MINUTES_PER_SET
    try:
        return dp.make_schedule(seed)
    finally:
        dp.CONDS, dp.MINUTES_PER_SET = conds, mins


# ---------------------------------------------------------------- reconciler next to the collector

DBZ_COLLECTOR_START = pe.collector_start  # dbz_protect's switch between the Go and the Debezium collector


def collector_start(cond, out, timeout=900, trace=False):
    took = DBZ_COLLECTOR_START(cond, out, timeout, trace)
    if R['on']:
        R['start'] = pe.reconciler_start(out)
    return took


pe.collector_start = collector_start
ORIG_MARK = mt.mark


def mark(label):
    ORIG_MARK(label)
    if label == 'stop' and R['on'] and R['start'] and R['stop'] is None:
        R['stop'] = pe.reconciler_stop(R['dir'], R['start']['since']) or {}


mt.mark = mark
DP_RUN_BLOCK = mt.run_block  # dbz_protect.run_block


def run_block(d, cond, *a, **kw):
    pe.sh('docker', 'rm', '-f', pe.RECONCILER, check=False)  # never left running into another block
    R.update(on=cond == 'C2DR', dir=d, start=None, stop=None)
    try:
        return DP_RUN_BLOCK(d, cond, *a, **kw)
    finally:
        if R['on']:
            if R['start'] and R['stop'] is None:  # the block ended before 'stop' (error or interruption)
                R['stop'] = pe.reconciler_stop(d, R['start']['since']) or {}
            pe.sh('docker', 'rm', '-f', pe.RECONCILER, check=False)
            p = f'{d}/block.json'
            if os.path.exists(p):
                meta = json.load(open(p))
                meta['reconciler'] = reconciler_facts(d, R['start'], R['stop'])
                mt.write_json(p, meta)
        R.update(on=False, dir=None, start=None, stop=None)


mt.run_block = run_block


# ---------------------------------------------------------------- reconciler facts

# The primary's log of the reconciler's statements (log_statement=all for its role only). Simple-protocol
# statements are logged as "statement:", extended-protocol ones as "execute <name>:"; continuation lines of a
# multi-line statement start with a tab.
LOG_LINE = re.compile(r'^\S+ \S+ \S+ \[(\d+)\] (\w+):  (.*)$')
STATEMENT = re.compile(r'^(?:statement|execute [^:]+): (.*)$', re.S)
TABLE_READ = re.compile(r'\bFROM\s+public\.cdc_src\b', re.I)


def statement_kind(sql):
    s = ' '.join(sql.split()).rstrip(';')
    if re.fullmatch(r'(?i)begin isolation level repeatable read read only', s):
        return 'begin_ro'
    if re.fullmatch(r'(?i)begin\b.*', s):
        return 'begin_other'
    if re.fullmatch(r'(?i)SET LOCAL statement_timeout = \d+', s):
        return 'set_local_timeout'
    if re.fullmatch(r'(?i)(commit|rollback)', s):
        return 'end'
    if re.match(r'(?i)SELECT\b', s):
        return 'select'
    return 'other'


def parse_statements(lines):
    """[(pid, sql)] from the primary's log lines, joining continuation lines."""
    out, cur = [], None
    for line in lines:
        line = line.rstrip('\n')
        m = LOG_LINE.match(line)
        if m:
            cur = None
            if m.group(2) == 'LOG':
                s = STATEMENT.match(m.group(3))
                if s:
                    cur = [m.group(1), s.group(1)]
                    out.append(cur)
        elif cur is not None and line.startswith('\t'):
            cur[1] += '\n' + line
    return [(p, s) for p, s in out]


def statement_check(statements):
    """Every statement a SELECT, a READ ONLY REPEATABLE READ begin, its SET LOCAL statement_timeout or its end, and
    every read of cdc_src inside such a transaction. The L0 read and the start-up catalog read are SELECTs that
    read no table, sent outside the transaction (plan §2)."""
    kinds, in_ro, outside, other = {}, {}, 0, []
    for pid, sql in statements:
        k = statement_kind(sql)
        kinds[k] = kinds.get(k, 0) + 1
        if k == 'begin_ro':
            in_ro[pid] = True
        elif k == 'end':
            in_ro[pid] = False
        elif k == 'select' and TABLE_READ.search(sql) and not in_ro.get(pid):
            outside += 1
        if k in ('other', 'begin_other') and len(other) < 5:
            other.append(sql[:200])
    ok = bool(statements) and outside == 0 and not other and kinds.get('begin_ro', 0) > 0
    return {'statements': len(statements), 'kinds': kinds, 'sessions': len({p for p, _ in statements}),
            'table_reads_outside_ro': outside, 'other_sample': other, 'ok': ok}


def window_ns(d):
    try:
        m = {x['label']: x['realtime_ns'] for x in map(json.loads, open(f'{d}/markers.jsonl'))}
        return m.get('measure'), m.get('stop')
    except (OSError, ValueError, KeyError):
        return None, None


def pass_facts(events, measure, stop):
    """Chunks and passes from the reconciler's events. A pass is complete in the window when it began (the start
    event or the previous pass's end) at or after 'measure' and ended at or before 'stop'. Passes ending in the
    window are those whose end lies in ['measure', 'stop'], whenever they began; their longest duration is kept."""
    begin = next((e['utc'] for e in events if e.get('type') == 'reconcile_source_started'), None)
    chunks = [e for e in events if e.get('type') == 'reconcile_chunk']
    passes, complete, prev, ending = [], 0, begin, []
    for e in events:
        if e.get('type') == 'reconcile_pass':
            passes.append({'pass': e['pass'], 'chunks': e.get('chunks'), 'stalled': e.get('stalled'),
                           'seconds': None if prev is None else round((e['utc'] - prev) / 1e9, 1)})
            if None not in (prev, measure, stop) and prev >= measure and e['utc'] <= stop:
                complete += 1
            if None not in (prev, measure, stop) and measure <= e['utc'] <= stop:
                ending.append(passes[-1]['seconds'])
            prev = e['utc']
    in_win = [c for c in chunks if None not in (measure, stop) and measure <= c['utc'] < stop]
    read = sorted(c['read_ms'] for c in chunks)
    return {'chunks': len(chunks), 'chunks_in_window': len(in_win), 'rows_in_window': sum(c['rows'] for c in in_win),
            'passes': len(passes), 'passes_complete_in_window': complete, 'passes_ending_in_window': len(ending),
            'max_pass_s_ending_in_window': max(ending, default=None), 'pass_log': passes,
            'retries': sum(1 for e in events if e.get('type') == 'reconcile_chunk_retry'),
            'stalls': sum(1 for e in events if e.get('type') == 'reconcile_stalled'),
            'read_ms_p50': read[len(read) // 2] if read else None, 'read_ms_max': read[-1] if read else None}


def reconciler_facts(d, start, stop):
    """Per C2DR block: start record, state at stop, chunk and pass counts, the statement check; `ok` is the plan's
    C2DR requirement (the plan's pass requirement, see PLANS, and every statement of the allowed kinds)."""
    if start is None:
        return {'started': False, 'ok': False}
    events = []
    try:
        for line in open(f'{d}/reconciler.log', errors='replace'):
            if line.startswith('{'):
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    measure, stop_ns = window_ns(d)
    pf = pass_facts(events, measure, stop_ns)
    try:
        st = statement_check(parse_statements(open(f'{d}/reconciler-source.log', errors='replace')))
    except OSError:
        st = {'ok': False, 'error': 'no reconciler-source.log'}
    alive = (stop or {}).get('running_at_stop') is True
    return {'started': True, 'start': start, 'stop': stop, **pf, 'statement_check': st, 'alive_at_stop': alive,
            'cycle_s': P['cycle_s'], 'passes_ok': passes_ok(pf, P['cycle_s']),
            'ok': alive and passes_ok(pf, P['cycle_s']) and pf['stalls'] == 0 and st['ok']}


def passes_ok(pf, cycle_s):
    if cycle_s is None:
        return pf['passes_complete_in_window'] >= 1
    return pf['passes_ending_in_window'] >= 1 and pf['max_pass_s_ending_in_window'] <= cycle_s


# ---------------------------------------------------------------- install and run

def install():
    """Builds src/cdc for linux into RECONCILE_BIN; the frozen bin/ of v3.5 is left alone."""
    os.makedirs(pe.RECONCILE_BIN, exist_ok=True)
    env = dict(os.environ, GOOS='linux', GOARCH='amd64', CGO_ENABLED='0')
    subprocess.run(['go', '-C', os.path.join(REPO, 'src', 'cdc'), 'build', '-trimpath', '-o',
                    f'{pe.RECONCILE_BIN}/verdandi-cdc', '.'], check=True, env=env)
    print(json.dumps({'installed': f'{pe.RECONCILE_BIN}/verdandi-cdc'}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('schedule')
    s.add_argument('seed', type=int)
    s.add_argument('out')
    h = sub.add_parser('hash')
    h.add_argument('schedule')
    sub.add_parser('install')
    sub.add_parser('account')
    r = sub.add_parser('run')
    r.add_argument('schedule')
    r.add_argument('session', type=int)
    r.add_argument('run')
    r.add_argument('--units')
    k = sub.add_parser('shakedown')
    k.add_argument('run')
    k.add_argument('conds', nargs='?', default='C1,C2D,C2DR')
    a = ap.parse_args()
    if a.cmd == 'schedule':
        sched = make_schedule(a.seed)
        mt.write_json(a.out, sched)
        print(mt.canonical_hash(sched))
    elif a.cmd == 'hash':
        print(mt.canonical_hash(json.load(open(a.schedule))))
    elif a.cmd == 'install':
        install()
    elif a.cmd == 'account':
        pe.reconciler_account()
    elif a.cmd == 'shakedown':
        pe.reconciler_account()
        blocks = a.conds.split(',')
        unit = {'id': 'K-R', 'kind': 'set3', 'rate': RATE, 'blocks': blocks, 'restart': False,
                'load_seeds': [87 + j for j in range(len(blocks))]}
        mt.with_host_probe(a.run, mt.shakedown, a.run, [unit])
    else:
        if os.environ.get('VERDANDI_PROT_RECONCILE_ENV'):
            sys.exit('VERDANDI_PROT_RECONCILE_ENV is for unregistered shakedowns only')
        if not mt.SHORT and not FROZEN_SCHEDULE_HASH:
            sys.exit('no frozen schedule hash: registered runs start after the freeze')
        pe.reconciler_account()
        mt.FROZEN_SCHEDULE_HASH = FROZEN_SCHEDULE_HASH or mt.canonical_hash(json.load(open(a.schedule)))
        only = a.units.split(',') if a.units else None
        st = mt.with_host_probe(a.run, mt.run_session, a.schedule, a.session, a.run, only)
        print(json.dumps({k: st.get(k) for k in ('session', 'invalid_share', 'session_invalid', 'safety_stop')}))


if __name__ == '__main__':
    main()
