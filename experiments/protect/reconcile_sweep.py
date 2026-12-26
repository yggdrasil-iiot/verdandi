"""Unregistered shakedown sweep of the reconciler's read-rate budget (docs/PROTECTION-RECONCILE-RESULT-PG-20261111.md
§7, follow-up 1): for each setting one C1 block and one C2DR block through reconcile_protect.py shakedown, then a
summary of block write latency p99 and the reconciler's read facts. Single blocks on the primary at 400 tx/s:
for narrowing the candidates only, no verdict.

  python reconcile_sweep.py OUT_DIR [--only S1,S2]

Settings are passed to the reconciler through VERDANDI_PROT_RECONCILE_ENV. VERDANDI_RECONCILE_GAP_MS cannot be 0
(reconcileSettings keeps positive values only), so a budgeted setting uses 1 ms and lets the rate pace the reads.
"""
import json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = 'D:/Eidos-Reference-Archive/working/runtime/protect'
SETTINGS = {  # [제안값] candidates for narrowing
    'S1': {'VERDANDI_RECONCILE_RATE': '1000', 'VERDANDI_RECONCILE_CHUNK': '1000'},
    'S2': {'VERDANDI_RECONCILE_RATE': '3000', 'VERDANDI_RECONCILE_CHUNK': '1000'},
    'S3': {'VERDANDI_RECONCILE_RATE': '10000', 'VERDANDI_RECONCILE_CHUNK': '1000'},
    'S4': {'VERDANDI_RECONCILE_RATE': '3000', 'VERDANDI_RECONCILE_CHUNK': '5000'},
}
COMMON = {'VERDANDI_RECONCILE_GAP_MS': '1', 'VERDANDI_RECONCILE_TIMEOUT_MS': '2000'}


def log(out, **kv):
    kv['utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    with open(os.path.join(out, 'sweep.jsonl'), 'a') as f:
        f.write(json.dumps(kv) + '\n')
    print(json.dumps(kv), flush=True)


def block(d, name):
    for sub in sorted(os.listdir(d)):
        if sub.endswith('-' + name) and os.path.isdir(os.path.join(d, sub)):
            p = os.path.join(d, sub)
            s = json.load(open(os.path.join(p, 'summary.json'))) if os.path.exists(os.path.join(p, 'summary.json')) else {}
            b = json.load(open(os.path.join(p, 'block.json'))) if os.path.exists(os.path.join(p, 'block.json')) else {}
            return s, b
    return {}, {}


def summarize(out, names):
    rows = []
    for n in names:
        d = os.path.join(out, n, 'K-R-try0')
        if not os.path.isdir(d):
            rows.append({'setting': n, 'missing': True})
            continue
        c1, _ = block(d, 'C1')
        c2, b2 = block(d, 'C2DR')
        r = b2.get('reconciler', {})
        p1, p2 = c1.get('write_p99_ms'), c2.get('write_p99_ms')
        rows.append({'setting': n, **SETTINGS[n], 'C1_write_p99_ms': p1, 'C2DR_write_p99_ms': p2,
                     'diff_p99_ms': round(p2 - p1, 3) if p1 is not None and p2 is not None else None,
                     'C1_write_p50_ms': c1.get('write_p50_ms'), 'C2DR_write_p50_ms': c2.get('write_p50_ms'),
                     'rows_in_window': r.get('rows_in_window'), 'rows_per_s': round(r['rows_in_window'] / 600, 1) if r.get('rows_in_window') else None,
                     'chunks_in_window': r.get('chunks_in_window'), 'read_ms_p50': r.get('read_ms_p50'),
                     'read_ms_max': r.get('read_ms_max'), 'retries': r.get('retries'), 'stalls': r.get('stalls'),
                     'statement_check_ok': (r.get('statement_check') or {}).get('ok')})
    json.dump(rows, open(os.path.join(out, 'sweep-summary.json'), 'w'), indent=1)
    return rows


def main():
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    names = sys.argv[sys.argv.index('--only') + 1].split(',') if '--only' in sys.argv else list(SETTINGS)
    binp = f'{RUNTIME}/reconcile/verdandi-cdc'
    if os.path.exists(binp) and not os.path.exists(binp + '.before-sweep'):
        shutil.copy2(binp, binp + '.before-sweep')  # the binary of the registered run stays available
    r = subprocess.run([sys.executable, 'reconcile_protect.py', 'install'], cwd=HERE, capture_output=True, text=True)
    log(out, step='install', rc=r.returncode, output=(r.stdout + r.stderr)[-500:])
    if r.returncode:
        sys.exit(1)
    for n in names:
        env = dict(os.environ, VERDANDI_PROT_RECONCILE_ENV=json.dumps({**COMMON, **SETTINGS[n]}))
        log(out, step='setting_start', setting=n, settings={**COMMON, **SETTINGS[n]})
        with open(os.path.join(out, f'{n}.log'), 'w', encoding='utf-8') as f:
            r = subprocess.run([sys.executable, 'reconcile_protect.py', 'shakedown', os.path.join(out, n), 'C1,C2DR'],
                               cwd=HERE, stdout=f, stderr=subprocess.STDOUT, text=True, env=env)
        log(out, step='setting_done', setting=n, rc=r.returncode)
        if r.returncode:
            break
    for row in summarize(out, names):
        log(out, step='summary', **row)


if __name__ == '__main__':
    main()
