"""S6 of the vertical slice: the least-privilege source accounts (experiments/vslice/mes_env.py, design §6
follow-up). The collector connects as verdandi_capture, the Governor's capture metrics as verdandi_monitor.

  python s6_least_privilege.py <out-dir> --bin-dir <dir> [--writer-seconds 90]

  N  privilege matrix on the primary, each statement in its own session as the account over TCP: what each
     account can do (its job) and what it is refused (writes, DDL, other tables and databases, server files,
     other sessions, role changes, temporary tables, physical replication, more sessions than its limit).
     Statements the REPLICATION attribute still allows beyond the collector's job are recorded as
     observations (PostgreSQL: "a very highly privileged role").
  P  the slice under these accounts, statement logging on: initial sync, writer at 50 tx/s with one collector
     kill and restart from the slot, catch-up; then the orphan-slot path (sink emptied, the collector drops its
     old slot and syncs again). The controller's capture state is sampled every second. Afterwards: sink
     equals source, capture metrics never failed, every source session of Verdandi used one of the two
     accounts, the collector's replication commands used pgoutput and its publication only, and the
     collector's sessions stayed within its limit.
"""
import argparse, json, subprocess, threading, time
from pathlib import Path

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
import mes_env
from vslice import Slice, Controller, SourceLog, api

JOB_MIB = 768
NODE = 'verdandi-cdc-primary'
APP = '?application_name='
PRIVATE = 'mes_recipe'  # a table outside the approved set, created for N and dropped afterwards
PROBE_SLOT = 'verdandi_probe_s6'


def as_role(role, sql, db='verdandimes', replication=False, host=True, node=NODE):
    """One psql session as role on the node container; returns (ok, output or error text)."""
    conn = f"host={node} dbname={db} user={role}" + (' replication=database' if replication else '') if host else \
        f"dbname={db} user={role}"
    r = subprocess.run(['docker', 'exec', '-e', f'PGPASSWORD={cm.PW}', node, 'psql', conn, '-v', 'ON_ERROR_STOP=1',
                        '-tA', '-c', sql], capture_output=True, text=True, encoding='utf-8', errors='replace')
    text = (r.stdout + r.stderr).strip()
    return r.returncode == 0, text[-300:]


def admin(sql, db='verdandimes'):
    return cm.psql(NODE, db, sql)


METRIC_SQL = """SELECT (CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END)::text,
  coalesce(s.wal_status, 'missing'), pg_size_bytes(current_setting('max_slot_wal_keep_size'))
  FROM (SELECT 1) x LEFT JOIN pg_replication_slots s ON s.slot_name = 'vs_s6'"""

# (account, check, statement, expected: 'ok' or a substring of the refusal, options)
CHECKS = [
    ('verdandi_capture', 'read approved table', 'SELECT count(*) FROM lot', 'ok', {}),
    ('verdandi_capture', 'logical replication session', 'IDENTIFY_SYSTEM', 'ok', {'replication': True}),
    ('verdandi_capture', "read its walsender's reply (verdandi_ops.walsender_reply)",
     "SELECT count(*) FROM verdandi_ops.walsender_reply('vs_s6')", 'ok', {}),
    ('verdandi_capture', 'no pg_read_all_stats', "SELECT 1 / (NOT pg_has_role('pg_read_all_stats', 'USAGE'))::int", 'ok', {}),
    ('verdandi_capture', 'insert', "INSERT INTO lot VALUES ('s6-x','p','l',now(),'open')", 'permission denied for table lot', {}),
    ('verdandi_capture', 'update', "UPDATE lot SET state = state", 'permission denied for table lot', {}),
    ('verdandi_capture', 'delete', 'DELETE FROM defect', 'permission denied for table defect', {}),
    ('verdandi_capture', 'truncate', 'TRUNCATE mes_audit', 'permission denied for table mes_audit', {}),
    ('verdandi_capture', 'read unapproved table', f'SELECT count(*) FROM {PRIVATE}', f'permission denied for table {PRIVATE}', {}),
    ('verdandi_capture', 'create table', 'CREATE TABLE public.s6_probe(x int)', 'permission denied for schema public', {}),
    ('verdandi_capture', 'create temporary table', 'CREATE TEMP TABLE s6_probe(x int)', 'permission denied to create temporary tables', {}),
    ('verdandi_capture', 'create publication', 'CREATE PUBLICATION s6_pub FOR TABLE lot', 'permission denied for database', {}),
    ('verdandi_capture', 'widen publication', f'ALTER PUBLICATION verdandi_mes_pub ADD TABLE {PRIVATE}', 'must be owner of publication', {}),
    ('verdandi_capture', 'drop table', 'DROP TABLE lot', 'must be owner of table lot', {}),
    ('verdandi_capture', 'replica identity', 'ALTER TABLE lot REPLICA IDENTITY FULL', 'must be owner of table lot', {}),
    ('verdandi_capture', 'copy to server file', "COPY lot TO '/tmp/s6.csv'", 'permission denied to COPY to a file', {}),
    ('verdandi_capture', 'read server file', "SELECT pg_read_file('postgresql.conf')", 'permission denied for function pg_read_file', {}),
    ('verdandi_capture', 'terminate other session',
     "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 's6-target'", 'permission denied to terminate', {}),
    ('verdandi_capture', 'reload configuration', 'SELECT pg_reload_conf()', 'permission denied for function pg_reload_conf', {}),
    ('verdandi_capture', 'raise own role', 'ALTER ROLE verdandi_capture SUPERUSER', 'permission denied to alter role', {}),
    ('verdandi_capture', 'lift own session limit', 'ALTER ROLE verdandi_capture CONNECTION LIMIT -1', 'permission denied to alter role', {}),
    ('verdandi_capture', 'become superuser', 'SET ROLE postgres', 'permission denied to set role', {}),
    ('verdandi_capture', 'other database', 'SELECT 1', 'pg_hba.conf rejects connection', {'db': 'postgres'}),
    ('verdandi_capture', 'local socket', 'SELECT 1', 'pg_hba.conf rejects connection', {'host': False}),
    ('verdandi_monitor', 'capture metric query', METRIC_SQL, 'ok', {}),
    ('verdandi_monitor', 'read approved table', 'SELECT count(*) FROM lot', 'permission denied for table lot', {}),
    ('verdandi_monitor', 'read unapproved table', f'SELECT count(*) FROM {PRIVATE}', f'permission denied for table {PRIVATE}', {}),
    ('verdandi_monitor', 'create replication slot', f"SELECT pg_create_logical_replication_slot('{PROBE_SLOT}_m', 'pgoutput')",
     'permission denied to use replication slots', {}),
    ('verdandi_monitor', 'drop replication slot', f"SELECT pg_drop_replication_slot('{PROBE_SLOT}')", 'permission denied to use replication slots', {}),
    ('verdandi_monitor', 'replication session', 'IDENTIFY_SYSTEM', 'permission denied to start WAL sender', {'replication': True}),
    ('verdandi_monitor', 'create table', 'CREATE TABLE public.s6_probe(x int)', 'permission denied for schema public', {}),
    ('verdandi_monitor', 'create temporary table', 'CREATE TEMP TABLE s6_probe(x int)', 'permission denied to create temporary tables', {}),
    ('verdandi_monitor', 'long statement', 'SELECT pg_sleep(3)', 'canceling statement due to statement timeout', {}),
    ('verdandi_monitor', 'other database', 'SELECT 1', 'pg_hba.conf rejects connection', {'db': 'postgres'}),
]


def basebackup(role):
    r = subprocess.run(['docker', 'exec', '-e', f'PGPASSWORD={cm.PW}', NODE, 'sh', '-c',
                        f'pg_basebackup -h {NODE} -U {role} -D /tmp/s6-bb -X none -w; s=$?; rm -rf /tmp/s6-bb; exit $s'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-300:]


def session_limit(role, limit, sleep_s):
    """limit+1 concurrent sessions; returns (opened, refused with 'too many connections for role'). Starts once the
    account has no session left (an exiting backend still counts towards the limit for a moment)."""
    t = time.time()
    while admin(f"SELECT count(*) FROM pg_stat_activity WHERE usename = '{role}'") != '0' and time.time() - t < 30:
        time.sleep(.5)
    procs =[subprocess.Popen(['docker', 'exec', '-e', f'PGPASSWORD={cm.PW}', NODE, 'psql', f'host={NODE} dbname=verdandimes user={role}',
                               '-tAc', f'SELECT pg_sleep({sleep_s})'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for _ in range(limit + 1)]
    outs = [p.communicate() for p in procs]
    refused = sum('too many connections for role' in (o + e) for o, e in outs)
    opened = sum(p.returncode == 0 for p in procs)
    return opened, refused


def matrix():
    admin(f'CREATE TABLE IF NOT EXISTS {PRIVATE}(recipe_id int PRIMARY KEY, setpoint double precision NOT NULL); '
          f'INSERT INTO {PRIVATE} VALUES (1, 72.5) ON CONFLICT DO NOTHING')
    admin(f"SELECT pg_create_logical_replication_slot('{PROBE_SLOT}', 'pgoutput') "
          f"WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = '{PROBE_SLOT}')")
    # A postgres session for the 'terminate other session' check to aim at.
    target = subprocess.Popen(['docker', 'exec', NODE, 'psql', 'dbname=verdandimes user=postgres application_name=s6-target',
                               '-tAc', 'SELECT pg_sleep(600)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    rows = []
    for role, name, sql, expect, opt in CHECKS:
        ok, text = as_role(role, sql, **opt)
        passed = ok if expect == 'ok' else (not ok and expect.lower() in text.lower())
        rows.append({'account': role, 'check': name, 'expected': expect, 'succeeded': ok, 'pass': passed, 'output': text})
    # Observations: what the REPLICATION attribute allows beyond the collector's job; other sessions' statement text
    # (shown with pg_read_all_stats, which the capture account no longer holds: mes_env.py ACCOUNTS).
    obs = []
    ok, text = as_role('verdandi_capture', "SELECT query FROM pg_stat_activity WHERE application_name = 's6-target'")
    obs.append({'account': 'verdandi_capture', 'check': "read another account's statement text",
                'succeeded': ok and 'pg_sleep' in text, 'output': text})
    admin("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = 's6-target'")
    target.wait(30)
    for role in ('verdandi_capture', 'verdandi_monitor'):
        ok, text = basebackup(role)
        rows.append({'account': role, 'check': 'physical replication (base backup)', 'expected': 'pg_hba.conf rejects',
                     'succeeded': ok, 'pass': not ok and 'pg_hba.conf rejects' in text, 'output': text})
    for role, limit, sleep_s in (('verdandi_capture', mes_env.CAPTURE_CONN_LIMIT, 4), ('verdandi_monitor', mes_env.MONITOR_CONN_LIMIT, 1.5)):
        opened, refused = session_limit(role, limit, sleep_s)
        rows.append({'account': role, 'check': f'session limit {limit}', 'expected': f'{limit} opened, 1 refused',
                     'succeeded': None, 'pass': opened == limit and refused == 1, 'output': f'opened {opened}, refused {refused}'})
    ok, text = as_role('verdandi_capture', f"SELECT pg_create_logical_replication_slot('{PROBE_SLOT}_td', 'test_decoding')")
    obs.append({'account': 'verdandi_capture', 'check': 'create a slot with another output plugin (test_decoding)', 'succeeded': ok, 'output': text})
    if ok:
        admin(f'UPDATE {PRIVATE} SET setpoint = setpoint + 1 WHERE recipe_id = 1')
        ok2, text2 = as_role('verdandi_capture', f"SELECT data FROM pg_logical_slot_get_changes('{PROBE_SLOT}_td', NULL, NULL) "
                                              f"WHERE data LIKE '%{PRIVATE}%'")
        obs.append({'account': 'verdandi_capture', 'check': f'read changes of the unapproved table {PRIVATE} through that slot',
                    'succeeded': ok2 and PRIVATE in text2, 'output': text2})
    ok, text = as_role('verdandi_capture', f"SELECT pg_drop_replication_slot('{PROBE_SLOT}')")
    obs.append({'account': 'verdandi_capture', 'check': 'drop a replication slot it did not create', 'succeeded': ok, 'output': text})
    admin(f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name LIKE '{PROBE_SLOT}%'")
    admin(f'DROP TABLE IF EXISTS {PRIVATE}')
    return rows, obs


def flow(a, out):
    s = Slice(out, a.bin_dir, 'vs_s6', node=a.node, job_mib=JOB_MIB)
    node = f'verdandi-cdc-{a.node}'  # the collector and the capture metrics read here; the writer writes to the primary
    s.engine.writer_dsn = s.engine.writer_dsn + APP + 'verdandi-test-writer'
    s.engine.verify_dsn = s.engine.verify_dsn + APP + 'verdandi-test-verifier'
    srclog = SourceLog(node)
    s.reset()
    src_ports = {f'127.0.0.1:{p}' for p in s.engine.nodes.values()}  # the source nodes; the sink is Verdandi's own store
    res = {'collector_cmd_accounts': sorted({w.split('://')[1].split(':')[0] for w in s.collector_cmd()
                                             if '://' in w and any(p in w for p in src_ports)}),
           'monitor_account': vslice.capture_env(s)['VERDANDI_CAPTURE_SOURCE'].split('://')[1].split(':')[0]}
    timeline, peak = [], {'verdandi_capture': 0, 'verdandi_monitor': 0}
    stop = threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st = api('/status', timeout=2)
                cs = st.get('capture_state') or {}
                m = cs.get('metrics') or {}
                timeline.append({'t': round(time.time() - s.t0, 1), 'capture': st.get('capture'), 'verdict': cs.get('verdict'),
                                 'source_ok': m.get('source_ok'), 'error': m.get('error'), 'wal_status': m.get('wal_status')})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'error': str(e)})
            try:
                rows = vslice.activity(node)
                for user in peak:  # normal sessions, the ones CONNECTION LIMIT counts
                    peak[user] = max(peak[user], sum(int(r[3]) for r in rows if r[1] == user and r[2] == 'client backend'))
            except Exception:
                pass

    srclog.enable()
    t_log = time.time()
    ctl = None
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started()
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=vslice.capture_env(s))
        ctl.wait_mode('NORMAL', 60)
        th = threading.Thread(target=sample, daemon=True)
        th.start()
        w = s.writer(a.writer_seconds)
        time.sleep(a.writer_seconds / 3)
        s.stop()
        s.note('collector_killed')
        s.start()
        res['restart_s'] = s.wait_started()  # resumes from the slot: capture_started without a snapshot
        res['writer'] = Slice.writer_result(w)
        res['catch_up'], res['catch_up_s'] = s.catch_up()
        res['initial_snapshots_before_orphan'] = int(cm.psql(
            'verdandi-cdc-sink', s.engine.sink_db, "SELECT count(*) FROM sink_coverage WHERE slot='vs_s6' AND state='INITIAL_SNAPSHOT'"))
        # Orphan-slot path: the sink loses its state; the collector must drop its old slot (as verdandi_capture).
        s.stop()
        cm.psql('verdandi-cdc-sink', s.engine.sink_db,
                'DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage, sink_approval, raw_changes, state_rows')
        s.start()
        res['orphan_resync_s'] = s.wait_started()
        res['orphan_slot_dropped'] = '"orphan_slot_dropped"' in (s.out / 'collector.jsonl').read_text()
        res['catch_up_after_orphan'], _ = s.catch_up()
        stop.set()
        th.join(5)
    finally:
        stop.set()
        t_end = time.time()
        if ctl:
            ctl.close()
        srclog.disable()
        s.close()
    log = srclog.summary(t_log, t_end)
    res['source_log'] = log
    res['peak_sessions'] = peak
    res['timeline'] = timeline
    # Replication commands of the collector account, from the statement log.
    repl_cmds = [l for l in srclog.lines(t_log, t_end) if 'user=verdandi_capture' in l and 'received replication command' in l]
    res['replication_commands'] = sorted({l.split('received replication command:', 1)[1].strip()[:200] for l in repl_cmds})
    return res


def harness_session(key):
    app, user, db = key.split('|')
    return user == 'postgres' and (app.startswith('verdandi-test-') or app in ('psql', '[unknown]', '-'))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=90)
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary',
                    help='node for P; N runs on the primary only (roles replicate, both nodes carry the same pg_hba rules)')
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mes_env.accounts()
    hba_errors = {n: cm.psql(n, 'postgres', 'SELECT count(*) FROM pg_hba_file_rules WHERE error IS NOT NULL')
                  for n in ('verdandi-cdc-primary', 'verdandi-cdc-standby')}
    rows, obs = matrix() if a.node == 'primary' else ([], [])
    (out / 'matrix.json').write_text(json.dumps({'checks': rows, 'observations': obs}, indent=1))
    for r in rows:
        print(json.dumps({k: r[k] for k in ('account', 'check', 'pass')} | {'output': r['output'][:120]}), flush=True)
    res = flow(a, out / 'flow')
    (out / 'flow.json').write_text(json.dumps(res, indent=1, default=str))
    tl = res['timeline']
    # Lines before authentication carry no user ([unknown], -) and count no statement or session.
    verdandi_keys = {k: v for k, v in res['source_log'].items()
                  if not harness_session(k) and k.split('|')[1] not in ('[unknown]', '-')}
    pre_auth = {k: v for k, v in res['source_log'].items() if k.split('|')[1] in ('[unknown]', '-')}
    checks = {
        'hba_rules_without_error': all(v == '0' for v in hba_errors.values()),
        **({'N_matrix_all_pass': all(r['pass'] for r in rows)} if a.node == 'primary' else {}),
        'P_collector_uses_capture_account_only': res['collector_cmd_accounts'] == ['verdandi_capture'],
        'P_metrics_use_monitor_account': res['monitor_account'] == 'verdandi_monitor',
        'P_sink_equals_source': res['catch_up']['state_equal'] and res['catch_up']['audit_txns_not_in_stream'] == 0,
        'P_single_initial_snapshot_across_kill': res['initial_snapshots_before_orphan'] == 1,
        'P_orphan_slot_dropped_by_capture_account': res['orphan_slot_dropped'],
        'P_sink_equals_source_after_orphan': res['catch_up_after_orphan']['state_equal'],
        # The source side, sampled as verdandi_monitor; the sink side fails by design while the orphan path empties it.
        'P_source_metrics_never_failed': bool(tl) and all(r.get('source_ok') and not (r.get('error') or '').startswith('source')
                                                          for r in tl),
        'P_pre_auth_lines_without_statements': all(v['statements'] == 0 and v['connections'] == 0 for v in pre_auth.values()),
        'P_capture_normal': bool(tl) and all(r.get('capture') == 'NORMAL' for r in tl),
        'P_verdandi_sessions_only_least_privilege_accounts': all(k.split('|')[1] in ('verdandi_capture', 'verdandi_monitor') for k in verdandi_keys),
        'P_replication_commands_pgoutput_and_publication_only': bool(res['replication_commands']) and all(
            'test_decoding' not in c and ('START_REPLICATION' not in c or 'verdandi_mes_pub' in c) for c in res['replication_commands']),
        'P_capture_sessions_within_limit': res['peak_sessions']['verdandi_capture'] <= mes_env.CAPTURE_CONN_LIMIT,
    }
    summary = {'node': a.node, 'checks': checks, 'all_pass': all(checks.values()), 'hba_errors': hba_errors,
               'observations': [{k: o[k] for k in ('check', 'succeeded')} for o in obs],
               'verdandi_source_sessions': verdandi_keys, 'peak_sessions': res['peak_sessions'],
               'replication_commands': res['replication_commands'],
               'timeline_samples': len(tl), 'sink_side_metric_errors': [r for r in tl if (r.get('error') or '').startswith('sink')],
'initial_sync_s': res['initial_sync_s'], 'catch_up_s': res['catch_up_s'],
               'orphan_resync_s': res['orphan_resync_s'], 'writer': res['writer']}
    (out / 'summary.json').write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps(summary, indent=1, default=str))


if __name__ == '__main__':
    main()
