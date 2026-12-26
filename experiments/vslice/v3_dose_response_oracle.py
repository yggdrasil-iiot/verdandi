"""Short dose-response of the reconciler's read budget on the Oracle MES source in source-only mode (step 7 of
docs/DIRECTION-CORE-CLAIMS-20261112.md; docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §2 step 2: protection
measurement in source-only mode before the Oracle collector exists). The Oracle counterpart of
v3_dose_response_mysql.py. Unregistered: it reports the direction and the shape of the curve, not limits.

  python v3_dose_response_oracle.py <out-dir> --bin <verdandi-cdc.exe> [--scenario scenario-mes-v1.json] [--reps 2]
                                   [--doses D0,D1,D3,D10,DU] [--settle-s 20]

On the Oracle source (experiments/protect/protect_oracle.py up, mes_env_oracle.py up first). No collector runs: the
reconciler's source-only reads (verdandi-cdc reconcile-source, account verdandi_reconcile, node primary) issue exactly
the source statements of a reconcile chunk (CURRENT_SCN, then the chunk SELECT ... AS OF SCN). Blocks, one per dose, in the order of --doses and reversed for the second repetition: each block
starts the reconciler at the dose's budget, waits --settle-s, runs one cycle of the scenario's load (verdandi-cdc
mes-load as the schema owner VERDANDIMES: MES transactions, operator lookups and reports with its phases, latency from the scheduled time),
and stops the reconciler. D0 runs no reconciler; DU runs it unbudgeted (VERDANDI_ALLOW_UNBUDGETED=1). Per block:
latency quantiles per phase and kind, dropped requests, the rows the reconciler read and the bytes the source's
container sent.
"""
import argparse, json, os, subprocess, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE, PORT, PDB, PW = 'verdandi-prot-oracle', 58240, 'FREEPDB1', 'verdandi-prot-only'  # PW: local test fixture
WRITER = f'oracle://verdandimes:{PW}@127.0.0.1:{PORT}/{PDB}'
COLUMNS = ','.join([f'VERDANDIMES.LOT.{c}' for c in ('LOT_ID', 'PRODUCT', 'LINE', 'STARTED_AT', 'STATE')] +
                   [f'VERDANDIMES.INSPECTION.{c}' for c in ('INSP_ID', 'LOT_ID', 'STATION', 'MEASURED_AT', 'VALUE', 'RESULT')] +
                   [f'VERDANDIMES.DEFECT.{c}' for c in ('DEFECT_ID', 'LOT_ID', 'STATION', 'CODE', 'QTY')])
# The scenario's report in Oracle's dialect (GROUP BY by position needs group_by_position_enabled, off by default).
REPORT_SQL = ('SELECT station, result, count(*), avg(value) FROM inspection '
              'WHERE insp_id > (SELECT max(insp_id) - 30000 FROM inspection) GROUP BY station, result')
DOSES = {'D0': None, 'D1': 1000, 'D3': 3000, 'D10': 10000, 'DU': 0}  # rows/s; None: no reconciler, 0: unbudgeted


def tx_bytes():
    """Bytes the source's container has sent (the reconciler's rows leave over this interface)."""
    return int(subprocess.run(['docker', 'exec', SOURCE, 'cat', '/sys/class/net/eth0/statistics/tx_bytes'],
                              capture_output=True, text=True, check=True).stdout)


def sysdba(text):
    return subprocess.run(['docker', 'exec', '-i', SOURCE, 'sqlplus', '-s', '/', 'as', 'sysdba'], input=text,
                          capture_output=True, text=True, check=True).stdout


def counts():
    out = sysdba('SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 400\n'
                 f'ALTER SESSION SET CONTAINER = {PDB};\n'
                 "SELECT (SELECT count(*) FROM verdandimes.lot)||' '||(SELECT count(*) FROM verdandimes.inspection)||' '||"
                 "(SELECT count(*) FROM verdandimes.defect)||' '||(SELECT version_full FROM v$instance) FROM dual;\n")
    lot, insp, de, ver = out.split()[-4:]
    return {'lot': int(lot), 'inspection': int(insp), 'defect': int(de), 'version': ver, 'fra': fra()}


def fra():
    """FRA use (archived redo of the block's load), MB."""
    out = sysdba('SET HEADING OFF FEEDBACK OFF PAGESIZE 0\nSELECT ROUND(space_used/1048576) FROM v$recovery_file_dest;\n')
    return int(out.split()[-1])


def reconciler(binary, out, rate):
    env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='1000', VERDANDI_RECONCILE_GAP_MS='1', VERDANDI_RECONCILE_TIMEOUT_MS='2000')
    for k in ('VERDANDI_CONTROL_URL', 'VERDANDI_RECONCILE_RATE', 'VERDANDI_ALLOW_UNBUDGETED', 'VERDANDI_RECONCILE_PASSES'):
        env.pop(k, None)
    if rate:
        env['VERDANDI_RECONCILE_RATE'] = str(rate)
    else:
        env['VERDANDI_ALLOW_UNBUDGETED'] = '1'
    src = f'oracle://verdandi_reconcile:{PW}@127.0.0.1:{PORT}/{PDB}'
    return subprocess.Popen([binary, 'reconcile-source', src, COLUMNS, 'primary'], stdout=(out / 'reconcile.jsonl').open('w'),
                            stderr=(out / 'reconcile.err').open('w'), env=env)


def chunks(out, since, until):
    rows, n = 0, 0
    p = out / 'reconcile.jsonl'
    for l in (p.read_text().splitlines() if p.exists() else []):
        if l.startswith('{'):
            e = json.loads(l)
            if e.get('type') == 'reconcile_chunk' and since <= e['utc'] / 1e9 <= until:
                rows += e['rows']
                n += 1
    return rows, n


def block(binary, root, scen, name, dose, rep, a):
    out = root / f'{rep}-{name}'
    out.mkdir(parents=True, exist_ok=True)
    rec = reconciler(binary, out, dose) if dose is not None else None
    time.sleep(a.settle_s)
    prof = dict(scen['load'], dsn=WRITER, seed=scen['load'].get('seed', 7) + rep, out=str(out / 'load'),
                report=dict(scen['load']['report'], sql=REPORT_SQL))
    (out / 'profile.json').write_text(json.dumps(prof, indent=1))
    samples, stop = [], threading.Event()

    def sample():
        while not stop.is_set():
            samples.append((time.time(), tx_bytes()))
            stop.wait(2)
    th = threading.Thread(target=sample, daemon=True)
    th.start()
    t0 = time.time()
    r = subprocess.run([binary, 'mes-load', str(out / 'profile.json')], capture_output=True, text=True)
    t1 = time.time()
    stop.set()
    th.join()
    if rec:
        rec.kill()
        rec.wait()
    if r.returncode:
        raise RuntimeError(f'mes-load {name}: {r.stderr[-800:]}')
    summ = json.loads((out / 'load' / 'summary.json').read_text())
    rrows, rchunks = chunks(out, t0, t1)
    sent = samples[-1][1] - samples[0][1] if len(samples) > 1 else None
    res = {'dose': name, 'budget': dose, 'rep': rep, 'seconds': round(t1 - t0, 1), 'latency': summ,
           'reconciler_rows': rrows, 'reconciler_chunks': rchunks,
           'reconciler_rows_per_s': round(rrows / (t1 - t0)) if dose is not None else 0,
           'source_sent_bytes_per_s': round(sent / (samples[-1][0] - samples[0][0])) if sent is not None else None,
           'fra_mb_after': fra()}
    (out / 'block.json').write_text(json.dumps(res, indent=1))
    print(json.dumps({'block': name, 'rep': rep, 'rows_per_s': res['reconciler_rows_per_s'],
                      'write_p99': {k: v.get('p99') for k, v in summ.items() if k.endswith('|write')}}), flush=True)
    return res


def table(blocks):
    """Per dose: the block values of the headline quantiles (every phase and kind of the scenario)."""
    keys = sorted({k for b in blocks for k in b['latency']})
    out = {}
    for b in blocks:
        d = out.setdefault(b['dose'], {'budget': b['budget'], 'reconciler_rows_per_s': [], 'source_sent_bytes_per_s': [], 'latency': {}})
        d['reconciler_rows_per_s'].append(b['reconciler_rows_per_s'])
        d['source_sent_bytes_per_s'].append(b['source_sent_bytes_per_s'])
        for k in keys:
            v = b['latency'].get(k, {})
            e = d['latency'].setdefault(k, {'p50': [], 'p99': [], 'p999': [], 'max': [], 'dropped': [], 'failures': []})
            for q in e:
                e[q].append(v.get(q))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin', required=True)
    ap.add_argument('--scenario', default=str(HERE / 'scenario-mes-v1.json'))
    ap.add_argument('--reps', type=int, default=2)
    ap.add_argument('--doses', default='D0,D1,D3,D10,DU')
    ap.add_argument('--settle-s', type=int, default=20)
    a = ap.parse_args()
    root = Path(a.out)
    root.mkdir(parents=True, exist_ok=True)
    scen = json.loads(Path(a.scenario).read_text(encoding='utf-8'))
    names = a.doses.split(',')
    res = {'engine': 'oracle', 'mode': 'source_only', 'node': 'primary', 'scenario': scen.get('name'),
           'scenario_file': Path(a.scenario).name, 'doses': names, 'reps': a.reps, 'source': counts(),
           'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    blocks = []
    for rep in range(a.reps):
        for name in (names if rep % 2 == 0 else names[::-1]):
            blocks.append(block(a.bin, root, scen, name, DOSES[name], rep, a))
    res['source_after'] = counts()
    res['blocks'] = blocks
    res['by_dose'] = table(blocks)
    (root / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps({d: {k: v['p99'] for k, v in x['latency'].items()} for d, x in res['by_dose'].items()}, indent=1))


if __name__ == '__main__':
    main()
