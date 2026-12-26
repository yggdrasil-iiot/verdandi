"""Verdicts of the reconciler source-protection comparison (the plan VERDANDI_PROT_RECONCILE_PLAN picks, see
reconcile_protect.PLANS), computed with the v3.5 functions of analyze_main.py and the C2D mapping of analyze_dbz.py; nothing here is tuned
after data.

  python analyze_reconcile.py OUT.json SCHEDULE.json RUN_DIR [RUN_DIR ...] [--selftest]

Confirmatory: C2DR-C1 at 400/s under the v3.5 rules (write p50/p99 Hodges-Lehmann 95% interval against the
frozen margins, error and deadline shares fail-only, stall test, source resource caps) together with the v3.5
axis-2 checks and the reconciler requirement (plan §4) on every C2DR block. Descriptive, no verdict: C2DR-C2D
(the reconciler's increment) and C2D-C1 (beside the Debezium result), collection lag of C2D and C2DR, and the
reconciler's chunks and passes per window. Plan B adds the registered descriptive chunk-aligned write latency
(plan B §4): per C2DR block the writes scheduled during a chunk read and outside one (analyze_reconcile_mechanism),
and the paired differences of their p50 and p99 against the C1 block's, with no verdict.
"""
import json, sys

import analyze_main as am
import analyze_dbz as ad  # installs the C2D/C2DR -> C2 validity mapping
import main_test as mt
import reconcile_protect as rp
import analyze_reconcile_mechanism as arm

TREATED = ('C2D', 'C2DR')


def ledger_row(b, blocks):
    row = ad.ledger_row(b, blocks)
    if b['condition'] == 'C2DR':
        rf = b['meta'].get('reconciler') or {}
        row['reconciler'] = {k: rf.get(k) for k in ('ok', 'alive_at_stop', 'chunks_in_window', 'rows_in_window',
                                                    'passes_complete_in_window', 'passes_ending_in_window',
                                                    'max_pass_s_ending_in_window', 'passes_ok', 'retries', 'stalls',
                                                    'read_ms_p50', 'read_ms_max')}
        row['reconciler']['statement_check'] = rf.get('statement_check')
        if b['valid'] and rf.get('ok') is not True:
            row['axis2_failed'] = row['axis2_failed'] + ['reconciler']
    return row


def chunk_aligned(units):
    """Plan B §4, descriptive: C1 block write latency and C2DR during/outside-chunk write latency per unit."""
    def lat(b):
        a, e, _ = arm.window_realtime(b['dir'])
        return arm.latency(b['dir'], a, e, json.load(open(f"{b['dir']}/block.json"))['load']['timeout'])
    per_unit = {uid: {b['condition']: {'latency': lat(b), 'dir': b['dir']} for b in bl if b['condition'] in ('C1', 'C2DR')}
                for uid, bl in sorted(units.items())}
    spread = {k: arm.spread(arm.get(u.get('C2DR'), f'latency.{k}') for u in per_unit.values())
              for k in ('duty', 'chunks', 'during.n', 'during.p50_ms', 'during.p99_ms', 'outside.n', 'outside.p50_ms',
                        'outside.p99_ms', 'top1pct_share_during')}
    pairs = {f'C2DR {w}-chunk {q} - C1 {q}': arm.paired(per_unit, 'C1', f'latency.{q}_ms', 'C2DR', f'latency.{w}.{q}_ms')
             for w in ('during', 'outside') for q in ('p50', 'p99')}
    return {'C2DR': spread, 'paired': pairs,
            'per_unit': {u: {c: v['latency'] | {'dir': v['dir']} for c, v in x.items()} for u, x in per_unit.items()}}


def main(out, schedule_path, roots, selftest=False):
    sched = json.load(open(schedule_path))
    h = mt.canonical_hash(sched)
    if not selftest and h != rp.FROZEN_SCHEDULE_HASH:
        sys.exit(f'schedule hash {h} is not the frozen one')
    units, rec = am.load_units(roots, sched, selftest)
    status = rec['status']
    blocks = rec['all_blocks']
    ledger = [ledger_row(b, blocks) for b in blocks if b['condition'] in TREATED and b['meta'] is not None]
    res_fail = {c: sorted(r['dir'] for r in ledger if r['condition'] == c and not r['resources']['pass']) for c in TREATED}
    gate = 'NOT_APPLICABLE'
    conf = am.comparison(units, 'C1', 'C2DR', rp.RATE, True, gate)
    conf['resource_fail_blocks'] = res_fail['C2DR']
    if res_fail['C2DR']:
        conf['axis1'] = 'NOT_PROTECTED'
    desc = [am.comparison(units, a, b, rp.RATE, False, gate) for a, b in (('C2D', 'C2DR'), ('C1', 'C2D'))]
    entry = [b['dir'] for b in blocks if b['condition'] == 'C2DR' and b['record'].get('failure') in ('entry_failure', 'treatment')]
    axis2_fail = [r['dir'] for r in ledger if r['condition'] == 'C2DR' and r['axis2_failed']]
    lost = [u for u, s in status.items() if s == 'lost']
    unfinished = sorted(u for u, s in status.items() if s in ('missing', 'pending', 'excluded'))
    axis2_status = 'FAIL' if axis2_fail or entry or lost else ('INCOMPLETE' if unfinished else 'PASS')
    if axis2_status == 'FAIL' or res_fail['C2DR'] or conf['axis1'] == 'NOT_PROTECTED':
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
    recon = [r['reconciler'] | {'dir': r['dir'], 'selected': r['dir'] in selected} for r in ledger if 'reconciler' in r]
    report = {'mode': 'SELF-TEST, not registered data' if selftest else 'registered',
              'schedule_sha256': h, 'schedule_frozen': h == rp.FROZEN_SCHEDULE_HASH,
              'sessions': rec['sessions'], 'unit_status': status, 'rejected_attempts': rec['rejected_attempts'],
              'unreadable_blocks': rec['unreadable_blocks'], 'units_analysed': len(units),
              'confirmatory': conf, 'descriptive': desc, 'rates_by_condition': am.rates_by_condition(units),
              'axis2': {'status': axis2_status, 'failed_blocks': axis2_fail, 'entry_and_treatment_errors': entry,
                        'lost_units': lost, 'ledger': ledger},
              'reconciler': recon, 'plan': rp.P['doc'], 'plan_id': rp.PLAN_ID,
              'chunk_aligned': chunk_aligned(units) if rp.P['cycle_s'] is not None and units else None,
              'resource_failed_blocks_any_attempt': res_fail, 'capture_reconciliation': capture,
              'reset_covariates': {b['dir']: b['meta'].get('reset_covariates') for b in blocks if b['meta']},
              ('selftest_overall' if selftest else 'overall'): overall}
    with open(out, 'w') as f:
        json.dump(report, f, indent=1, default=str)
    print(json.dumps({'mode': report['mode'], 'overall': overall, 'axis2': axis2_status,
                      'unit_status': {s: sum(1 for v in status.values() if v == s) for s in set(status.values())},
                      'C2DR-C1': {m: conf[m] for m in ('write_p50_ms', 'write_p99_ms')} | {'axis1': conf.get('axis1')}},
                     indent=1, default=str))


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--selftest']
    main(args[0], args[1], args[2:], selftest='--selftest' in sys.argv[1:])
