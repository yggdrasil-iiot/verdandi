"""Verdicts of the Debezium source-protection comparison (docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md),
computed with the v3.5 functions of analyze_main.py; nothing here is tuned after data.

  python analyze_dbz.py OUT.json SCHEDULE.json RUN_DIR [RUN_DIR ...] [--selftest]

Confirmatory: C2D-C1 at 400/s under the v3.5 rules (write p50/p99 Hodges-Lehmann 95% interval against
the frozen margins, error and deadline shares fail-only, stall test, source resource caps) together
with the v3.5 axis-2 checks on every C2D block. Descriptive, no verdict: C2-C1 (the Go collector,
against the v3.5 result) and C2D-C2 (Debezium against Go). There is no embedded A/A pair in this
comparison; the v3.5 gate (PASS) characterised the same host, containers and block procedure.
"""
import json, sys

import analyze_main as am
import main_test as mt
import dbz_protect as dp

ORIG_VALIDITY = am.validity


def validity(meta, s, d):
    """C2D blocks are checked exactly as C2 blocks (the runner ran them through the C2 path)."""
    if meta.get('condition') in dp.BASE:
        meta = dict(meta, condition=dp.BASE[meta['condition']])
    return ORIG_VALIDITY(meta, s, d)


am.validity = validity
TREATED = ('C2', 'C2D')


def ledger_row(b, blocks):
    ref = am.c1_reference(b, blocks)
    if b['valid']:
        a2, rs = am.axis2(b), am.resources(b, ref)
        fails = [k for k, v in a2.items() if k != 'pass' and v is False]
    else:
        a2 = None
        rs = am.resources(b, ref, observed_only=True) if b['summary'] is not None else {'pass': True, 'unavailable': True}
        fails = am.hard_failures(b)
    cap = b['meta'].get('capture') or {}
    return {'dir': b['dir'], 'unit': b['unit'], 'attempt': b['attempt'], 'condition': b['condition'],
            'block_valid': b['valid'], 'session_invalid': b['session_invalid'], 'unreadable': b['unreadable'],
            'axis2_failed': fails, 'axis2_checks': a2, 'resources': rs,
            'lag_p50_ms': (b['summary'] or {}).get('lag_p50_ms'), 'lag_p99_ms': (b['summary'] or {}).get('lag_p99_ms'),
            'warmup_s': b['meta'].get('warmup_s'),
            'unmatched_reported_only': cap.get('unmatched') if not b['valid'] and 'unmatched' not in fails else None}


def main(out, schedule_path, roots, selftest=False):
    sched = json.load(open(schedule_path))
    h = mt.canonical_hash(sched)
    if not selftest and h != dp.FROZEN_SCHEDULE_HASH:
        sys.exit(f'schedule hash {h} is not the frozen one')
    units, rec = am.load_units(roots, sched, selftest)
    status = rec['status']
    blocks = rec['all_blocks']
    ledger = [ledger_row(b, blocks) for b in blocks if b['condition'] in TREATED and b['meta'] is not None]
    res_fail = {c: sorted(r['dir'] for r in ledger if r['condition'] == c and not r['resources']['pass']) for c in TREATED}
    gate = 'NOT_APPLICABLE'
    conf = am.comparison(units, 'C1', 'C2D', dp.RATE, True, gate)
    conf['resource_fail_blocks'] = res_fail['C2D']
    if res_fail['C2D']:
        conf['axis1'] = 'NOT_PROTECTED'
    desc = [am.comparison(units, a, b, dp.RATE, False, gate) for a, b in (('C1', 'C2'), ('C2', 'C2D'))]
    entry = [b['dir'] for b in blocks if b['condition'] == 'C2D' and b['record'].get('failure') in ('entry_failure', 'treatment')]
    axis2_fail = [r['dir'] for r in ledger if r['condition'] == 'C2D' and r['axis2_failed']]
    lost = [u for u, s in status.items() if s == 'lost']
    unfinished = sorted(u for u, s in status.items() if s in ('missing', 'pending', 'excluded'))
    axis2_status = 'FAIL' if axis2_fail or entry or lost else ('INCOMPLETE' if unfinished else 'PASS')
    if axis2_status == 'FAIL' or res_fail['C2D'] or conf['axis1'] == 'NOT_PROTECTED':
        overall = 'NOT_PROTECTED'
    elif unfinished:
        overall = 'INCOMPLETE'
    elif conf['axis1'] == 'PROTECTED':
        overall = 'PROTECTED'
    else:
        overall = 'NOT_ESTABLISHED'
    selected = {b['dir'] for bs in units.values() for b in bs}
    capture = [{'dir': b['dir'], 'condition': b['condition'], 'selected': b['dir'] in selected, 'block_valid': b['valid'],
                **{k: (b['meta'].get('capture') or {}).get(k) for k in
                   ('source_tokens', 'acked_tokens', 'sink_tokens', 'unmatched', 'observed_s_after_drain', 'straddle_s', 'error')}}
               for b in blocks if b['condition'] in TREATED and b['meta'] is not None]
    report = {'mode': 'SELF-TEST, not registered data' if selftest else 'registered',
              'schedule_sha256': h, 'schedule_frozen': h == dp.FROZEN_SCHEDULE_HASH,
              'sessions': rec['sessions'], 'unit_status': status, 'rejected_attempts': rec['rejected_attempts'],
              'unreadable_blocks': rec['unreadable_blocks'], 'units_analysed': len(units),
              'confirmatory': conf, 'descriptive': desc, 'rates_by_condition': am.rates_by_condition(units),
              'axis2': {'status': axis2_status, 'failed_blocks': axis2_fail, 'entry_and_treatment_errors': entry,
                        'lost_units': lost, 'ledger': ledger},
              'resource_failed_blocks_any_attempt': res_fail, 'capture_reconciliation': capture,
              'reset_covariates': {b['dir']: b['meta'].get('reset_covariates') for b in blocks if b['meta']},
              ('selftest_overall' if selftest else 'overall'): overall}
    with open(out, 'w') as f:
        json.dump(report, f, indent=1, default=str)
    print(json.dumps({'mode': report['mode'], 'overall': overall, 'axis2': axis2_status,
                      'unit_status': {s: sum(1 for v in status.values() if v == s) for s in set(status.values())},
                      'C2D-C1': {m: conf[m] for m in ('write_p50_ms', 'write_p99_ms')} | {'axis1': conf.get('axis1')}}, indent=1, default=str))


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--selftest']
    main(args[0], args[1], args[2:], selftest='--selftest' in sys.argv[1:])
