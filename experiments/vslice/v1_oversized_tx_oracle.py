"""A source transaction too big for the Oracle collector's Java heap, under collector-supervise (issue I-07, R22 of
docs/ORACLE-APPROVAL-APPLY-20261113.md §8). Unregistered short check (mes_env_oracle.py up and tls first).

  S1 run       schema-approve of LOT, INSPECTION, DEFECT; collector-supervise (Job 768 MiB, -Xmx256m, the harness
               default) starts the collector; the initial sync completes
  S2 oversize  one source transaction updates every INSPECTION row (about 900,000 rows). Debezium holds the
               transaction in the heap until its commit, so the collector runs out of heap: it exits 78
               (Main.OUT_OF_MEMORY) with collector_out_of_memory, and collector-supervise writes
               collector_supervise_stopped (reason out_of_memory, the remedy) and exits 78 without starting it again;
               the sink keeps its last consistent state (no GAP, the cursor before the transaction)
  S3 remedy    collector-supervise again with the heap raised (--big-heap, Job --big-job MiB): the transaction is
               applied and the sink equals the source

  python v1_oversized_tx_oracle.py <out> <bin-dir> [--budget 20000] [--big-heap -Xmx4g] [--big-job 5120]
"""
import argparse, json, os, re, subprocess, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--budget', type=int, default=20000)
ap.add_argument('--big-heap', default='-Xmx4g')  # -Xmx1536m was not enough for ~880,000 rows (oracle-oversize-1)
ap.add_argument('--big-job', type=int, default=5120)
ap.add_argument('--wait-s', type=int, default=1800)
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(a.bin_dir) / 'verdandi-cdc.exe'))

import vslice  # noqa: E402
import cdc_matrix as cm  # noqa: E402
import preflight  # noqa: E402
from vslice import Controller, slice_for  # noqa: E402
import mes_env_oracle as env  # noqa: E402
from engine_oraclemes import PW  # noqa: E402

SLOT = 'vs_oversize'
SCHEMA, PDB = env.SCHEMA, env.PDB
TABLES = ','.join(f'{SCHEMA}.{t}' for t in ('LOT', 'INSPECTION', 'DEFECT'))
CAPTURE = f'oracle://{env.CAPTURE.lower().replace("#", "%23")}:{PW}@127.0.0.1:{env.PORT}/{PDB}'
s = slice_for('oraclemes', a.out, a.bin_dir, SLOT)
catalog = s.store / 'catalog.sqlite'
res = {'budget': a.budget, 'heap': s.jopts, 'job_mib': s.job_mib or 768, 'big_heap': a.big_heap, 'big_job_mib': a.big_job}


def app(sql, timeout=1800):
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'sqlplus', '-s', f'{SCHEMA.lower()}/{PW}@//localhost:1521/{PDB}'],
                       input='WHENEVER SQLERROR EXIT FAILURE\nSET HEADING OFF FEEDBACK OFF PAGESIZE 0\n' + sql + '\nEXIT\n',
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode or re.search(r'^(ORA|SP2)-\d+', r.stdout, re.M):
        raise RuntimeError(f'app sql: {r.stdout[-1500:]} {r.stderr[-300:]}')
    return r.stdout.strip()


def approve():
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), CAPTURE, '-', 'v1-oversize', TABLES],
                       capture_output=True, text=True)
    return r.returncode


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def lines():
    p = s.out / 'collector.jsonl'
    return [json.loads(l) for l in p.read_text().splitlines() if l.startswith('{')] if p.exists() else []


def events(kind, since=0):
    return [e for e in lines()[since:] if e.get('type') == kind]


def cursor():
    return sink(f"SELECT resume FROM sink_cursor WHERE slot='{SLOT}'")


def gaps():
    return sink(f"SELECT count(*) FROM sink_coverage WHERE slot='{SLOT}' AND state='GAP'")


s.store.mkdir(parents=True, exist_ok=True)
s.reset()
s.config = preflight.collector_config(s.config, s.out / 'intake-base.properties', columns=None, approval_version=None)
s.supervise = (catalog, 5)
orig = s.collector_env
s.collector_env = lambda fault=None: {**orig(fault), 'VERDANDI_CONTROL_URL': vslice.CONTROL}
ctl = None
try:
    res['S1'] = {'approve_exit': approve()}
    ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_BUDGET': str(a.budget)})
    ctl.wait_mode('NORMAL')
    s.start()
    res['S1']['initial_sync_s'] = s.wait_started(timeout=1800)
    res['S1']['source'] = s.source_counts()
    time.sleep(10)
    s.note('S1', initial_sync_s=res['S1']['initial_sync_s'])

    m, before = len(lines()), cursor()
    t = time.time()
    app(f'UPDATE {SCHEMA}.inspection SET value = value + 1;\nCOMMIT;')
    res['S2'] = {'update_s': round(time.time() - t, 1), 'cursor_before': before}
    while s.p.poll() is None and time.time() - t < a.wait_s:
        time.sleep(2)
    res['S2'].update({'supervise_exit': s.p.poll(), 'seconds': round(time.time() - t, 1),
                      'job_started': len(events('collector_job_started', m)), 'job_exit': events('collector_job_exit', m),
                      'out_of_memory': events('collector_out_of_memory', m),
                      'supervise_stopped': events('collector_supervise_stopped', m),
                      'restart_backoff': events('collector_restart_backoff', m),
                      'engine_stopped': [e.get('message', '')[:200] for e in events('engine_stopped', m)],
                      'cursor_after': cursor(), 'gaps': gaps()})
    s.note('S2', supervise_exit=res['S2']['supervise_exit'], seconds=res['S2']['seconds'])
    s.stop()

    m, t = len(lines()), time.time()
    s.jopts, s.job_mib = [a.big_heap], a.big_job
    s.start()
    try:
        v, catch, err = *s.catch_up(timeout=a.wait_s), None
    except RuntimeError as e:  # the collector stopped again (e.g. exit 78 with a heap still too small)
        v, catch, err = None, None, str(e)
    res['S3'] = {'seconds': round(time.time() - t, 1), 'verify': v, 'catch_up_s': catch, 'error': err, 'gaps': gaps(),
                 'job_exit': events('collector_job_exit', m), 'out_of_memory': events('collector_out_of_memory', m),
                 'supervise_running': s.p.poll() is None}
    s.note('S3', equal=(v or {}).get('state_equal'))
finally:
    if ctl:
        ctl.close()
    s.stop()
    s.close()

S1, S2, S3 = (res.get(k, {}) for k in ('S1', 'S2', 'S3'))
stop = (S2.get('supervise_stopped') or [{}])[0]
res['checks'] = {
    'S1_initial_sync': S1.get('approve_exit') == 0 and S1.get('initial_sync_s') is not None,
    'S2_job_exit_78': [j.get('exit') for j in S2.get('job_exit', [])] == [78],
    'S2_out_of_memory_event': bool(S2.get('out_of_memory')),
    'S2_supervise_stopped_out_of_memory': S2.get('supervise_exit') == 78 and stop.get('reason') == 'out_of_memory'
                                          and bool(stop.get('remedy')),
    'S2_not_started_again': S2.get('job_started') == 0 and not S2.get('restart_backoff'),
    'S2_sink_kept_no_gap': S2.get('gaps') == '0',
    'S3_remedy_sink_equals_source': bool((S3.get('verify') or {}).get('state_equal')) and S3.get('gaps') == '0'
                                    and not S3.get('out_of_memory') and S3.get('supervise_running') is True,
}
res['pass'] = all(res['checks'].values())
(s.out / 'result.json').write_text(json.dumps(res, indent=1, default=str), newline='\n')
print(json.dumps(res['checks'], indent=1), '\npass', res['pass'])
