"""Inventory of what Verdandi does to the MySQL MES source, release on stop, and withdrawal: the MySQL counterpart of
v2_inventory_withdraw.py (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 5 and 6; promises 2 and 3 for the
reconciler, live). Unregistered short check on the MySQL MES source (mes_env_mysql.py up first, node source).

  python v2_inventory_withdraw_mysql.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe,
                                        sqlite3.dll, frozen-limits.json> [--writer-seconds 30] [--budget 20000]

With the general query log on the source (log_output=TABLE, general_log=ON; reset at the end), one run of every
Verdandi component that touches it:
  1. the controller with a source budget and capture metrics on the source (verdandi_monitor,
     src/capture_metrics_mysql.go); the collector (verdandi.intake.MySqlMain, account verdandi_capture, columns=*) asks it for the snapshot permit and
     makes its initial sync; the writer runs; then the reconciler (verdandi_reconcile) asks it for the reconcile
     permit and makes one full pass against the sink at the granted rate;
  2. inventory (promise 6), generated from the run: per Verdandi account its connections and statement shapes
     (literals replaced by ?), classified as read, replication command, session or write; the tables it read;
     READ ONLY transactions; and from the catalog the accounts, their grants and limits, the binlog settings Verdandi
     depends on, binlog dump threads, and objects defined by Verdandi accounts;
  3. stop (promise 5): reconciler, collector and controller killed one after the other (nothing released by the
     component itself); per component the time until its sessions are gone on the source (the collector's binlog
     dump thread included) and the source-read lease is free (reconciler); then 15 s with no Verdandi statement in
     the source log;
  4. withdrawal (promise 5): the steps of docs/SOURCE-DBA-CHECKLIST-MYSQL.md as written. DROP USER commits at once,
     so they run for real (not in a rolled-back transaction as on PostgreSQL) and what they leave is recorded; then
     the complete steps; afterwards nothing of Verdandi may remain (accounts, sessions, defined objects). The
     accounts are restored with mes_env_mysql.py accounts.
"""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import preflight  # noqa: E402
import vslice  # noqa: E402
from vslice import Controller, api, cm, slice_for  # noqa: E402
from engine_mysql import sql, PW  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_inventory'
SOURCE, PORT, DB = 'verdandi-cdc-mysql', 58120, 'verdandimes'
TABLES = ('lot', 'inspection', 'defect')
GRANTED = {f'{DB}.{t}' for t in TABLES} | {f'{DB}.mes_audit'}  # mes_env_mysql.py: SELECT grants (columns=*: all approved)
ACCOUNTS = ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')
ACCOUNTS_SQL = "('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')"  # Verdandi's accounts only (the CDC lab's
# own account verdandi, experiments/cdc/engine_mysql.py, is not one of them)
WRITE = re.compile(r'^\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|TRUNCATE|RENAME|GRANT|REVOKE|LOCK|UNLOCK|FLUSH|'
                   r'PURGE|RESET|KILL|INSTALL|UNINSTALL|LOAD|CALL|DO|HANDLER|OPTIMIZE|ANALYZE|REPAIR|CHANGE|START\s+REPLICA|'
                   r'STOP\s+REPLICA|SET\s+(GLOBAL|PERSIST|PASSWORD))\b|\bFOR\s+UPDATE\b|\bGET_LOCK\s*\(', re.I)
READ = re.compile(r'^\s*(\(?\s*SELECT|SHOW|DESCRIBE|DESC|EXPLAIN|WITH)\b', re.I)
SESSION = re.compile(r'^\s*(SET\s+(SESSION|NAMES|character_set|autocommit|time_zone|max_execution_time|@@session|'
                     r'@?\w+\s*=)|START\s+TRANSACTION|BEGIN|COMMIT|ROLLBACK|USE)\b', re.I)
TABLE_REF = re.compile(r'\b(?:FROM|JOIN)\s+(`?\w+`?)(?:\s*\.\s*(`?\w+`?))?', re.I)
REPLICATION_COMMANDS = vslice.MySqlSourceLog.REPLICATION


def rows(text):
    out = sql(SOURCE, text)
    return [r.split('\t') for r in out.splitlines() if r]


def verdandi_lines(glog, since, until):
    return [x for x in glog.lines(since, until) if x[0] in ACCOUNTS]


def shape(stmt):
    s = re.sub(r"'(?:[^'\\]|\\.)*'", '?', stmt)
    s = re.sub(r'\b\d+(\.\d+)?\b', '?', s)
    return re.sub(r'\s+', ' ', s).strip()[:240]


def kind(cmd, stmt):
    if cmd in REPLICATION_COMMANDS:
        return 'replication'
    if cmd in ('Connect', 'Quit', 'Init DB', 'Ping', 'Statistics', 'Change user', 'Reset connection'):
        return 'session'
    if cmd not in ('Query', 'Execute', 'Prepare'):
        return 'other'
    if WRITE.search(stmt):
        return 'write'
    if SESSION.search(stmt):
        return 'session'
    if READ.search(stmt):
        return 'read'
    return 'other'


def statement_inventory(lines):
    acc = {}
    for user, thread, cmd, arg in lines:
        e = acc.setdefault(user, {'connections': 0, 'statements': 0, 'kinds': {}, 'shapes': {}, 'tables_read': set(),
                                  'read_only_transactions': 0, 'threads': set()})
        e['threads'].add(thread)
        if cmd == 'Connect':
            e['connections'] += 1
        k = kind(cmd, arg)
        e['statements'] += 1
        e['kinds'][k] = e['kinds'].get(k, 0) + 1
        sh = f'{cmd}: {shape(arg)}' if cmd != 'Query' else shape(arg)
        sk = e['shapes'].setdefault(sh, {'kind': k, 'count': 0})
        sk['count'] += 1
        if re.search(r'START\s+TRANSACTION.*READ\s+ONLY', arg, re.I):
            e['read_only_transactions'] += 1
        if k == 'read':
            for a, b in TABLE_REF.findall(arg):
                a, b = a.strip('`'), b.strip('`')
                name = f'{a}.{b}' if b else f'{DB}.{a}'
                if name.split('.')[0].lower() not in ('information_schema', 'performance_schema', 'mysql', 'sys'):
                    e['tables_read'].add(name)
    for e in acc.values():
        e['tables_read'] = sorted(e['tables_read'])
        e['threads'] = len(e['threads'])
        e['shapes'] = dict(sorted(e['shapes'].items(), key=lambda kv: -kv[1]['count'])[:40])
    return acc


def catalog_inventory():
    users = rows("SELECT user, host, plugin, max_user_connections, account_locked FROM mysql.user "
                 "WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') ORDER BY 1, 2")
    grants = {f'{u}@{h}': [g[0] for g in rows(f"SHOW GRANTS FOR '{u}'@'{h}'")] for u, h, *_ in users}
    defined = rows("SELECT 'routine', count(*) FROM information_schema.ROUTINES WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                   "SELECT 'view', count(*) FROM information_schema.VIEWS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                   "SELECT 'trigger', count(*) FROM information_schema.TRIGGERS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                   "SELECT 'event', count(*) FROM information_schema.EVENTS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')")
    settings = rows("SELECT variable_name, variable_value FROM performance_schema.global_variables WHERE variable_name IN "
                    "('log_bin','binlog_format','binlog_row_image','binlog_row_metadata','gtid_mode',"
                    "'enforce_gtid_consistency','binlog_expire_logs_seconds','server_id','sync_binlog') ORDER BY 1")
    return {'accounts': users, 'grants': grants, 'defined_objects': {k: int(n) for k, n in defined}, 'settings': settings,
            'binlog_dump_threads': dump_threads()}


def sessions():
    return {u: int(n) for u, n in rows("SELECT user, count(*) FROM information_schema.PROCESSLIST "
                                        "WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') GROUP BY user")}


def dump_threads():
    # Verdandi's own: the replica's replication reads the source too (account repl)
    return rows("SELECT user, command, count(*) FROM information_schema.PROCESSLIST WHERE command LIKE 'Binlog Dump%' "
                f"AND user IN {ACCOUNTS_SQL} GROUP BY user, command ORDER BY 1")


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


AS_WRITTEN = ["DROP USER 'verdandi_capture'@'%', 'verdandi_monitor'@'%', 'verdandi_reconcile'@'%'"]


def residue():
    return {'accounts': rows("SELECT user, host FROM mysql.user WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')"),
            'sessions': sessions(),
            'defined_objects': sum(int(n) for _, n in rows(
                "SELECT 'r', count(*) FROM information_schema.ROUTINES WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                "SELECT 'v', count(*) FROM information_schema.VIEWS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                "SELECT 't', count(*) FROM information_schema.TRIGGERS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') UNION ALL "
                "SELECT 'e', count(*) FROM information_schema.EVENTS WHERE SUBSTRING_INDEX(DEFINER, '@', 1) IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')"))}


def withdraw(res, holders):
    """The checklist's steps as written, what they leave, then the complete steps. `holders` keeps sessions of both
    accounts open (as a running or crashed component would) so the as-written steps are tried against them."""
    done = []
    for st in AS_WRITTEN:
        r = sh_sql(st)
        done.append({'sql': st, **r})
    res['withdrawal_as_written'] = {'steps': done, 'residue': residue()}
    complete = []
    for pid, in rows("SELECT id FROM information_schema.PROCESSLIST WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')"):
        st = f'KILL {pid}'
        complete.append({'sql': st, **sh_sql(st)})
    for p in holders:
        p.wait(timeout=30)
    res['withdrawal_complete'] = {'steps': complete, 'residue': residue()}
    return all(x['exit'] == 0 for x in done)


def sh_sql(st):
    r = subprocess.run(['docker', 'exec', '-i', SOURCE, 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-N', '-B'],
                       input=st + ';', capture_output=True, text=True)
    return {'exit': r.returncode, 'err': r.stderr.replace('mysql: [Warning] Using a password on the command line interface '
                                                          'can be insecure.', '').strip()[-300:]}


def holder(account):
    """A session of account that stays open (SELECT SLEEP), like a component that has not released its connection."""
    return subprocess.Popen(['docker', 'exec', '-i', SOURCE, 'mysql', '-h127.0.0.1', f'-u{account}', f'-p{PW}', '-N', '-B',
                             '-e', 'SELECT SLEEP(600)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def approved_config(s):
    """The collector's configuration with every column of the three tables approved (approval_version 1): the
    reconciler compares approved columns only and refuses a sink without an approval (reconcile_no_approval); on
    PostgreSQL schema-approve writes it from the catalog."""
    cols = [f'{DB}.{t}.{c}' for t in TABLES for c, in rows(
        f"SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '{DB}' AND TABLE_NAME = '{t}' "
        "ORDER BY ORDINAL_POSITION")]
    return preflight.collector_config(s.config, s.out / 'intake-approved.properties', columns=','.join(cols),
                                      approval_version=1)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=30)
    ap.add_argument('--budget', type=int, default=20000)
    a = ap.parse_args()
    s = slice_for('mysqlmes', a.out, a.bin_dir, SLOT)
    s.config = approved_config(s)
    s.reset()
    counts = s.source_counts()
    nrows = sum(int(x.split('=')[1]) for x in counts.split() if x.split('=')[0] in TABLES)
    res = {'source': counts, 'budget': a.budget, 'dump_threads_before': dump_threads()}
    s.note('source', counts=counts)
    glog = vslice.MySqlSourceLog(SOURCE)
    glog.enable()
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
        res['dump_threads_running'] = dump_threads()
        w = s.writer(a.writer_seconds)
        res['writer'] = s.writer_result(w)
        res['catch_up'], res['catch_up_s'] = s.catch_up()
        env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='5000', VERDANDI_RECONCILE_GAP_MS='200', VERDANDI_CONTROL_URL=vslice.CONTROL)
        env.pop('VERDANDI_RECONCILE_RATE', None)
        env.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        src = f'verdandi_reconcile:{PW}@tcp(127.0.0.1:{PORT})/{DB}'
        t_rec = time.time()
        rec = subprocess.Popen([str(cm.BIN), 'reconcile', src, s.sink, SLOT, 'source'], stdout=rlog.open('a'),
                               stderr=(s.out / 'reconcile.err').open('a'), env=env)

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
        t = time.time()
        s.stop()
        stop['collector'] = {'sessions_gone_s': until(lambda: 'verdandi_capture' not in sessions()),
                             'dump_thread_gone_s': until(lambda: not dump_threads())}
        before = sessions().get('verdandi_monitor', 0)
        ctl.close()
        stop['controller'] = {'monitor_sessions_before': before,
                              'sessions_gone_s': until(lambda: 'verdandi_monitor' not in sessions())}
        ctl = None
        t_quiet = time.time()
        time.sleep(15)
        stop['after'] = {'verdandi_statements_15s': len(verdandi_lines(glog, t_quiet, time.time())), 'sessions': sessions()}
        res['stop'] = stop
        t_end = time.time()

        # 2. inventory, from the run's own log and the catalog
        lines = verdandi_lines(glog, t_run - 2, t_end)
        res['inventory'] = {'statements': statement_inventory(lines), 'catalog': catalog_inventory()}
        first_dump = next((i for i, x in enumerate(lines) if x[2] in REPLICATION_COMMANDS), None)
        res['first_replication_command'] = lines[first_dump][2:] if first_dump is not None else None
    finally:
        if rec and rec.poll() is None:
            rec.kill()
        if ctl:
            ctl.close()
        s.close()
        glog.disable()

    # 4. withdrawal, with a session of each account still open
    holders = [holder(u) for u in ACCOUNTS]
    until(lambda: all(u in sessions() for u in ACCOUNTS), timeout=20)
    res['sessions_before_withdrawal'] = sessions()
    ok = withdraw(res, holders)
    r = subprocess.run([sys.executable, str(HERE / 'mes_env_mysql.py'), 'accounts'], capture_output=True, text=True)
    res['restored'] = {'exit': r.returncode, 'accounts': rows("SELECT user FROM mysql.user WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile') ORDER BY 1")}

    inv = res['inventory']['statements']
    st = res['stop']
    rec_ = res['reconciler']
    permit = [e['type'] for e in res['collector_permit']]
    checks = {
        'inventory_three_accounts_only': set(inv) == set(ACCOUNTS),
        'inventory_no_write_statement': all(e['kinds'].get('write', 0) == 0 for e in inv.values()),
        'inventory_reads_approved_tables_only': all(set(e['tables_read']) <= GRANTED for e in inv.values()),
        'inventory_monitor_reads_no_table': not inv.get('verdandi_monitor', {}).get('tables_read'),
        'inventory_replication_by_capture_only': all(e['kinds'].get('replication', 0) == 0 for u, e in inv.items()
                                                     if u != 'verdandi_capture') and inv.get('verdandi_capture', {}).get('kinds', {}).get('replication', 0) >= 1,
        'inventory_one_dump_thread': len(res['dump_threads_running']) == 1 and res['dump_threads_running'][0][0] == 'verdandi_capture'
                                     and res['dump_threads_running'][0][2] == '1',
        'inventory_no_owned_objects': sum(res['inventory']['catalog']['defined_objects'].values()) == 0,
        'snapshot_granted_before_stream': permit[:2] == ['snapshot_permit_wait', 'snapshot_permit_granted'] or
                                          'snapshot_permit_granted' in permit,
        'reconciler_granted_controller_budget': bool(rec_['granted']) and rec_['granted'][0].get('rate') == a.budget,
        'reconciler_pass_within_budget': rec_['pass_s'] is not None and rec_['pass_s'] >= rec_['min_pass_s_at_budget'] * 0.9,
        'reconciler_no_divergence': not rec_['diverged'],
        'stop_reconciler_sessions_10s': (st['reconciler']['sessions_gone_s'] or 99) <= 10,
        'stop_reconciler_lease_free_15s': (st['reconciler']['lease_free_s_after_kill'] or 99) <= 15 and st['reconciler']['lease_free_s'] is not None,
        'stop_collector_sessions_30s': (st['collector']['sessions_gone_s'] or 99) <= 30 and st['collector']['dump_thread_gone_s'] is not None,
        'stop_controller_sessions_10s': st['controller']['monitor_sessions_before'] == 1 and (st['controller']['sessions_gone_s'] or 99) <= 10,
        'stop_no_source_work_after': st['after']['verdandi_statements_15s'] == 0 and not st['after']['sessions'],
        'withdrawal_steps_succeeded': ok,
        'withdrawal_nothing_left': not res['withdrawal_complete']['residue']['accounts'] and not res['withdrawal_complete']['residue']['sessions']
                                   and res['withdrawal_complete']['residue']['defined_objects'] == 0,
        'restored': res['restored']['exit'] == 0 and [x[0] for x in res['restored']['accounts']] == list(ACCOUNTS),
    }
    res['checks'] = checks
    res['pass'] = all(checks.values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1, default=list))
    (s.out / 'inventory.md').write_text(inventory_md(res), encoding='utf-8')
    s.note('result', **checks)
    sys.exit(0 if res['pass'] else 1)


def inventory_md(res):
    out = ['# Source work inventory (MySQL MES, generated)', '']
    for user, e in res['inventory']['statements'].items():
        out.append(f"## {user}")
        out.append(f"- connections {e['connections']}, threads {e['threads']}, statements {e['statements']}, kinds "
                   + ', '.join(f'{k} {n}' for k, n in sorted(e['kinds'].items())))
        out.append(f"- tables read: {', '.join(e['tables_read']) or '-'}; READ ONLY transactions {e['read_only_transactions']}")
        for sh, v in list(e['shapes'].items())[:15]:
            out.append(f"  - [{v['kind']}] x{v['count']} `{sh[:160]}`")
        out.append('')
    c = res['inventory']['catalog']
    out.append('## Catalog')
    for u in c['accounts']:
        out.append(f"- account {u[0]}@{u[1]} plugin {u[2]} max_user_connections {u[3]} locked {u[4]}")
    for k, g in c['grants'].items():
        out.append(f"- grants {k}: " + '; '.join(g))
    out.append('- settings: ' + ', '.join(f'{k}={v}' for k, v in c['settings']))
    out.append(f"- binlog dump threads now: {c['binlog_dump_threads'] or '-'}; defined objects: {c['defined_objects']}")
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    main()
