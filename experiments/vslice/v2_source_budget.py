"""Source-read budget and permit of the collector's snapshots (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises
2 and 3). Unregistered short check on the primary of the MES source (mes_env.py up first).

  python v2_source_budget.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, sqlite3.dll, frozen-limits.json>
                             [--engine pgmes|mysqlmes|oraclemes|mssqlmes]

With --engine mysqlmes the same cases run on the MySQL MES source (mes_env_mysql.py up first, node source, collector
verdandi.intake.MySqlMain); MySQL has no slot, so case N checks that the capture account opened no new source
session. With --engine oraclemes on the Oracle MES source (mes_env_oracle.py up and tls first, node source, collector
verdandi.intake.OracleMain); LogMiner keeps no slot either, case N checks the capture account's sessions (v$session).
With --engine mssqlmes on the SQL Server MES source (mes_env_mssql.py up first, node primary, collector
verdandi.intake.SqlServerMain); CDC keeps no reader state either, case N checks the capture login's sessions
(sys.dm_exec_sessions).

Each case resets the sink and the slot, so the collector starts with an initial sync of the three retained tables:
  U  unbudgeted (VERDANDI_ALLOW_UNBUDGETED=1): the snapshot's own speed, for reference;
  N  no budget in the configuration and no controller: the collector must refuse to start, and create no slot;
  L  local budget source_read_rate=--local-rate, no controller;
  C  controller budget VERDANDI_SOURCE_BUDGET=--controller-rate (below the local 20,000 of mes.properties) while another
     holder (kind snapshot: a reconcile holder yields to a snapshot at its next ask since 2026-11-14,
     src/internal/control/source_permit.go) keeps the lease for --busy-s seconds and then lets it lapse: the
     collector must wait without reading
     (no slot activity, no snapshot statements), then read at the controller's rate.
For U, L and C the bytes the primary's container sends are sampled every 2 s (pg_stat_user_tables is no use here:
a snapshot is one transaction, its counters are reported only at its end). Over the read window (permit granted ..
released) they give the source-side read rate in rows with the window's bytes per row; reported are the duration,
the mean rate, the highest 10 s rate against the budget, and the handler's own 5 s rate (snapshot_progress).
On Oracle the sent bytes per row are not constant (they differ between the tables, and within INSPECTION the later
rows are wider), so bytes converted to rows overstate the rate while the wider rows are read. There the source counts
the rows itself: v$sql rows_processed of the snapshot statements, advanced at every fetch (1,000 rows), sampled with
the bytes; its highest 10 s rate is the source-side rate checked. Reported as well: the bytes converted with the
window's bytes per row and with each table's own (the table the capture session reads, from v$session and v$sql).
"""
import argparse, json, re, subprocess, sys, threading, time
from pathlib import Path

import os
os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
import vslice  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, api, cm, engine_arg, slice_for

TABLES = ('lot', 'inspection', 'defect')


SOURCE = {'pgmes': 'verdandi-cdc-primary', 'mysqlmes': 'verdandi-cdc-mysql', 'oraclemes': 'verdandi-prot-oracle',
          'mssqlmes': 'verdandi-cdc-mssql'}
SESSIONS = ('mysqlmes', 'oraclemes', 'mssqlmes')  # engines without a slot: case N looks at the capture account's sessions
ENGINE = 'pgmes'


def tx_bytes():
    """Bytes the source's container has sent (the snapshot's rows leave the source over this interface)."""
    return int(subprocess.run(['docker', 'exec', SOURCE[ENGINE], 'cat', '/sys/class/net/eth0/statistics/tx_bytes'],
                              capture_output=True, text=True, check=True).stdout)


def capture_sessions():
    """MySQL, Oracle, SQL Server: ids of the capture account's sessions now (SQL Server: session id and login time, so
    a reused session id is a new session)."""
    if ENGINE == 'mssqlmes':
        from vslice import mssql_rows
        return {'|'.join(r) for r in mssql_rows("SELECT CONVERT(varchar(12), session_id) + '|' + CONVERT(varchar(30), login_time, 126) "
                                                 "FROM sys.dm_exec_sessions WHERE login_name = 'verdandi_capture';")}
    if ENGINE == 'oraclemes':
        import mes_env_oracle as env
        return set(env.sysdba(env.Q + f"SELECT sid || ',' || serial# FROM v$session WHERE username = '{env.CAPTURE}';"
                              + '\nEXIT\n').split())
    from engine_mysql import sql
    return set(sql(SOURCE[ENGINE], "SELECT id FROM information_schema.PROCESSLIST WHERE USER='verdandi_capture'").split())


def slot_exists(slot, before=frozenset()):
    """PostgreSQL: the collector's replication slot. MySQL keeps no slot: a capture account session that was not
    open before (`before`; one of the previous case's collector can still be closing)."""
    if ENGINE in SESSIONS:
        return bool(capture_sessions() - set(before))
    return cm.psql('verdandi-cdc-primary', 'verdandimes', f"SELECT count(*) FROM pg_replication_slots WHERE slot_name='{slot}'") == '1'


def events(s):
    return [json.loads(l) for l in (s.out / 'collector.jsonl').read_text().splitlines() if l.startswith('{')]


def config(s, rate):
    return preflight.collector_config(cm.INTAKE / getattr(s.engine, 'intake_config', 'mes.properties'),
                                      s.out / f'intake-{rate}.properties', source_read_rate=rate)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def source_view():
    """Oracle, source side: (the retained table whose snapshot statement the capture account's session runs now or ran
    last, or None; rows the snapshot statements have returned, v$sql rows_processed; the capture account's SQL*Net
    roundtrips, v$sesstat). Other engines: (None, None, None)."""
    if ENGINE != 'oraclemes':
        return None, None, None
    import mes_env_oracle as env
    out = env.sysdba(env.Q + "SELECT q.sql_text FROM v$session s JOIN v$sql q ON q.sql_id = NVL(s.sql_id, s.prev_sql_id) "
                     f"AND q.con_id = s.con_id WHERE s.username = '{env.CAPTURE}' AND q.sql_text LIKE 'SELECT%AS OF SCN%';\n"
                     "SELECT 'ROWS=' || NVL(SUM(rows_processed), 0) FROM v$sql WHERE sql_text LIKE 'SELECT%AS OF SCN%' "
                     f"AND parsing_schema_name = '{env.CAPTURE}';\n"
                     "SELECT 'TRIPS=' || NVL(SUM(st.value), 0) FROM v$sesstat st JOIN v$statname n ON n.statistic# = st.statistic# "
                     f"JOIN v$session s ON s.sid = st.sid WHERE s.username = '{env.CAPTURE}' "
                     "AND n.name = 'SQL*Net roundtrips to/from client';\nEXIT\n", check=False)
    m = re.findall(r'"VERDANDIMES"\."(LOT|INSPECTION|DEFECT)"', out)
    rows = re.search(r'ROWS=(\d+)', out)
    trips = re.search(r'TRIPS=(\d+)', out)
    return (m[0].lower() if len(set(m)) == 1 else None, int(rows.group(1)) if rows else None,
            int(trips.group(1)) if trips else None)


def sampled(s, fn):
    """Runs fn while sampling the source's sent bytes every 2 s; returns (fn result, samples [(t, bytes, table)])."""
    samples, stop = [], threading.Event()

    def loop():
        while not stop.is_set():
            samples.append((time.time(), tx_bytes(), *source_view()))
            stop.wait(2)
    th = threading.Thread(target=loop, daemon=True)
    th.start()
    try:
        r = fn()
    finally:
        stop.set()
        th.join()
    samples.append((time.time(), tx_bytes(), *source_view()))
    return r, samples


def rates(s, samples, budget, since, rows, counts=None, name=''):
    """Read window = this start's snapshot_permit_granted .. snapshot_permit_released. Source side: the primary's
    sent bytes over the window, converted to rows with the window's own bytes per row; highest 10 s rate. Handler
    side: snapshot_progress (rows taken per 5 s)."""
    ev = [e for e in events(s) if e['utc'] / 1e9 >= since]
    g = next(e['utc'] / 1e9 for e in ev if e['type'] == 'snapshot_permit_granted')
    r = next(e['utc'] / 1e9 for e in ev if e['type'] == 'snapshot_permit_released')
    win = [x for x in samples if g - 2 <= x[0] <= r + 2]
    if name:
        (s.out / f'samples-{name}.json').write_text(json.dumps(win))
    total = win[-1][1] - win[0][1]
    per_row = total / rows

    def peak_of(step_rows):  # highest rate over the first sample pair spanning at least 10 s from each sample
        best = 0.0
        for i in range(len(win)):
            for j in range(i + 1, len(win)):
                if win[j][0] - win[i][0] >= 10:
                    best = max(best, sum(step_rows[i:j]) / (win[j][0] - win[i][0]))
                    break
        return best
    steps = [(win[k + 1][1] - win[k][1], win[k + 1][2] or win[k][2]) for k in range(len(win) - 1)]
    peak = peak_of([b / per_row for b, _ in steps])
    out = {'read_s': round(r - g, 1), 'mean_rows_per_s': round(rows / (r - g)), 'source_bytes_per_row': round(per_row, 1),
           'source_peak_10s_rows_per_s': round(peak), 'handler_peak_5s_rows_per_s': None, 'budget': budget}
    labelled = {t for _, t in steps if t}
    if counts and labelled:  # per-table bytes per row (Oracle)
        sent = {t: sum(b for b, x in steps if x == t) for t in labelled}
        bpr = {t: sent[t] / counts[t] for t in labelled}
        peak_t = peak_of([b / bpr[t] if t else b / per_row for b, t in steps])
        out.update({'source_bytes_per_row_by_table': {t: round(v, 1) for t, v in sorted(bpr.items())},
                    'unlabelled_bytes': sum(b for b, t in steps if not t),
                    'source_peak_10s_rows_per_s_window_bpr': round(peak), 'source_peak_10s_rows_per_s': round(peak_t)})
        peak = peak_t
    if all(len(x) > 3 and x[3] is not None for x in win):  # Oracle: rows the source returned (v$sql rows_processed)
        out['source_peak_10s_rows_per_s_table_bpr'] = out['source_peak_10s_rows_per_s']
        peak = peak_of([win[k + 1][3] - win[k][3] for k in range(len(win) - 1)])
        out.update({'source_rows_returned': win[-1][3] - win[0][3], 'source_peak_10s_rows_per_s': round(peak),
                    'source_rate_basis': 'v$sql rows_processed'})
    prog = [e['rows_per_s'] for e in ev if e['type'] == 'snapshot_progress']
    out['handler_peak_5s_rows_per_s'] = max(prog) if prog else None
    out['peak_over_budget'] = round(peak / budget, 3) if budget else None
    return out


def run_case(s, name, rate, env=None):
    s.reset()
    s.config = config(s, rate)
    extra = dict(env or {})
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), **extra}
    t0 = time.time()
    try:
        s.start()
        sec, samples = sampled(s, s.wait_started)
    finally:
        s.collector_env = orig
    s.stop()
    return sec, samples, t0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--local-rate', type=int, default=10000)
    ap.add_argument('--controller-rate', type=int, default=8000)
    ap.add_argument('--busy-s', type=int, default=20)
    engine_arg(ap)
    a = ap.parse_args()
    global ENGINE
    ENGINE = a.engine
    s = slice_for(a.engine, a.out, a.bin_dir, 'vs_budget')
    res = {'source': s.source_counts()}
    s.note('source', counts=res['source'])

    # U: the snapshot's own speed
    rows = sum(int(x.split('=')[1]) for x in res['source'].split() if x.split('=')[0] in TABLES)
    sec, smp, t0 = run_case(s, 'U', None, {'VERDANDI_ALLOW_UNBUDGETED': '1'})
    counts = {x.split('=')[0]: int(x.split('=')[1]) for x in res['source'].split() if x.split('=')[0] in TABLES}
    res['U'] = {'initial_sync_s': sec, **rates(s, smp, None, t0, rows, counts, 'U')}
    s.note('case_U', **res['U'])

    # N: no budget, no controller: refused before any connection to the source's slot
    s.reset()
    s.config = config(s, None)
    before = capture_sessions() if ENGINE in SESSIONS else frozenset()
    p = subprocess.run(s.collector_cmd(), env=s.collector_env(), capture_output=True, text=True, timeout=120)
    res['N'] = {'exit': p.returncode, 'stderr': p.stderr.strip()[-300:], 'slot_created': slot_exists(s.slot, before)}
    if ENGINE in SESSIONS:
        res['N']['capture_sessions_open_before'] = len(before)
    s.note('case_N', **res['N'])

    # L: local budget
    sec, smp, t0 = run_case(s, 'L', a.local_rate)
    res['L'] = {'initial_sync_s': sec, **rates(s, smp, a.local_rate, t0, rows, counts, 'L')}
    s.note('case_L', **res['L'])

    # C: controller budget, lease held by another holder first
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(),
                     env={'VERDANDI_SOURCE_BUDGET': str(a.controller_rate)})
    try:
        ctl.wait_mode('NORMAL', 60)  # a permit asked before the first metrics is refused METRICS_STALE
        first = api('/source-permit', {'holder': 'blocker', 'kind': 'snapshot'})
        stop = threading.Event()

        def hold():
            end = time.time() + a.busy_s
            while time.time() < end and not stop.is_set():
                api('/source-permit', {'holder': 'blocker', 'kind': 'snapshot'})
                stop.wait(2)
        th = threading.Thread(target=hold, daemon=True)
        th.start()
        t_start = time.time()
        sec, smp, _ = run_case(s, 'C', 20000, {'VERDANDI_CONTROL_URL': vslice.CONTROL})
        stop.set()
        ev = events(s)
        ev = [e for e in ev if e['utc'] / 1e9 >= t_start - 1]
        kinds = [e['type'] for e in ev if e['type'].startswith('snapshot_permit')]
        denied = [e for e in ev if e['type'] == 'snapshot_permit_denied']
        granted = [e for e in ev if e['type'] == 'snapshot_permit_granted']
        sent_before_grant = None
        if granted:
            g = granted[0]['utc'] / 1e9
            before = [x[1] for x in smp if x[0] < g - 1]
            sent_before_grant = (before[-1] - before[0]) if len(before) > 1 else 0
        res['C'] = {'blocker_first': first, 'initial_sync_s': sec, **rates(s, smp, a.controller_rate, t_start, rows, counts, 'C'),
                    'permit_events': kinds, 'denied_reason': denied[0]['reason'] if denied else None,
                    'granted_rate': granted[0]['rate'] if granted else None,
                    'waited_s': round(granted[0]['utc'] / 1e9 - t_start, 1) if granted else None,
                    'source_bytes_sent_while_waiting': sent_before_grant}
        s.note('case_C', **res['C'])
    finally:
        ctl.close()

    checks = {
        'N_refused_without_slot': res['N']['exit'] == 2 and not res['N']['slot_created'] and 'BUDGET_NOT_SET' in res['N']['stderr'],
        'L_within_budget': res['L']['source_peak_10s_rows_per_s'] <= a.local_rate * 1.1,
        'C_waited_for_lease': res['C']['denied_reason'] == 'SOURCE_READ_BUSY' and (res['C']['waited_s'] or 0) >= a.busy_s
                              and res['C']['source_bytes_sent_while_waiting'] < 2_000_000,
        'C_controller_rate': res['C']['granted_rate'] == a.controller_rate
                             and res['C']['source_peak_10s_rows_per_s'] <= a.controller_rate * 1.1,
    }
    res['checks'] = checks
    s.close()  # drops the slot: a slot left behind retains WAL on the source
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    s.note('result', **checks)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == '__main__':
    main()
