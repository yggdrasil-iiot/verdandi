"""Inventory of what Verdandi does to the source, release on stop, and withdrawal
(docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 5 and 6; promises 2 and 3 for the reconciler, live).
Unregistered short check on the primary of the MES source (mes_env.py up first).

  python v2_inventory_withdraw.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe, sqlite3.dll,
                                  frozen-limits.json> [--writer-seconds 30] [--budget 20000]

With statement logging on the source (log_statement=all), one run of every Verdandi component that touches it:
  1. the controller with Go capture metrics (account verdandi_monitor) and a source budget, started before the slot
     exists; the collector (verdandi_capture) under collector-supervise asks it for the snapshot permit and makes its
     initial sync; the writer runs; then the reconciler (verdandi_reconcile) asks it for the reconcile permit and
     makes one full pass at the granted rate;
  2. inventory (promise 6), generated from the run: per Verdandi account its connections and statement shapes
     (literals replaced by ?), classified as read, replication command, session or write; the tables it read;
     READ ONLY transactions; and from the catalog the roles, their privileges and memberships, slots with their
     retained WAL, publications, pg_hba lines, the WAL settings Verdandi depends on, and objects owned by Verdandi roles;
  3. stop (promise 5): reconciler, collector and controller killed one after the other (the worst case: nothing
     released by the component itself); per component the time until its sessions are gone on the source, the
     slot is inactive (collector) and the source-read lease is free (reconciler); then 15 s with no Verdandi
     statement in the source log;
  4. withdrawal (promise 5): the steps of docs/SOURCE-DBA-CHECKLIST-PG.md §9 as written, inside a transaction
     that is rolled back (to record whether they are enough), then the complete steps; afterwards nothing of Verdandi
     may remain on primary or standby (roles, slot, publication, pg_hba lines, sessions). mes_env.py up restores
     the source for the next run.
"""
import argparse, json, os, re, subprocess, sys, threading, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402
from vslice import Slice, Controller, SourceLog, api, cm, activity, capture_env  # noqa: E402
import mes_env  # noqa: E402

HERE = Path(__file__).resolve().parent
SLOT = 'vs_inventory'
TABLES = ('lot', 'inspection', 'defect')
ACCOUNTS = ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile')
PRIMARY, STANDBY = 'verdandi-cdc-primary', 'verdandi-cdc-standby'
PUB = 'verdandi_mes_pub'
LOGLINE = re.compile(r'app=(.*?) user=(\S*) db=(\S*) (LOG|ERROR|FATAL|STATEMENT):\s+(.*)')
WRITE = re.compile(r'(?is)^\s*(INSERT|UPDATE|DELETE|TRUNCATE|MERGE|CREATE|ALTER|DROP|GRANT|REVOKE|COMMENT|VACUUM|'
                   r'ANALYZE|CLUSTER|REINDEX|REFRESH|COPY\s+\S+\s+FROM)\b|\b(pg_create_\w+|pg_drop_\w+|nextval|setval|'
                   r'pg_advisory_\w*lock\w*|pg_terminate_backend|pg_cancel_backend)\s*\(')
SESSION = re.compile(r'(?is)^\s*(SET|SHOW|RESET|BEGIN|START\s+TRANSACTION|COMMIT|ROLLBACK|END|SAVEPOINT|RELEASE|'
                     r'DISCARD|DEALLOCATE|PREPARE|CLOSE)\b')
LOCK = re.compile(r'(?is)^\s*LOCK\b')
REL = re.compile(r'(?i)\b(?:from|join|copy|lock\s+table|table)\s+((?:"?[a-z_][\w$]*"?\.)?"?[a-z_][\w$]*"?)')


def q(container, db, sql):
    """psql as postgres; (exit code, stdout, stderr), errors returned, not raised."""
    r = subprocess.run(['docker', 'exec', '-i', container, 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db,
                        '-tAF', '|'], input=sql, capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def rows(container, db, sql):
    code, out, err = q(container, db, sql)
    if code:
        raise RuntimeError(err)
    return [l.split('|') for l in out.splitlines() if l]


def shape(stmt):
    """A statement with its literals replaced: strings, numbers, LSNs, hex; whitespace collapsed."""
    s = re.sub(r"'(?:[^']|'')*'", '?', stmt)
    s = re.sub(r'\b[0-9A-F]+/[0-9A-F]+\b', '?', s)
    s = re.sub(r'\b\d+(\.\d+)?\b', '?', s)
    s = re.sub(r'\$\d+', '?', s)
    return re.sub(r'\s+', ' ', s).strip()[:240]


def kind(stmt, replication):
    if replication:
        return 'replication'
    if WRITE.search(stmt):
        return 'write'
    if LOCK.match(stmt):
        return 'lock'
    if SESSION.match(stmt):
        return 'session'
    return 'read'


def statement_inventory(lines):
    """Per Verdandi account: connections, statements, shapes by kind, relations named, READ ONLY transactions;
    sessions of any other account that is not the harness's (postgres) are reported separately."""
    acc, other = {}, {}
    for line in lines:
        m = LOGLINE.search(line)
        if not m:
            continue
        app, user, db, level, msg = m.groups()
        if user not in ACCOUNTS:
            if user not in ('postgres', '', '[unknown]'):
                other[f'{app}|{user}|{db}'] = other.get(f'{app}|{user}|{db}', 0) + 1
            continue
        a = acc.setdefault(user, {'applications': set(), 'databases': set(), 'connections': 0, 'statements': 0,
                                  'shapes': {}, 'relations': set(), 'read_only_transactions': 0, 'errors': 0})
        a['applications'].add(app or '-')
        a['databases'].add(db or '-')
        if 'connection authorized' in msg:
            a['connections'] += 1
            continue
        if level in ('ERROR', 'FATAL'):
            a['errors'] += 1
            continue
        rep = msg.startswith('received replication command:')
        st = re.match(r'(?:statement|execute [^:]*|received replication command):\s*(.*)', msg)
        if not st or level != 'LOG':
            continue
        stmt = st.group(1)
        a['statements'] += 1
        k = kind(stmt, rep)
        sh = a['shapes'].setdefault(k, {})
        key = shape(stmt)
        sh[key] = sh.get(key, 0) + 1
        if re.search(r'(?i)\bREAD\s+ONLY\b', stmt):
            a['read_only_transactions'] += 1
        if k in ('read', 'lock'):
            for r in REL.findall(stmt):
                r = r.replace('"', '').lower()
                if not r.startswith(('pg_', 'information_schema.')) and '.pg_' not in r:
                    a['relations'].add(r)
    for a in acc.values():
        for k in ('applications', 'databases', 'relations'):
            a[k] = sorted(a[k])
        a['shape_count'] = {k: len(v) for k, v in a['shapes'].items()}
    return acc, other


def catalog_inventory():
    like = "LIKE 'verdandi%'"
    inv = {
        'roles': rows(PRIMARY, 'verdandimes', f"SELECT rolname, rolcanlogin, rolreplication, rolsuper, rolcreatedb, rolcreaterole, "
                                           f"rolbypassrls, rolconnlimit, coalesce(array_to_string(rolconfig, ','), '') "
                                           f"FROM pg_roles WHERE rolname {like} ORDER BY 1"),
        'memberships': rows(PRIMARY, 'verdandimes', f"SELECT m.rolname, g.rolname FROM pg_auth_members x JOIN pg_roles m ON m.oid = x.member "
                                                 f"JOIN pg_roles g ON g.oid = x.roleid WHERE m.rolname {like} ORDER BY 1, 2"),
        'table_privileges': rows(PRIMARY, 'verdandimes', f"SELECT grantee, table_schema || '.' || table_name, privilege_type "
                                                      f"FROM information_schema.role_table_grants WHERE grantee {like} ORDER BY 1, 2, 3"),
        'database_privileges': rows(PRIMARY, 'verdandimes', "SELECT datname, coalesce(array_to_string(datacl, ','), '') FROM pg_database "
                                                         "WHERE datname = 'verdandimes'"),
        'owned_objects': rows(PRIMARY, 'verdandimes', f"SELECT r.rolname, count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                                                   f"WHERE r.rolname {like} GROUP BY 1"),
        'slots': rows(PRIMARY, 'verdandimes', "SELECT slot_name, slot_type, coalesce(plugin, ''), coalesce(database, ''), active, "
                                           "coalesce(wal_status, ''), coalesce(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)::bigint, 0) "
                                           "FROM pg_replication_slots ORDER BY 1"),
        'publications': rows(PRIMARY, 'verdandimes', "SELECT pubname, schemaname || '.' || tablename FROM pg_publication_tables ORDER BY 1, 2"),
        'public_tables': [x[0] for x in rows(PRIMARY, 'verdandimes', "SELECT 'public.' || tablename FROM pg_tables "
                                                                    "WHERE schemaname = 'public'")],
        'settings': rows(PRIMARY, 'verdandimes', "SELECT name, setting, coalesce(unit, '') FROM pg_settings WHERE name IN "
                                              "('wal_level', 'max_replication_slots', 'max_wal_senders', 'max_slot_wal_keep_size', "
                                              "'wal_sender_timeout', 'idle_replication_slot_timeout') ORDER BY 1"),
        'hba': {n: [l for l in subprocess.run(['docker', 'exec', n, 'sh', '-c', 'cat "$PGDATA/pg_hba.conf"'], capture_output=True,
                                              text=True, check=True).stdout.splitlines() if ' verdandi_' in l] for n in (PRIMARY, STANDBY)},
    }
    return inv


def sessions(container=PRIMARY):
    return {u: int(n) for app, u, bt, n in activity(container) if u in ACCOUNTS}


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


def hba_remove():
    for node in (PRIMARY, STANDBY):
        cur = subprocess.run(['docker', 'exec', node, 'sh', '-c', 'cat "$PGDATA/pg_hba.conf"'], capture_output=True, text=True,
                             check=True).stdout.splitlines()
        keep = [l for l in cur if l != mes_env.HBA_MARK and ' verdandi_' not in l]
        subprocess.run(['docker', 'exec', '-i', node, 'sh', '-c', 'cat > "$PGDATA/pg_hba.conf" && psql -U postgres -tAc "SELECT pg_reload_conf()"'],
                       input='\n'.join(keep) + '\n', capture_output=True, text=True, check=True)


def residue():
    like = "LIKE 'verdandi%'"
    out = {}
    for n in (PRIMARY, STANDBY):
        out[n] = {
            'roles': rows(n, 'postgres', f"SELECT rolname FROM pg_roles WHERE rolname {like}"),
            'slots': rows(n, 'postgres', "SELECT slot_name FROM pg_replication_slots WHERE database = 'verdandimes'"),
            'publications': rows(n, 'verdandimes', f"SELECT pubname FROM pg_publication WHERE pubname = '{PUB}'"),
            'sessions': sessions(n),
            'hba': [l for l in subprocess.run(['docker', 'exec', n, 'sh', '-c', 'cat "$PGDATA/pg_hba.conf"'], capture_output=True,
                                              text=True, check=True).stdout.splitlines() if ' verdandi_' in l],
        }
    return out


def withdraw(res):
    """§9 as written, rolled back; then the complete withdrawal."""
    as_written = (f"BEGIN;\nSELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '{SLOT}';\n"
                  f"DROP PUBLICATION {PUB};\nDROP ROLE verdandi_capture;\nDROP ROLE verdandi_monitor;\nROLLBACK;\n")
    code, _, err = q(PRIMARY, 'verdandimes', as_written)
    res['checklist_as_written'] = {'exit': code, 'error': err[-400:]}
    steps = [f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '{SLOT}'",
             f'DROP PUBLICATION IF EXISTS {PUB}',
             'DROP OWNED BY ' + ', '.join(ACCOUNTS),
             'DROP ROLE ' + ', '.join(ACCOUNTS)]
    done = []
    for st in steps:
        code, _, err = q(PRIMARY, 'verdandimes', st + ';')
        done.append({'sql': st, 'exit': code, 'error': err[-300:]})
        if code:
            break
    t = time.time()
    hba_remove()
    done.append({'sql': 'pg_hba.conf: verdandi_ lines removed, reloaded (primary and standby)', 'exit': 0,
                 'seconds': round(time.time() - t, 2)})
    res['steps'] = done
    time.sleep(2)  # the standby replays the role and publication drops
    res['residue'] = residue()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=30)
    ap.add_argument('--budget', type=int, default=20000)
    a = ap.parse_args()
    s = Slice(a.out, a.bin_dir, SLOT)
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.supervise = (catalog, 5)
    s.reset()
    counts = s.source_counts()
    nrows = sum(int(x.split('=')[1]) for x in counts.split() if x.split('=')[0] in TABLES)
    res = {'source': counts, 'budget': a.budget}
    s.note('source', counts=counts)
    res['slots_before'] = rows(PRIMARY, 'postgres', "SELECT slot_name FROM pg_replication_slots WHERE database = 'verdandimes'")
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'inventory',
                        ','.join(f'public.{t}' for t in TABLES)], capture_output=True, text=True)
    s.note('approved', out=r.stdout[-200:])
    srclog = SourceLog(PRIMARY)
    srclog.enable()
    rlog = s.out / 'reconcile.jsonl'
    ctl = rec = None
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
    t_run = time.time()
    try:
        # 1. run
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(),
                         env={**capture_env(s), 'VERDANDI_SOURCE_BUDGET': str(a.budget)})
        time.sleep(3)
        res['capture_before_slot'] = {k: api('/status').get(k) for k in ('mode', 'capture', 'streaming')}
        s.start()
        res['initial_sync_s'] = s.wait_started()
        w = s.writer(a.writer_seconds)
        res['writer'] = s.writer_result(w)
        res['catch_up'], res['catch_up_s'] = s.catch_up()
        env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='5000', VERDANDI_RECONCILE_GAP_MS='200', VERDANDI_CONTROL_URL=vslice.CONTROL)
        env.pop('VERDANDI_RECONCILE_RATE', None)
        env.pop('VERDANDI_ALLOW_UNBUDGETED', None)
        src = f'postgres://verdandi_reconcile:{cm.PW}@127.0.0.1:{s.engine.nodes["primary"]}/verdandimes?application_name=verdandi-reconcile'
        t_rec = time.time()
        rec = subprocess.Popen([str(cm.BIN), 'reconcile', src, s.sink, SLOT, 'primary'], stdout=rlog.open('a'),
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
                             'slot_inactive_s': until(lambda: rows(PRIMARY, 'postgres', f"SELECT active FROM pg_replication_slots "
                                                                                       f"WHERE slot_name = '{SLOT}'") == [['f']])}
        t = time.time()
        ctl.close()
        ctl = None
        stop['controller'] = {'sessions_gone_s': until(lambda: 'verdandi_monitor' not in sessions())}
        t_stopped = time.time()
        time.sleep(15)
        t_quiet = time.time()
        quiet, _ = statement_inventory(srclog.lines(t_stopped + .5, t_quiet))
        stop['quiet_15s'] = {u: v['statements'] + v['connections'] for u, v in quiet.items()}
        stop['sessions_after'] = sessions()
        stop['slot_after_stop'] = rows(PRIMARY, 'postgres', "SELECT active, coalesce(wal_status, ''), "
                                                            "pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)::bigint "
                                                            f"FROM pg_replication_slots WHERE slot_name = '{SLOT}'")
        res['stop'] = stop
        s.note('stop', **{k: v for k, v in stop.items() if isinstance(v, dict) and k in ('reconciler', 'collector', 'controller')})

        # 2. inventory over the whole run (needs the log lines, read before the setting is reset)
        acc, other = statement_inventory(srclog.lines(t_run - 1, t_stopped))
        res['inventory'] = {'accounts': acc, 'other_accounts': other, 'catalog': catalog_inventory()}
    finally:
        if rec and rec.poll() is None:
            rec.kill()
        if ctl:
            ctl.close()
        s.collector_env = orig
        srclog.disable()
        s.stop()

    # 4. withdrawal, then restore
    wd = {}
    withdraw(wd)
    res['withdrawal'] = wd
    s.note('withdrawal', steps=[x['exit'] for x in wd['steps']], as_written=wd['checklist_as_written']['exit'])
    r = subprocess.run([sys.executable, str(HERE / 'mes_env.py'), 'up'], capture_output=True, text=True)
    res['restored'] = {'exit': r.returncode, 'out': r.stdout[-300:], 'err': r.stderr[-300:]}
    s.log.close()
    s.err.close()

    inv = res['inventory']
    acc = inv['accounts']
    approved = {f'public.{t}' for t in TABLES} | {'public.mes_audit'}
    rr = res['reconciler']
    checks = {
        # promise 6: the inventory is complete and matches least privilege
        'inventory_three_accounts_only': set(acc) <= set(ACCOUNTS) and not inv['other_accounts'] and 'verdandi_capture' in acc,
        'inventory_no_write_statement': all(not v['shapes'].get('write') for v in acc.values()),
        # relations named after FROM/JOIN that are tables of the source (aliases and functions are not)
        'inventory_reads_approved_tables_only': all({r if '.' in r else f'public.{r}' for r in v['relations']}
                                                    & set(inv['catalog']['public_tables']) <= approved for v in acc.values()),
        'inventory_monitor_reads_no_table': not acc.get('verdandi_monitor', {}).get('relations'),
        'inventory_no_owned_objects': not inv['catalog']['owned_objects'],
        'inventory_one_slot_by_verdandi': not res['slots_before'] and [x[0] for x in inv['catalog']['slots'] if x[1] == 'logical'] == [SLOT]
                                       and sum(sh.startswith('CREATE_REPLICATION_SLOT') for v in acc.values()
                                               for sh in v['shapes'].get('replication', {})) == 1,
        # promises 2 and 3, reconciler live
        'reconciler_granted_controller_budget': bool(rr['granted']) and rr['granted'][0]['rate'] == a.budget,
        'reconciler_pass_within_budget': rr['pass_s'] is not None and rr['pass_s'] >= rr['min_pass_s_at_budget'] * .95,
        'snapshot_granted_before_slot': any(e['type'] == 'snapshot_permit_granted' for e in res['collector_permit']),
        # promise 5: release on stop
        'stop_reconciler_sessions_10s': (res['stop']['reconciler']['sessions_gone_s'] or 99) <= 10,
        'stop_reconciler_lease_free_15s': (res['stop']['reconciler']['lease_free_s_after_kill'] or 99) <= 15,
        'stop_collector_slot_inactive_30s': (res['stop']['collector']['slot_inactive_s'] or 99) <= 30
                                             and (res['stop']['collector']['sessions_gone_s'] or 99) <= 30,
        'stop_controller_sessions_10s': (res['stop']['controller']['sessions_gone_s'] or 99) <= 10,
        'stop_no_source_work_after': not any(res['stop']['quiet_15s'].values()) and not res['stop']['sessions_after'],
        # promise 5: withdrawal
        'withdrawal_steps_succeeded': all(x['exit'] == 0 for x in wd['steps']),
        'withdrawal_nothing_left': all(not any(v.values()) for v in wd['residue'].values()),
        'restored': res['restored']['exit'] == 0,
    }
    res['checks'] = checks
    res['pass'] = all(checks.values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1, default=list))
    (s.out / 'inventory.md').write_text(inventory_md(res), encoding='utf-8')
    print(json.dumps(checks, indent=1))
    sys.exit(0 if res['pass'] else 1)


def inventory_md(res):
    """The generated inventory: one section per account and one for the catalog (data, no claims)."""
    inv, out = res['inventory'], ['# Source inventory (generated by experiments/vslice/v2_inventory_withdraw.py)', '']
    out.append(f"Source: {res['source']}; budget {res['budget']} rows/s.")
    for u, v in sorted(inv['accounts'].items()):
        out += ['', f'## {u}', '', f"- applications: {', '.join(v['applications'])}; databases: {', '.join(v['databases'])}",
                f"- connections {v['connections']}, statements {v['statements']}, errors {v['errors']}, "
                f"READ ONLY transactions {v['read_only_transactions']}",
                f"- relations read: {', '.join(v['relations']) or '-'}", '', '| kind | count | shape |', '|---|---|---|']
        for k in ('replication', 'read', 'lock', 'session', 'write'):
            for sh, n in sorted(v['shapes'].get(k, {}).items(), key=lambda x: -x[1]):
                out.append(f"| {k} | {n} | `{sh.replace('|', '/')}` |")
    c = inv['catalog']
    out += ['', '## Catalog', '']
    for k in ('roles', 'memberships', 'table_privileges', 'database_privileges', 'owned_objects', 'slots', 'publications', 'settings'):
        out.append(f'- {k}: ' + ('; '.join(' '.join(x) for x in c[k]) or '-'))
    for n, lines in c['hba'].items():
        out.append(f'- pg_hba {n}: ' + ('; '.join(lines) or '-'))
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    main()
