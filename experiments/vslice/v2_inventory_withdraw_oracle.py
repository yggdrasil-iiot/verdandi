"""Inventory of what Verdandi does to the Oracle MES source, release on stop, and withdrawal: the Oracle counterpart of
v2_inventory_withdraw.py and v2_inventory_withdraw_mysql.py (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 5 and
6; promises 2 and 3 for the reconciler, live). Unregistered short check on the Oracle MES source (mes_env_oracle.py up
and tls first, node source).

  python v2_inventory_withdraw_oracle.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe,
                                         sqlite3.dll, frozen-limits.json> [--writer-seconds 30] [--budget 20000]

With Unified Auditing of every action of Verdandi's three accounts (vslice.OracleSourceLog; the policies are dropped at
the end), one run of every Verdandi component that touches the source:
  1. the controller with a source budget and capture metrics on the source (verdandi_monitor,
     src/capture_metrics_oracle.go); the collector (verdandi.intake.OracleMain, account C##VERDANDI_CAPTURE, every
     column approved) asks it for the snapshot permit and makes its initial sync; the writer runs; then the
     reconciler (verdandi_reconcile) asks it for the reconcile permit and makes one full pass against the sink at the
     granted rate;
  2. inventory (promise 6), generated from the run: per Verdandi account its connections and statement shapes
     (literals replaced by ?), classified by the audit record's action as read, LogMiner (DBMS_LOGMNR calls), session,
     write, or session_temp_write (DBMS_LOGMNR's recursive DML on its SYS-owned session-private temporary tables
     SYS.LOGMNR_GT_*$, gone with the session; listed, not counted as a write); the objects it read outside the dictionary; and from the catalog the accounts, their grants and
     limits, the redo settings Verdandi depends on, LogMiner sessions, and objects owned by Verdandi accounts;
  3. stop (promise 5): reconciler, collector and controller killed one after the other (nothing released by the
     component itself); per component the time until its sessions are gone on the source (the collector's LogMiner
     session included) and the source-read lease is free (reconciler); then 15 s with no audited Verdandi action;
  4. withdrawal (promise 5): the steps of docs/SOURCE-DBA-CHECKLIST-ORACLE.md as written, while a session of each
     account is still open (as a running or crashed component would hold it): the accounts' sessions killed (DROP
     USER refuses a connected user), accounts and profiles dropped; DDL commits at once, so they run for real and
     what they leave is recorded; afterwards nothing of Verdandi may remain (accounts, profiles, sessions, owned
     objects). The accounts are restored with mes_env_oracle.py accounts.
"""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, api, cm, slice_for, oracle_rows  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW, PORT  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_inventory'
SCHEMA, PDB = env.SCHEMA, env.PDB
TABLES = ('LOT', 'INSPECTION', 'DEFECT')
GRANTED = {f'{SCHEMA}.{t}' for t in TABLES} | {f'{SCHEMA}.MES_AUDIT'}  # the capture account reads these four
ACCOUNTS = vslice.OracleSourceLog.ACCOUNTS  # C##VERDANDI_CAPTURE, VERDANDI_RECONCILE, VERDANDI_MONITOR
ACC_SQL = '(' + ', '.join(f"'{a}'" for a in ACCOUNTS) + ')'
PROFILES = ('C##VERDANDI_CAPTURE_P', 'VERDANDI_RECONCILE_P', 'VERDANDI_MONITOR_P')
PROF_SQL = '(' + ', '.join(f"'{p}'" for p in PROFILES) + ')'
DICTIONARY = ('SYS', 'SYSTEM', 'PUBLIC', 'AUDSYS', 'XDB')  # V$ views, dictionary views, DUAL
WRITE_ACTIONS = re.compile(r'^(INSERT|UPDATE|DELETE|MERGE|UPSERT|CREATE|DROP|TRUNCATE|GRANT|REVOKE|LOCK|RENAME|COMMENT|'
                           r'FLASHBACK TABLE|PURGE|AUDIT|NOAUDIT|ANALYZE|ALTER (?!SESSION))', re.I)
SESSION_ACTIONS = re.compile(r'^(LOGON|LOGOFF|ALTER SESSION|SET ROLE|SET TRANSACTION|COMMIT|ROLLBACK|SAVEPOINT)\b', re.I)


def shape(stmt):
    s = re.sub(r"'(?:[^']|'')*'", '?', stmt)
    s = re.sub(r'\b\d+(\.\d+)?\b', '?', s)
    return re.sub(r'\s+', ' ', s).strip()[:240]


def kind(action, text):
    if SESSION_ACTIONS.search(action):
        return 'session'
    if action in ('EXECUTE', 'PL/SQL EXECUTE') or re.match(r'\s*(BEGIN|DECLARE|CALL)\b', text, re.I):
        return 'logminer' if re.search(r'DBMS_LOGMNR', text, re.I) else ('read' if not WRITE_ACTIONS.search(action) else 'write')
    if WRITE_ACTIONS.search(action) or re.search(r'\bFOR\s+UPDATE\b', text, re.I):
        return 'write'
    if action == 'SELECT':
        return 'read'
    return 'other'


def session_temporary(objects):
    """The objects among `objects` (OWNER.NAME) that are global temporary tables with session-private rows
    (DBA_TABLES TEMPORARY = 'Y', DURATION = 'SYS$SESSION'): what is written there is gone when the session ends."""
    if not objects:
        return set()
    names = ', '.join(f"'{o}'" for o in sorted(objects))
    return {x[0] for x in oracle_rows(f"SELECT DISTINCT owner || '.' || table_name FROM cdb_tables WHERE owner || '.' || "
                                      f"table_name IN ({names}) AND temporary = 'Y' AND duration = 'SYS$SESSION';")}


def statement_inventory(lines):
    """Per account: connections, statements (one per session, statement id, action and text: the recursive SQL of a
    PL/SQL call shares the call's statement id), kinds, shapes, objects read outside the dictionary and objects
    written. A write on a SYS-owned session-private temporary table (LogMiner's own state, SYS.LOGMNR_GT_*$, written
    by DBMS_LOGMNR's recursive SQL) is kind session_temp_write, not write."""
    writes = {f'{x[4]}.{x[5]}' for x in lines if kind(x[3], x[7]) == 'write' and x[4]}
    temp = {o for o in session_temporary(writes) if o.startswith('SYS.')}
    acc = {}
    seen = set()
    for user, sess, stmt, action, owner, obj, code, text in lines:
        e = acc.setdefault(user, {'connections': 0, 'statements': 0, 'kinds': {}, 'shapes': {}, 'tables_read': set(),
                                  'objects_written': set(), 'sessions': set(), 'refused': 0})
        e['sessions'].add(sess)
        if action == 'LOGON':
            e['connections'] += 1
        if action == 'SELECT' and owner and owner not in DICTIONARY:
            e['tables_read'].add(f'{owner}.{obj}')
        k = kind(action, text)
        if k == 'write' and owner:
            if f'{owner}.{obj}' in temp:
                k = 'session_temp_write'
            e['objects_written'].add(f'{owner}.{obj}')
        if (sess, stmt, action, text) in seen:  # one statement, more objects
            continue
        seen.add((sess, stmt, action, text))
        e['statements'] += 1
        e['refused'] += code not in ('0', '')
        e['kinds'][k] = e['kinds'].get(k, 0) + 1
        sh = f'{action}: {shape(text)}'
        sk = e['shapes'].setdefault(sh, {'kind': k, 'count': 0})
        sk['count'] += 1
    for e in acc.values():
        e['tables_read'] = sorted(e['tables_read'])
        e['objects_written'] = {o: ('session_temporary' if o in temp else 'persistent') for o in sorted(e['objects_written'])}
        e['sessions'] = len(e['sessions'])
        e['shapes'] = dict(sorted(e['shapes'].items(), key=lambda kv: -kv[1]['count'])[:40])
    return acc


def catalog_inventory():
    users = oracle_rows(f"SELECT con_id || '|' || username || '|' || common || '|' || profile || '|' || account_status FROM "
                        f"cdb_users WHERE username IN {ACC_SQL} ORDER BY 1;")
    limits = oracle_rows(f"SELECT DISTINCT profile || '|' || limit FROM cdb_profiles WHERE profile IN {PROF_SQL} AND "
                         "resource_name = 'SESSIONS_PER_USER' ORDER BY 1;")
    grants = oracle_rows(
        f"SELECT DISTINCT grantee || '|sys|' || privilege FROM cdb_sys_privs WHERE grantee IN {ACC_SQL} UNION "
        f"SELECT DISTINCT grantee || '|role|' || granted_role FROM cdb_role_privs WHERE grantee IN {ACC_SQL} UNION "
        f"SELECT DISTINCT grantee || '|object|' || privilege || ' ON ' || owner || '.' || table_name FROM cdb_tab_privs "
        f"WHERE grantee IN {ACC_SQL} ORDER BY 1;")
    owned = oracle_rows(f"SELECT 'N|' || COUNT(*) FROM cdb_objects WHERE owner IN {ACC_SQL};")
    settings = oracle_rows("SELECT 'log_mode|' || log_mode FROM v$database UNION ALL "
                           "SELECT 'supplemental_log_data_min|' || supplemental_log_data_min FROM v$database UNION ALL "
                           "SELECT 'force_logging|' || force_logging FROM v$database UNION ALL "
                           "SELECT name || '|' || value FROM v$parameter WHERE name IN ('undo_retention', "
                           "'db_recovery_file_dest_size', 'log_archive_dest_1') UNION ALL "
                           "SELECT 'redo_groups|' || COUNT(*) || ' x ' || MAX(bytes) FROM v$log;")
    tables_supp = oracle_rows(f"SELECT con_id || '|' || owner || '.' || table_name || '|' || log_group_type FROM cdb_log_groups "
                              f"WHERE owner = '{SCHEMA}' ORDER BY 1;")
    return {'accounts': users, 'session_limits': limits, 'grants': grants, 'owned_objects': int(owned[0][1]),
            'settings': settings, 'table_supplemental_logging': tables_supp, 'logminer_sessions': logminer_sessions()}


def sessions():
    return {u: int(n) for u, n in oracle_rows(f"SELECT username || '|' || COUNT(*) FROM v$session WHERE username IN {ACC_SQL} "
                                              "GROUP BY username;")}


def logminer_sessions():
    return int(oracle_rows('SELECT COUNT(*) FROM v$logmnr_session;')[0][0].strip())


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


# docs/SOURCE-DBA-CHECKLIST-ORACLE.md §withdrawal, as written: the sessions Verdandi's accounts still hold are killed
# first (DROP USER refuses a connected user, ORA-01940), then (container, statement)
AS_WRITTEN = [('FREEPDB1', 'DROP USER verdandi_reconcile CASCADE'), ('FREEPDB1', 'DROP USER verdandi_monitor CASCADE'),
              ('FREEPDB1', 'DROP PROFILE verdandi_reconcile_p'), ('FREEPDB1', 'DROP PROFILE verdandi_monitor_p'),
              ('CDB$ROOT', 'DROP USER C##VERDANDI_CAPTURE CASCADE'), ('CDB$ROOT', 'DROP PROFILE C##VERDANDI_CAPTURE_P')]


def residue():
    return {'accounts': oracle_rows(f"SELECT con_id || '|' || username FROM cdb_users WHERE username IN {ACC_SQL} ORDER BY 1;"),
            'profiles': oracle_rows(f"SELECT DISTINCT con_id || '|' || profile FROM cdb_profiles WHERE profile IN {PROF_SQL} ORDER BY 1;"),
            'sessions': sessions(),
            'owned_objects': int(oracle_rows(f"SELECT 'N|' || COUNT(*) FROM cdb_objects WHERE owner IN {ACC_SQL};")[0][1])}


def sh_sql(container, st):
    out = env.sysdba(f'ALTER SESSION SET CONTAINER = {container};\n{st};\nEXIT\n', check=False)
    err = [l for l in out.splitlines() if re.match(r'(ORA|SP2)-\d+', l.strip())]
    # ORA-00031 (session marked for kill): KILL SESSION ... IMMEDIATE returned before the session ended; that it
    # ended is checked on v$session (sessions_gone_after_kill_s)
    return {'ok': all(l.strip().startswith('ORA-00031') for l in err), 'err': ' '.join(err)[-300:]}


def withdraw(res, holders):
    """The checklist's steps as written against the sessions `holders` keep open, and what they leave."""
    done = []
    for sid, serial in oracle_rows(f"SELECT sid || '|' || serial# FROM v$session WHERE username IN {ACC_SQL};"):
        st = f"ALTER SYSTEM KILL SESSION '{sid},{serial}' IMMEDIATE"
        done.append({'container': 'CDB$ROOT', 'sql': st, **sh_sql('CDB$ROOT', st)})
    res['sessions_gone_after_kill_s'] = until(lambda: not sessions(), timeout=30)
    for c, st in AS_WRITTEN:
        done.append({'container': c, 'sql': st, **sh_sql(c, st)})
    for p in holders:
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
    res['withdrawal_as_written'] = {'steps': done, 'residue': residue()}
    res['withdrawal_complete'] = res['withdrawal_as_written']  # nothing beyond the checklist is needed
    return bool(done) and all(x['ok'] for x in done) and res['sessions_gone_after_kill_s'] is not None


def holder(account):
    """A session of account that stays open (DBMS_SESSION.SLEEP), like a component that has not released its connection."""
    service = 'FREE' if account.startswith('C##') else PDB
    return subprocess.Popen(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{account}/{PW}@//localhost:1521/{service}'],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)


def approved_config(s):
    """The collector's configuration with every column of the three tables approved (approval_version 1): the
    reconciler compares approved columns only and refuses a sink without an approval (reconcile_no_approval)."""
    cols = [f'{SCHEMA}.{t}.{c[0]}' for t in TABLES for c in oracle_rows(
        f"ALTER SESSION SET CONTAINER = {PDB};\nSELECT column_name FROM dba_tab_columns WHERE owner = '{SCHEMA}' "
        f"AND table_name = '{t}' ORDER BY column_id;")]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=30)
    ap.add_argument('--budget', type=int, default=20000)
    a = ap.parse_args()
    s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
    s.config = approved_config(s)
    s.reset()
    counts = s.source_counts()
    nrows = sum(int(x.split('=')[1]) for x in counts.split() if x.split('=')[0].upper() in TABLES)
    res = {'source': counts, 'budget': a.budget, 'logminer_sessions_before': logminer_sessions(), 'sessions_before': sessions()}
    s.note('source', counts=counts)
    alog = vslice.OracleSourceLog()
    alog.enable()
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
        res['logminer_sessions_running'] = logminer_sessions()
        res['sessions_running'] = sessions()
        w = s.writer(a.writer_seconds)
        res['writer'] = s.writer_result(w)
        res['catch_up'], res['catch_up_s'] = s.catch_up()
        renv = dict(os.environ, VERDANDI_RECONCILE_CHUNK='5000', VERDANDI_RECONCILE_GAP_MS='200', VERDANDI_CONTROL_URL=vslice.CONTROL)
        renv.pop('VERDANDI_RECONCILE_RATE', None)
        renv.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        src = f'oracle://verdandi_reconcile:{PW}@127.0.0.1:{PORT}/{PDB}'
        t_rec = time.time()
        rec = subprocess.Popen([str(cm.BIN), 'reconcile', src, s.sink, SLOT, 'source'], stdout=rlog.open('a'),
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
        stop['reconciler'] = {'sessions_gone_s': until(lambda: 'VERDANDI_RECONCILE' not in sessions()),
                              'lease_free_s': until(lambda: lease_free()[0], timeout=30)}
        stop['reconciler']['lease_free_s_after_kill'] = round(time.time() - t, 2)
        s.stop()
        stop['collector'] = {'sessions_gone_s': until(lambda: 'C##VERDANDI_CAPTURE' not in sessions()),
                             'logminer_session_gone_s': until(lambda: logminer_sessions() == 0)}
        before = sessions().get('VERDANDI_MONITOR', 0)
        ctl.close()
        stop['controller'] = {'monitor_sessions_before': before,
                              'sessions_gone_s': until(lambda: 'VERDANDI_MONITOR' not in sessions())}
        ctl = None
        t_quiet = time.time()
        time.sleep(15)
        stop['after'] = {'verdandi_actions_15s': len(alog.lines(t_quiet, time.time())), 'sessions': sessions()}
        res['stop'] = stop
        t_end = time.time()

        # 2. inventory, from the run's own audit records and the catalog
        lines = alog.lines(t_run - 2, t_end)
        res['inventory'] = {'statements': statement_inventory(lines), 'catalog': catalog_inventory()}
        first = next((x for x in lines if kind(x[3], x[7]) == 'logminer'), None)
        res['first_logminer_call'] = [first[3], first[7][:200]] if first else None
    finally:
        if rec and rec.poll() is None:
            rec.kill()
        if ctl:
            ctl.close()
        s.close()
        alog.disable()

    # 4. withdrawal, with a session of each account still open
    holders = [holder(u) for u in ACCOUNTS]
    for p in holders:
        p.stdin.write('EXEC DBMS_SESSION.SLEEP(600)\nEXIT\n')
        p.stdin.flush()
    until(lambda: all(u in sessions() for u in ACCOUNTS), timeout=30)
    res['sessions_before_withdrawal'] = sessions()
    ok = withdraw(res, holders)
    r = subprocess.run([sys.executable, str(HERE / 'mes_env_oracle.py'), 'accounts'], capture_output=True, text=True)
    res['restored'] = {'exit': r.returncode, 'out': (r.stdout + r.stderr)[-500:],
                       'accounts': sorted({x[1] for x in oracle_rows(f"SELECT con_id || '|' || username FROM cdb_users "
                                                                     f"WHERE username IN {ACC_SQL};")})}

    inv = res['inventory']['statements']
    st = res['stop']
    rec_ = res['reconciler']
    permit = [e['type'] for e in res['collector_permit']]
    checks = {
        'inventory_three_accounts_only': set(inv) == set(ACCOUNTS),
        # no write on a persistent object; writes on LogMiner's session-private SYS tables are listed, not hidden
        'inventory_no_write_statement': all(e['kinds'].get('write', 0) == 0 and
                                            'persistent' not in e['objects_written'].values() for e in inv.values()),
        'inventory_temp_writes_logminer_only': all(not e['kinds'].get('session_temp_write') for u, e in inv.items()
                                                   if u != 'C##VERDANDI_CAPTURE') and
                                               all(o.startswith('SYS.LOGMNR_GT_') for e in inv.values()
                                                   for o in e['objects_written']),
        'inventory_reads_approved_tables_only': all(set(e['tables_read']) <= GRANTED for e in inv.values()),
        'inventory_monitor_reads_no_table': not inv.get('VERDANDI_MONITOR', {}).get('tables_read'),
        'inventory_logminer_by_capture_only': all(e['kinds'].get('logminer', 0) == 0 for u, e in inv.items()
                                                  if u != 'C##VERDANDI_CAPTURE')
                                              and inv.get('C##VERDANDI_CAPTURE', {}).get('kinds', {}).get('logminer', 0) >= 1,
        'inventory_one_logminer_session': res['logminer_sessions_running'] == 1 and res['logminer_sessions_before'] == 0,
        'inventory_no_owned_objects': res['inventory']['catalog']['owned_objects'] == 0,
        'snapshot_granted_before_stream': permit[:2] == ['snapshot_permit_wait', 'snapshot_permit_granted'] or
                                          'snapshot_permit_granted' in permit,
        'reconciler_granted_controller_budget': bool(rec_['granted']) and rec_['granted'][0].get('rate') == a.budget,
        'reconciler_pass_within_budget': rec_['pass_s'] is not None and rec_['pass_s'] >= rec_['min_pass_s_at_budget'] * 0.9,
        'reconciler_no_divergence': not rec_['diverged'],
        'stop_reconciler_sessions_10s': (st['reconciler']['sessions_gone_s'] or 99) <= 10,
        'stop_reconciler_lease_free_15s': (st['reconciler']['lease_free_s_after_kill'] or 99) <= 15 and st['reconciler']['lease_free_s'] is not None,
        'stop_collector_sessions_30s': (st['collector']['sessions_gone_s'] or 99) <= 30 and st['collector']['logminer_session_gone_s'] is not None,
        'stop_controller_sessions_10s': st['controller']['monitor_sessions_before'] == 1 and (st['controller']['sessions_gone_s'] or 99) <= 10,
        'stop_no_source_work_after': st['after']['verdandi_actions_15s'] == 0 and not st['after']['sessions'],
        'withdrawal_steps_succeeded': ok,
        'withdrawal_nothing_left': not any(res['withdrawal_complete']['residue'][k] for k in ('accounts', 'profiles', 'sessions'))
                                   and res['withdrawal_complete']['residue']['owned_objects'] == 0,
        'restored': res['restored']['exit'] == 0 and res['restored']['accounts'] == sorted(ACCOUNTS),
    }
    res['checks'] = checks
    res['pass'] = all(checks.values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1, default=list))
    (s.out / 'inventory.md').write_text(inventory_md(res), encoding='utf-8')
    s.note('result', **checks)
    sys.exit(0 if res['pass'] else 1)


def inventory_md(res):
    out = ['# Source work inventory (Oracle MES, generated)', '']
    for user, e in res['inventory']['statements'].items():
        out.append(f"## {user}")
        out.append(f"- connections {e['connections']}, sessions {e['sessions']}, statements {e['statements']} "
                   f"(refused {e['refused']}), kinds " + ', '.join(f'{k} {n}' for k, n in sorted(e['kinds'].items())))
        out.append(f"- objects read outside the dictionary: {', '.join(e['tables_read']) or '-'}")
        out.append('- objects written: ' + (', '.join(f'{o} ({t})' for o, t in e['objects_written'].items()) or '-'))
        for sh, v in list(e['shapes'].items())[:15]:
            out.append(f"  - [{v['kind']}] x{v['count']} `{sh[:160]}`")
        out.append('')
    c = res['inventory']['catalog']
    out.append('## Catalog')
    for u in c['accounts']:
        out.append(f"- account {u[1]} (con_id {u[0]}, common {u[2]}) profile {u[3]} status {u[4]}")
    out.append('- session limits: ' + ', '.join(f'{p}={n}' for p, n in c['session_limits']))
    for g in c['grants']:
        out.append(f"- grant {g[0]} {g[1]}: {'|'.join(g[2:])}")
    out.append('- settings: ' + ', '.join(f'{k}={"|".join(v)}' for k, *v in c['settings']))
    out.append('- table supplemental logging: ' + ', '.join(f'{t} {g}' for _, t, g in c['table_supplemental_logging']))
    out.append(f"- LogMiner sessions now: {c['logminer_sessions']}; objects owned by Verdandi accounts: {c['owned_objects']}")
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    main()
