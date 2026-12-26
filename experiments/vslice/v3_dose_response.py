"""Short dose-response of the reconciler's read budget in the representative MES scenario
(docs/DIRECTION-CORE-CLAIMS-20261112.md §5 step 4, promise 7). Unregistered: it reports the direction and the shape
of the curve, not limits.

  python v3_dose_response.py <out-dir> --bin-dir <dir with verdandi-fanout.exe, verdandi-cdc.exe, sqlite3.dll,
                             frozen-limits.json> [--scenario scenario-mes-v1.json] [--reps 2] [--doses D0,D1,...]

On the primary of the MES source (mes_env.py up first). The collector streams the whole time (initial sync under its
budget first). Then blocks, one per dose, in the order of --doses and reversed for the second repetition (so a
drift over the run does not line up with the dose): each block starts the reconciler's source-only reads
(verdandi-cdc reconcile-source, account verdandi_reconcile) at the dose's budget, waits --settle-s, runs one cycle of
the scenario's load (verdandi-cdc mes-load: MES transactions, operator lookups and reports with its phases, latency
from the scheduled time), and stops the reconciler. D0 runs no reconciler; DU runs it unbudgeted
(VERDANDI_ALLOW_UNBUDGETED=1). Per block: latency quantiles per phase and kind, dropped requests, the rows the
reconciler read and the bytes the primary's container sent (the reconciler's reads leave over that interface).
D0 in both repetitions gives the block-to-block noise to read the other doses against.
"""
import argparse, json, os, subprocess, sys, threading, time
from pathlib import Path

os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
import vslice  # noqa: E402,F401
from vslice import Slice, cm  # noqa: E402
from v2_source_budget import tx_bytes  # noqa: E402

HERE = Path(__file__).resolve().parent
COLUMNS = ','.join([f'public.lot.{c}' for c in ('lot_id', 'product', 'line', 'started_at', 'state')] +
                   [f'public.inspection.{c}' for c in ('insp_id', 'lot_id', 'station', 'measured_at', 'value', 'result')] +
                   [f'public.defect.{c}' for c in ('defect_id', 'lot_id', 'station', 'code', 'qty')])
DOSES = {'D0': None, 'D1': 1000, 'D3': 3000, 'D10': 10000, 'DU': 0}  # rows/s; None: no reconciler, 0: unbudgeted


def reconciler(out, rate, port):
    env = dict(os.environ, VERDANDI_RECONCILE_CHUNK='1000', VERDANDI_RECONCILE_GAP_MS='1', VERDANDI_RECONCILE_TIMEOUT_MS='2000')
    for k in ('VERDANDI_CONTROL_URL', 'VERDANDI_RECONCILE_RATE', 'VERDANDI_ALLOW_UNBUDGETED'):
        env.pop(k, None)
    if rate:
        env['VERDANDI_RECONCILE_RATE'] = str(rate)
    else:
        env['VERDANDI_ALLOW_UNBUDGETED'] = '1'
    src = f'postgres://verdandi_reconcile:{cm.PW}@127.0.0.1:{port}/verdandimes?application_name=verdandi-reconcile'
    return subprocess.Popen([str(cm.BIN), 'reconcile-source', src, COLUMNS, 'primary'], stdout=(out / 'reconcile.jsonl').open('w'),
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


def block(s, scen, name, dose, rep, a):
    out = s.out / f'{rep}-{name}'
    out.mkdir(parents=True, exist_ok=True)
    rec = None
    if dose is not None:
        rec = reconciler(out, dose, s.engine.nodes['primary'])
    time.sleep(a.settle_s)
    prof = dict(scen['load'], dsn=f"postgres://postgres:{cm.PW}@127.0.0.1:{s.engine.nodes['primary']}/verdandimes"
                                  "?application_name=verdandi-test-mesload", seed=scen['load'].get('seed', 7) + rep, out=str(out / 'load'))
    (out / 'profile.json').write_text(json.dumps(prof, indent=1))
    samples, stop = [], threading.Event()

    def sample():
        while not stop.is_set():
            samples.append((time.time(), tx_bytes()))
            stop.wait(2)
    th = threading.Thread(target=sample, daemon=True)
    th.start()
    t0 = time.time()
    r = subprocess.run([str(cm.BIN), 'mes-load', str(out / 'profile.json')], capture_output=True, text=True)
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
    s.note('block', **{k: v for k, v in res.items() if k != 'latency'},
           write_p99={k: v.get('p99') for k, v in summ.items() if k.endswith('|write')})
    return res


def table(blocks, scen):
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
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--scenario', default=str(HERE / 'scenario-mes-v1.json'))
    ap.add_argument('--reps', type=int, default=2)
    ap.add_argument('--doses', default='D0,D1,D3,D10,DU')
    ap.add_argument('--settle-s', type=int, default=20)
    a = ap.parse_args()
    scen = json.loads(Path(a.scenario).read_text(encoding='utf-8'))
    s = Slice(a.out, a.bin_dir, 'vs_dose')
    names = a.doses.split(',')
    res = {'scenario': scen.get('name'), 'scenario_file': Path(a.scenario).name, 'doses': names, 'reps': a.reps,
           'source': s.source_counts()}
    s.note('source', counts=res['source'])
    s.reset()
    blocks = []
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started()
        for rep in range(a.reps):
            for name in (names if rep % 2 == 0 else names[::-1]):
                blocks.append(block(s, scen, name, DOSES[name], rep, a))
        res['catch_up'], res['catch_up_s'] = s.catch_up()
    finally:
        s.close()  # drops the slot
    res['blocks'] = blocks
    res['by_dose'] = table(blocks, scen)
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps({d: {k: v['p99'] for k, v in x['latency'].items()} for d, x in res['by_dose'].items()}, indent=1))


if __name__ == '__main__':
    main()
