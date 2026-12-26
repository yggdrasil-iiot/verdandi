"""Periodic schema check and fences on the Oracle and MySQL MES sources: the counterpart of v1_schema.py (PostgreSQL).
Unregistered short check (mes_env_oracle.py / mes_env_mysql.py up first). The collector streams with columns=* (no
sink_approval row, so cut holds no approval version); the controller's capture metrics run as verdandi_monitor with
VERDANDI_SCHEMA_CATALOG and VERDANDI_SCHEMA_EVERY. verdandi_monitor sees the approved tables' dictionary rows through a
per-table REFERENCES grant (mes_env_*.py accounts), which allows no SELECT. Approvals are recorded by schema-approve as
the capture account, as in v1_approval_apply_oracle.py and v1_resync_approval_mysql.py.

The approval scope is lot, inspection, defect and a probe table verdandi_probe_v1 that the harness creates as the
schema owner, with REFERENCES for verdandi_monitor and SELECT for the capture account (the collector does not capture
it). Each step makes one change, waits until /status reports the expected drift, and records a new approval version:

  column_added, column_type, column_not_null, column_removed, primary_key   on the probe
  replica_identity   (Oracle) the probe's supplemental log group dropped
  recreated          (Oracle) the probe dropped and created again without grants: table_missing with the detail that
                     names both causes; with REFERENCES given again: table_recreated (new OBJECT_ID)
  grant_revoked      REFERENCES on lot revoked: lot fenced, cut refused (schema_drift); the grant given again clears
                     the drift but not the fence (cut still refused); re-approving the unchanged schema lifts it
  none_visible       every REFERENCES grant revoked: every approved table fenced, event schema_check_none_visible
  reach_not_compared a further table readable by the capture account: no drift (the periodic check does not count
                     the capture account's reach), its name never stored
After the controller stops: verdandi_monitor's SELECT on lot is refused (its session limit is 1).

  python v1_schema_engines.py <out> <bin-dir> --engine oracle|mysql [--every 10]
"""
import argparse, json, os, re, sqlite3, subprocess, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--engine', choices=('oracle', 'mysql'), required=True)
ap.add_argument('--every', type=int, default=10)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
from vslice import Controller, slice_for, api  # noqa: E402
from v1_schema import vslice_time  # noqa: E402

ORA = a.engine == 'oracle'
if ORA:
    import mes_env_oracle as env  # noqa: E402
    from engine_oraclemes import PW  # noqa: E402
    OWNER, PDB = env.SCHEMA, env.PDB
    PROBE, OTHER = 'VERDANDI_PROBE_V1', 'VERDANDI_PROBE_V1B'
    BASE = ('LOT', 'INSPECTION', 'DEFECT')
    CAPTURE = f'oracle://{env.CAPTURE.lower().replace("#", "%23")}:{PW}@127.0.0.1:{env.PORT}/{PDB}'
    SLOT, ENGINE = 'vs_v1schema_ora', 'oraclemes'
    CAPTURE_USER, MONITOR_USER = env.CAPTURE.lower(), 'verdandi_monitor'
else:
    import mes_env_mysql as env  # noqa: E402
    PW = env.PW
    OWNER = env.DB
    PROBE, OTHER = 'verdandi_probe_v1', 'verdandi_probe_v1b'
    BASE = ('lot', 'inspection', 'defect')
    CAPTURE = f'verdandi_capture:{PW}@tcp(127.0.0.1:{env.PORT})/{env.DB}'
    SLOT, ENGINE = 'vs_v1schema_my', 'mysqlmes'
    CAPTURE_USER, MONITOR_USER = "'verdandi_capture'@'%'", "'verdandi_monitor'@'%'"
q = lambda t: f'{OWNER}.{t}'  # noqa: E731
LOT, P = q(BASE[0]), q(PROBE)
TABLES = ','.join(q(t) for t in BASE + (PROBE,))
s = slice_for(ENGINE, a.out, a.bin_dir, SLOT)
catalog = s.store / 'catalog.sqlite'
res = {'engine': a.engine, 'every': a.every}


def owner(sql_text, check=True, timeout=600):
    """Statements as the schema owner (Oracle VERDANDIMES; MySQL root in verdandimes)."""
    if ORA:
        r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{OWNER.lower()}/{PW}@//localhost:1521/{PDB}'],
                           input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql_text + '\nEXIT\n',
                           capture_output=True, text=True, timeout=timeout)
        bad = r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M)
    else:
        r = subprocess.run(['docker', 'exec', '-i', env.SOURCE, 'mysql', '-h127.0.0.1', '-uroot', f'-p{PW}', '-N', '-B', env.DB],
                           input=sql_text, capture_output=True, text=True, timeout=timeout)
        bad = r.returncode
    if check and bad:
        raise RuntimeError(f'owner sql: {r.stdout[-1200:]} {r.stderr[-400:]}')
    return r.stdout.strip()


def as_monitor(sql_text):
    """One statement as verdandi_monitor; returns its output and error text."""
    if ORA:
        r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'verdandi_monitor/{PW}@//localhost:1521/{PDB}'],
                           input='SET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql_text + '\nEXIT\n', capture_output=True, text=True, timeout=120)
    else:
        r = subprocess.run(['docker', 'exec', '-i', env.SOURCE, 'mysql', '-h127.0.0.1', '-uverdandi_monitor', f'-p{PW}', '-N', '-B'],
                           input=sql_text, capture_output=True, text=True, timeout=120)
    return (r.stdout + r.stderr).strip()


def grant(priv, table, user):
    owner(f'GRANT {priv} ON {q(table) if not ORA else table} TO {user};')


def revoke(priv, table, user):
    owner(f'REVOKE {priv} ON {q(table) if not ORA else table} FROM {user};')


def create_probe(grants=True):
    if ORA:
        owner(f'CREATE TABLE {PROBE}(id NUMBER(10) PRIMARY KEY, a NUMBER(10) DEFAULT 0 NOT NULL, b VARCHAR2(16 CHAR));\n'
              f'ALTER TABLE {PROBE} ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS;')
    else:
        owner(f'CREATE TABLE {PROBE}(id int PRIMARY KEY, a int NOT NULL DEFAULT 0, b varchar(16));')
    if grants:
        grant('REFERENCES', PROBE, MONITOR_USER)
        grant('SELECT', PROBE, CAPTURE_USER)


def drop_probes():
    for t in (PROBE, OTHER):
        if ORA:
            owner(f"BEGIN EXECUTE IMMEDIATE 'DROP TABLE {t} PURGE'; EXCEPTION WHEN OTHERS THEN IF SQLCODE != -942 THEN RAISE; END IF; END;\n/")
        else:
            owner(f'DROP TABLE IF EXISTS {t};')


def reset_accounts():
    """Back to the accounts of mes_env_*.py (REFERENCES on the three retained tables for verdandi_monitor)."""
    env.accounts()
    if ORA:
        env.capture()


approvals = []


def approve(note):
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), CAPTURE, '-', 'v1-harness', TABLES], capture_output=True, text=True)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
    if r.returncode != 0 or not ev:
        raise RuntimeError(f'schema-approve failed: {r.stderr[-1500:]}')
    approvals.append(dict(ev[-1], note=note))
    s.note('approved', note=note, version=ev[-1]['version'], fences_lifted=ev[-1].get('fences_lifted'))
    return ev[-1]


def schema_state():
    st = api('/status', timeout=2)
    return st, st.get('schema_state') or {}


timeline, stop = [], threading.Event()


def sample():
    while not stop.wait(1):
        try:
            st, sc = schema_state()
            cs = st.get('capture_state') or {}
            timeline.append({'t': round(time.time() - s.t0, 1), 'verdict': cs.get('verdict'), 'capture_error': (cs.get('metrics') or {}).get('error'),
                             'schema_at': sc.get('at'), 'version': sc.get('approval_version'), 'error': sc.get('error'),
                             'drift': [(d['table'], d['kind'], d.get('detail', '')) for d in sc.get('drift') or []],
                             'fenced': sc.get('fenced')})
        except Exception as e:  # noqa: BLE001
            timeline.append({'t': round(time.time() - s.t0, 1), 'error': 'status: ' + str(e)})


def wait_check(pred, since, timeout):
    """Seconds from `since` until a check made after `since` satisfies pred(schema_state), or None."""
    t = time.time()
    while time.time() - t < timeout:
        try:
            _, sc = schema_state()
            at = sc.get('at')
            if at and vslice_time(at) > since and pred(sc):
                return round(vslice_time(at) - since, 1)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(.3)
    return None


limit = 2 * a.every + 10  # a check right after an approval may be skipped once (approval changed)
window = a.every + 3
clean = lambda sc: not sc.get('drift') and not sc.get('error')  # noqa: E731
has = lambda want: lambda sc: want <= {(d['table'], d['kind']) for d in sc.get('drift') or []}  # noqa: E731
steps = []


def change(name, statement, table, kinds, reapprove=True):
    since = time.time()
    owner(statement)
    want = {(table, k) for k in kinds}
    detected = wait_check(has(want), since, limit)
    _, sc = schema_state()
    steps.append({'step': name, 'statement': statement, 'expect': sorted(want), 'detected_s': detected,
                  'drift': sc.get('drift'), 'fenced': sc.get('fenced')})
    s.note(name, detected_s=detected, fenced=sc.get('fenced'))
    if reapprove:
        approve(name)
        steps[-1]['cleared_s'] = wait_check(clean, time.time(), limit)
    return steps[-1]


def cut():
    ev = s.cut()
    return {'exit': ev['exit'], 'type': ev.get('type'), 'reason': ev.get('reason'), 'tables': ev.get('tables')}


cuts, events_seen = {}, []
ctl = None
drop_probes()
reset_accounts()
s.store.mkdir(parents=True, exist_ok=True)
s.reset()
create_probe()
try:
    approve('initial')
    s.start()
    res['initial_sync_s'] = s.wait_started(timeout=1800)
    env_ = dict(vslice.capture_env(s), VERDANDI_SCHEMA_CATALOG=str(catalog), VERDANDI_SCHEMA_EVERY=str(a.every))
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=env_)
    ctl.wait_mode('NORMAL', 120)
    th = threading.Thread(target=sample, daemon=True)
    th.start()
    steps.append({'step': 'baseline', 'detected_s': wait_check(clean, time.time() - a.every, limit)})
    _, sc = schema_state()
    steps[-1].update({'drift': sc.get('drift'), 'error': sc.get('error')})
    s.note('baseline', **steps[-1])
    cuts['baseline'] = cut()

    if ORA:
        change('column_added', f'ALTER TABLE {PROBE} ADD (c NUMBER(10));', P, ['column_added'])
        change('column_type', f'ALTER TABLE {PROBE} MODIFY (c NUMBER(19));', P, ['column_type'])
        change('column_not_null', f'UPDATE {PROBE} SET c = 0;\nALTER TABLE {PROBE} MODIFY (c NOT NULL);', P, ['column_not_null'])
        change('column_removed', f'ALTER TABLE {PROBE} DROP COLUMN c;', P, ['column_removed'])
        change('primary_key', f'ALTER TABLE {PROBE} DROP PRIMARY KEY;\nALTER TABLE {PROBE} ADD PRIMARY KEY (id, a);', P, ['primary_key'])
        change('replica_identity', f'ALTER TABLE {PROBE} DROP SUPPLEMENTAL LOG DATA (ALL) COLUMNS;', P, ['replica_identity'])
        # Dropped and created again without grants: not visible, fenced as missing; with REFERENCES given again the
        # new OBJECT_ID shows as recreated.
        since = time.time()
        owner(f'DROP TABLE {PROBE} PURGE;')
        create_probe(grants=False)
        missing = wait_check(has({(P, 'table_missing')}), since, limit)
        _, sc = schema_state()
        rec = {'step': 'recreated', 'missing_s': missing, 'missing_drift': sc.get('drift'), 'missing_fenced': sc.get('fenced')}
        since = time.time()
        grant('REFERENCES', PROBE, MONITOR_USER)
        rec['recreated_s'] = wait_check(has({(P, 'table_recreated')}), since, limit)
        _, sc = schema_state()
        rec.update({'recreated_drift': sc.get('drift'), 'recreated_fenced': sc.get('fenced')})
        grant('SELECT', PROBE, CAPTURE_USER)
        approve('recreated')
        rec['cleared_s'] = wait_check(clean, time.time(), limit)
        steps.append(rec)
        s.note('recreated', missing_s=rec['missing_s'], recreated_s=rec['recreated_s'])
    else:
        change('column_added', f'ALTER TABLE {PROBE} ADD COLUMN c int;', P, ['column_added'])
        change('column_type', f'ALTER TABLE {PROBE} MODIFY c bigint;', P, ['column_type'])
        change('column_not_null', f'UPDATE {PROBE} SET c = 0;\nALTER TABLE {PROBE} MODIFY c bigint NOT NULL;', P, ['column_not_null'])
        change('column_removed', f'ALTER TABLE {PROBE} DROP COLUMN c;', P, ['column_removed'])
        change('primary_key', f'ALTER TABLE {PROBE} DROP PRIMARY KEY, ADD PRIMARY KEY (id, a);', P, ['primary_key'])

    # REFERENCES on lot revoked: fenced, cut refused; given again: the drift clears, the fence stays until an approval
    # of the unchanged schema.
    since = time.time()
    revoke('REFERENCES', BASE[0], MONITOR_USER)
    g = {'step': 'grant_revoked', 'detected_s': wait_check(has({(LOT, 'table_missing')}), since, limit)}
    _, sc = schema_state()
    g.update({'drift': sc.get('drift'), 'fenced': sc.get('fenced')})
    cuts['revoked'] = cut()
    since = time.time()
    grant('REFERENCES', BASE[0], MONITOR_USER)
    g['regranted_clean_s'] = wait_check(clean, since, limit)
    _, sc = schema_state()
    g['regranted_fenced'] = sc.get('fenced')
    cuts['regranted_not_approved'] = cut()
    g['approve'] = approve('grant_revoked')
    g['approved_fenced'] = wait_check(lambda sc: clean(sc) and not sc.get('fenced'), time.time(), limit)
    cuts['regranted_approved'] = cut()
    steps.append(g)
    s.note('grant_revoked', **{k: v for k, v in g.items() if k.endswith('_s') or k.endswith('fenced')})

    # Every REFERENCES grant revoked: every approved table fenced.
    since = time.time()
    for t in BASE + (PROBE,):
        revoke('REFERENCES', t, MONITOR_USER)
    n = {'step': 'none_visible', 'detected_s': wait_check(lambda sc: len(sc.get('fenced') or []) == len(BASE) + 1, since, limit)}
    _, sc = schema_state()
    n.update({'drift': sc.get('drift'), 'fenced': sc.get('fenced')})
    for t in BASE + (PROBE,):
        grant('REFERENCES', t, MONITOR_USER)
    approve('none_visible')
    n['cleared_s'] = wait_check(lambda sc: clean(sc) and not sc.get('fenced'), time.time(), limit)
    steps.append(n)
    s.note('none_visible', detected_s=n['detected_s'], cleared_s=n['cleared_s'])

    # A further table readable by the capture account: the periodic check does not count reach.
    owner(f'CREATE TABLE {OTHER}(id {"NUMBER(10)" if ORA else "int"} PRIMARY KEY);')
    grant('SELECT', OTHER, CAPTURE_USER)
    since = time.time()
    seen = wait_check(lambda sc: True, since + a.every, 2 * limit)  # two checks after the grant
    _, sc = schema_state()
    steps.append({'step': 'reach_not_compared', 'checked_s': seen, 'drift': sc.get('drift'), 'error': sc.get('error')})
    s.note('reach_not_compared', drift=sc.get('drift'))
    time.sleep(3)
finally:
    stop.set()
    if ctl:
        ctl.close()
    s.stop()
    s.close()

# verdandi_monitor with its REFERENCES grants: dictionary yes, rows no (after the controller stops: session limit 1).
monitor_select = as_monitor(f'SELECT count(*) FROM {LOT};')
drop_probes()
reset_accounts()

ctl_events = []
for f in (s.out / 'control').glob('controller-events.jsonl'):
    for l in f.read_text(errors='replace').splitlines():
        if '"schema_check' in l:
            try:
                ctl_events.append(json.loads(l))
            except ValueError:
                pass
none_visible_events = [e for e in ctl_events if e.get('type') == 'schema_check_none_visible']
check_errors = [e for e in ctl_events if e.get('type') == 'schema_check_error']

con = sqlite3.connect(catalog)
dump = '\n'.join(str(r) for t in ('schema_approvals', 'schema_observations', 'schema_fences') for r in con.execute(f'SELECT * FROM {t}'))
observations = con.execute('SELECT count(*) FROM schema_observations').fetchone()[0]
fences_left = con.execute('SELECT tbl FROM schema_fences').fetchall()
con.close()

by = {x['step']: x for x in steps}
change_steps = ['column_added', 'column_type', 'column_not_null', 'column_removed', 'primary_key'] + (['replica_identity'] if ORA else [])
detail = lambda d, t: [x.get('detail') for x in d or [] if x['table'] == t and x['kind'] == 'table_missing']  # noqa: E731
G, N, R = by.get('grant_revoked', {}), by.get('none_visible', {}), by.get('reach_not_compared', {})
NOT_VISIBLE = 'not visible to the monitoring account: dropped, or its REFERENCES grant not given'
checks = {
    'baseline_clean_with_references_only': by['baseline']['detected_s'] is not None and cuts['baseline']['exit'] == 0,
    'each_change_within_one_interval': all(by[k]['detected_s'] is not None and by[k]['detected_s'] <= window for k in change_steps),
    'each_approval_cleared': all(by[k].get('cleared_s') is not None for k in change_steps),
    'revoked_fenced_with_detail': G.get('detected_s') is not None and G.get('fenced') == [LOT] and detail(G.get('drift'), LOT) == [NOT_VISIBLE],
    'revoked_cut_refused': cuts.get('revoked', {}).get('exit') == 3 and cuts['revoked'].get('reason') == 'schema_drift'
                           and cuts['revoked'].get('tables') == [LOT],
    'regranted_drift_clears_fence_stays': G.get('regranted_clean_s') is not None and G.get('regranted_fenced') == [LOT]
                                          and cuts.get('regranted_not_approved', {}).get('exit') == 3,
    'unchanged_reapproval_lifts_fence': (G.get('approve') or {}).get('fences_lifted') == 1 and G.get('approved_fenced') is not None
                                        and cuts.get('regranted_approved', {}).get('exit') == 0,
    'none_visible_every_table_fenced': N.get('detected_s') is not None and sorted(N.get('fenced') or []) == sorted(TABLES.split(','))
                                       and bool(none_visible_events),
    'none_visible_cleared_by_approval': N.get('cleared_s') is not None,
    'reach_not_compared': R.get('checked_s') is not None and not R.get('drift') and not R.get('error'),
    'unapproved_names_never_stored': OTHER not in dump and 'MES_AUDIT' not in dump.upper(),
    'no_fences_left': not fences_left,
    'monitor_select_refused': bool(re.search(r'ORA-01031|ORA-00942|ORA-41900|ERROR 1142', monitor_select)),
    'no_check_errors': not check_errors,
    'no_capture_metrics_stale': not [x for x in timeline if x.get('verdict') == 'CAPTURE_METRICS_STALE'],
    'no_capture_source_errors': not [x for x in timeline if 'source' in str(x.get('capture_error') or '')],
}
if ORA:
    rec = by.get('recreated', {})
    checks['recreated_missing_then_recreated'] = (rec.get('missing_s') is not None and detail(rec.get('missing_drift'), P) == [NOT_VISIBLE]
                                                  and rec.get('recreated_s') is not None and rec.get('cleared_s') is not None)
res.update({'checks': checks, 'passed': all(checks.values()), 'steps': steps, 'cuts': cuts, 'approvals': approvals,
            'observations': observations, 'monitor_select': monitor_select[-300:], 'none_visible_events': none_visible_events,
            'check_errors': check_errors[:20], 'samples': len(timeline)})
(s.out / 'timeline.json').write_text(json.dumps(timeline, indent=1), newline='\n')
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str), newline='\n')
out = Path(__file__).resolve().parent / 'results' / f'v1-schema-{a.engine}.json'
out.write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(checks, indent=1), '\npassed', res['passed'])
