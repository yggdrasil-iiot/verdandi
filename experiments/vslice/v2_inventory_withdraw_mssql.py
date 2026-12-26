"""Inventory of what Verdandi does to the SQL Server MES source, release on stop, and withdrawal: the SQL Server
counterpart of v2_inventory_withdraw.py, v2_inventory_withdraw_mysql.py and v2_inventory_withdraw_oracle.py
(docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 5 and 6; promises 2 and 3 for the reconciler, live). Unregistered
short check on the SQL Server MES source (mes_env_mssql.py up first, node primary).

  python v2_inventory_withdraw_mssql.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe,
                                        sqlite3.dll, frozen-limits.json> [--writer-seconds 30] [--budget 20000]

With an Extended Events session on Verdandi's three logins (vslice.MSSQLSourceLog: logins, completed statements, and
errors of severity 11 or more; dropped at the end), one run of every Verdandi component that touches the source:
  1. the controller with a source budget and capture metrics on the source (verdandi_monitor,
     src/capture_metrics_mssql.go); the collector (verdandi.intake.SqlServerMain, login verdandi_capture, every
     column approved) asks it for the snapshot permit and makes its initial sync; the writer runs; then the
     reconciler (verdandi_reconcile) asks it for the reconcile permit and makes one full pass against the sink at the
     granted rate;
  2. inventory (promise 6), generated from the run: per Verdandi login its connections (new logins; pooled resets
     apart) and disconnects, refused statements, and statement shapes (literals replaced by ?), classified as read, cdc (the change
     functions and CDC metadata: cdc.*, sys.fn_cdc_*, sys.sp_cdc_*, sys.dm_cdc_*), session (SET, transaction
     control), write, session_temp_write (a #temporary table or a table variable, gone with the session or the
     batch; listed, not counted as a write) or other; the MES tables and the other objects it read; and from the catalog the logins, database users,
     their permissions and role memberships, the CDC settings Verdandi depends on (capture instances, CDC jobs), the
     sessions, and objects owned by Verdandi's users. CDC keeps no per-reader state on the server (no slot, no
     LogMiner session): the counterpart of the slot check is that the run changed no capture instance and no CDC job;
  3. stop (promise 5): reconciler, collector and controller killed one after the other (nothing released by the
     component itself); per component the time until its sessions are gone on the source and the source-read lease
     is free (reconciler); then 15 s with no logged Verdandi event;
  4. withdrawal (promise 5): the steps of docs/SOURCE-DBA-CHECKLIST-MSSQL.md as written, while a session of each
     login is still open (as a running or crashed component would hold it). First, DROP LOGIN is tried on one login
     with its session open, to record what SQL Server does (ENGINE-PLAN §3.6 left this open); then the sessions are
     killed, the database users dropped, the DBA's Agent status function and its certificate dropped, and the logins
     dropped. DDL commits at once, so they run for real and what they leave is recorded; afterwards nothing of
     Verdandi may remain (logins, users, sessions, owned objects, the status function and certificate). CDC itself
     (the capture instances, the gating role verdandi_cdc_reader, the Agent jobs) is the DBA's configuration and is
     left as it is. The accounts are restored with mes_env_mssql.py accounts.
"""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, api, cm, slice_for, mssql_rows  # noqa: E402
import mes_env_mssql as env  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_inventory'
DB = env.DB
TABLES = ('lot', 'inspection', 'defect')
MES = TABLES + ('mes_audit',)
GRANTED = {'verdandi_capture': {f'dbo.{t}' for t in MES}, 'verdandi_reconcile': {f'dbo.{t}' for t in TABLES},
           'verdandi_monitor': set()}
ACCOUNTS = vslice.MSSQLSourceLog.ACCOUNTS  # verdandi_capture, verdandi_reconcile, verdandi_monitor
ACC_SQL = '(' + ', '.join(f"'{a}'" for a in ACCOUNTS) + ')'
CERT, CERT_LOGIN, AGENT_FUNCTION = env.CERT, env.CERT_LOGIN, env.AGENT_FUNCTION
READS = re.compile(r'\b(from|join)\s+(\[?\w+\]?\s*\.\s*){0,2}\[?(' + '|'.join(MES) + r')\]?(?![\w(])', re.I)
OBJECTS = re.compile(r'\b(?:from|join)\s+((?:\[?[\w#]+\]?\s*\.\s*){0,2}\[?[\w#]+\]?)', re.I)
WRITE = re.compile(r'^\s*(INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|DENY|BULK|ENABLE|DISABLE)\b'
                   r'|\bINTO\s+\[?[\w#]', re.I)
SESSION = re.compile(r'^\s*(SET|USE|BEGIN\s+TRAN|COMMIT|ROLLBACK|SAVE\s+TRAN|IF\s+@@TRANCOUNT|DECLARE)\b', re.I)
CDC = re.compile(r'\bcdc\s*\.|\bsys\s*\.\s*(fn_cdc_|sp_cdc_|dm_cdc_)|\bfn_cdc_|\bdm_cdc_', re.I)


def shape(stmt):
    s = re.sub(r"N?'(?:[^']|'')*'", '?', stmt)
    s = re.sub(r'\b0x[0-9a-fA-F]+\b', '?', s)
    s = re.sub(r'\b\d+(\.\d+)?\b', '?', s)
    return re.sub(r'\s+', ' ', s).strip()[:240]


def kind(text):
    if WRITE.search(text):
        # a #temporary table or a table variable (@t: mssql-jdbc's metadata calls fill @mssqljdbc_temp_sp_columns_result)
        return 'session_temp_write' if re.search(r'(INTO|TABLE|UPDATE|DELETE\s+FROM|INSERT\s+INTO|MERGE\s+INTO?)\s+\[?[#@]', text, re.I) else 'write'
    if SESSION.search(text):
        return 'session'
    if CDC.search(text):
        return 'cdc'
    if re.match(r'\s*(SELECT|WITH)\b', text, re.I):
        return 'read'
    return 'other'


def obj(name):
    return re.sub(r'[\[\]\s]', '', name).lower()


def statement_inventory(lines):
    """Per login: connections (new logins), pooled resets, disconnects (logouts), refused statements, statements, kinds, shapes, MES tables
    read and the other objects named after FROM/JOIN."""
    acc = {}
    for user, sess, event, text in lines:
        e = acc.setdefault(user, {'connections': 0, 'pooled_resets': 0, 'pooled_logouts': 0, 'disconnects': 0, 'refused': 0, 'statements': 0, 'kinds': {},
                                  'shapes': {}, 'tables_read': set(), 'objects_read': set(), 'sessions': set(),
                                  'errors': []})
        e['sessions'].add(sess)
        if event == 'login':
            e['connections'] += 1
            continue
        if event == 'login_cached':
            e['pooled_resets'] += 1
            continue
        if event == 'logout_cached':  # the logout half of a pooled reset: neither a statement nor a disconnect
            e['pooled_logouts'] += 1
            continue
        if event == 'logout':
            e['disconnects'] += 1
            continue
        if event == 'error_reported':
            e['refused'] += 1
            if len(e['errors']) < 5 and text[:200] not in e['errors']:
                e['errors'].append(text[:200])
            continue
        e['statements'] += 1
        for m in READS.finditer(text):
            e['tables_read'].add(f'dbo.{m.group(3).lower()}')
        for m in OBJECTS.finditer(text):
            o = obj(m.group(1))
            if o.split('.')[-1] not in MES:
                e['objects_read'].add(o)
        k = kind(text)
        e['kinds'][k] = e['kinds'].get(k, 0) + 1
        sk = e['shapes'].setdefault(f'{event}: {shape(text)}', {'kind': k, 'count': 0})
        sk['count'] += 1
    for e in acc.values():
        e['tables_read'] = sorted(e['tables_read'])
        e['objects_read'] = sorted(e['objects_read'])
        e['sessions'] = len(e['sessions'])
        e['shapes'] = dict(sorted(e['shapes'].items(), key=lambda kv: -kv[1]['count'])[:40])
    return acc


def owned_objects():
    """Objects in the MES database owned by Verdandi's users (directly or through a schema they own), and schemas
    they own."""
    return int(mssql_rows(
        "SELECT CONVERT(varchar(12), (SELECT COUNT(*) FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id "
        f"WHERE USER_NAME(COALESCE(o.principal_id, s.principal_id)) IN {ACC_SQL}) + "
        f"(SELECT COUNT(*) FROM sys.schemas WHERE USER_NAME(principal_id) IN {ACC_SQL}));")[0][0])


def cdc_state():
    """What CDC is on the source: capture instances (with their gating role) and the CDC Agent jobs."""
    return {'capture_instances': mssql_rows("SELECT capture_instance + '|' + ISNULL(role_name, '') FROM cdc.change_tables "
                                            "ORDER BY capture_instance;"),
            'jobs': mssql_rows("SELECT job_type + '|' + CONVERT(varchar(12), pollinginterval) + '|' + "
                               "CONVERT(varchar(12), retention) FROM msdb.dbo.cdc_jobs WHERE database_id = DB_ID() "
                               "ORDER BY job_type;")}


def catalog_inventory():
    logins = mssql_rows(f"SELECT name COLLATE DATABASE_DEFAULT + '|' + type_desc COLLATE DATABASE_DEFAULT + '|' + CONVERT(varchar(1), is_disabled) + '|' + "
                        f"ISNULL(default_database_name, '') FROM sys.server_principals WHERE name IN {ACC_SQL} "
                        f"OR name = '{CERT_LOGIN}' ORDER BY name;", db='master')
    server_perms = mssql_rows(f"SELECT p.name COLLATE DATABASE_DEFAULT + '|' + sp.state_desc COLLATE DATABASE_DEFAULT + '|' + sp.permission_name COLLATE DATABASE_DEFAULT FROM sys.server_permissions sp "
                              f"JOIN sys.server_principals p ON p.principal_id = sp.grantee_principal_id WHERE p.name IN "
                              f"{ACC_SQL} OR p.name = '{CERT_LOGIN}' ORDER BY 1;", db='master')
    users = mssql_rows(f"SELECT name COLLATE DATABASE_DEFAULT + '|' + type_desc COLLATE DATABASE_DEFAULT + '|' + ISNULL(default_schema_name, '') COLLATE DATABASE_DEFAULT FROM sys.database_principals "
                       f"WHERE name IN {ACC_SQL} ORDER BY name;")
    perms = mssql_rows(
        "SELECT USER_NAME(p.grantee_principal_id) + '|' + p.state_desc COLLATE DATABASE_DEFAULT + '|' + p.permission_name COLLATE DATABASE_DEFAULT + '|' + "
        "CASE p.class WHEN 0 THEN 'DATABASE' ELSE ISNULL(OBJECT_SCHEMA_NAME(p.major_id) + '.' + OBJECT_NAME(p.major_id), "
        "CONVERT(varchar(12), p.major_id)) END + CASE WHEN p.minor_id > 0 THEN '(' + COL_NAME(p.major_id, p.minor_id) + ')' "
        f"ELSE '' END FROM sys.database_permissions p WHERE USER_NAME(p.grantee_principal_id) IN {ACC_SQL} ORDER BY 1;")
    roles = mssql_rows("SELECT USER_NAME(member_principal_id) + '|' + USER_NAME(role_principal_id) FROM sys.database_role_members "
                       f"WHERE USER_NAME(member_principal_id) IN {ACC_SQL} ORDER BY 1;")
    settings = mssql_rows(f"SELECT 'is_cdc_enabled|' + CONVERT(varchar(1), is_cdc_enabled) FROM sys.databases WHERE name = '{DB}' "
                          f"UNION ALL SELECT 'recovery_model|' + recovery_model_desc COLLATE DATABASE_DEFAULT FROM sys.databases WHERE name = '{DB}' "
                          "UNION ALL SELECT 'agent_function_signed|' + CONVERT(varchar(12), COUNT(*)) FROM sys.crypt_properties "
                          f"WHERE major_id = OBJECT_ID('{AGENT_FUNCTION}');")
    return {'logins': logins, 'server_permissions': server_perms, 'users': users, 'permissions': perms,
            'role_memberships': roles, 'settings': settings, 'cdc': cdc_state(), 'sessions': sessions(),
            'owned_objects': owned_objects()}


def sessions():
    return {u: int(n) for u, n in mssql_rows(f"SELECT login_name + '|' + CONVERT(varchar(12), COUNT(*)) FROM sys.dm_exec_sessions "
                                             f"WHERE login_name IN {ACC_SQL} GROUP BY login_name;")}


def lease_free():
    a = api('/source-permit', {'holder': 'probe', 'kind': 'snapshot'})
    if a.get('allowed'):
        api('/source-permit/release', {'holder': 'probe'})
    return a.get('allowed'), a.get('reason')


def until(check, timeout=60, step=.25):
    t = time.time()
    while time.time() - t < timeout:
        if check():
            return round(time.time() - t, 2)
        time.sleep(step)
    return None


# docs/SOURCE-DBA-CHECKLIST-MSSQL.md §withdrawal, as written: (database, statement); the sessions Verdandi's logins
# still hold are killed first (DROP LOGIN refuses a logged-in login, see drop_login_while_connected)
AS_WRITTEN = ([(DB, f'DROP USER IF EXISTS {a}') for a in ACCOUNTS] +
              [(DB, f'DROP FUNCTION IF EXISTS {AGENT_FUNCTION}'),
               (DB, f"IF CERT_ID('{CERT}') IS NOT NULL DROP CERTIFICATE {CERT}")] +
              [('master', f"IF SUSER_ID('{a}') IS NOT NULL DROP LOGIN {a}") for a in ACCOUNTS] +
              [('master', f"IF SUSER_ID('{CERT_LOGIN}') IS NOT NULL DROP LOGIN {CERT_LOGIN}"),
               ('master', f"IF CERT_ID('{CERT}') IS NOT NULL DROP CERTIFICATE {CERT}")])


def residue():
    return {'logins': [x[0] for x in mssql_rows(f"SELECT name FROM sys.server_principals WHERE name IN {ACC_SQL} "
                                                 f"OR name = '{CERT_LOGIN}' ORDER BY name;", db='master')],
            'users': [x[0] for x in mssql_rows(f"SELECT name FROM sys.database_principals WHERE name IN {ACC_SQL} ORDER BY name;")],
            'sessions': sessions(),
            'owned_objects': owned_objects(),
            'agent_function': [x[0] for x in mssql_rows(f"SELECT name FROM sys.objects WHERE object_id = OBJECT_ID('{AGENT_FUNCTION}');")],
            'certificates': [x[0] for x in mssql_rows(f"SELECT 'master' FROM master.sys.certificates WHERE name = '{CERT}' UNION ALL "
                                                      f"SELECT '{DB}' FROM sys.certificates WHERE name = '{CERT}';")]}


def run_sql(db, st):
    try:
        mssql_rows(st + ';', db=db)
        return {'ok': True, 'err': ''}
    except RuntimeError as e:
        return {'ok': False, 'err': str(e)[-300:]}


def withdraw(res, holders):
    """The checklist's steps as written against the sessions `holders` keep open, and what they leave."""
    # What DROP LOGIN does to a login that is logged in (ENGINE-PLAN §3.6 [근거 필요]): tried once, recorded.
    probe = 'verdandi_monitor'
    before = sessions().get(probe, 0)
    r = run_sql('master', f'DROP LOGIN {probe}')
    time.sleep(1)
    res['drop_login_while_connected'] = {'login': probe, 'sessions_before': before, **r,
                                         'login_exists_after': bool(mssql_rows(f"SELECT name FROM sys.server_principals WHERE name = '{probe}';", db='master')),
                                         'sessions_after_1s': sessions().get(probe, 0)}
    done = []
    for (spid,) in mssql_rows(f"SELECT CONVERT(varchar(12), session_id) FROM sys.dm_exec_sessions WHERE login_name IN {ACC_SQL};"):
        done.append({'db': 'master', 'sql': f'KILL {spid}', **run_sql('master', f'KILL {spid}')})
    res['sessions_gone_after_kill_s'] = until(lambda: not sessions(), timeout=30)
    for db, st in AS_WRITTEN:
        done.append({'db': db, 'sql': st, **run_sql(db, st)})
    for p in holders:
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
    res['withdrawal_as_written'] = {'steps': done, 'residue': residue(), 'left_to_dba': cdc_state()}
    res['withdrawal_complete'] = res['withdrawal_as_written']  # nothing beyond the checklist is needed
    return bool(done) and all(x['ok'] for x in done) and res['sessions_gone_after_kill_s'] is not None


def holder(account):
    """A session of account that stays open (WAITFOR), like a component that has not released its connection."""
    return subprocess.Popen(['docker', 'exec', '-i', env.NAME, '/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost',
                             '-U', account, '-P', env.PW, '-d', DB], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, text=True)


def approved_config(s):
    """The collector's configuration with every column of the three tables approved (approval_version 1): the
    reconciler compares approved columns only and refuses a sink without an approval (reconcile_no_approval)."""
    cols = [f'dbo.{t}.{c}' for t in TABLES for (c,) in mssql_rows(
        f"SELECT name FROM sys.columns WHERE object_id = OBJECT_ID('dbo.{t}') ORDER BY column_id;")]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=30)
    ap.add_argument('--budget', type=int, default=20000)
    a = ap.parse_args()
    s = slice_for('mssqlmes', a.out, a.bin_dir, SLOT)
    s.config = approved_config(s)
    s.reset()
    counts = s.source_counts()
    nrows = sum(int(x.split('=')[1]) for x in counts.split() if x.split('=')[0].lower() in TABLES)
    res = {'source': counts, 'budget': a.budget, 'cdc_before': cdc_state(), 'sessions_before': sessions()}
    s.note('source', counts=counts)
    xlog = vslice.MSSQLSourceLog()
    xlog.enable()
    rlog = s.out / 'reconcile.jsonl'
    ctl = rec = None
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
    t_run = time.time()
    try:
        # 1. run
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(),
                         env={**vslice.capture_env(s), 'VERDANDI_SOURCE_BUDGET': str(a.budget)})
        time.sleep(3)
        s.start()
        res['initial_sync_s'] = s.wait_started()
        res['sessions_running'] = sessions()
        w = s.writer(a.writer_seconds)
        res['writer'] = s.writer_result(w)
        res['catch_up'], res['catch_up_s'] = s.catch_up()
        # The reconciler reads the retained tables as they stand after the writer: the verify count, not the count
        # taken before the writer (external review 1, PR #80).
        nrows = int((res['catch_up'] or {}).get('source_rows') or nrows)
        renv = dict(os.environ, VERDANDI_RECONCILE_CHUNK='5000', VERDANDI_RECONCILE_GAP_MS='200', VERDANDI_CONTROL_URL=vslice.CONTROL)
        renv.pop('VERDANDI_RECONCILE_RATE', None)
        renv.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        src = f'sqlserver://verdandi_reconcile:{env.PW}@127.0.0.1:{env.PORT}?database={DB}&encrypt=disable'
        t_rec = time.time()
        rec = subprocess.Popen([str(cm.BIN), 'reconcile', src, s.sink, SLOT, s.node], stdout=rlog.open('a'),
                               stderr=(s.out / 'reconcile.err').open('a'), env=renv)

        def rev(kind_):
            return [json.loads(l) for l in (rlog.read_text().splitlines() if rlog.exists() else [])
                    if l.startswith('{') and json.loads(l).get('type') == kind_]
        until(lambda: rev('reconcile_pass') or rec.poll() is not None, timeout=1800, step=1)
        granted = rev('reconcile_permit_granted')
        passes = rev('reconcile_pass')
        res['reconciler'] = {'exit': rec.poll(), 'pass_s': round(passes[0]['utc'] / 1e9 - t_rec, 1) if passes else None,
                             'pass': passes[0] if passes else None, 'granted': granted[:3],
                             'denied': rev('reconcile_permit_denied')[:5], 'rows': nrows,
                             'min_pass_s_at_budget': round(nrows / a.budget, 1),
                             'diverged': rev('reconcile_diverged')}
        s.note('reconciler', **{k: v for k, v in res['reconciler'].items() if not isinstance(v, (list, dict))})
        cev = [json.loads(l) for l in (s.out / 'collector.jsonl').read_text().splitlines() if l.startswith('{')]
        res['collector_permit'] = [e for e in cev if e.get('type', '').startswith('snapshot_permit')][:4]
        res['inventory_sessions_running'] = sessions()

        # 3. stop: worst case, every component killed
        stop = {}
        t = time.time()
        rec.kill()
        rec.wait()
        stop['reconciler'] = {'sessions_gone_s': until(lambda: 'verdandi_reconcile' not in sessions()),
                              'lease_free_s': until(lambda: lease_free()[0], timeout=30)}
        stop['reconciler']['lease_free_s_after_kill'] = round(time.time() - t, 2)
        s.stop()
        stop['collector'] = {'sessions_gone_s': until(lambda: 'verdandi_capture' not in sessions())}
        before = sessions().get('verdandi_monitor', 0)
        ctl.close()
        stop['controller'] = {'monitor_sessions_before': before,
                              'sessions_gone_s': until(lambda: 'verdandi_monitor' not in sessions())}
        ctl = None
        t_quiet = time.time()
        time.sleep(15)
        stop['after'] = {'verdandi_events_15s': len(xlog.lines(t_quiet, time.time())), 'sessions': sessions()}
        res['stop'] = stop
        t_end = time.time()

        # 2. inventory, from the run's own event records and the catalog
        res['inventory'] = {'statements': statement_inventory(xlog.lines(t_run - 2, t_end)), 'catalog': catalog_inventory()}
        res['cdc_after'] = cdc_state()
    finally:
        if rec and rec.poll() is None:
            rec.kill()
        if ctl:
            ctl.close()
        s.close()
        xlog.disable()

    # 4. withdrawal, with a session of each login still open
    holders = [holder(u) for u in ACCOUNTS]
    for p in holders:
        p.stdin.write("WAITFOR DELAY '00:10:00'\nGO\n")
        p.stdin.flush()
    until(lambda: all(u in sessions() for u in ACCOUNTS), timeout=30)
    res['sessions_before_withdrawal'] = sessions()
    ok = withdraw(res, holders)
    r = subprocess.run([sys.executable, str(HERE / 'mes_env_mssql.py'), 'accounts'], capture_output=True, text=True)
    res['restored'] = {'exit': r.returncode, 'out': (r.stdout + r.stderr)[-500:], 'residue_check': residue()}

    inv = res['inventory']['statements']
    st = res['stop']
    rec_ = res['reconciler']
    rest = res['restored']['residue_check']
    left = res['withdrawal_complete']['residue']
    permit = [e['type'] for e in res['collector_permit']]
    checks = {
        'inventory_three_accounts_only': set(inv) == set(ACCOUNTS),
        # no write on a persistent object; #temporary tables are listed, not hidden
        'inventory_no_write_statement': all(e['kinds'].get('write', 0) == 0 for e in inv.values()),
        'inventory_reads_approved_tables_only': all(set(e['tables_read']) <= GRANTED[u] for u, e in inv.items()),
        'inventory_monitor_reads_no_table': not inv.get('verdandi_monitor', {}).get('tables_read'),
        # no slot, no LogMiner session: the run left CDC's capture instances and Agent jobs as they were
        'inventory_no_reader_state_by_verdandi': res['cdc_before'] == res['cdc_after'],
        'inventory_no_owned_objects': res['inventory']['catalog']['owned_objects'] == 0,
        'snapshot_granted_before_stream': permit[:2] == ['snapshot_permit_wait', 'snapshot_permit_granted'] or
                                          'snapshot_permit_granted' in permit,
        'reconciler_granted_controller_budget': bool(rec_['granted']) and rec_['granted'][0].get('rate') == a.budget,
        'reconciler_pass_within_budget': rec_['pass_s'] is not None and rec_['pass_s'] >= rec_['min_pass_s_at_budget'] * 0.9,
        'reconciler_no_divergence': not rec_['diverged'],
        'stop_reconciler_sessions_10s': (st['reconciler']['sessions_gone_s'] or 99) <= 10,
        'stop_reconciler_lease_free_15s': (st['reconciler']['lease_free_s_after_kill'] or 99) <= 15 and st['reconciler']['lease_free_s'] is not None,
        'stop_collector_sessions_30s': (st['collector']['sessions_gone_s'] or 99) <= 30,
        'stop_controller_sessions_10s': st['controller']['monitor_sessions_before'] == 1 and (st['controller']['sessions_gone_s'] or 99) <= 10,
        'stop_no_source_work_after': st['after']['verdandi_events_15s'] == 0 and not st['after']['sessions'],
        'withdrawal_steps_succeeded': ok,
        'withdrawal_nothing_left': not any(left[k] for k in ('logins', 'users', 'sessions', 'agent_function', 'certificates'))
                                   and left['owned_objects'] == 0,
        'withdrawal_cdc_left_to_dba': res['withdrawal_as_written']['left_to_dba'] == res['cdc_before'],
        'restored': res['restored']['exit'] == 0 and sorted(rest['logins']) == sorted([*ACCOUNTS, CERT_LOGIN])
                    and sorted(rest['users']) == sorted(ACCOUNTS) and bool(rest['agent_function']),
    }
    res['checks'] = checks
    res['pass'] = all(checks.values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1, default=list))
    (s.out / 'inventory.md').write_text(inventory_md(res), encoding='utf-8')
    s.note('result', **checks)
    sys.exit(0 if res['pass'] else 1)


def inventory_md(res):
    out = ['# Source work inventory (SQL Server MES, generated)', '']
    for user, e in res['inventory']['statements'].items():
        out.append(f"## {user}")
        out.append(f"- connections {e['connections']} (pooled resets {e['pooled_resets']}, pooled logouts {e.get('pooled_logouts', 0)}, disconnects {e['disconnects']}), sessions {e['sessions']}, statements "
                   f"{e['statements']} (refused {e['refused']}), kinds " + ', '.join(f'{k} {n}' for k, n in sorted(e['kinds'].items())))
        out.append(f"- MES tables read: {', '.join(e['tables_read']) or '-'}")
        out.append(f"- other objects read: {', '.join(e['objects_read']) or '-'}")
        for x in e['errors']:
            out.append(f"  - refused: {x}")
        for sh, v in list(e['shapes'].items())[:15]:
            out.append(f"  - [{v['kind']}] x{v['count']} `{sh[:160]}`")
        out.append('')
    c = res['inventory']['catalog']
    out.append('## Catalog')
    for x in c['logins']:
        out.append(f"- login {'|'.join(x)}")
    for x in c['server_permissions']:
        out.append(f"- server permission {'|'.join(x)}")
    for x in c['users']:
        out.append(f"- database user {'|'.join(x)}")
    for x in c['permissions']:
        out.append(f"- permission {'|'.join(x)}")
    for x in c['role_memberships']:
        out.append(f"- role {'|'.join(x)}")
    out.append('- settings: ' + ', '.join('|'.join(x) for x in c['settings']))
    out.append('- capture instances: ' + ', '.join('|'.join(x) for x in c['cdc']['capture_instances']))
    out.append('- CDC jobs (type|polling s|retention min): ' + ', '.join('|'.join(x) for x in c['cdc']['jobs']))
    out.append(f"- objects owned by Verdandi users: {c['owned_objects']}")
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    main()
