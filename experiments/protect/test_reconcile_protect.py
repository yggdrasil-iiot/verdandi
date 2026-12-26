"""Unit tests for the reconciler protection harness (docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md).

  python -m pytest experiments/protect/test_reconcile_protect.py -q

No Docker: log lines and events are synthetic, in the formats the source and verdandi-cdc write.
"""
import reconcile_protect as rp

P = '2026-11-10 15:53:50.771 UTC [60] LOG:  '
CHUNK = [P + 'execute s1: SELECT pg_current_wal_insert_lsn()::text',
         P + 'statement: begin isolation level repeatable read read only',
         P + 'statement: SET LOCAL statement_timeout = 2000',
         P + 'execute s2: SELECT pg_current_snapshot()::text, pg_current_wal_insert_lsn()::text',
         P + 'execute s3: SELECT id::text, to_jsonb(x)::text FROM (SELECT id, val, note, ver FROM public.cdc_src '
             'WHERE id > $1::text::bigint ORDER BY id LIMIT 5000) x',
         "2026-11-10 15:53:50.772 UTC [60] DETAIL:  parameters: $1 = '5000'",
         P + 'statement: commit']


def check(lines):
    return rp.statement_check(rp.parse_statements(lines))


def test_reconcile_chunks_pass():
    catalog = [P + 'execute s0: SELECT a.attname, format_type(a.atttypid, NULL),', '\t\tFROM pg_index i',
               '\t\tWHERE i.indrelid = $1::regclass AND i.indisprimary']
    other = ['2026-11-10 15:53:51.000 UTC [27] LOG:  checkpoint starting: time']
    st = check(catalog + CHUNK + other + CHUNK)
    assert st['ok'] and st['statements'] == 13 and st['table_reads_outside_ro'] == 0
    assert st['kinds'] == {'select': 7, 'begin_ro': 2, 'set_local_timeout': 2, 'end': 2}


def test_table_read_outside_read_only_transaction_fails():
    st = check([CHUNK[4]])
    assert not st['ok'] and st['table_reads_outside_ro'] == 1


def test_write_or_other_begin_fails():
    st = check(CHUNK + [P + 'statement: UPDATE cdc_src SET val = 1 WHERE id = 1'])
    assert not st['ok'] and st['other_sample'] == ['UPDATE cdc_src SET val = 1 WHERE id = 1']
    st = check([P + 'statement: begin isolation level repeatable read'] + CHUNK[2:])
    assert not st['ok'] and st['kinds']['begin_other'] == 1 and st['table_reads_outside_ro'] == 1


def test_no_statements_fails():
    assert not check([])['ok']


def test_passes_complete_in_window():
    s = 10**9
    ev = [{'type': 'reconcile_source_started', 'utc': 0}]
    for p, end in enumerate((50 * s, 100 * s, 150 * s, 200 * s), 1):
        ev += [{'type': 'reconcile_chunk', 'utc': end - s, 'rows': 5000, 'read_ms': 30},
               {'type': 'reconcile_pass', 'pass': p, 'chunks': 201, 'stalled': 0, 'utc': end}]
    f = rp.pass_facts(ev, 60 * s, 180 * s)
    # Passes 1 (0-50) and 2 (50-100) began before 'measure'; pass 3 (100-150) is inside; pass 4 ends after 'stop'.
    assert f['passes'] == 4 and f['passes_complete_in_window'] == 1
    assert f['chunks_in_window'] == 2 and f['rows_in_window'] == 10000
    assert [p['seconds'] for p in f['pass_log']] == [50.0, 50.0, 50.0, 50.0]


def test_schedule_orders_and_sessions():
    s = rp.make_schedule(20261030)
    orders = sorted(tuple(u['blocks']) for u in s['units'])
    assert len(s['units']) == 12 and len(set(orders)) == 6 and all(orders.count(o) == 2 for o in set(orders))
    assert all(sorted(u['blocks']) == sorted(rp.CONDS) for u in s['units'])
    assert [len(x) for x in s['sessions']] == [10, 2] and s['plan'] == 'PROTECTION-TEST-PLAN-RECONCILE-PG-20261030'
    assert rp.make_schedule(20261030) == s


def test_passes_ending_in_window_and_cycle_rule():
    s = 10**9
    ev = [{'type': 'reconcile_source_started', 'utc': 0}]
    for p, end in enumerate((334 * s, 668 * s, 1010 * s), 1):
        ev.append({'type': 'reconcile_pass', 'pass': p, 'chunks': 1001, 'stalled': 0, 'utc': end})
    f = rp.pass_facts(ev, 340 * s, 900 * s)
    # Only pass 2 (334-668) ends in the window, and it began before 'measure': no pass begins and ends inside it.
    assert f['passes_complete_in_window'] == 0 and f['passes_ending_in_window'] == 1
    assert f['max_pass_s_ending_in_window'] == 334.0
    assert not rp.passes_ok(f, None) and rp.passes_ok(f, 360) and not rp.passes_ok(f, 330)
    assert not rp.passes_ok(rp.pass_facts(ev, 700 * s, 1000 * s), 360)  # no pass ends in the window


def test_plan_b_settings_and_schedule(monkeypatch):
    import importlib
    monkeypatch.setenv('VERDANDI_PROT_RECONCILE_PLAN', 'B')
    monkeypatch.delenv('VERDANDI_PROT_RECONCILE_ENV', raising=False)
    b = importlib.reload(rp)
    try:
        assert b.pe.RECONCILE_ENV['VERDANDI_RECONCILE_RATE'] == '3000' and b.P['cycle_s'] == 360
        assert b.FREEZE.endswith('freeze-reconcile-B-PG.json')
        s = b.make_schedule(b.P['seed'])
        assert s['plan'] == 'PROTECTION-TEST-PLAN-RECONCILE-B-PG-20261112'
        assert all(u['id'].startswith('B') for u in s['units']) and [len(x) for x in s['sessions']] == [10, 2]
    finally:
        monkeypatch.delenv('VERDANDI_PROT_RECONCILE_PLAN')
        importlib.reload(rp)
    assert rp.pe.RECONCILE_ENV['VERDANDI_RECONCILE_CHUNK'] == '5000' and rp.PLAN_ID == 'main'
