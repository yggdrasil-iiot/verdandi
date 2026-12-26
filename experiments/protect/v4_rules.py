"""Rules shared by the v4 runner and the v4 analysis (plan v4 draft §2-§3), so both decide the same way:
block validity, the per-look verdict and the sequential decision of one comparison.

Validity keeps the v3.5 checks that do not depend on PostgreSQL (assertion, host, sampler, schedule,
request ids, disk observation, source stability, OOM inspection, reconciliation, acknowledged tokens
in the source, lag-log completeness, collector log, warm-up observation). The v3.5 WAL-directory and
retained-WAL observation checks are PostgreSQL resources and are not applied: MySQL and Oracle keep
no consumer-driven log retention, and the SQL Server caps are left to the pilot (plan v4 draft §4).
"""
import gzip, json, os

from analyze_p4 import wilcoxon_ci
from main_test import collector_died, source_disturbed

SAMPLER_EDGE_S = 6  # first and last slow sample at most this far inside 'measure'..'stop' (5 s period)
SAMPLER_GAP_S = 5


def window(d):
    marks = {m['label']: m['mono_ns'] for m in map(json.loads, open(f'{d}/markers.jsonl'))}
    return marks['measure'], marks['stop']


def boundary_gap_s(d):
    """How far the first and last slow sampler sample sit inside the window; None without samples."""
    p = f'{d}/samples.jsonl.gz'
    if not os.path.exists(p):
        return None
    a, b = window(d)
    slow = [s['mono_ns'] for s in map(json.loads, gzip.open(p, 'rt')) if s.get('slow') and a <= s['mono_ns'] <= b]
    if not slow:
        return None
    return max(slow[0] - a, b - slow[-1]) / 1e9


def validity(meta, s, d=None):
    """Instrument validity of one v4 block. Treatment outcomes never make a block invalid."""
    h, sm, sc = s.get('host') or {}, s.get('sampler') or {}, s.get('schedule') or {}
    cond = meta['condition']
    edge = boundary_gap_s(d) if d else None
    checks = {'assert': bool((meta.get('assert') or {}).get('ok')), 'host_ok': bool(h.get('host_ok')),
              'sampler_gap': (sm.get('gap_max_s') if sm.get('gap_max_s') is not None else 99) <= SAMPLER_GAP_S
              and edge is not None and edge <= SAMPLER_EDGE_S,
              'scheduled': bool(sc.get('scheduled_ok')), 'request_ids': bool(sc.get('ids_complete')),
              'disk_obs': h.get('disk_free_bytes_min') is not None}
    t = meta.get('treatment') or {}
    restarted = any((t.get('source_restarted_in_block') or {}).values())
    checks['source_stable'] = not source_disturbed(t) and (not restarted or (cond in ('C2', 'C3') and t.get('oom') is True))
    if cond in ('C2', 'C3'):
        died = collector_died(meta)
        checks['oom_known'] = 'treatment' not in meta or t.get('oom_inspected', t.get('oom') is not None)
        cap = meta.get('capture') or {}
        checks['reconcile_obs'] = 'error' not in cap and 'unmatched' in cap
        checks['acked_in_source'] = cap.get('acked_not_in_source', 1) == 0
        checks['lag_log_complete'] = bool(meta.get('event')) or died or cap.get('unmatched', 1) > 0 \
            or s.get('lag_unmatched') == 0
        checks['collector_log'] = (meta.get('collector_events') or t.get('collector_events') or {}).get('capture_started') is True
        wc = meta.get('warmup_checks') or []
        checks['warmup_observed'] = bool(meta.get('warmup_converged')) or \
            (any(v is not None for _, v in (wc[-1].get('samples') or [])) if wc else False)
    return {'valid': all(checks.values()), **checks}


def look_verdict(rows, delta, alpha):
    """rows: (p50 difference, p99 difference) per unit, B - A in ms. Exact Walsh-average interval at
    one-sided level alpha for each metric: PASS when both upper limits are below the margins,
    NOT_PROTECTED when either lower limit is above its margin, else None (undecided)."""
    out = {'n': len(rows)}
    res = []
    for i, m in enumerate(('write_p50_ms', 'write_p99_ms')):
        hl, lo, hi = wilcoxon_ci([r[i] for r in rows], 1 - 2 * alpha)
        out[m] = {'hl': hl, 'ci': [lo, hi], 'delta': delta[m]}
        res.append((lo, hi, delta[m]))
    if all(hi < dm for _, hi, dm in res):
        out['verdict'] = 'PASS'
    elif any(lo > dm for lo, _, dm in res):
        out['verdict'] = 'NOT_PROTECTED'
    else:
        out['verdict'] = None
    return out


def sequential(rows, looks, delta, alpha):
    """Sequential decision of one comparison over its units in schedule order. Returns the first look
    that decides ({'verdict', 'look', ...}), UNKNOWN when the last look is reached undecided, or
    {'verdict': None} while units for the next look are still missing."""
    trace = []
    for n in looks:
        if len(rows) < n:
            return {'verdict': None, 'looks': trace, 'n_available': len(rows)}
        v = look_verdict(rows[:n], delta, alpha)
        trace.append(v)
        if v['verdict']:
            return {'verdict': v['verdict'], 'look': n, 'looks': trace}
    return {'verdict': 'UNKNOWN', 'look': looks[-1], 'looks': trace}
