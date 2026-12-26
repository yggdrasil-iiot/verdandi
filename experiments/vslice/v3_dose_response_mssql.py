"""Short dose-response of the reconciler's read budget on the SQL Server MES source in source-only mode (step 7 of
docs/DIRECTION-CORE-CLAIMS-20261112.md; docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3, step 2: protection
measurement in source-only mode before the SQL Server collector exists). The SQL Server counterpart of
v3_dose_response.py and v3_dose_response_mysql.py. Unregistered: it reports the direction and the shape of the curve,
not limits.

  python v3_dose_response_mssql.py <out-dir> --bin <verdandi-cdc.exe> [--scenario scenario-mes-v1.json] [--reps 2]
                                   [--doses D0,D1,D3,D10,DU] [--settle-s 20]

On the SQL Server source (engine_mssql.py up, mes_env_mssql.py up first). No collector runs: the reconciler's
source-only reads (verdandi-cdc reconcile-source, account verdandi_reconcile, node primary) issue exactly the source
statements of a reconcile chunk. The capture job of the MES database keeps running, as it would under a collector. Blocks, one per dose, in the order of --doses and reversed for the second repetition: each block
starts the reconciler at the dose's budget, waits --settle-s, runs one cycle of the scenario's load (verdandi-cdc
mes-load on sa: MES transactions, operator lookups and reports with its phases, latency from the scheduled time),
and stops the reconciler. D0 runs no reconciler; DU runs it unbudgeted (VERDANDI_ALLOW_UNBUDGETED=1). Per block:
latency quantiles per phase and kind, dropped requests, the rows the reconciler read and the bytes the source's
container sent.
"""
import argparse, json, os, subprocess, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE, PORT, PW = 'verdandi-cdc-mssql', 58130, 'Verdandi-cdc-only1'  # PW: local test fixture (engine_mssql.py)
SQLCMD = ['/opt/mssql-tools18/bin/sqlcmd', '-C', '-S', 'localhost', '-U', 'sa', '-P', PW, '-h', '-1', '-W', '-b', '-d', 'verdandimes']
COLUMNS = ','.join([f'dbo.lot.{c}' for c in ('lot_id', 'product', 'line', 'started_at', 'state')] +
                   [f'dbo.inspection.{c}' for c in ('insp_id', 'lot_id', 'station', 'measured_at', 'value', 'result')] +
                   [f'dbo.defect.{c}' for c in ('defect_id', 'lot_id', 'station', 'code', 'qty')])
# The scenario's report in T-SQL: SQL Server does not group by column position.
REPORT_SQL = ('SELECT station, result, count(*), avg(value) FROM inspection '
              'WHERE insp_id > (SELECT max(insp_id) - 30000 FROM inspection) GROUP BY station, result')


def dsn(user):
    return f'sqlserver://{user}:{PW}@127.0.0.1:{PORT}?database=verdandimes&encrypt=disable'
DOSES = {'D0': None, 'D1': 1000, 'D3': 3000, 'D10': 10000, 'DU': 0}  # rows/s; None: no reconciler, 0: unbudgeted


def tx_bytes():
    """Bytes the source's container has sent (the reconciler's rows leave over this interface)."""
    return int(subprocess.run(['docker', 'exec', SOURCE, 'cat', '/sys/class/net/eth0/statistics/tx_bytes'],
                              capture_output=True, text=True, check=True).stdout)


def counts():
    r = subprocess.run(['docker', 'exec', SOURCE, *SQLCMD, '-Q',
                        "SET NOCOUNT ON; SELECT CONCAT((SELECT count(*) FROM dbo.lot), ' ', (SELECT count(*) FROM dbo.inspection), ' ', "
                        "(SELECT count(*) FROM dbo.defect), ' ', CAST(SERVERPROPERTY('ProductVersion') AS varchar(32)), ' ', "
                        "CAST(SERVERPROPERTY('ProductUpdateLevel') AS varchar(16)))"], capture_output=True, text=True, check=True)
    lot, insp, de, ver, cu = r.stdout.split()
    return {'lot': int(lot), 'inspection': int(insp), 'defect': int(de), 'version': f'{ver} {cu}'}


def reconciler(binary, out, rate):
    env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='1000', VERDANDI_RECONCILE_GAP_MS='1', VERDANDI_RECONCILE_TIMEOUT_MS='2000')
    for k in ('VERDANDI_CONTROL_URL', 'VERDANDI_RECONCILE_RATE', 'VERDANDI_ALLOW_UNBUDGETED', 'VERDANDI_RECONCILE_PASSES'):
        env.pop(k, None)
    if rate:
        env['VERDANDI_RECONCILE_RATE'] = str(rate)
    else:
        env['VERDANDI_ALLOW_UNBUDGETED'] = '1'
    return subprocess.Popen([binary, 'reconcile-source', dsn('verdandi_reconcile'), COLUMNS, 'primary'], stdout=(out / 'reconcile.jsonl').open('w'),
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
    prof = dict(scen['load'], dsn=dsn('sa'), seed=scen['load'].get('seed', 7) + rep, out=str(out / 'load'))
    prof['report'] = dict(prof['report'], sql=REPORT_SQL)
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
           'source_sent_bytes_per_s': round(sent / (samples[-1][0] - samples[0][0])) if sent is not None else None}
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
    res = {'engine': 'mssql', 'mode': 'source_only', 'node': 'primary', 'scenario': scen.get('name'),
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
