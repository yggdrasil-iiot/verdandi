"""The Oracle collector under verdandi-fanout collector-supervise, with its configuration written from an Oracle
schema approval (schema-approve over the capture account). Unregistered short check (mes_env_oracle.py up and tls
first). The MySQL observer is checked too (approval only here; v1_resync_approval_mysql.py runs the MySQL collector
under collector-supervise).

  S1 approve     schema-approve of LOT, INSPECTION, DEFECT as C##VERDANDI_CAPTURE: engine oracle, the source
                 without credentials, unapproved_readable 1 (MES_AUDIT)
  S2 supervise   collector-supervise writes the configuration (approval_version 1, every approved column) and starts
                 the collector; the initial sync completes; a cut is served
  S3 resync      reconcile-resync of LOT: the collector exits 75, collector-supervise starts it again after its
                 backoff (collector_restart_backoff), the request is done, the sink equals the source
  S4 version     schema-approve version 2 with the same columns: collector-supervise stops the collector and starts it
                 with approval_version 2; the sink records version 2; a cut is served
  S5 refused     schema-approve of the MySQL MES tables into this Oracle catalog is refused (another engine and
                 source: use another catalog); the catalog stays at version 2. (An approval with changed columns was
                 refused here until the Oracle collector applied them, a42654a; v1_approval_apply_oracle.py checks it.)
  S6 mysql       schema-approve of the MySQL MES tables as verdandi_capture: engine mysql, unapproved_readable 1;
                 a changed-columns approval is recorded as version 2 (the MySQL collector applies them, e535e6c)

  python v1_supervise_oracle.py <out> <bin-dir> [--budget 20000]
"""
import argparse, json, os, re, sqlite3, subprocess, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--budget', type=int, default=20000)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, slice_for  # noqa: E402
import mes_env_oracle as env  # noqa: E402
import mes_env_mysql as menv  # noqa: E402
from engine_oraclemes import PW  # noqa: E402

SLOT = 'vs_supervise'
SCHEMA, PDB = env.SCHEMA, env.PDB
TABLES = ','.join(f'{SCHEMA}.{t}' for t in ('LOT', 'INSPECTION', 'DEFECT'))
CAPTURE = f'oracle://{env.CAPTURE.lower().replace("#", "%23")}:{PW}@127.0.0.1:{env.PORT}/{PDB}'
MYSQL = f'verdandi_capture:{menv.PW}@tcp(127.0.0.1:{menv.PORT})/{menv.DB}'
MTABLES = ','.join(f'{menv.DB}.{t}' for t in ('lot', 'inspection', 'defect'))
s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
catalog = s.store / 'catalog.sqlite'
res = {'budget': a.budget}


def approve(cat, dsn, tables, who='v1-supervise'):
    r = subprocess.run([str(s.fanout), 'schema-approve', str(cat), dsn, '-', who, tables], capture_output=True, text=True)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
    err = re.findall(r'schema-approve: [^\n"]*', r.stderr + r.stdout)
    return {'exit': r.returncode, 'event': ev[-1] if ev else None, 'error': err[0] if err else r.stderr[-300:]}


def base_config():
    """The Oracle MES collector configuration without columns (collector-supervise adds the approved ones)."""
    return preflight.collector_config(s.config, s.out / 'intake-base.properties', columns=None, approval_version=None)  # logical lines replaced, trust store kept, file read back (preflight.collector_config)


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def lines():
    p = s.out / 'collector.jsonl'
    return [json.loads(l) for l in p.read_text().splitlines() if l.startswith('{')] if p.exists() else []


def events(kind, since=0):
    return [e for e in lines()[since:] if e.get('type') == kind]


def mark():
    return len(lines())


def wait_for(what, check, timeout=900):
    t = time.time()
    while time.time() - t < timeout:
        if s.p.poll() is not None:
            raise RuntimeError(f'{what}: collector-supervise exited {s.p.returncode}')
        got = check()
        if got:
            return got
        time.sleep(1)
    raise RuntimeError(f'{what}: not seen in {timeout} s')


def sink_version():
    return sink(f"SELECT version FROM sink_approval WHERE slot='{SLOT}'")


def catalog_version():
    return sqlite3.connect(catalog).execute('SELECT max(version) FROM schema_approvals').fetchone()[0]


s.store.mkdir(parents=True, exist_ok=True)
s.reset()
s.config = base_config()
s.supervise = (catalog, 5)
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
ctl = None
try:
    res['S1'] = approve(catalog, CAPTURE, TABLES)
    s.note('S1', exit=res['S1']['exit'])
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['S2'] = {'initial_sync_s': s.wait_started(timeout=1800), 'config': events('schema_intake_config'),
                 'job': events('collector_job_started'), 'sink_version': sink_version()}
    res['S2']['cut'] = s.cut()
    s.note('S2', cut=res['S2']['cut'].get('exit'))

    m, t = mark(), time.time()
    r = subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, f'{SCHEMA}.LOT'], capture_output=True, text=True)
    wait_for('resync_restart', lambda: events('resync_restart', m), timeout=120)
    wait_for('approval_applied', lambda: events('approval_applied', m), timeout=1800)
    v, catch = s.catch_up()
    res['S3'] = {'request': r.stdout.strip(), 'seconds': round(time.time() - t, 1), 'restart': events('resync_restart', m),
                 'job_exit': events('collector_job_exit', m), 'backoff': events('collector_restart_backoff', m),
                 'jobs_started': len(events('collector_job_started', m)), 'applied': events('approval_applied', m),
                 'pending': sink(f"SELECT count(*) FROM sink_resync_request WHERE slot='{SLOT}' AND done_utc IS NULL"),
                 'verify': v, 'catch_up_s': catch}
    s.note('S3', pending=res['S3']['pending'])

    m = mark()
    res['S4'] = {'approve': approve(catalog, CAPTURE, TABLES)}
    wait_for('approval_changed', lambda: events('approval_changed', m), timeout=120)
    wait_for('sink at version 2', lambda: sink_version() == '2', timeout=900)
    res['S4'].update({'changed': events('approval_changed', m), 'stopped': events('collector_job_stopped', m),
                      'config': events('schema_intake_config', m), 'unchanged': events('approval_unchanged', m),
                      'sink_version': sink_version(), 'cut': s.cut()})
    s.note('S4', sink_version=res['S4']['sink_version'], cut=res['S4']['cut'].get('exit'))

    res['S5'] = {'approve': approve(catalog, MYSQL, MTABLES), 'catalog_version': catalog_version(),
                 'supervise_running': s.p.poll() is None}
    s.note('S5', exit=res['S5']['approve']['exit'])
finally:
    if ctl:
        ctl.close()
    s.stop()
    s.close()

mcat = s.out / 'mysql-catalog.sqlite'
res['S6'] = {'approve': approve(mcat, MYSQL, MTABLES), 'changed': approve(mcat, MYSQL, f'{menv.DB}.lot,{menv.DB}.inspection')}
S1, S2, S3, S4, S5, S6 = (res.get(k, {}) for k in ('S1', 'S2', 'S3', 'S4', 'S5', 'S6'))
e1, e6 = S1.get('event') or {}, S6.get('approve', {}).get('event') or {}
res['checks'] = {
    'S1_approved_oracle': S1.get('exit') == 0 and e1.get('engine') == 'oracle' and e1.get('version') == 1,
    'S1_no_credentials': 'verdandi-prot-only' not in json.dumps(e1) and e1.get('source') == f'127.0.0.1:{env.PORT}/{PDB}',
    'S1_unapproved_readable_1': e1.get('unapproved_readable') == 1,
    'S2_config_from_catalog': any(c.get('version') == 1 for c in S2.get('config', [])),
    'S2_sink_version_1': S2.get('sink_version') == '1',
    'S2_cut_served': S2.get('cut', {}).get('exit') == 0,
    'S3_exit_75_restarted_by_supervise': any(j.get('exit') == 75 for j in S3.get('job_exit', [])) and S3.get('jobs_started', 0) >= 1,
    'S3_backoff_recorded': bool(S3.get('backoff')),
    'S3_request_done': S3.get('pending') == '0' and bool(S3.get('applied')),
    'S3_sink_equals_source': bool(S3.get('verify', {}).get('state_equal')),
    'S4_version_2_applied': S4.get('approve', {}).get('exit') == 0 and bool(S4.get('changed')) and S4.get('sink_version') == '2',
    'S4_cut_served': S4.get('cut', {}).get('exit') == 0,
    'S5_other_engine_refused': S5.get('approve', {}).get('exit') not in (0, None) and 'use another catalog' in (S5.get('approve', {}).get('error') or ''),
    'S5_catalog_unchanged': S5.get('catalog_version') == 2 and S5.get('supervise_running') is True,
    'S6_mysql_approved': S6.get('approve', {}).get('exit') == 0 and e6.get('engine') == 'mysql' and e6.get('unapproved_readable') == 1,
    'S6_mysql_changed_recorded': S6.get('changed', {}).get('exit') == 0 and (S6.get('changed', {}).get('event') or {}).get('version') == 2,
}
res['passed'] = all(res['checks'].values())
out = Path(__file__).resolve().parent / 'results' / 'v1-supervise-oracle.json'
out.write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(res['checks'], indent=1), '\npassed', res['passed'])
