"""Unit tests for the v4 fast design (plan v4 draft): schedule, look rules, validity, runner looks and
analysis verdicts.

  python -m pytest experiments/protect/test_v4.py -q

No Docker: blocks and run states are synthetic.
"""
import gzip, json, os

import pytest

import analyze_v4 as av
import v4_engines as eng
import v4_runner as vr
import v4_rules as rules
import v4_schedule as vs
from main_test import canonical_hash

DELTA = {'write_p50_ms': 0.4, 'write_p99_ms': 6.0}


# ---------------------------------------------------------------- schedule

@pytest.mark.parametrize('engine', ['mysql', 'mssql', 'oracle'])
def test_every_look_is_position_balanced(engine):
    s = vs.main_schedule(engine, 7, 0.4, 6.0)
    assert all(vs.balanced(s).values())
    assert s['looks'] == vs.LOOKS[len(eng.ENGINES[engine]['conditions'])]


@pytest.mark.parametrize('engine', ['mysql', 'mssql'])
def test_aa_pairs_run_before_the_first_look(engine):
    s = vs.main_schedule(engine, 7, 0.4, 6.0)
    ids = [u['id'] for u in s['units']]
    first_look_set = f"S{s['looks'][0] - 1:02d}"
    aa = [u for u in s['units'] if u['kind'] == 'aa']
    assert len(aa) == 6 and sorted(u['aa_sign'] for u in aa) == [-1, -1, -1, 1, 1, 1]
    assert all(ids.index(u['id']) < ids.index(first_look_set) for u in aa)
    assert all(u['blocks'] == [s['base']] * 2 for u in aa)
    assert [u['kind'] for u in s['units'][-2:]] == ['C4', 'C5']


def test_schedule_is_reproducible_and_fixes_the_margins():
    a, b = vs.main_schedule('mysql', 7, 0.4, 6.0), vs.main_schedule('mysql', 7, 0.4, 6.0)
    assert canonical_hash(a) == canonical_hash(b)
    assert canonical_hash(a) != canonical_hash(vs.main_schedule('mysql', 7, 0.41, 6.0))


def test_comparisons_per_engine():
    assert eng.comparisons('mysql') == [('C0', 'C1'), ('C1', 'C2'), ('C1', 'C3')]
    assert eng.comparisons('oracle') == [('C0', 'C1b'), ('C1b', 'C2')]


def test_condition_ok():
    assert eng.condition_ok('mysql', 'C0', {'source': 'MINIMAL', 'replica': 'MINIMAL'})
    assert not eng.condition_ok('mysql', 'C2', {'source': 'FULL', 'replica': 'MINIMAL'})
    assert eng.condition_ok('mssql', 'C2', {'cdc_enabled': True})
    assert eng.condition_ok('oracle', 'C1b', {'db_minimal': 'YES', 'tables_all_columns': 2})
    assert not eng.condition_ok('oracle', 'C0', {'db_minimal': 'YES', 'tables_all_columns': 0})


# ---------------------------------------------------------------- look rules

def rows(p50, p99, n=8):
    return [(p50 + 0.01 * (i % 3 - 1), p99 + 0.1 * (i % 3 - 1)) for i in range(n)]


def test_look_verdicts():
    assert rules.look_verdict(rows(0.0, 0.0), DELTA, 0.00625)['verdict'] == 'PASS'
    assert rules.look_verdict(rows(1.0, 0.0), DELTA, 0.00625)['verdict'] == 'NOT_PROTECTED'
    assert rules.look_verdict(rows(0.0, 9.0), DELTA, 0.00625)['verdict'] == 'NOT_PROTECTED'
    straddle = [(0.4 + 0.2 * (i % 2 * 2 - 1), 0.0) for i in range(8)]
    assert rules.look_verdict(straddle, DELTA, 0.00625)['verdict'] is None


def test_sequential_stops_at_the_first_deciding_look():
    r = rules.sequential(rows(0.0, 0.0, 20), [8, 12, 16, 20], DELTA, 0.00625)
    assert r['verdict'] == 'PASS' and r['look'] == 8
    assert rules.sequential(rows(0.0, 0.0, 7), [8, 12], DELTA, 0.00625)['verdict'] is None
    straddle = [(0.4 + 0.2 * (i % 2 * 2 - 1), 0.0) for i in range(12)]
    r = rules.sequential(straddle, [8, 12], DELTA, 0.00625)
    assert r['verdict'] == 'UNKNOWN' and r['look'] == 12


# ---------------------------------------------------------------- validity

def block_dir(tmp_path, first_s=2.0, last_s=598.0):
    d = tmp_path / 'b'
    d.mkdir()
    a, b = 10**12, 10**12 + 600 * 10**9
    with open(d / 'markers.jsonl', 'w') as f:
        f.write(json.dumps({'label': 'measure', 'mono_ns': a}) + '\n' + json.dumps({'label': 'stop', 'mono_ns': b}) + '\n')
    with gzip.open(d / 'samples.jsonl.gz', 'wt') as f:
        for t in (first_s, 300.0, last_s):
            f.write(json.dumps({'mono_ns': a + int(t * 1e9), 'slow': True}) + '\n')
    return str(d)


GOOD = {'host': {'host_ok': True, 'disk_free_bytes_min': 5e10}, 'sampler': {'gap_max_s': 5.0},
        'schedule': {'scheduled_ok': True, 'ids_complete': True}, 'lag_unmatched': 0}


def c2(**treat):
    t = {'oom': False, 'oom_inspected': True, 'source_restarted_in_block': {'source': False}, 'collector_dead': False,
         'source_state': {'source': {'running': True}}, **treat}
    return {'condition': 'C2', 'assert': {'ok': True}, 'collector_alive_at_stop': True, 'warmup_converged': True,
            'warmup_checks': [], 'capture': {'unmatched': 0, 'acked_not_in_source': 0},
            'collector_events': {'capture_started': True}, 'treatment': t}


def test_valid_block_without_postgresql_resources(tmp_path):
    assert rules.validity(c2(), GOOD, block_dir(tmp_path))['valid']


def test_sampler_edge_and_missing_samples_invalidate(tmp_path):
    assert not rules.validity(c2(), GOOD, block_dir(tmp_path, first_s=9.0))['sampler_gap']
    d = tmp_path / 'x'
    d.mkdir()
    (d / 'markers.jsonl').write_text(json.dumps({'label': 'measure', 'mono_ns': 0}) + '\n' + json.dumps({'label': 'stop', 'mono_ns': 1}))
    assert not rules.validity(c2(), GOOD, str(d))['valid']


def test_source_restart_without_oom_is_instrument_failure(tmp_path):
    v = rules.validity(c2(source_restarted_in_block={'source': True}), GOOD, block_dir(tmp_path))
    assert not v['valid'] and not v['source_stable']


def test_unknown_oom_invalidates(tmp_path):
    assert not rules.validity(c2(oom=None, oom_inspected=False), GOOD, block_dir(tmp_path))['oom_known']


# ---------------------------------------------------------------- runner looks

def set_attempt(inv, values):
    return {'tag': f'i{inv}-try0', 'invocation': inv, 'status': 'complete',
            'blocks': [{'dir': f'd{c}', 'condition': c, 'valid': True, 'write_p50_ms': v[0], 'write_p99_ms': v[1]}
                       for c, v in values.items()]}


def state_with_sets(sched, n, step=0.0, inv=0):
    st = {'units': {}, 'looks': {}, 'decided': {}, 'sets_stopped': None, 'invocation': inv,
          'invocations': [{'invalid': False}] * (inv + 1)}
    for i, u in enumerate([u for u in sched['units'] if u['kind'] == 'set'][:n]):
        vals = {c: (4.0 + (step if c != 'C0' else 0) + 0.01 * (i % 3), 12.0 + 0.1 * (i % 3)) for c in u['blocks']}
        st['units'][u['id']] = {'attempts': [set_attempt(inv, vals)], 'done': True}
    return st


def test_runner_stops_sets_when_every_comparison_passes():
    s = vs.main_schedule('mysql', 7, 0.4, 6.0)
    st = state_with_sets(s, 8)
    vr.interim(s, st)
    assert st['looks']['8']['decisions'] == {'C1-C0': 'PASS', 'C2-C1': 'PASS', 'C3-C1': 'PASS'}
    assert st['sets_stopped']['look'] == 8


def test_runner_waits_between_looks_and_voids_an_invalid_invocation():
    s = vs.main_schedule('mysql', 7, 0.4, 6.0)
    st = state_with_sets(s, 7)
    vr.interim(s, st)
    assert st['looks'] == {} and st['sets_stopped'] is None
    st = state_with_sets(s, 8, step=1.0)  # C1 is 1 ms slower than C0: C1-C0 is NOT_PROTECTED
    vr.interim(s, st)
    assert st['decided']['C1-C0']['verdict'] == 'NOT_PROTECTED' and st['sets_stopped']
    st['invocations'] = [{'invalid': True}]
    vr.void_invocation(st, 0)
    assert st['looks'] == {} and st['decided'] == {} and st['sets_stopped'] is None
    assert not any(u['done'] for u in st['units'].values())


# ---------------------------------------------------------------- analysis verdicts

def ablock(cond, p50, p99, err=0.0, late=0.0, stall=0.0):
    return {'condition': cond, 'summary': {'write_p50_ms': p50, 'write_p99_ms': p99, 'host': {'foreign_cores_max': 0.1}},
            'extra': {'err_pp': err, 'late250_pp': late, 'stall_s': stall}}


def test_analysis_comparison_uses_the_deciding_look():
    s = vs.main_schedule('mssql', 7, 0.4, 6.0)
    sets = [u for u in s['units'] if u['kind'] == 'set']
    units = {u['id']: [ablock(c, 4.0 + 0.01 * (i % 3), 12.0 + 0.1 * (i % 3)) for c in u['blocks']] for i, u in enumerate(sets)}
    out = av.comparison(s, units, [u['id'] for u in sets], 'C1b', 'C2')
    assert out['axis1'] == 'PROTECTED' and out['sequential']['look'] == 9 and len(out['units']) == 9


def test_analysis_fail_only_rule_at_the_look():
    s = vs.main_schedule('mssql', 7, 0.4, 6.0)
    sets = [u for u in s['units'] if u['kind'] == 'set']
    units = {u['id']: [ablock(c, 4.0 + 0.01 * (i % 3), 12.0, err=(0.5 + 0.01 * (i % 3)) if c == 'C2' else 0.0)
                       for c in u['blocks']] for i, u in enumerate(sets)}
    out = av.comparison(s, units, [u['id'] for u in sets], 'C1b', 'C2')
    assert out['err_pp']['verdict'] == 'FAIL' and out['axis1'] == 'NOT_PROTECTED'


def test_aa_gate():
    s = vs.main_schedule('mysql', 7, 0.4, 6.0)
    aa = [u for u in s['units'] if u['kind'] == 'aa']
    units = {u['id']: [ablock('C1', 4.0, 12.0), ablock('C1', 4.05, 12.5)] for u in aa}
    status = {u['id']: 'completed' for u in aa}
    assert av.aa_gate(s, units, status)['gate'] == 'PASS'
    units = {u['id']: [ablock('C1', 4.0, 12.0), ablock('C1', 4.0 + 0.5 * u['aa_sign'], 12.0)] for u in aa}
    assert av.aa_gate(s, units, status)['gate'] == 'FAIL'
    status[aa[0]['id']] = 'lost'
    assert av.aa_gate(s, units, status)['gate'] == 'INCOMPLETE'


# ---------------------------------------------------------------- review fixes (reviewers A and B; 2026-10-27)

def test_voided_attempts_do_not_drive_looks():
    s = vs.main_schedule('mysql', 7, 0.4, 6.0)
    st = state_with_sets(s, 8, inv=0)
    st['invocations'] = [{'invalid': True}, {'invalid': False}]
    st['invocation'] = 1
    vr.interim(s, st)
    assert st['looks'] == {}  # every completed set came from the invalid invocation


def test_gate_and_resource_failures_qualify_each_comparison():
    s = vs.main_schedule('mssql', 7, 0.4, 6.0)
    sets = [u for u in s['units'] if u['kind'] == 'set']
    units = {u['id']: [ablock(c, 4.0 + 0.01 * (i % 3), 12.0 + 0.1 * (i % 3)) for c in u['blocks']] for i, u in enumerate(sets)}
    ids = [u['id'] for u in sets]
    assert av.comparison(s, units, ids, 'C1b', 'C2', gate='FAIL')['axis1'] == 'INVALID'
    assert av.comparison(s, units, ids, 'C1b', 'C2', gate='INCOMPLETE')['axis1'] == 'INCOMPLETE'
    assert av.comparison(s, units, ids, 'C1b', 'C2', resource_fail=['x'])['axis1'] == 'NOT_PROTECTED'


def test_fail_only_rules_wait_for_a_registered_look():
    s = vs.main_schedule('mssql', 7, 0.4, 6.0)
    sets = [u for u in s['units'] if u['kind'] == 'set'][:7]  # before the first look (9)
    units = {u['id']: [ablock(c, 4.0, 12.0, err=1.0 if c == 'C2' else 0.0) for c in u['blocks']] for u in sets}
    out = av.comparison(s, units, [u['id'] for u in sets], 'C1b', 'C2')
    assert out['err_pp']['verdict'] is None and out['axis1'] == 'INCOMPLETE'


# ---------------------------------------------------------------- capacity ramp

def _fake_ramp(monkeypatch, host_ok_for):
    """run_block stub: p95 2 ms at 100/s, rising past 2x base from 800/s; host_ok from host_ok_for(dir)."""
    import v4_capacity as vc
    dirs = []

    def run_block(engine, d, cond, rate, seed, warm, win):
        dirs.append(d.rsplit('/', 1)[-1])
        p95 = 2.0 if rate < 800 else 9.0
        return {}, {'write_p50_ms': 1.0, 'write_p95_ms': p95, 'write_p99_ms': p95, 'write_fail_rate': 0,
                    'schedule': {'scheduled_ok': True}, 'outcomes_w': {}, 'host': {'host_ok': host_ok_for(d)}}

    monkeypatch.setattr(vc.vr, 'run_block', run_block)
    monkeypatch.setattr(vc.vr, 'write_json', lambda p, o: None)
    monkeypatch.setattr(vc.vr.eng, 'env', lambda e: type('E', (), {'collector_stop': staticmethod(lambda: None)}))
    monkeypatch.setattr(vc.pe, 'event', lambda **k: None)
    return vc, dirs


def test_capacity_reruns_a_step_whose_host_check_failed(monkeypatch, tmp_path):
    vc, dirs = _fake_ramp(monkeypatch, lambda d: not d.endswith('1-r300'))  # first try of 300/s is dirty
    out = vc.ramp('mysql', str(tmp_path), (200, 300, 400, 600, 800, 1200), {'short': False})
    assert dirs.count('1-r300') == 1 and '1-r300-try1' in dirs
    assert out['capacity'] == 600 and out['test_rate'] == 300 and out['aborted'] is None
    assert [r['block'] for r in out['host_retries']] == ['1-r300']


def test_capacity_stops_without_a_value_when_the_host_stays_dirty(monkeypatch, tmp_path):
    vc, dirs = _fake_ramp(monkeypatch, lambda d: '2-r400' not in d)
    out = vc.ramp('mysql', str(tmp_path), (200, 300, 400, 600), {'short': False})
    assert out['capacity'] is None and out['test_rate'] is None and 'host check failed' in out['aborted']
    assert sum(d.startswith('2-r400') for d in dirs) == vc.MAX_TRIES


def test_capacity_base_blocks_need_a_clean_host_but_the_discarded_block_does_not(monkeypatch, tmp_path):
    vc, dirs = _fake_ramp(monkeypatch, lambda d: not (d.endswith('/warm') or d.endswith('base0')))
    out = vc.ramp('mysql', str(tmp_path), (200,), {'short': False})
    assert dirs[:3] == ['warm', 'base0', 'base0-try1'] and out['capacity'] == 200


def test_capacity_self_test_does_not_rerun(monkeypatch, tmp_path):
    vc, dirs = _fake_ramp(monkeypatch, lambda d: False)
    out = vc.ramp('mysql', str(tmp_path), (200, 300), {'short': True})
    assert not any('-try' in d for d in dirs) and out['capacity'] == 300 and out['aborted'] is None
