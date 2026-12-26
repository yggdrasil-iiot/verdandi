"""Post-hoc descriptive panel of the registered reconciler comparison (docs/PROTECTION-RECONCILE-RESULT-PG-20261111.md).
Not part of the registered analysis (analyze_reconcile.py, analysis.json): no verdict, and nothing here changes one.
Written after the result, to locate the p99 increase of C2DR in the data the campaign already collected.

  python analyze_reconcile_mechanism.py OUT.json SCHEDULE.json RUN_DIR [RUN_DIR ...]

Uses the same analysed blocks as analyze_reconcile.py (analyze_main.load_units) and, per block over the window
'measure'..'stop':
- mechanism: primary cgroup CPU, client-backend relation I/O of pg_stat_io (reads, evictions, writes),
  pg_stat_bgwriter (buffers_backend, buffers_clean, maxwritten_clean, buffers_checkpoint), WAL bytes, and the
  write await of the busiest VM disk, all as differences of the first and last slow sample;
- latency: write p50/p99/p99.9 with the v3.5 censoring (blockstats.requests), and for C2DR the writes scheduled
  during a chunk read ([utc - read_ms, utc] of each reconcile_chunk event) and outside one (split further into the
  200 ms after a read and the rest; at the registered gap of 200 ms the rest is a few hundred writes).
Paired per-unit differences get the Hodges-Lehmann estimate and 95% interval of analyze_main.hl, descriptively.
"""
import bisect, csv, gzip, json, os, sys

import analyze_main as am
import analyze_dbz as ad  # noqa: F401  installs the C2D/C2DR -> C2 validity mapping
import blockstats as bs
import main_test as mt
import reconcile_protect as rp

CONDS = ('C1', 'C2D', 'C2DR')
AFTER_NS = 200_000_000  # writes scheduled up to 200 ms after a chunk read ends
BG = ('buffers_backend', 'buffers_clean', 'maxwritten_clean', 'buffers_checkpoint')
IO = ('reads', 'evictions', 'writes', 'hits')


def window_realtime(d):
    """(measure, stop) in mono ns and the mono -> realtime offset of the block's markers."""
    marks = {m['label']: m for m in map(json.loads, open(f'{d}/markers.jsonl'))}
    return marks['measure']['mono_ns'], marks['stop']['mono_ns'], marks['measure']['realtime_ns'] - marks['measure']['mono_ns']


def writes(d, a, b, timeout):
    """(sched_ns, latency_ns) of every write scheduled in the window; failures censored at the timeout as in
    blockstats.requests."""
    out = []
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        s = int(r['sched_ns'])
        if r['kind'] != 'w' or not a <= s < b:
            continue
        out.append((s, min(int(r['end_ns']) - s, timeout) if r['outcome'] == 'ok' else timeout))
    out.sort()
    return out


def chunk_intervals(d, offset):
    """[start, end] in mono ns of every chunk read in reconciler.log (event utc is realtime ns)."""
    p = f'{d}/reconciler.log'
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, errors='replace'):
        if not line.startswith('{'):
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('type') == 'reconcile_chunk':
            end = e['utc'] - offset
            out.append((end - e['read_ms'] * 1_000_000, end))
    out.sort()
    return out


def classify(ws, chunks, after_ns=AFTER_NS):
    """Splits (sched, latency) pairs into those scheduled during a chunk read, within after_ns after one, and the rest."""
    starts = [c[0] for c in chunks]
    during, after, other = [], [], []
    for t, lat in ws:
        i = bisect.bisect_right(starts, t) - 1
        if i >= 0 and t <= chunks[i][1]:
            during.append(lat)
        elif i >= 0 and t <= chunks[i][1] + after_ns:
            after.append(lat)
        else:
            other.append(lat)
    return during, after, other


def duty(chunks, a, b):
    return sum(min(e, b) - max(s, a) for s, e in chunks if e > a and s < b) / (b - a)


def ms(v):
    return None if v is None else round(v / 1e6, 3)


def mechanism(d, a, b):
    ss = [s for s in map(json.loads, gzip.open(f'{d}/samples.jsonl.gz', 'rt')) if s.get('slow') and a <= s['mono_ns'] <= b]
    if len(ss) < 2:
        return None
    f, l = ss[0], ss[-1]
    dt = (l['mono_ns'] - f['mono_ns']) / 1e9
    cpu = lambda s: s['cgroups']['primary']['cpuacct_usage_ns']
    io = lambda s: {r['context']: r for r in s['primary']['io'] if r['backend_type'] == 'client backend' and r['object'] == 'relation'}
    i0, i1 = io(f), io(l)
    normal = {k: (i1['normal'].get(k) or 0) - (i0['normal'].get(k) or 0) for k in IO}
    bg = {k: l['primary']['bgwriter'][0][k] - f['primary']['bgwriter'][0][k] for k in BG}
    disk = bs.samples(d, a, b).get('disk') or {}
    busy = max(disk.items(), key=lambda kv: kv[1]['write_MBps'], default=(None, {}))
    return {'seconds': round(dt, 1), 'primary_cores': round((cpu(l) - cpu(f)) / dt / 1e9, 3),
            **{f'backend_{k}': v for k, v in normal.items()}, **{f'bgwriter_{k}': v for k, v in bg.items()},
            'wal_MB': round((int(l['primary']['wal'][0]['wal_bytes']) - int(f['primary']['wal'][0]['wal_bytes'])) / 1e6, 1),
            'disk': busy[0], 'disk_write_MBps': busy[1].get('write_MBps'), 'disk_w_await_ms': busy[1].get('w_await_ms')}


def latency(d, a, b, timeout):
    ws = writes(d, a, b, timeout)
    lat = [x for _, x in ws]
    res = {'writes': len(ws), 'p50_ms': ms(bs.pct(lat, .5)), 'p99_ms': ms(bs.pct(lat, .99)), 'p999_ms': ms(bs.pct(lat, .999))}
    chunks = [c for c in chunk_intervals(d, window_realtime(d)[2]) if c[1] > a and c[0] < b]
    if chunks:
        during, after, other = classify(ws, chunks)
        top = bs.pct(lat, .99)
        res |= {'chunks': len(chunks), 'duty': round(duty(chunks, a, b), 4),
                'during': {'n': len(during), 'p50_ms': ms(bs.pct(during, .5)), 'p99_ms': ms(bs.pct(during, .99))},
                'after_200ms': {'n': len(after), 'p50_ms': ms(bs.pct(after, .5)), 'p99_ms': ms(bs.pct(after, .99))},
                'other': {'n': len(other), 'p50_ms': ms(bs.pct(other, .5)), 'p99_ms': ms(bs.pct(other, .99))},
                'outside': {'n': len(after) + len(other), 'p50_ms': ms(bs.pct(after + other, .5)),
                            'p99_ms': ms(bs.pct(after + other, .99))},
                'top1pct_share_during': round(sum(1 for x in during if x >= top) / max(1, sum(1 for x in lat if x >= top)), 3)}
    return res


def block(d):
    a, b, _ = window_realtime(d)
    timeout = json.load(open(f'{d}/block.json'))['load']['timeout']
    return {'mechanism': mechanism(d, a, b), 'latency': latency(d, a, b, timeout)}


def get(row, path):
    for k in path.split('.'):
        row = (row or {}).get(k)
    return row


def spread(xs):
    xs = sorted(x for x in xs if x is not None)
    return {'n': len(xs), 'median': xs[len(xs) // 2] if xs else None, 'min': xs[0] if xs else None, 'max': xs[-1] if xs else None}


def paired(per_unit, a_cond, a_path, b_cond, b_path):
    d = [get(u[b_cond], b_path) - get(u[a_cond], a_path) for u in per_unit.values()
         if get(u.get(b_cond), b_path) is not None and get(u.get(a_cond), a_path) is not None]
    est, lo, hi = am.hl(d)
    r = lambda v: None if v is None else round(v, 3)
    return {'n': len(d), 'hl': r(est), 'ci95': [r(lo), r(hi)], 'min': r(min(d, default=None)), 'max': r(max(d, default=None))}


def main(out, schedule_path, roots):
    sched = json.load(open(schedule_path))
    if mt.canonical_hash(sched) != rp.FROZEN_SCHEDULE_HASH:
        sys.exit('schedule is not the frozen one')
    units, _ = am.load_units(roots, sched)
    per_unit = {uid: {b['condition']: block(b['dir']) | {'dir': b['dir']} for b in bl if b['condition'] in CONDS}
                for uid, bl in sorted(units.items())}
    mech_keys = ['primary_cores'] + [f'backend_{k}' for k in IO] + [f'bgwriter_{k}' for k in BG] + \
                ['wal_MB', 'disk_write_MBps', 'disk_w_await_ms']
    by_cond = {c: {k: spread(get(u.get(c), f'mechanism.{k}') for u in per_unit.values()) for k in mech_keys}
               for c in CONDS}
    lat_cond = {c: {k: spread(get(u.get(c), f'latency.{k}') for u in per_unit.values()) for k in ('p50_ms', 'p99_ms', 'p999_ms')}
                for c in CONDS}
    aligned = {k: spread(get(u.get('C2DR'), f'latency.{k}') for u in per_unit.values())
               for k in ('duty', 'chunks', 'during.n', 'during.p50_ms', 'during.p99_ms', 'after_200ms.p99_ms',
                         'other.n', 'outside.n', 'outside.p50_ms', 'outside.p99_ms', 'top1pct_share_during')}
    pairs = {'C2DR-C1 p99.9': paired(per_unit, 'C1', 'latency.p999_ms', 'C2DR', 'latency.p999_ms'),
             'C2DR during-chunk p99 - C1 p99': paired(per_unit, 'C1', 'latency.p99_ms', 'C2DR', 'latency.during.p99_ms'),
             'C2DR outside-chunk p99 - C1 p99': paired(per_unit, 'C1', 'latency.p99_ms', 'C2DR', 'latency.outside.p99_ms'),
             'C2DR during-chunk p50 - C1 p50': paired(per_unit, 'C1', 'latency.p50_ms', 'C2DR', 'latency.during.p50_ms'),
             'C2DR outside-chunk p50 - C1 p50': paired(per_unit, 'C1', 'latency.p50_ms', 'C2DR', 'latency.outside.p50_ms'),
             **{f'C2DR-C1 {k}': paired(per_unit, 'C1', f'mechanism.{k}', 'C2DR', f'mechanism.{k}') for k in mech_keys}}
    report = {'mode': 'post-hoc descriptive, not registered; no verdict', 'units': len(per_unit),
              'mechanism_by_condition': by_cond, 'latency_by_condition': lat_cond, 'chunk_aligned_C2DR': aligned,
              'paired': pairs, 'per_unit': per_unit}
    with open(out, 'w') as f:
        json.dump(report, f, indent=1, default=str)
    print(json.dumps({'units': len(per_unit), 'paired': pairs, 'chunk_aligned_C2DR': aligned}, indent=1, default=str))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
