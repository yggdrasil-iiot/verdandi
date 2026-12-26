"""Verdicts of the PostgreSQL main test (plan v3.4 §5-§6). Reads the session state files written by
main_test.py and computes every registered estimate and verdict; nothing here is tuned after data.

  python analyze_main.py OUT.json SCHEDULE.json RUN_DIR [RUN_DIR ...] [--selftest]

Interval method (v3.4 §5.3): Hodges-Lehmann estimate = median of the Walsh averages of the paired
differences; 95% interval = the k-th smallest and k-th largest Walsh average, k from the exact
null distribution of the Wilcoxon signed-rank statistic for n untied pairs (k-1 = largest t with
P(T+ <= t) <= 0.025). Ties and zeros stay in the Walsh averages; with ties the interval is the same
order-statistic rule, not an exact one. Fewer than 6 pairs give no interval (checked first); six or
more all-zero differences give [0, 0]. Inputs are block percentiles in milliseconds rounded to
0.001 ms by blockstats, recomputed here from the raw block records.

Units (v3.4 §6.1): every attempt of every unit, from every session file, is read and ordered by its
start time. A unit is completed (first attempt whose blocks are all valid), pending (its session has
not finished it), lost (a valid session gave up after its attempts), excluded (attempted only in
invalid sessions) or missing (never attempted). A lost set or restart pair stays lost; make-up
attempts are accepted only for embedded A/A pairs and for units of invalid sessions.

Treatment ledger (v3.4 §6.1, §6.6): C2/C3 treatment outcomes are kept from every attempt of every
session, invalid sessions and replaced attempts included. From a valid block every axis-2 and
resource check counts; from an invalid block only observed hard facts count (collector death, OOM,
source restart, GAP or resync after capture start, unmatched tokens from a successful reconciliation,
an observed resource value over its cap), never a check whose evidence the invalidity concerns.
"""
import csv, gzip, json, math, os, statistics, sys

import scipy
from scipy.stats import wilcoxon

import blockstats
from analyze_p4 import wilcoxon_ci
from main_test import (canonical_hash, validity, session_share, session_closed, makeup_allowed, source_disturbed,
                       FROZEN_SCHEDULE_HASH)

DELTA = {'write_p50_ms': 0.406, 'write_p99_ms': 6.33}  # v3.4 §5, frozen
ERR_ALLOW_PP, LATE_ALLOW_PP = 0.001, 0.05  # v3.4 §6.3, percentage points, fail-only
RETAIN_MAX, WALDIR_MAX, DISK_FREE_MIN = 2 ** 30, 1.5 * 2 ** 30, 20e9  # bytes: 1 GiB, 1.5 GiB (primary), 20 GB
STANDBY_WALDIR_RISE_MAX = 2 ** 30  # standby WAL directory: rise over the same attempt's C1 block (owner, 2026-10-24)
LAG_P99_MAX_MS, LAG_GROWTH, LAG_FLOOR_MS = 1000.0, 2.0, 1.0  # v3.4 §6.7
STALL_MS, STALL_ALPHA = 100, 0.05
AA_N = 6
AA_WIDTH_DIAG = {'write_p50_ms': 0.976, 'write_p99_ms': 12.293}  # v3.4 §6.5: plan_sim.py, 95th pct at n = 6
RECOVERY_LAG_MS, RECOVERY_BIN_S, RECOVERY_MIN_SHARE, RECOVERY_MAX_S = 50, 10, 0.5, 1200
CONFIRMATORY = (('C0', 'C1'), ('C1', 'C2'), ('C1', 'C3'))
SESSION_INVALID_SHARE = 0.25


def hl(d):
    if not d:
        return None, None, None
    est = statistics.median((d[i] + d[j]) / 2 for i in range(len(d)) for j in range(i, len(d)))
    if len(d) < 6:
        return est, None, None
    if all(x == 0 for x in d):
        return 0.0, 0.0, 0.0
    return wilcoxon_ci(d)


def latency_verdict(d, delta, verdict=True):
    est, lo, hi = hl(d)
    out = {'n': len(d), 'hl': est, 'ci95': [lo, hi], 'delta': delta}
    if not verdict:
        return out  # exploratory: estimate and interval only (v3.4 §6.6)
    if hi is None:
        v = 'UNKNOWN'
    elif hi < -delta:
        v = 'ANOMALY'  # counts as non-inferior; investigated (v3.4 §6.2)
    elif hi < delta:
        v = 'NON_INFERIOR'
    elif lo > delta:
        v = 'NOT_PROTECTED'
    else:
        v = 'UNKNOWN'
    return {**out, 'verdict': v}


def fail_only(d, allow, verdict=True):
    est, lo, hi = hl(d)
    out = {'n': len(d), 'hl': est, 'ci95': [lo, hi], 'allowance': allow}
    if not verdict:
        return out
    if lo is None:
        return {**out, 'verdict': 'NO_INTERVAL'}  # cannot fail; reported as such (v3.4 §5.3)
    return {**out, 'verdict': 'FAIL' if lo > allow else 'PASS', 'straddles': lo <= allow < hi}


def block_extra(d):
    """Per-block values not in blockstats: error and deadline shares, stall seconds, first/last-minute
    lag p50, lag-record coverage of acknowledged tokens. The window is measure..stop as marked."""
    marks = {m['label']: m['mono_ns'] for m in (json.loads(l) for l in open(f'{d}/markers.jsonl'))}
    a, b = marks['measure'], marks['stop']
    writes = bad = late250 = 0
    first_end, last_end, tok_end = a + 60e9, b - 60e9, {}
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        t = int(r['sched_ns'])
        if not a <= t < b or r['kind'] != 'w':
            continue
        writes += 1
        if r['outcome'] != 'ok':
            bad += 1
            late250 += 1
        elif int(r['end_ns']) - t > 250e6:
            late250 += 1
        if r['outcome'] == 'ok' and r['token']:
            tok_end[r['token']] = int(r['end_ns'])
    stall = sum(max(0, int(h['late_us']) - STALL_MS * 1000) for h in csv.DictReader(gzip.open(f'{d}/heartbeat.csv.gz', 'rt'))
                if a <= int(h['expected_ns']) < b) / 1e6
    lag_first, lag_last, seen = [], [], 0
    for p in sorted(x for x in os.listdir(d) if x.startswith('lag-') and not x.endswith('-C2s.csv')):
        for row in csv.reader(open(f'{d}/{p}')):
            if len(row) == 2 and row[0] in tok_end:
                seen += 1
                e = tok_end[row[0]]
                (lag_first if e < first_end else lag_last if e >= last_end else []).append((int(row[1]) - e) / 1e6)
    return {'writes': writes, 'bad': bad, 'late250': late250,
            'err_pp': 100 * bad / writes if writes else None, 'late250_pp': 100 * late250 / writes if writes else None,
            'stall_s': stall, 'lag_first_p50_ms': statistics.median(lag_first) if lag_first else None,
            'lag_last_p50_ms': statistics.median(lag_last) if lag_last else None,
            'lag_coverage': seen / len(tok_end) if tok_end else None}


def read_block(r, unit, attempt):
    """One block. block.json (metadata and treatment facts) is read first and kept whatever happens to
    the measurement files; the summary is then recomputed from the raw records (the stored
    summary.json is not trusted) and validity recomputed with the runner's function. A block whose
    measurement files cannot be read is invalid, with its treatment facts still available."""
    d = r['dir']
    b = {'dir': d, 'unit': unit, 'attempt': attempt, 'condition': r['condition'], 'record': r,
         'meta': None, 'summary': None, 'extra': None, 'valid': False, 'validity': None, 'unreadable': None}
    try:
        b['meta'] = json.load(open(f'{d}/block.json'))
    except (OSError, ValueError) as e:
        b['unreadable'] = f'block.json: {type(e).__name__}'
        return b
    if 'error' in r:
        return b  # the block raised or was interrupted: no measurement to recompute
    try:
        s = blockstats.summarize(d)
        v = validity(b['meta'], s, d)
        b.update(summary=s, validity=v, valid=v['valid'], extra=block_extra(d))
    except Exception as e:  # truncated gzip, missing heartbeat or marker, malformed rows
        b['unreadable'] = f'{type(e).__name__}: {e}'[:200]
        b['valid'] = False
    return b


def normalise(att, nblocks):
    """Attempt record of either state format: v3.3/v3.4 dicts, or v3.2 lists of block results."""
    if isinstance(att, dict):
        return att
    return {'tag': None, 'status': 'complete' if len(att) == nblocks else 'failed', 'blocks': att, 'utc_start': ''}


def rate_of(b):
    return b['meta'].get('rate') or b['meta'].get('load', {}).get('rate')


def check_manifest(meta, plan_unit, j):
    """The block must be the frozen schedule's block: condition, rate, seed, restart flag, A/A sign."""
    bad = []
    if meta.get('condition') != plan_unit['blocks'][j]:
        bad.append('condition')
    if meta.get('rate') != plan_unit['rate']:
        bad.append('rate')
    if meta.get('seed') != plan_unit['load_seeds'][j]:
        bad.append('seed')
    if meta.get('restart_scheduled') != plan_unit['restart']:
        bad.append('restart')
    if 'aa_sign' in plan_unit and 'aa_sign' in meta and meta['aa_sign'] != plan_unit['aa_sign']:
        bad.append('aa_sign')
    return bad


def load_units(roots, sched, selftest=False):
    """Returns (units, record): units = uid -> analysed blocks; record = unit statuses, sessions, the
    treatment ledger and every attempted block. Steps (v3.4 §6.1): read every block of every attempt;
    recompute each session's invalid share from the recomputed block validity; check scheduled-session
    membership and the make-up rule in session order (the runner's makeup_allowed, with the recomputed
    session validity); then choose attempts and classify units."""
    plan = {u['id']: u for u in sched['units']}
    sessions_plan = sched['sessions']
    h = canonical_hash(sched)
    states, tags, mismatch = [], set(), []
    for root in roots:
        for f in sorted(os.listdir(root)):
            if not (f.startswith('session') and f.endswith('.json')):
                continue
            st = json.load(open(f'{root}/{f}'))
            if st.get('schedule_hash') != h:
                sys.exit(f'{root}/{f} was run with another schedule')
            flags = [r.get('flags') or {} for r in st.get('runs', [])]
            if not selftest and any(fl.get('short') or fl.get('skip_preflight') for fl in flags):
                sys.exit(f'{root}/{f} contains short-mode or preflight-skipped runs; not registered data')
            if not selftest and not session_closed(st):
                sys.exit(f'{root}/{f} is not closed (queue left or an attempt running); invoke the session again first')
            st['_file'] = f'{root}/{f}'
            st['_start'] = st['runs'][0]['utc_start'] if st.get('runs') else ''
            for uid, u in st['units'].items():
                u['attempts'] = [normalise(a, len(plan[uid]['blocks'])) for a in u['attempts']]
                for a in u['attempts']:
                    if a.get('tag') is not None:
                        if (uid, a['tag']) in tags:
                            sys.exit(f'duplicate attempt {uid} {a["tag"]}')
                        tags.add((uid, a['tag']))
            states.append(st)
    states.sort(key=lambda st: st['_start'])
    # 1. Every block of every attempt, read once.
    blocks = {}
    for st in states:
        for uid, u in st['units'].items():
            for a in u['attempts']:
                for j, r in enumerate(a['blocks']):
                    b = read_block(r, uid, a.get('tag'))
                    if b['meta'] is not None:
                        bad = check_manifest(b['meta'], plan[uid], j)
                        if bad:
                            mismatch.append({'dir': b['dir'], 'fields': bad})
                    blocks[r['dir']] = b
    if mismatch:
        sys.exit(f'blocks do not match the frozen schedule: {mismatch[:5]}')
    # 2. Session validity from the recomputed block validity.
    for st in states:
        st['_share'] = session_share(st, valid=lambda r: blocks[r['dir']]['valid'] and 'error' not in r)
        st['_invalid'] = st['_share'] > SESSION_INVALID_SHARE
    invalid = lambda st: st['_invalid']
    # Completion from the recomputed validity, never the runner's stored flags (review round 7).
    complete = lambda a: a.get('status') == 'complete' and bool(a['blocks']) and all(blocks[r['dir']]['valid'] for r in a['blocks'])
    # 3. Membership and the make-up rule, in session order.
    rejected = []
    for k, st in enumerate(states):
        sid = st.get('session')
        for uid in st['units']:
            if st.get('kind', 'scheduled') == 'scheduled':
                ok = sid is not None and sid < len(sessions_plan) and uid in sessions_plan[sid]
            else:
                ok = makeup_allowed(uid, {s['_file']: s for s in states[:k]}, invalid, complete)
            if not ok:
                rejected.append({'unit': uid, 'session': st['_file']})
    rejected_keys = {(r['unit'], r['session']) for r in rejected}
    # 4. Attempts, statuses, ledger.
    units, status, ledger, entry, errors, all_blocks = {}, {}, [], [], [], []
    for uid in plan:
        # Rejected attempts (membership or make-up rule) still feed the treatment ledger (owner decision
        # 9, review round 7); they are only kept out of selection and unit status.
        every = sorted(((a.get('utc_start') or st['_start'], st, a, (uid, st['_file']) in rejected_keys)
                        for st in states if uid in st['units'] for a in st['units'][uid]['attempts']), key=lambda x: x[0])
        atts = [x for x in every if not x[3]]
        chosen = None
        for _, st, a, rej in every:
            bs = [blocks[r['dir']] for r in a['blocks']]
            for b in bs:
                b['session_invalid'], b['rejected'] = st['_invalid'], rej
                r = b['record']
                all_blocks.append(b)
                if 'error' in r:
                    errors.append({'unit': uid, 'tag': a.get('tag'), 'session_invalid': st['_invalid'], **r})
                if r['condition'] in ('C2', 'C3') and r.get('failure') in ('entry_failure', 'treatment'):
                    entry.append({'unit': uid, 'session_invalid': st['_invalid'], **r})
                if b['meta'] is not None and r['condition'] in ('C2', 'C3') and not b['meta'].get('event'):
                    ledger.append(b)
            if chosen is None and not rej and not st['_invalid'] and complete(a) and \
                    len(bs) == len(plan[uid]['blocks']) and all(b['valid'] for b in bs):
                chosen = bs
        lost = any(st['units'][uid].get('lost') and not st['_invalid'] for st in states
                   if uid in st['units'] and (uid, st['_file']) not in rejected_keys)
        pending = any(not st['units'][uid].get('done') and not st['_invalid'] for st in states
                      if uid in st['units'] and (uid, st['_file']) not in rejected_keys)
        if chosen is not None:
            units[uid], status[uid] = chosen, 'completed'
        elif not atts:
            status[uid] = 'missing'
        elif lost:
            status[uid] = 'lost'
        elif pending:
            status[uid] = 'pending'
        else:
            status[uid] = 'excluded'  # attempted only in invalid sessions
    return units, {'status': status, 'ledger': ledger, 'entry_failures': entry, 'all_blocks': all_blocks, 'errors': errors,
                   'rejected_attempts': rejected,
                   'unreadable_blocks': [{'dir': b['dir'], 'why': b['unreadable']} for b in blocks.values() if b['unreadable']],
                   'sessions': [{'file': st['_file'], 'kind': st.get('kind', 'scheduled'), 'invalid_share': st['_share'],
                                 'invalid': st['_invalid'], 'runner_said_invalid': st.get('session_invalid'),
                                 'closed': session_closed(st)} for st in states]}


def axis2(b):
    s, m, x = b['summary'], b['meta'], b['extra']
    t = m.get('treatment') or {}
    cap, ev = m.get('capture') or {}, m.get('collector_events') or t.get('collector_events') or {}
    first = None if x['lag_first_p50_ms'] is None else max(x['lag_first_p50_ms'], LAG_FLOOR_MS)  # no evidence: fails
    checks = {'alive_at_stop': m.get('collector_alive_at_stop') is True and not t.get('collector_dead'),
              'warmup_converged': m.get('warmup_converged') is True,
              'lag_p99_ok': s.get('lag_p99_ms') is not None and s['lag_p99_ms'] <= LAG_P99_MAX_MS,
              'lag_no_growth': first is not None and x['lag_last_p50_ms'] is not None and x['lag_last_p50_ms'] <= LAG_GROWTH * first,
              'capture_started': ev.get('capture_started') is True,
              'no_unmatched': cap.get('unmatched') == 0,
              'no_gap_or_resync': ev.get('gaps_after_start', 1) == 0 and ev.get('resyncs_after_start', 1) == 0,
              # An unknown OOM state makes the block invalid (validity 'oom_known'), so here only a
              # recorded OOM fails.
              'no_oom': t.get('oom') is not True if 'oom' in t else
              not any((m.get('source_state') or {}).get(n, {}).get('oom_killed') for n in ('primary', 'standby'))}
    return {'pass': all(checks.values()), **checks}


def hard_failures(b):
    """Treatment facts observed in a block regardless of its validity (v3.4 §6.1), from the one
    treatment schema (falling back to the top-level fields of older records). Unmatched tokens count
    only together with another hard fact (owner, 2026-10-24): on their own, in an invalid block, they
    are capture lag the invalidity may concern, and are reported descriptively."""
    m = b['meta'] or {}
    t = m.get('treatment') or {}
    if source_disturbed(t):
        return []  # outside disturbance (owner decision 15): nothing in the block counts as treatment
    cap, ev = m.get('capture') or {}, m.get('collector_events') or t.get('collector_events') or {}
    out = []
    if m.get('collector_alive_at_stop') is False or t.get('collector_dead'):
        out.append('collector_dead')
    if t.get('oom') is True:
        out.append('oom')
        if any((t.get('source_restarted_in_block') or {}).values()):
            out.append('source_restart')
    if ev.get('gaps_after_start', 0) > 0 or ev.get('resyncs_after_start', 0) > 0:
        out.append('gap_or_resync')
    if out and 'error' not in cap and (cap.get('unmatched') or 0) > 0:
        out.append('unmatched')
    return out


def c1_reference(b, blocks):
    """The C1 block of the same attempt with usable standby WAL observations, or None (v3.4 §6.3)."""
    for x in blocks:
        if x['condition'] == 'C1' and x['unit'] == b['unit'] and x['attempt'] == b['attempt'] and x['dir'] != b['dir'] \
                and x['summary'] is not None:
            obs = ((x['summary'].get('sampler') or {}).get('raw') or {}).get('obs') or {}
            if obs.get('standby_waldir', 0) >= 0.9:
                return x
    return None


def resources(b, ref, observed_only=False):
    """Source resource caps for a C2/C3 block (v3.4 §6.3), from raw bytes. For a valid block missing data
    fails; without a usable C1 reference the standby rise is 'no_reference' and left out (absolute caps
    still apply). observed_only (invalid blocks): only a value that is present and over its cap fails."""
    raw = (b['summary'].get('sampler') or {}).get('raw') or {}
    rraw = ((ref or {}).get('summary', {}).get('sampler') or {}).get('raw') or {}
    h = b['summary'].get('host') or {}
    retained, primary = raw.get('logical_retained_bytes_max'), raw.get('primary_waldir_bytes_max')
    sb, sref = raw.get('standby_waldir_bytes_max'), rraw.get('standby_waldir_bytes_max')
    rise = None if sb is None or sref is None else sb - sref
    free = h.get('disk_free_bytes_min')
    chk = lambda v, ok: (None if v is None else ok(v)) if observed_only else (v is not None and ok(v))
    checks = {'retained_ok': chk(retained, lambda v: v <= RETAIN_MAX),
              'primary_waldir_ok': chk(primary, lambda v: v <= WALDIR_MAX),
              'standby_waldir_rise_ok': None if ref is None or (observed_only and rise is None)
              else (rise is not None and rise <= STANDBY_WALDIR_RISE_MAX),
              'disk_ok': chk(free, lambda v: v >= DISK_FREE_MIN)}
    return {'pass': all(v is not False for v in checks.values()), 'dir': b['dir'], 'reference': None if ref is None else ref['dir'],
            'retained_bytes': retained, 'primary_waldir_bytes': primary, 'standby_waldir_rise_bytes': rise,
            'disk_free_bytes_min': free, **checks}


def stall_verdict(pairs, verdict=True):
    """pairs: list of (A block, B block). One-sided signed-rank (Pratt zeros, normal approximation) on
    B-A stall seconds."""
    d = [b['extra']['stall_s'] - a['extra']['stall_s'] for a, b in pairs]
    if not d or all(x == 0 for x in d):
        out = {'n': len(d), 'p': 1.0}
    else:
        out = {'n': len(d), 'p': float(wilcoxon(d, zero_method='pratt', alternative='greater', method='approx').pvalue)}
    if not verdict:
        return out
    if out['p'] >= STALL_ALPHA or len(d) < 6:
        return {**out, 'verdict': 'PASS' if len(d) >= 6 else 'UNKNOWN'}
    # Attribution: B blocks whose stall seconds came with foreign host work over the limit.
    outside = sum(1 for a, b in pairs if ((b['summary'].get('host') or {}).get('foreign_cores_max') or 0) > 0.5)
    return {**out, 'outside_vm_units': outside, 'verdict': 'UNKNOWN' if outside * 2 >= len(pairs) else 'NOT_PROTECTED'}


def triples(units, a_cond, b_cond, rate):
    out = []
    for uid, blocks in sorted(units.items()):
        if uid.startswith(('A', 'E')) or rate_of(blocks[0]) != rate:
            continue
        by = {b['condition']: b for b in blocks}
        if a_cond in by and b_cond in by:
            out.append((by[a_cond], by[b_cond], by.get('C1')))
    return out


def comparison(units, a_cond, b_cond, rate, confirmatory, gate, ledger_fail=()):
    """One comparison. confirmatory: registered verdicts (v3.4 §6.2); otherwise estimates only.
    ledger_fail: resource failures of b_cond blocks from any attempt (v3.4 §6.3), which make the
    comparison NOT_PROTECTED as they make the overall result."""
    tr = triples(units, a_cond, b_cond, rate)
    pairs = [(a, b) for a, b, _ in tr]
    v = confirmatory
    out = {'comparison': f'{b_cond}-{a_cond}', 'rate': rate, 'units': [b['unit'] for _, b in pairs], 'n': len(pairs)}
    for m, delta in DELTA.items():
        out[m] = latency_verdict([b['summary'][m] - a['summary'][m] for a, b in pairs], delta, v)
    out['err_pp'] = fail_only([b['extra']['err_pp'] - a['extra']['err_pp'] for a, b in pairs], ERR_ALLOW_PP, v)
    out['late250_pp'] = fail_only([b['extra']['late250_pp'] - a['extra']['late250_pp'] for a, b in pairs], LATE_ALLOW_PP, v)
    out['stall'] = stall_verdict(pairs, v)
    if b_cond in ('C2', 'C3'):
        out['resource_fail_blocks'] = sorted(set(ledger_fail))
    if not (confirmatory and rate == 400):
        return out
    if gate == 'FAIL':
        out['axis1'] = 'INVALID'  # the embedded A/A gate failed: no comparison is qualified (v3.4 §6.5)
        return out
    lat = [out[m]['verdict'] for m in DELTA]
    if out['err_pp']['verdict'] == 'FAIL' or out['late250_pp']['verdict'] == 'FAIL' or \
            out['stall']['verdict'] == 'NOT_PROTECTED' or out.get('resource_fail_blocks') or 'NOT_PROTECTED' in lat:
        a1 = 'NOT_PROTECTED'
    elif 'UNKNOWN' in lat or out['stall']['verdict'] == 'UNKNOWN':
        a1 = 'UNKNOWN'
    else:
        a1 = 'PROTECTED'
    out['axis1'] = 'INCOMPLETE' if gate == 'INCOMPLETE' and a1 != 'NOT_PROTECTED' else a1
    return out


def rates_by_condition(units):
    """Aggregate error and deadline rates per condition over the analysed 400/s blocks (v3.4 §6.3)."""
    agg = {}
    for blocks in units.values():
        for b in blocks:
            if rate_of(b) != 400 or b['meta'].get('event'):
                continue
            a = agg.setdefault(b['condition'], {'blocks': 0, 'writes': 0, 'bad': 0, 'late250': 0})
            a['blocks'] += 1
            for k in ('writes', 'bad', 'late250'):
                a[k] += b['extra'][k]
    for a in agg.values():
        a['err_pct'] = 100 * a['bad'] / a['writes'] if a['writes'] else None
        a['late250_pct'] = 100 * a['late250'] / a['writes'] if a['writes'] else None
    return agg


def embedded_aa(units):
    res = {}
    for typ in ('restart', 'set', 'all'):
        sel = [b for uid, b in sorted(units.items()) if uid.startswith('A') and
               (typ == 'all' or (b[0]['meta'].get('restart_scheduled') is True) == (typ == 'restart'))]
        res[typ] = {'units': [b[0]['unit'] for b in sel],
                    'orientation': [b[1]['meta'].get('aa_sign') for b in sel]}
        for m, delta in DELTA.items():
            d = [(b[1]['summary'][m] - b[0]['summary'][m]) * b[1]['meta']['aa_sign'] for b in sel]
            est, lo, hi = hl(d)
            w = None if hi is None else hi - lo
            res[typ][m] = {'n': len(d), 'hl': est, 'ci95': [lo, hi], 'bias_ok': est is not None and abs(est) <= delta / 2,
                           'width': w, 'width_flag': w is not None and w > AA_WIDTH_DIAG[m]}
    # Gate (v3.4 §6.5) on all six registered pairs. Fewer: INCOMPLETE until the lost pair is re-run
    # in a make-up session (owner, 2026-10-24).
    n = len(res['all']['units'])
    if n < AA_N:
        res['gate'] = 'INCOMPLETE'
    else:
        res['gate'] = 'PASS' if all(res['all'][m]['bias_ok'] for m in DELTA) else 'FAIL'
    return res


def position_effects(units):
    sets = [b for uid, b in sorted(units.items()) if uid.startswith('S')]
    out = {}
    for k in (1, 2, 3):
        d = [b[k]['summary']['write_p50_ms'] - b[0]['summary']['write_p50_ms'] for b in sets if len(b) > k]
        out[f'set_slot{k + 1}_minus_slot1_p50'] = dict(zip(('hl', 'lo', 'hi'), hl(d)), n=len(d))
    pairs = [b for uid, b in sorted(units.items()) if uid.startswith('P')]
    d = [b[1]['summary']['write_p50_ms'] - b[0]['summary']['write_p50_ms'] for b in pairs]
    out['pair_second_minus_first_p50'] = dict(zip(('hl', 'lo', 'hi'), hl(d)), n=len(d))
    # C1 used as reference after C3 in the same set (review round 4): C3-before-C1 vs C1-before-C3.
    order = lambda b: [x['condition'] for x in b]
    after = [b for b in sets if order(b).index('C3') < order(b).index('C1')]
    before = [b for b in sets if b not in after]
    c1 = lambda bs: statistics.median(next(x for x in b if x['condition'] == 'C1')['summary']['write_p50_ms'] for b in bs) if bs else None
    out['c1_p50_median_after_c3'], out['c1_p50_median_before_c3'] = c1(after), c1(before)
    return out


SENSITIVITY = {
    'a_peak_foreign': 'any block with foreign host work over 1.0 core at any probe sample',
    'b_heartbeat': 'any block with a heartbeat late by more than 100 ms',
    'c_low_perf': 'any block with mean relative processor performance under 250%',
    'd_unscheduled_restart': 'any block whose primary was restarted outside the schedule or during the block',
    'e_agent_plus_foreign': 'any block with agent plus foreign host work averaging over 0.5 core',
}


def excluded_by(rule, b):
    s = b['summary'] or {}
    h = s.get('host') or {}
    if rule == 'a_peak_foreign':
        return (h.get('foreign_cores_max') or 0) > 1.0
    if rule == 'b_heartbeat':
        return (s.get('hb_late_max_ms') or 0) > STALL_MS
    if rule == 'c_low_perf':
        return (h.get('perf_pct_mean') or 0) < 250
    if rule == 'd_unscheduled_restart':
        m = b['meta'] or {}
        t = m.get('treatment') or {}
        return bool(m.get('restart_unscheduled')) or any((t.get('source_restarted_in_block') or {}).values())
    if rule == 'e_agent_plus_foreign':
        return (h.get('agent_cores_mean') or 0) + (h.get('foreign_cores_mean') or 0) > 0.5
    raise KeyError(rule)


def sensitivity(units, rule, gate, ledger_fail):
    """Sensitivity analysis: the confirmatory comparisons without units that have any block matching
    the rule. Policy (v3.4 §6.4): the main A/A gate result and the treatment ledger are kept as they
    are, not recomputed; only the latency, error, deadline and stall statistics are recomputed."""
    drop = sorted(uid for uid, blocks in units.items() if any(excluded_by(rule, b) for b in blocks))
    keep = {uid: b for uid, b in units.items() if uid not in drop}
    comps = []
    for a, b in CONFIRMATORY:
        c = comparison(keep, a, b, 400, True, gate, ledger_fail.get(b, ()))
        comps.append({'comparison': c['comparison'], 'n': c['n'], 'too_few': c['n'] < 6, 'axis1': c.get('axis1'),
                      **{m: {k: c[m].get(k) for k in ('hl', 'ci95', 'verdict')} for m in DELTA},
                      **{m: {k: c[m].get(k) for k in ('hl', 'ci95', 'p', 'verdict')} for m in ('err_pp', 'late250_pp', 'stall')}})
    return {'rule': SENSITIVITY[rule], 'excluded_units': drop, 'comparisons': comps}


def event_outcome(b):
    """C4/C5 block (v3.4 §6.8), reported, not part of the overall result: source write p50/p99 per phase;
    recovery = start of the first complete 10 s bin after the event's end, inside the observation window
    (bins end at most at min('stop', end + 1,200 s), by each token's commit-response time), whose
    median lag is under 50 ms and which holds at least half the tokens of an average 10 s bin before the
    event; GAP and resync after the block's first capture_started; lag-record coverage; WAL maxima."""
    d, ev = b['dir'], b['meta']['event']
    marks = {m['label']: m['mono_ns'] for m in (json.loads(l) for l in open(f'{d}/markers.jsonl'))}
    if f'{ev}-end' not in marks or 'stop' not in marks:
        return {'unit': b['unit'], 'attempt': b['attempt'], 'event': ev, 'status': 'incomplete', 'valid': b['valid']}
    s0, s1, stop = marks[f'{ev}-begin'], marks[f'{ev}-end'], marks['stop']
    horizon = min(stop, s1 + RECOVERY_MAX_S * 1e9)
    phases = [('before', marks['measure'], s0), ('during', s0, s1), ('after_0_5m', s1, min(stop, s1 + 300e9)),
              ('after_5m', s1 + 300e9, stop)]
    lat, end = {k: [] for k, _, _ in phases}, {}
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        if r['kind'] != 'w':
            continue
        t = int(r['sched_ns'])
        for k, a, z in phases:
            if a <= t < z:
                lat[k].append(int(r['end_ns']) - t if r['outcome'] == 'ok' else 5e9)
        if r['outcome'] == 'ok' and r['token']:
            end[r['token']] = int(r['end_ns'])
    before_tokens = sum(1 for e in end.values() if marks['measure'] <= e < s0)
    per_bin = before_tokens / max(1e-9, (s0 - marks['measure']) / (RECOVERY_BIN_S * 1e9))
    bins, lagged = {}, 0
    for p in sorted(x for x in os.listdir(d) if x.startswith('lag-')):
        for row in csv.reader(open(f'{d}/{p}')):
            if len(row) == 2 and row[0] in end:
                e = end[row[0]]
                if marks['measure'] <= e < stop:
                    lagged += 1
                if s1 <= e < horizon:
                    bins.setdefault(int((e - s1) // (RECOVERY_BIN_S * 1e9)), []).append((int(row[1]) - e) / 1e6)
    full = int((horizon - s1) // (RECOVERY_BIN_S * 1e9))  # complete bins inside the window
    rec = next((k * RECOVERY_BIN_S for k in sorted(bins) if k < full
                and len(bins[k]) >= RECOVERY_MIN_SHARE * per_bin and statistics.median(bins[k]) < RECOVERY_LAG_MS), None)
    q = lambda v, p: None if not v else sorted(v)[max(0, math.ceil(p * len(v)) - 1)] / 1e6
    ev_log = b['meta'].get('collector_events') or {}
    raw = (b['summary'].get('sampler') or {}).get('raw') or {}
    window_tokens = sum(1 for e in end.values() if marks['measure'] <= e < stop)
    return {'unit': b['unit'], 'attempt': b['attempt'], 'event': ev, 'status': 'observed', 'valid': b['valid'],
            'session_invalid': b.get('session_invalid'), 'event_s': round((s1 - s0) / 1e9, 1),
            'phases': {k: {'p50_ms': q(v, .5), 'p99_ms': q(v, .99), 'n': len(v)} for k, v in lat.items()},
            'recovery_s': rec, 'recovered_in_window': rec is not None,
            'lag_coverage': lagged / window_tokens if window_tokens else None,
            'gaps_after_start': ev_log.get('gaps_after_start'), 'resyncs_after_start': ev_log.get('resyncs_after_start'),
            'unmatched': (b['meta'].get('capture') or {}).get('unmatched'),
            'primary_waldir_bytes_max': raw.get('primary_waldir_bytes_max'),
            'logical_retained_bytes_max': raw.get('logical_retained_bytes_max')}


def sham_fidelity(units):
    """C2s (v3.4 §6.6): replay coverage on the shared CLOCK_MONOTONIC (replay_done at or after 'stop' with
    every traced call), calls replayed and calls more than 1 ms late."""
    out = []
    for blocks in units.values():
        for b in blocks:
            if b['condition'] != 'C2s':
                continue
            rp = (b['meta'].get('collector_events') or {}).get('replay') or {}
            done = rp.get('replay_done') or {}
            out.append({'unit': b['unit'], 'covers_window': b['validity'].get('replay_covers_window'),
                        'calls': done.get('calls'), 'late_over_1ms': done.get('late_over_1ms'),
                        'trace_seconds': done.get('trace_seconds'), 'elapsed_seconds': done.get('elapsed_seconds')})
    return out


def main(out, schedule_path, roots, selftest=False):
    sched = json.load(open(schedule_path))
    h = canonical_hash(sched)
    if h != FROZEN_SCHEDULE_HASH and not selftest:
        sys.exit(f'schedule hash {h} is not the frozen one')
    units, rec = load_units(roots, sched, selftest)
    status = rec['status']
    aa = embedded_aa(units)
    gate = aa['gate']
    by_dir = {b['dir']: b for b in rec['all_blocks']}
    # Treatment ledger (v3.4 §6.1): 400/s C2/C3 blocks of set units, every attempt and session.
    ledger_rows = []
    for b in rec['ledger']:
        if rate_of(b) != 400 or not b['unit'].startswith('S'):
            continue
        ref = c1_reference(b, rec['all_blocks'])
        if b['valid']:
            a2, rs = axis2(b), resources(b, ref)
            fails = [k for k, v in a2.items() if k != 'pass' and v is False]
        else:
            a2 = None
            rs = resources(b, ref, observed_only=True) if b['summary'] is not None else {'pass': True, 'unavailable': True}
            fails = hard_failures(b)
        cap = (b['meta'].get('capture') or {})
        ledger_rows.append({'dir': b['dir'], 'unit': b['unit'], 'attempt': b['attempt'], 'condition': b['condition'],
                            'block_valid': b['valid'], 'session_invalid': b['session_invalid'], 'unreadable': b['unreadable'],
                            'axis2_failed': fails, 'axis2_checks': a2, 'resources': rs,
                            'unmatched_reported_only': cap.get('unmatched') if not b['valid'] and 'unmatched' not in fails else None})
    ledger_fail = {c: [r['dir'] for r in ledger_rows if r['condition'] == c and not r['resources']['pass']] for c in ('C2', 'C3')}
    conf = [comparison(units, a, b, 400, True, gate, ledger_fail.get(b, ())) for a, b in CONFIRMATORY]
    expl = [comparison(units, a, b, 400, False, gate) for a, b in (('C2', 'C3'), ('C1', 'C2s'), ('C2s', 'C2'))]
    expl += [comparison(units, a, b, 200, False, gate) for a, b in CONFIRMATORY]
    total = {}
    for b in ('C2', 'C3'):  # approximate total effect: sum of the two incremental estimates, descriptive only
        inc = next(c for c in conf if c['comparison'] == f'{b}-C1')
        for m in DELTA:
            x, y = inc[m]['hl'], conf[0][m]['hl']
            total[f'{b}-C0_{m}_sum_of_hl'] = None if x is None or y is None else x + y
    axis2_fail = [r['dir'] for r in ledger_rows if r['axis2_failed']]
    res_fail = sorted(ledger_fail['C2'] + ledger_fail['C3'])
    entry = [e['dir'] for e in rec['entry_failures'] if e['unit'].startswith('S')]
    lost_sets = [u for u, s in status.items() if s == 'lost' and u.startswith('S')]
    axis2_status = 'FAIL' if axis2_fail or entry or lost_sets else \
        ('INCOMPLETE' if any(s != 'completed' for u, s in status.items() if u.startswith('S')) else 'PASS')
    unfinished = sorted(u for u, s in status.items() if u[0] in 'PSA' and s in ('missing', 'pending', 'excluded'))
    lost_aa = [u for u, s in status.items() if u.startswith('A') and s == 'lost']
    axis1 = [c['axis1'] for c in conf]
    # Overall order (v3.4 §6.6): A/A gate FAIL; then any protection or capture failure, which holds even
    # while A/A pairs are incomplete; then unfinished registered work; then establishment.
    if gate == 'FAIL':
        overall = 'INVALID'
    elif axis2_status == 'FAIL' or res_fail or 'NOT_PROTECTED' in axis1:
        overall = 'NOT_PROTECTED'
    elif gate == 'INCOMPLETE' or unfinished or lost_aa:
        overall = 'INCOMPLETE'
    elif all(a == 'PROTECTED' for a in axis1):
        overall = 'PROTECTED'
    else:
        overall = 'NOT_ESTABLISHED'
    selected = {b['dir'] for bs in units.values() for b in bs}
    capture = [{'dir': b['dir'], 'selected': b['dir'] in selected, 'block_valid': b['valid'], 'session_invalid': b['session_invalid'],
                **{k: (b['meta'].get('capture') or {}).get(k) for k in
                   ('source_tokens', 'acked_tokens', 'sink_tokens', 'unmatched', 'acked_not_in_source', 'committed_without_ack',
                    'sink_not_in_source', 'sink_query_failures', 'observed_s_after_drain', 'straddle_s', 'error')}}
               for b in rec['all_blocks'] if b['condition'] in ('C2', 'C3') and b['meta'] is not None]
    report = {'mode': 'SELF-TEST, not registered data' if selftest else 'registered',
              'schedule_sha256': h, 'schedule_frozen': h == FROZEN_SCHEDULE_HASH, 'scipy': scipy.__version__,
              'sessions': rec['sessions'], 'unit_status': status, 'rejected_attempts': rec['rejected_attempts'],
              'unreadable_blocks': rec['unreadable_blocks'],
              'units_analysed': len(units),
              'unscheduled_restarts': sorted(b['dir'] for b in rec['all_blocks'] if b['meta'] and excluded_by('d_unscheduled_restart', b)),
              'embedded_aa': aa, 'confirmatory': conf, 'exploratory': expl,
              'rates_by_condition': rates_by_condition(units),
              'total_effect_descriptive': total, 'position_effects': position_effects(units),
              'axis2': {'status': axis2_status, 'failed_blocks': axis2_fail, 'entry_and_treatment_errors': entry,
                        'lost_set_units': lost_sets, 'ledger': ledger_rows},
              'resource_failed_blocks_any_attempt': res_fail, 'capture_reconciliation': capture,
              'events': [event_outcome(b) for b in rec['all_blocks'] if b['meta'] and b['meta'].get('event') and b['summary']]
              + [{'unit': b['unit'], 'attempt': b['attempt'], 'status': 'unobservable', 'why': b['unreadable']}
                 for b in rec['all_blocks'] if b['meta'] and b['meta'].get('event') and not b['summary'] and 'error' not in b['record']]
              + [{'unit': e['unit'], 'attempt': e.get('tag'), 'status': 'error', 'failure': e.get('failure'), 'error': e.get('error')}
                 for e in rec['errors'] if e['unit'].startswith('E')],
              'sham_fidelity': sham_fidelity(units),
              'reset_covariates': {b['dir']: b['meta'].get('reset_covariates') for b in rec['all_blocks'] if b['meta']},
              'sensitivity': {r: sensitivity(units, r, gate, ledger_fail) for r in SENSITIVITY},
              ('selftest_overall' if selftest else 'overall_incremental_claim'): overall}
    with open(out, 'w') as f:
        json.dump(report, f, indent=1, default=str)
    print(json.dumps({'mode': report['mode'], 'overall': overall, 'aa_gate': gate, 'axis2': axis2_status,
                      'unit_status': {s: sum(1 for v in status.values() if v == s) for s in set(status.values())},
                      'confirmatory': {c['comparison']: c.get('axis1') for c in conf}}, indent=1))


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--selftest']
    main(args[0], args[1], args[2:], selftest='--selftest' in sys.argv[1:])
