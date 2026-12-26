"""Unit tests for the main-test harness paths named in review rounds 5 and 6 (plan v3.4 §9.1).

  python -m pytest experiments/protect/test_main_harness.py -q

No Docker: container calls are replaced by stubs, blocks and session files are synthetic.
"""
import gzip, json, os

import pytest

import analyze_main as am
import blockstats
import main_test as mt


def block_json(d, cond='C2', **meta):
    os.makedirs(d, exist_ok=True)
    m = {'condition': cond, 'event': None, 'rate': 400, 'seed': 1, 'restart_scheduled': False,
         'assert': {'ok': True}, **meta}
    json.dump(m, open(f'{d}/block.json', 'w'))
    return m


GOOD_SUMMARY = {'host': {'host_ok': True, 'disk_free_bytes_min': 5e10},
                'sampler': {'gap_max_s': 5.0, 'raw': {'boundary_gap_s': 3.0,
                                                      'obs': {'primary_waldir': 1.0, 'standby_waldir': 1.0,
                                                              'primary_retained': 1.0, 'standby_retained': 1.0}}},
                'schedule': {'scheduled_ok': True, 'ids_complete': True}, 'lag_unmatched': 0}


def c2_meta(**treat):
    t = {'oom': False, 'source_restarted_in_block': {'primary': False, 'standby': False}, 'collector_dead': False, **treat}
    return {'condition': 'C2', 'assert': {'ok': True}, 'collector_alive_at_stop': True, 'warmup_converged': True,
            'warmup_checks': [], 'capture': {'unmatched': 0, 'acked_not_in_source': 0},
            'collector_events': {'capture_started': True, 'gaps_after_start': 0, 'resyncs_after_start': 0}, 'treatment': t}


# ---------------------------------------------------------------- validity (owner decisions 2026-10-24)

def test_valid_c2_block_passes():
    assert mt.validity(c2_meta(), GOOD_SUMMARY)['valid']


def test_unknown_oom_makes_block_invalid_not_a_failure():
    v = mt.validity(c2_meta(oom=None), GOOD_SUMMARY)
    assert not v['valid'] and v['oom_known'] is False


def test_source_restart_without_oom_is_instrument():
    v = mt.validity(c2_meta(source_restarted_in_block={'primary': True, 'standby': False}), GOOD_SUMMARY)
    assert not v['valid'] and v['source_stable'] is False


def test_source_restart_with_oom_stays_valid_treatment():
    v = mt.validity(c2_meta(oom=True, source_restarted_in_block={'primary': True, 'standby': False}), GOOD_SUMMARY)
    assert v['source_stable'] is True


def test_sampler_edge_and_rounding():
    s = json.loads(json.dumps(GOOD_SUMMARY))
    s['sampler']['gap_max_s'] = 5.004  # unrounded: just over the limit fails
    assert not mt.validity(c2_meta(), s)['sampler_gap']


def test_retained_obs_required_unless_collector_died():
    s = json.loads(json.dumps(GOOD_SUMMARY))
    s['sampler']['raw']['obs']['primary_retained'] = 0.5
    assert not mt.validity(c2_meta(), s)['retained_obs']
    m = c2_meta(collector_dead=True)
    m['collector_alive_at_stop'] = False
    assert mt.validity(m, s)['retained_obs']


def test_warmup_without_any_numeric_sample_is_instrument():
    m = c2_meta()
    m['warmup_converged'] = False
    m['warmup_checks'] = [{'samples': [[180, None], [185, None]]}]
    assert mt.validity(m, GOOD_SUMMARY)['warmup_observed'] is False
    m['warmup_checks'] = [{'samples': [[180, None], [185, 3.0e7]]}]
    assert mt.validity(m, GOOD_SUMMARY)['warmup_observed'] is True


def c2s_meta(tmp_path, done, calls=100):
    d = str(tmp_path / 'c2s')
    os.makedirs(d, exist_ok=True)
    with open(f'{d}/markers.jsonl', 'w') as f:
        f.write(json.dumps({'label': 'stop', 'mono_ns': 1000}) + '\n')
    rp = {'replay_started': {'mono_ns': 10}}
    if done is not None:
        rp['replay_done'] = done
    m = {'condition': 'C2s', 'assert': {'ok': True}, 'sham_trace_calls': calls, 'collector_alive_at_stop': True,
         'collector_events': {'replay': rp}, 'treatment': {'oom': False, 'source_restarted_in_block': {}}}
    return m, d


def test_live_replay_without_done_is_invalid(tmp_path):
    m, d = c2s_meta(tmp_path, None)
    assert not mt.validity(m, GOOD_SUMMARY, d)['replay_covers_window']


def test_replay_done_after_stop_with_all_calls_is_valid(tmp_path):
    m, d = c2s_meta(tmp_path, {'mono_ns': 1000, 'calls': 100})
    assert mt.validity(m, GOOD_SUMMARY, d)['replay_covers_window']
    m, d = c2s_meta(tmp_path, {'mono_ns': 2000, 'calls': 40})  # stuck part-way: fewer calls than traced
    assert not mt.validity(m, GOOD_SUMMARY, d)['replay_covers_window']
    m, d = c2s_meta(tmp_path, {'mono_ns': 999, 'calls': 100})  # finished before 'stop'
    assert not mt.validity(m, GOOD_SUMMARY, d)['replay_covers_window']


# ---------------------------------------------------------------- failure classes

def test_classify_c1_oom_and_restart_are_instrument(tmp_path):
    d = str(tmp_path / 'b')
    block_json(d, 'C1', treatment={'oom': True, 'source_restarted_in_block': {'primary': True}})
    assert mt.classify('C1', 'RuntimeError: x', d) == 'instrument'
    assert mt.classify('C2s', 'RuntimeError: x', d) == 'instrument'


def test_classify_c2_dead_collector_exit_zero_is_treatment(tmp_path):
    d = str(tmp_path / 'b')
    block_json(d, 'C2', treatment={'oom': False, 'collector_dead': True,
                                   'collector_state': {'running': False, 'exit_code': 0}})
    assert mt.classify('C2', 'RuntimeError: x', d) == 'treatment'


def test_classify_c2_restart_without_oom_is_instrument(tmp_path):
    d = str(tmp_path / 'b')
    block_json(d, 'C2', treatment={'oom': False, 'collector_dead': False, 'source_restarted_in_block': {'primary': True}})
    assert mt.classify('C2', 'RuntimeError: x', d) == 'instrument'
    assert mt.classify('C3', 'RuntimeError: collector exited: boom', d) == 'entry_failure'


# ---------------------------------------------------------------- hard facts in invalid blocks

def test_unmatched_alone_is_not_a_hard_failure():
    b = {'meta': {'condition': 'C2', 'capture': {'unmatched': 12}, 'treatment': {'oom': False}}}
    assert am.hard_failures(b) == []


def test_unmatched_counts_with_collector_death_from_nested_schema():
    b = {'meta': {'condition': 'C2', 'capture': {'unmatched': 12},
                  'treatment': {'oom': False, 'collector_dead': True,
                                'collector_events': {'gaps_after_start': 1, 'resyncs_after_start': 0}}}}
    assert am.hard_failures(b) == ['collector_dead', 'gap_or_resync', 'unmatched']


# ---------------------------------------------------------------- make-up rule and sessions

def att(status='complete', valid=True, n=1, tag='t'):
    return {'tag': tag, 'status': status, 'blocks': [{'dir': f'x{i}', 'condition': 'C1', 'valid': valid} for i in range(n)]}


def state(units, invalid=False, queue=None, kind='scheduled', session=0):
    return {'units': units, 'session_invalid': invalid, 'queue': queue or [], 'kind': kind, 'session': session}


def test_makeup_set_lost_in_valid_makeup_stays_lost():
    states = {'s0': state({'S01': {'attempts': [att(valid=False)] * 3, 'done': True, 'lost': True}}, invalid=True),
              's6': state({'S01': {'attempts': [att(valid=False)] * 3, 'done': True, 'lost': True}}, kind='make-up', session=6)}
    assert not mt.makeup_allowed('S01', states)


def test_makeup_set_of_invalid_session_allowed():
    states = {'s0': state({'S01': {'attempts': [att()], 'done': True}}, invalid=True)}
    assert mt.makeup_allowed('S01', states)


def test_makeup_aa_complete_only_in_invalid_session_allowed():
    states = {'s0': state({'A01': {'attempts': [att()], 'done': True}}, invalid=True),
              's6': state({'A01': {'attempts': [att(valid=False)] * 3, 'done': True, 'lost': True}}, kind='make-up', session=6)}
    assert mt.makeup_allowed('A01', states)


def test_makeup_refused_while_source_session_open():
    states = {'s0': state({'S01': {'attempts': [att()], 'done': True}}, invalid=True, queue=['S02'])}
    assert not mt.makeup_allowed('S01', states)


def test_makeup_refused_for_unattempted_or_completed():
    assert not mt.makeup_allowed('S01', {})
    assert not mt.makeup_allowed('A01', {'s0': state({'A01': {'attempts': [att()], 'done': True}})})


def test_session_share_excludes_treatment_and_counts_interruption():
    st = state({'S01': {'attempts': [
        {'status': 'complete', 'blocks': [{'dir': 'a', 'valid': True}, {'dir': 'b', 'valid': False, 'error': 'e',
                                                                        'failure': 'treatment'}]},
        {'status': 'interrupted', 'blocks': [{'dir': 'c', 'valid': True}]}]}})
    assert mt.session_share(st) == pytest.approx(1 / 3)  # a valid, c valid, interrupted adds 1/1
    assert mt.session_share(st, valid=lambda r: False) == pytest.approx(3 / 3)


def test_close_interrupted_salvages_running_block(monkeypatch, tmp_path):
    d = str(tmp_path / 'blk')
    block_json(d, 'C2')
    calls = []
    monkeypatch.setattr(mt.pe, 'sh', lambda *a, **k: calls.append(a))
    monkeypatch.setattr(mt.pe, 'sampler_stop', lambda: None)
    monkeypatch.setattr(mt, 'treatment_facts', lambda d, c, m: {'oom': False, 'collector_dead': True})
    st = state({'S01': {'attempts': [att(), att(), {'tag': 's0-try2', 'status': 'running',
                                                   'blocks': [{'dir': d, 'condition': 'C2', 'status': 'running', 'valid': False}]}]}})
    mt.close_interrupted(st)
    a = st['units']['S01']['attempts'][-1]
    assert a['status'] == 'interrupted' and a['blocks'][-1]['error'] == 'interrupted'
    assert a['blocks'][-1]['failure'] == 'treatment'  # the dead collector seen at salvage
    assert st['units']['S01']['lost'] is True
    assert json.load(open(f'{d}/block.json'))['interrupted'] is True


# ---------------------------------------------------------------- analysis: statuses and ledger

def write_session(root, name, st):
    os.makedirs(root, exist_ok=True)
    st.setdefault('runs', [{'utc_start': st.pop('_start', '2026-10-24T00:00:00Z'), 'flags': {}}])
    st['schedule_hash'] = SCHED_HASH
    json.dump(st, open(f'{root}/{name}', 'w'))


SCHED = {'units': [{'id': 'S01', 'kind': 'set', 'rate': 400, 'blocks': ['C1', 'C2', 'C3', 'C2s'], 'restart': False,
                    'load_seeds': [1, 2, 3, 4]},
                   {'id': 'A00', 'kind': 'aa', 'rate': 400, 'blocks': ['C1', 'C1'], 'restart': True, 'load_seeds': [5, 6],
                    'aa_sign': 1}],
         'sessions': [['S01', 'A00']]}
SCHED_HASH = mt.canonical_hash(SCHED)


def fake_reader(valid_dirs):
    def read(r, unit, attempt):
        return {'dir': r['dir'], 'unit': unit, 'attempt': attempt, 'condition': r['condition'], 'record': r,
                'meta': {'condition': r['condition'], 'rate': 400, 'event': None, 'restart_scheduled': False,
                         'seed': int(os.path.basename(r['dir'])[0]) + 1}, 'summary': None, 'extra': None,
                'valid': r['dir'] in valid_dirs and 'error' not in r, 'validity': None, 'unreadable': None}
    return read


def blocks(prefix, conds, valid=True):
    return [{'dir': f'{prefix}/{i}-{c}', 'condition': c, 'valid': valid} for i, c in enumerate(conds)]


def test_set_exhausted_in_valid_makeup_is_lost(monkeypatch, tmp_path):
    root = str(tmp_path)
    s_conds = ['C1', 'C2', 'C3', 'C2s']
    bad = [{'tag': f's0-try{k}', 'status': 'complete', 'utc_start': f'2026-10-24T00:0{k}:00Z',
            'blocks': blocks(f'S01-s0-try{k}', s_conds, valid=False)} for k in range(3)]
    write_session(root, 'session0.json', {'session': 0, 'kind': 'scheduled', 'queue': [],
                                          'units': {'S01': {'attempts': bad, 'done': True, 'lost': True}}})
    bad6 = [{'tag': f's6-try{k}', 'status': 'complete', 'utc_start': f'2026-10-24T01:0{k}:00Z',
             'blocks': blocks(f'S01-s6-try{k}', s_conds, valid=False)} for k in range(3)]
    write_session(root, 'session6.json', {'session': 6, 'kind': 'make-up', 'queue': [], '_start': '2026-10-24T01:00:00Z',
                                          'units': {'S01': {'attempts': bad6, 'done': True, 'lost': True}}})
    valid_dirs = {b['dir'] for a in bad6 for b in a['blocks']} - {'S01-s6-try0/0-C1', 'S01-s6-try1/0-C1', 'S01-s6-try2/0-C1'}
    monkeypatch.setattr(am, 'read_block', fake_reader(valid_dirs))
    _, rec = am.load_units([root], SCHED, selftest=True)
    assert rec['sessions'][0]['invalid'] and not rec['sessions'][1]['invalid']
    assert rec['status']['S01'] == 'lost'


def test_makeup_for_set_lost_in_valid_session_is_rejected(monkeypatch, tmp_path):
    root = str(tmp_path)
    s_conds = ['C1', 'C2', 'C3', 'C2s']
    att0 = [{'tag': f's0-try{k}', 'status': 'complete', 'utc_start': f'2026-10-24T00:0{k}:00Z',
             'blocks': blocks(f'S01-s0-try{k}', s_conds)} for k in range(3)]
    write_session(root, 'session0.json', {'session': 0, 'kind': 'scheduled', 'queue': [],
                                          'units': {'S01': {'attempts': att0, 'done': True, 'lost': True}}})
    ok6 = [{'tag': 's6-try0', 'status': 'complete', 'utc_start': '2026-10-24T01:00:00Z', 'blocks': blocks('S01-s6-try0', s_conds)}]
    write_session(root, 'session6.json', {'session': 6, 'kind': 'make-up', 'queue': [], '_start': '2026-10-24T01:00:00Z',
                                          'units': {'S01': {'attempts': ok6, 'done': True}}})
    # Session 0 valid overall (one invalid block per attempt: share 3/12 = 0.25, not above the limit),
    # S01 lost there; the make-up success is rejected.
    valid_dirs = {b['dir'] for a in att0 for b in a['blocks']} | {b['dir'] for b in ok6[0]['blocks']}
    valid_dirs -= {'S01-s0-try0/0-C1', 'S01-s0-try1/0-C1', 'S01-s0-try2/0-C1'}
    monkeypatch.setattr(am, 'read_block', fake_reader(valid_dirs))
    _, rec = am.load_units([root], SCHED, selftest=True)
    assert any(r['unit'] == 'S01' and r['session'].endswith('session6.json') for r in rec['rejected_attempts'])
    assert rec['status']['S01'] == 'lost'


def test_unit_outside_its_scheduled_session_is_rejected(monkeypatch, tmp_path):
    root = str(tmp_path)
    write_session(root, 'session1.json', {'session': 1, 'kind': 'scheduled', 'queue': [],
                                          'units': {'S01': {'attempts': [{'tag': 's1-try0', 'status': 'complete',
                                                                          'utc_start': 'x', 'blocks': blocks('p', ['C1', 'C2', 'C3', 'C2s'])}],
                                                            'done': True}}})
    monkeypatch.setattr(am, 'read_block', fake_reader(set()))
    _, rec = am.load_units([root], SCHED, selftest=True)
    assert rec['rejected_attempts'] and rec['status']['S01'] == 'missing'


def test_unreadable_block_keeps_treatment_facts(tmp_path):
    d = str(tmp_path / 'S01-s0-try0' / '1-C2')
    block_json(d, 'C2', seed=2, load={'rate': 400, 'timeout': 5e9}, treatment={'oom': True, 'collector_dead': False},
               capture={'unmatched': 5})
    b = am.read_block({'dir': d, 'condition': 'C2'}, 'S01', 's0-try0')  # complete metadata, measurement files missing
    assert b['meta'] is not None and b['unreadable'] and not b['valid']
    assert am.hard_failures(b) == ['oom', 'unmatched']


def test_registered_analysis_refuses_open_session(tmp_path):
    root = str(tmp_path)
    write_session(root, 'session0.json', {'session': 0, 'kind': 'scheduled', 'queue': ['S01'], 'units': {}})
    with pytest.raises(SystemExit):
        am.load_units([root], SCHED, selftest=False)


def test_fail_only_below_six_pairs_has_no_interval():
    assert am.fail_only([0.0, 1.0], 0.001)['verdict'] == 'NO_INTERVAL'


# ---------------------------------------------------------------- blockstats

def write_samples(d, samples):
    os.makedirs(d, exist_ok=True)
    with gzip.open(f'{d}/samples.jsonl.gz', 'wt') as f:
        for s in samples:
            f.write(json.dumps(s) + '\n')


def pg_sample(t, wal=True, retained=1000):
    p = {'waldir': [{'bytes': 100 + t}], 'slots': [{'slot_type': 'logical', 'retained_bytes': retained}]}
    if wal:
        p['wal'] = [{'wal_bytes': 10 * t}]
    return {'mono_ns': int(t * 1e9), 'slow': True, 'cgroups': {}, 'primary': p,
            'standby': {'waldir': [{'bytes': 50}], 'slots': []}}


def test_resource_evidence_survives_failed_last_wal_query(tmp_path):
    d = str(tmp_path)
    write_samples(d, [pg_sample(t) for t in range(0, 600, 5)] + [pg_sample(600, wal=False)])
    s = blockstats.samples(d, 0, int(600e9))
    assert s['raw']['primary_waldir_bytes_max'] == 700
    assert s['raw']['obs']['primary_retained'] == 1.0 and s['pg']['wal_MBps'] is None


def test_null_retained_values_are_not_observations(tmp_path):
    d = str(tmp_path)
    write_samples(d, [pg_sample(t, retained=None if t > 0 else 999) for t in range(0, 600, 5)])
    s = blockstats.samples(d, 0, int(600e9))
    assert s['raw']['logical_retained_bytes_max'] == 999 and s['raw']['obs']['primary_retained'] < 0.1


def test_host_ok_uses_unrounded_overlap_weighted_mean(tmp_path):
    root = tmp_path / 'run'
    d = root / 'u' / 'b'
    os.makedirs(d)
    with open(d / 'markers.jsonl', 'w') as f:
        f.write(json.dumps({'label': 'measure', 'mono_ns': 0, 'realtime_ns': int(1000e6 * 1e6)}) + '\n')
        f.write(json.dumps({'label': 'stop', 'mono_ns': 1, 'realtime_ns': int((1000e6 + 600e3) * 1e6)}) + '\n')
    with open(root / 'host.jsonl', 'w') as f:
        for k in range(0, 125):
            t = 1000e6 + 5000 * k
            f.write(json.dumps({'host': {'t_ms': t, 'battery_status': 2, 'perf_pct': 300, 'disk_free_bytes': 5e10},
                                'interval_s': 5.0, 'cores': {'foreign': 0.5004, 'agent': 0.1}}) + '\n')
    h = blockstats.host(str(d))
    assert h['coverage'] >= 0.99 and h['foreign_cores_mean'] > 0.5 and not h['host_ok']


# ---------------------------------------------------------------- reconciliation deadline

class Clock:
    def __init__(self):
        self.t = 100.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_reconcile_stale_sink_set_is_observation_failure(monkeypatch, tmp_path):
    clk = Clock()
    monkeypatch.setattr(mt.time, 'monotonic', clk.monotonic)
    monkeypatch.setattr(mt.time, 'sleep', clk.sleep)
    answers = iter([{'a', 'b'}, {'a'}] + [None] * 100)  # source, then one incomplete sink set, then failures

    def tokens(node, db, table, timeout=60):
        clk.t += 1
        return next(answers)
    monkeypatch.setattr(mt, 'audit_tokens', tokens)
    monkeypatch.setattr(mt, 'acked_tokens', lambda d: {'a', 'b'})
    r = mt.reconcile(str(tmp_path), drained_at=100.0)
    assert r.get('error') == 'sink token query failed'


def reconcile_with(monkeypatch, tmp_path, answer, query_s=2.0):
    """reconcile() on a fake clock: answer(t) gives the sink set seen by a query started at time t."""
    clk = Clock()
    monkeypatch.setattr(mt.time, 'monotonic', clk.monotonic)
    monkeypatch.setattr(mt.time, 'sleep', clk.sleep)
    first = [True]

    def tokens(node, db, table, timeout=60):
        start = clk.t
        clk.t += query_s
        if first[0]:
            first[0] = False
            return {'a', 'b'}  # the source query
        return answer(start)
    monkeypatch.setattr(mt, 'audit_tokens', tokens)
    monkeypatch.setattr(mt, 'acked_tokens', lambda d: {'a', 'b'})
    return mt.reconcile(str(tmp_path), drained_at=100.0)


def test_reconcile_late_complete_set_does_not_count(monkeypatch, tmp_path):
    # Complete only for queries started after the deadline (160): the last counted query (started at 160) is incomplete.
    r = reconcile_with(monkeypatch, tmp_path, lambda t: {'a', 'b'} if t > 160.0 else {'a'})
    assert r['unmatched'] == 1 and r['straddle_s'] <= 2.0


def test_reconcile_token_arriving_in_last_half_second_counts(monkeypatch, tmp_path):
    # The token reaches the sink at 159.8 s, inside the 60 s allowance: the query started at the deadline sees it.
    r = reconcile_with(monkeypatch, tmp_path, lambda t: {'a', 'b'} if t >= 159.8 else {'a'}, query_s=0.3)
    assert r['unmatched'] == 0


def test_oom_confirmed_on_one_container_does_not_hide_failed_inspection(monkeypatch, tmp_path):
    states = iter([{'oom_killed': True, 'running': True, 'exit_code': 0, 'started_at': 'x'},
                   {'oom_killed': None, 'running': None, 'exit_code': None, 'started_at': None},
                   {'oom_killed': False, 'running': True, 'exit_code': 0, 'started_at': 'y'}])
    monkeypatch.setattr(mt, 'container_state', lambda name: next(states))
    monkeypatch.setattr(mt.pe, 'sh', lambda *a, **k: type('R', (), {'returncode': 1, 'stdout': '', 'stderr': ''})())
    t = mt.treatment_facts(str(tmp_path), 'C2', {'source_started_at': {}})
    assert t['oom'] is True and t['oom_inspected'] is False
    m = c2_meta(oom=True, oom_inspected=False)
    assert mt.validity(m, GOOD_SUMMARY)['oom_known'] is False


def test_selection_uses_recomputed_validity(monkeypatch, tmp_path):
    root = str(tmp_path)
    conds = ['C1', 'C2', 'C3', 'C2s']
    a0 = {'tag': 's0-try0', 'status': 'complete', 'utc_start': '2026-10-24T00:00:00Z',
          'blocks': blocks('S01-s0-try0', conds, valid=False)}  # the runner stored invalid
    write_session(root, 'session0.json', {'session': 0, 'kind': 'scheduled', 'queue': [],
                                          'units': {'S01': {'attempts': [a0], 'done': False}}})
    monkeypatch.setattr(am, 'read_block', fake_reader({b['dir'] for b in a0['blocks']}))  # recomputed: valid
    units, rec = am.load_units([root], SCHED, selftest=True)
    assert rec['status']['S01'] == 'completed' and 'S01' in units


def test_registered_analysis_refuses_short_mode_runs(tmp_path):
    root = str(tmp_path)
    st = {'session': 0, 'kind': 'scheduled', 'queue': [], 'units': {},
          'runs': [{'utc_start': 'x', 'flags': {'short': True, 'skip_preflight': True}}]}
    write_session(root, 'session0.json', st)
    with pytest.raises(SystemExit):
        am.load_units([root], SCHED, selftest=False)
    am.load_units([root], SCHED, selftest=True)  # allowed only as a self-test


# ---------------------------------------------------------------- round 7

def test_host_wide_stop_is_instrument_not_collector_death(tmp_path):
    d = str(tmp_path / 'b')
    t = {'oom': False, 'collector_dead': False, 'collector_state': {'running': False, 'exit_code': 255},
         'source_state': {'primary': {'running': False}, 'standby': {'running': False}},
         'source_restarted_in_block': {'primary': False, 'standby': False}}
    block_json(d, 'C2', collector_alive_at_stop=False, treatment=t, capture={'unmatched': 9},
               collector_events={'gaps_after_start': 0, 'resyncs_after_start': 0})
    assert mt.classify('C2', 'interrupted', d) == 'instrument'
    assert am.hard_failures({'meta': json.load(open(f'{d}/block.json'))}) == []
    assert mt.validity(c2_meta(**{k: v for k, v in t.items() if k != 'collector_dead'}), GOOD_SUMMARY)['source_stable'] is False


def test_treatment_facts_does_not_call_collector_dead_when_sources_restarted(monkeypatch, tmp_path):
    states = iter([{'oom_killed': False, 'running': True, 'exit_code': 0, 'started_at': 'new'},
                   {'oom_killed': False, 'running': True, 'exit_code': 0, 'started_at': 's'},
                   {'oom_killed': False, 'running': False, 'exit_code': 255, 'started_at': 'c'}])
    monkeypatch.setattr(mt, 'container_state', lambda name: next(states))
    monkeypatch.setattr(mt.pe, 'sh', lambda *a, **k: type('R', (), {'returncode': 1, 'stdout': '', 'stderr': ''})())
    t = mt.treatment_facts(str(tmp_path), 'C2', {'source_started_at': {'primary': 'old', 'standby': 's'}})
    assert t['source_disturbed'] is True and t['collector_dead'] is False


def test_unscheduled_restart_rule_tolerates_missing_metadata():
    assert am.excluded_by('d_unscheduled_restart', {'meta': None, 'summary': None}) is False


def test_rejected_attempt_still_feeds_treatment_ledger(monkeypatch, tmp_path):
    root = str(tmp_path)
    a = {'tag': 's1-try0', 'status': 'complete', 'utc_start': 'x', 'blocks': blocks('S01-s1-try0', ['C1', 'C2', 'C3', 'C2s'])}
    write_session(root, 'session1.json', {'session': 1, 'kind': 'scheduled', 'queue': [],
                                          'units': {'S01': {'attempts': [a], 'done': True}}})
    monkeypatch.setattr(am, 'read_block', fake_reader({b['dir'] for b in a['blocks']}))
    units, rec = am.load_units([root], SCHED, selftest=True)
    assert rec['rejected_attempts'] and 'S01' not in units
    assert {b['condition'] for b in rec['ledger']} == {'C2', 'C3'} and all(b['rejected'] for b in rec['ledger'])


def test_reconcile_final_query_survives_sleep_overshoot(monkeypatch, tmp_path):
    # The sleep returns 0.3 s late every time: the query meant for the deadline starts at 160.3 and is
    # still made; the token that reached the sink at 159.9 (inside 60 s) is seen.
    clk = Clock()
    monkeypatch.setattr(mt.time, 'monotonic', clk.monotonic)
    monkeypatch.setattr(mt.time, 'sleep', lambda s: setattr(clk, 't', clk.t + s + 0.3))
    first = [True]

    def tokens(node, db, table, timeout=60):
        start = clk.t
        clk.t += 0.2
        if first[0]:
            first[0] = False
            return {'a', 'b'}
        return {'a', 'b'} if start >= 159.9 else {'a'}
    monkeypatch.setattr(mt, 'audit_tokens', tokens)
    monkeypatch.setattr(mt, 'acked_tokens', lambda d: {'a', 'b'})
    r = mt.reconcile(str(tmp_path), drained_at=100.0)
    assert r['unmatched'] == 0 and r['straddle_s'] <= 1.0

