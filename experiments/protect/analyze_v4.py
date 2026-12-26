"""Registered analysis of the v4 fast design (plan v4 draft). Reads RUN/state.json written by v4_runner.py
and recomputes every block, look and verdict from the raw records; the runner's stored flags and
looks are not trusted.

  python analyze_v4.py OUT.json SCHEDULE.json RUN [--selftest]

Steps:
1. Every block of every attempt is read (block.json first, then the summary and v4 validity
   recomputed from the raw records).
2. Each invocation's invalid share is recomputed; an invocation over 0.25 is invalid and its
   attempts do not count (they still feed the treatment ledger).
3. A unit is completed by its first complete attempt (all blocks valid) in a valid invocation; lost
   after three failed attempts in one valid invocation; otherwise pending, excluded or missing.
4. Sequential confirmatory comparisons (v4 §3): over the completed sets at the head of the schedule,
   at each look the exact Walsh-average interval at one-sided alpha_look decides PASS (both upper
   limits below the margins) or NOT_PROTECTED (either lower limit above); undecided at the last look
   is UNKNOWN; data that end before a decision leave the comparison open (INCOMPLETE). Error and
   deadline shares (fail-only, at alpha_look) and the stall test (v3.5) use the units up to the look
   that decided.
5. Embedded A/A gate over six set-type pairs: pooled Hodges-Lehmann of (second - first) x sign
   within +-delta/2 for p50 and p99 (PASS / FAIL / INCOMPLETE).
6. Treatment ledger over every C2/C3 set block of every attempt: axis 2 from valid blocks, hard
   facts from invalid ones; resource check: Docker drive free disk.
7. Overall (v3.5 §6.6 order): INVALID, NOT_PROTECTED, INCOMPLETE, PROTECTED, NOT_ESTABLISHED.
"""
import json, os, statistics, sys

import scipy

import blockstats
import v4_engines as eng
from analyze_main import (axis2, hard_failures, block_extra, stall_verdict, event_outcome, hl, excluded_by, SENSITIVITY,
                          ERR_ALLOW_PP, LATE_ALLOW_PP)
from analyze_p4 import wilcoxon_ci
from main_test import canonical_hash, session_share
from v4_rules import validity, sequential

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_INVALID_SHARE = 0.25
DISK_FREE_MIN = 20e9
AA_N = 6
M = ('write_p50_ms', 'write_p99_ms')


def read_block(r, unit, attempt):
    d = r['dir']
    b = {'dir': d, 'unit': unit, 'attempt': attempt, 'condition': r['condition'], 'record': r, 'meta': None,
         'summary': None, 'extra': None, 'valid': False, 'validity': None, 'unreadable': None}
    try:
        b['meta'] = json.load(open(f'{d}/block.json'))
    except (OSError, ValueError) as e:
        b['unreadable'] = f'block.json: {type(e).__name__}'
        return b
    if 'error' in r:
        return b
    try:
        s = blockstats.summarize(d)
        v = validity(b['meta'], s, d)
        b.update(summary=s, validity=v, valid=v['valid'], extra=block_extra(d))
    except Exception as e:
        b['unreadable'] = f'{type(e).__name__}: {e}'[:200]
    return b


def check_manifest(meta, u, j, engine):
    event = u['kind'] if u['kind'] in ('C4', 'C5') else None
    bad = [k for k, want in (('condition', u['blocks'][j]), ('rate', u['rate']), ('seed', u['load_seeds'][j]),
                             ('engine', engine), ('event', event), ('restart_scheduled', u['restart']))
           if meta.get(k) != want]
    if 'aa_sign' in u and meta.get('aa_sign') != u['aa_sign']:
        bad.append('aa_sign')
    return bad


def load(sched, root, selftest):
    state = json.load(open(f'{root}/state.json'))
    if state['schedule_hash'] != canonical_hash(sched):
        sys.exit('the run was made with another schedule')
    flags = [inv.get('flags') or {} for inv in state['invocations']]
    if not selftest and any(f.get('short') or f.get('skip_preflight') for f in flags):
        sys.exit('short-mode or preflight-skipped invocations: not registered data')
    if not selftest:
        freeze = f"{HERE}/freeze-v4-{sched['engine']}.json"
        if not os.path.exists(freeze) or json.load(open(freeze)).get('schedule_canonical_sha256') != canonical_hash(sched):
            sys.exit(f'the schedule is not the frozen one ({freeze})')
        if any(a.get('status') == 'running' for u in state['units'].values() for a in u['attempts']) or                 any('utc_end' not in inv for inv in state['invocations']):
            sys.exit('an invocation or attempt is not closed; invoke the runner again first')
    plan = {u['id']: u for u in sched['units']}
    blocks, mismatch, tags = {}, [], set()
    for uid, st in state['units'].items():
        if uid not in plan:
            sys.exit(f'unit {uid} is not in the schedule')
        for a in st['attempts']:
            if (uid, a['tag']) in tags:
                sys.exit(f'duplicate attempt {uid} {a["tag"]}')
            tags.add((uid, a['tag']))
            for j, r in enumerate(a['blocks']):
                if r['dir'] in blocks:
                    sys.exit(f'block directory used twice: {r["dir"]}')
                b = read_block(r, uid, a['tag'])
                if b['meta'] is not None and check_manifest(b['meta'], plan[uid], j, sched['engine']):
                    mismatch.append(b['dir'])
                blocks[r['dir']] = b
    if mismatch:
        sys.exit(f'blocks do not match the schedule: {mismatch[:5]}')
    ninv = len(state['invocations'])
    share = [session_share({'units': {uid: {'attempts': [a for a in st['attempts'] if a.get('invocation') == i]}
                                      for uid, st in state['units'].items()}},
                           valid=lambda r: blocks[r['dir']]['valid'] and 'error' not in r) for i in range(ninv)]
    invalid = [s > SESSION_INVALID_SHARE for s in share]
    complete = lambda a: a.get('status') == 'complete' and bool(a['blocks']) and all(blocks[r['dir']]['valid'] for r in a['blocks'])
    units, status, ledger, entry = {}, {}, [], []
    for uid, u in plan.items():
        st = state['units'].get(uid) or {'attempts': []}
        chosen, per_inv, lost_at = None, {}, None
        for a in st['attempts']:
            bs = [blocks[r['dir']] for r in a['blocks']]
            inv_bad = invalid[a['invocation']]
            for b in bs:
                b['invocation_invalid'] = inv_bad
                if b['condition'] in eng.COLLECTOR_CONDS and u['kind'] == 'set' and b['meta'] is not None:
                    ledger.append(b)
                if b['condition'] in eng.COLLECTOR_CONDS and b['record'].get('failure') in ('entry_failure', 'treatment') \
                        and u['kind'] == 'set':
                    entry.append({'unit': uid, 'invocation_invalid': inv_bad, **b['record']})
            if not inv_bad and lost_at is None:
                per_inv.setdefault(a['invocation'], []).append(a)
                if chosen is None and complete(a) and len(bs) == len(u['blocks']):
                    chosen = bs
                v = per_inv[a['invocation']]
                if chosen is None and u['kind'] == 'set' and len(v) >= 3 and not any(complete(x) for x in v):
                    lost_at = a['invocation']  # a set lost in a valid invocation stays lost
        if chosen is not None:
            units[uid], status[uid] = chosen, 'completed'
        elif not st['attempts']:
            status[uid] = 'missing'
        elif any(len(v) >= 3 and not any(complete(a) for a in v) for v in per_inv.values()):
            status[uid] = 'lost'
        elif per_inv:
            status[uid] = 'pending'
        else:
            status[uid] = 'excluded'
    return state, units, status, ledger, entry, list(blocks.values()), \
        [{'invocation': i, 'invalid_share': share[i], 'invalid': invalid[i]} for i in range(ninv)]


def by_cond(blocks):
    return {b['condition']: b for b in blocks}


def comparison(sched, units, set_ids, a, b, gate='PASS', resource_fail=()):
    """One confirmatory comparison. The fail-only and stall rules are applied only at a registered
    look that decided (or the last look); before that they are reported without a verdict. The A/A
    gate and resource failures of the B condition qualify the comparison as in v3.5 §6.3 and §6.5."""
    rows, pairs = [], []
    for uid in set_ids:
        x = by_cond(units[uid])
        rows.append(tuple(x[b]['summary'][m] - x[a]['summary'][m] for m in M))
        pairs.append((x[a], x[b]))
    seq = sequential(rows, sched['looks'], sched['delta'], sched['alpha_look'])
    at_look = 'look' in seq
    used = pairs[:seq['look']] if at_look else pairs
    conf = 1 - 2 * sched['alpha_look']

    def fo(key, allow):  # fail-only rule at the deciding look (v3.5 §6.3, at alpha_look)
        d = [y['extra'][key] - x['extra'][key] for x, y in used]
        if len(d) < 6:
            return {'n': len(d), 'ci': None, 'verdict': 'NO_INTERVAL' if at_look else None, 'allowance': allow}
        _, lo, hi = wilcoxon_ci(d, conf)
        return {'n': len(d), 'ci': [lo, hi], 'verdict': ('FAIL' if lo > allow else 'PASS') if at_look else None,
                'allowance': allow}

    stall = stall_verdict(used, verdict=at_look)
    out = {'comparison': f'{b}-{a}', 'units': set_ids[:len(used)], 'sequential': seq,
           'err_pp': fo('err_pp', ERR_ALLOW_PP), 'late250_pp': fo('late250_pp', LATE_ALLOW_PP), 'stall': stall,
           'resource_fail_blocks': sorted(resource_fail)}
    v = seq['verdict']
    if v == 'NOT_PROTECTED' or out['err_pp']['verdict'] == 'FAIL' or out['late250_pp']['verdict'] == 'FAIL' or             stall.get('verdict') == 'NOT_PROTECTED' or resource_fail:
        a1 = 'NOT_PROTECTED'
    elif v is None:
        a1 = 'INCOMPLETE'
    elif v == 'UNKNOWN' or stall.get('verdict') == 'UNKNOWN':
        a1 = 'UNKNOWN'
    else:
        a1 = 'PROTECTED'
    if gate == 'FAIL':
        a1 = 'INVALID'  # the embedded A/A gate failed: no comparison is qualified (v3.5 §6.5)
    elif gate == 'INCOMPLETE' and a1 != 'NOT_PROTECTED':
        a1 = 'INCOMPLETE'
    out['axis1'] = a1
    return out


def position_effects(units, set_ids):
    """Report only (v3.5 §6.4): per slot, the median over sets of (block p50 - its set's mean p50)."""
    out = {}
    for uid in set_ids:
        bs = units[uid]
        mean = statistics.mean(b['summary']['write_p50_ms'] for b in bs)
        for k, b in enumerate(bs):
            out.setdefault(f'slot{k + 1}', []).append(b['summary']['write_p50_ms'] - mean)
    return {k: {'median_ms': statistics.median(v), 'n': len(v)} for k, v in out.items()}


def sensitivity(sched, units, set_ids, comps):
    """Report only (v3.5 §6.4): each comparison over the units it was decided on, without the sets that
    have any block matching the rule; Hodges-Lehmann estimate and interval at alpha_look."""
    out = {}
    conf = 1 - 2 * sched['alpha_look']
    for rule in SENSITIVITY:
        res = []
        for c, (a, b) in zip(comps, eng.comparisons(sched['engine'])):
            keep = [u for u in c['units'] if not any(excluded_by(rule, x) for x in units[u])]
            r = {'comparison': c['comparison'], 'n': len(keep), 'excluded_units': [u for u in c['units'] if u not in keep]}
            for m in M:
                d = [by_cond(units[u])[b]['summary'][m] - by_cond(units[u])[a]['summary'][m] for u in keep]
                r[m] = list(wilcoxon_ci(d, conf)) if len(d) >= 6 else None
            res.append(r)
        out[rule] = res
    return out


def aa_gate(sched, units, status):
    aa = [u for u in sched['units'] if u['kind'] == 'aa']
    done = [u for u in aa if status.get(u['id']) == 'completed']
    rows = [tuple((units[u['id']][1]['summary'][m] - units[u['id']][0]['summary'][m]) * u['aa_sign'] for m in M) for u in done]
    out = {'units': [u['id'] for u in done]}
    for i, m in enumerate(M):
        est, lo, hi = hl([r[i] for r in rows])
        out[m] = {'n': len(rows), 'hl': est, 'ci95': [lo, hi], 'bias_ok': est is not None and abs(est) <= sched['delta'][m] / 2}
    out['gate'] = 'INCOMPLETE' if len(rows) < AA_N else ('PASS' if all(out[m]['bias_ok'] for m in M) else 'FAIL')
    return out


def main(out_path, schedule_path, root, selftest=False):
    sched = json.load(open(schedule_path))
    state, units, status, ledger, entry, all_blocks, invs = load(sched, root, selftest)
    set_ids = []
    for u in sched['units']:
        if u['kind'] != 'set':
            continue
        if status.get(u['id']) != 'completed':
            break
        set_ids.append(u['id'])
    gate = aa_gate(sched, units, status)
    rows = []
    for b in ledger:
        # A valid block keeps every axis-2 check even when its invocation is invalid (v3.5 §6.1); the
        # invocation only decides which attempts are statistical units.
        if b['valid']:
            a2 = axis2(b)
            fails = [k for k, v in a2.items() if k != 'pass' and v is False]
        else:
            a2, fails = None, hard_failures(b)
        free = ((b['summary'] or {}).get('host') or {}).get('disk_free_bytes_min')
        rows.append({'dir': b['dir'], 'unit': b['unit'], 'condition': b['condition'], 'valid': b['valid'],
                     'invocation_invalid': b['invocation_invalid'], 'axis2_failed': fails, 'axis2_checks': a2,
                     'capture': (b['meta'] or {}).get('capture'),
                     'disk_free_bytes_min': free, 'disk_ok': None if free is None else free >= DISK_FREE_MIN})
    axis2_fail = [r['dir'] for r in rows if r['axis2_failed']]
    res_fail = [r['dir'] for r in rows if r['disk_ok'] is False]
    comps = [comparison(sched, units, set_ids, a, b, gate['gate'],
                        [r['dir'] for r in rows if r['disk_ok'] is False and r['condition'] == b])
             for a, b in eng.comparisons(sched['engine'])]
    lost_sets = [u for u, s in status.items() if u.startswith('S') and s == 'lost']
    stopped = all(c['sequential']['verdict'] for c in comps) or any(c['sequential']['verdict'] == 'NOT_PROTECTED' for c in comps)
    open_sets = [u['id'] for u in sched['units'] if u['kind'] == 'set' and status.get(u['id']) in ('pending', 'excluded')]
    axis2_status = 'FAIL' if axis2_fail or entry or lost_sets else ('INCOMPLETE' if not stopped else 'PASS')
    if gate['gate'] == 'FAIL':
        overall = 'INVALID'
    elif any(c['axis1'] == 'NOT_PROTECTED' for c in comps) or axis2_fail or entry or lost_sets or res_fail:
        overall = 'NOT_PROTECTED'
    elif gate['gate'] == 'INCOMPLETE' or not stopped or any(c['axis1'] == 'INCOMPLETE' for c in comps):
        overall = 'INCOMPLETE'
    elif all(c['axis1'] == 'PROTECTED' for c in comps):
        overall = 'PROTECTED'
    else:
        overall = 'NOT_ESTABLISHED'
    report = {'mode': 'SELF-TEST, not registered data' if selftest else 'registered', 'engine': sched['engine'],
              'schedule_sha256': canonical_hash(sched), 'delta': sched['delta'], 'alpha_look': sched['alpha_look'],
              'looks': sched['looks'], 'invocations': invs, 'unit_status': status, 'sets_in_order': set_ids,
              'sets_open': open_sets, 'runner_looks': state.get('looks'), 'embedded_aa': gate, 'confirmatory': comps,
              'axis2': axis2_status, 'ledger': rows, 'entry_failures': entry, 'lost_sets': lost_sets,
              'resource_failed_blocks': res_fail, 'scipy': scipy.__version__,
              'position_effects': position_effects(units, set_ids), 'sensitivity': sensitivity(sched, units, set_ids, comps),
              'events': [event_outcome(b) for b in all_blocks if b['meta'] and b['meta'].get('event') and b['summary']],
              ('selftest_overall' if selftest else 'overall_incremental_claim'): overall}
    with open(out_path, 'w') as f:
        json.dump(report, f, indent=1, default=str)
    print(json.dumps({'mode': report['mode'], 'overall': overall, 'aa_gate': gate['gate'], 'axis2': axis2_status,
                      'confirmatory': {c['comparison']: [c['axis1'], c['sequential'].get('look')] for c in comps}}, indent=1))
    return report


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--selftest']
    if len(args) != 3:
        sys.exit(__doc__)
    main(args[0], args[1], args[2], selftest='--selftest' in sys.argv[1:])
