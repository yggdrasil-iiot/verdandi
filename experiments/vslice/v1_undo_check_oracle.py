"""The Oracle collector's undo check before a budgeted snapshot (issue I-10; ORA-01555 risk of a paced Flashback
snapshot, docs/ORACLE-CUT-BUDGET-20261113.md §7). Unregistered short check (mes_env_oracle.py up and tls first).

Each case is a fresh slice (own catalog, Debezium state and sink tables) whose collector-supervise starts the
collector for the initial snapshot of LOT, INSPECTION, DEFECT under the controller's budget; the case ends once the
collector has written snapshot_undo_check and then a snapshot_progress (the snapshot went on after the check).

  U1 fits        budget --fit-rate rows/s: the paced read time (NUM_ROWS / rate) is below the undo retention:
                 snapshot_undo_check with warning "" and no snapshot_undo_warning
  U2 over        budget --over-rate rows/s: the read time is above the retention: snapshot_undo_warning
                 estimate_over_retention with the remedy; the snapshot goes on
  U3 no stats    DEFECT's optimizer statistics deleted: snapshot_undo_warning no_statistics; statistics gathered again
                 after the case

Before U1 the optimizer statistics of the three tables are gathered again (DBMS_STATS), so NUM_ROWS is refreshed; the
harness takes no COUNT of its own.

  python v1_undo_check_oracle.py <out> <bin-dir> [--fit-rate 20000] [--over-rate 500]
"""
import argparse, json, os, re, subprocess, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--fit-rate', type=int, default=20000)
ap.add_argument('--over-rate', type=int, default=500)
ap.add_argument('--wait-s', type=int, default=300)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, slice_for  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW  # noqa: E402

SCHEMA, PDB = env.SCHEMA, env.PDB
NAMES = ('LOT', 'INSPECTION', 'DEFECT')
TABLES = ','.join(f'{SCHEMA}.{t}' for t in NAMES)
CAPTURE = f'oracle://{env.CAPTURE.lower().replace("#", "%23")}:{PW}@127.0.0.1:{env.PORT}/{PDB}'
OUT = Path(a.out)
OUT.mkdir(parents=True, exist_ok=True)
res = {'fit_rate': a.fit_rate, 'over_rate': a.over_rate}


def app(sql, timeout=1800):
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{SCHEMA.lower()}/{PW}@//localhost:1521/{PDB}'],
                       input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql + '\nEXIT\n',
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M):
        raise RuntimeError(f'app sql: {r.stdout[-1500:]} {r.stderr[-300:]}')
    return r.stdout.strip()


def num_rows():
    q = "SELECT table_name || '=' || NVL(TO_CHAR(num_rows), 'null') FROM user_tables WHERE table_name IN ({}) ORDER BY 1;"
    return app(q.format(','.join(f"'{t}'" for t in NAMES))).split()


def gather(t):
    app(f"EXEC DBMS_STATS.GATHER_TABLE_STATS('{SCHEMA}', '{t}')")


def case(name, rate):
    out = OUT / name
    s = slice_for('oraclemes', out, a.bin_dir, f'vs_undo_{name.lower()}')
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.reset()
    s.config = preflight.collector_config(s.config, out / 'intake-base.properties', columns=None, approval_version=None)
    s.supervise = (catalog, 5)
    orig = s.collector_env
    s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
    r = {'rate': rate}
    ctl = None

    def evs(kind):
        p = out / 'collector.jsonl'
        ls = [json.loads(x) for x in p.read_text().splitlines() if x.startswith('{')] if p.exists() else []
        return [e for e in ls if e.get('type') == kind]

    try:
        r['approve_exit'] = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), CAPTURE, '-', 'v1-undo', TABLES],
                                           capture_output=True, text=True).returncode
        ctl = Controller(out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(rate)})
        ctl.wait_mode('NORMAL')
        t = time.time()
        s.start()
        while time.time() - t < a.wait_s and s.p.poll() is None:
            check = evs('snapshot_undo_check')
            if check and any(p.get('utc', 0) >= check[0].get('utc', 0) for p in evs('snapshot_progress')):
                break
            time.sleep(1)
        r.update({'seconds': round(time.time() - t, 1), 'supervise_running': s.p.poll() is None,
                  'permit_granted': evs('snapshot_permit_granted')[:1], 'check': evs('snapshot_undo_check'),
                  'warning': evs('snapshot_undo_warning'), 'check_failed': evs('snapshot_undo_check_failed'),
                  'progress_after': len(evs('snapshot_progress'))})
    finally:
        if ctl:
            ctl.close()
        s.stop()
        s.close()
    return r


res['num_rows_before'] = num_rows()
for t in NAMES:
    gather(t)
res['num_rows_gathered'] = num_rows()
res['U1'] = case('U1', a.fit_rate)
res['U2'] = case('U2', a.over_rate)
app(f"EXEC DBMS_STATS.DELETE_TABLE_STATS('{SCHEMA}', 'DEFECT')")
res['num_rows_deleted'] = num_rows()
try:
    res['U3'] = case('U3', a.fit_rate)
finally:
    gather('DEFECT')
    res['num_rows_after'] = num_rows()


def one(c):
    return (c.get('check') or [{}])[0]


def warn(c):
    return [w.get('warning') for w in c.get('warning', [])]


U1, U2, U3 = res['U1'], res['U2'], res['U3']
rows = sum(int(x.split('=')[1]) for x in res['num_rows_gathered'])
res['checks'] = {
    'U1_check_no_warning': one(U1).get('warning') == '' and warn(U1) == [] and one(U1).get('rows_estimate') == rows,
    'U1_snapshot_went_on': U1['progress_after'] > 0 and U1['supervise_running'],
    'U2_warning_over_retention': one(U2).get('warning') == 'estimate_over_retention'
                                 and warn(U2) == ['estimate_over_retention']
                                 and one(U2).get('estimate_s', 0) > one(U2).get('retention_compared_s', 1 << 62),
    'U2_snapshot_went_on': U2['progress_after'] > 0 and U2['supervise_running'],
    'U3_warning_no_statistics': one(U3).get('warning') == 'no_statistics' and warn(U3) == ['no_statistics']
                                and one(U3).get('tables_without_statistics') == f'{SCHEMA}.DEFECT',
    'no_check_failed': not (U1['check_failed'] or U2['check_failed'] or U3['check_failed']),
    'statistics_restored': all(not x.endswith('=null') for x in res['num_rows_after']),
}
res['pass'] = all(res['checks'].values())
(OUT / 'result.json').write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(res['checks'], indent=1), '\npass', res['pass'])
