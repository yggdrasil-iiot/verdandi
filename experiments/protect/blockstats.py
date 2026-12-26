"""Statistics of one pilot/main-test block over its measurement window, the span between the
harness markers 'measure' and 'stop' (plan v2.1 §2, §9).

Every scheduled request in the window is in the denominator. Timeouts, drops and incomplete
requests are counted at the timeout value in the latency percentiles (censored), never dropped.

  python blockstats.py BLOCK_DIR [BLOCK_DIR ...]
"""
import csv, glob, gzip, json, math, os, sys


def pct(xs, q):
    """Nearest-rank percentile on a sorted copy; None for an empty list."""
    if not xs:
        return None
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, math.ceil(q * len(xs)) - 1))]


def window(d):
    marks = [json.loads(l) for l in open(f'{d}/markers.jsonl')]
    by = {m['label']: m['mono_ns'] for m in marks}
    return by['measure'], by['stop']


HOST_OURS = {'vmmemWSL', 'vmmem', 'System Idle Process', 'python.exe', 'powershell.exe', 'claude.exe', 'Claude.exe',
             'com.docker.backend.exe', 'Docker Desktop.exe', 'wslservice.exe', 'wslhost.exe', 'docker.exe'}
HOST_FOREIGN_LIMIT = 0.5  # [제안값] host cores outside the WSL VM during a valid block


HOST_COVERAGE = 0.8  # [v3.1] share of the window's 5 s probe intervals that must be present
SLOW_PERIOD_S = 5  # sampler slow period (protect_env.sampler_start 'period')


def host(d):
    """Host state over the measurement window from host_probe.py (run_dir/host.jsonl, wall clock).
    A block is host_ok when it ran on AC power, the probe covered at least HOST_COVERAGE of the window,
    and foreign host work (all processes except the WSL VM, the harness and the agent) averaged at
    most HOST_FOREIGN_LIMIT cores. Records from the earlier probe (top eight processes only) fall
    back to that sum."""
    p, up = None, os.path.dirname(d)
    for _ in range(3):  # the probe writes host.jsonl at the run root; blocks sit one or two levels below
        if os.path.exists(os.path.join(up, 'host.jsonl')):
            p = os.path.join(up, 'host.jsonl')
            break
        up = os.path.dirname(up)
    if p is None:
        return None
    marks = {m['label']: m['realtime_ns'] for m in (json.loads(l) for l in open(f'{d}/markers.jsonl')) if 'realtime_ns' in m}
    a, b = marks['measure'] / 1e6, marks['stop'] / 1e6
    allrecs = [json.loads(l) for l in open(p)]
    if not any('cores' in r for r in allrecs):
        return host_legacy(allrecs, a, b)
    # Each record covers (t - interval, t]. Weight = overlap of that interval with the window (v3.3 §2.4),
    # so the first and last partly overlapping intervals count by their overlapping share.
    recs = []
    for r in allrecs:
        if 'cores' not in r:
            continue
        t1 = r['host']['t_ms']
        t0 = t1 - 1000 * r.get('interval_s', 5.0)
        w = max(0.0, min(t1, b) - max(t0, a)) / 1000
        if w > 0:
            recs.append((r, w))
    if not recs:
        return {'samples': 0, 'host_ok': False}
    wsum = sum(w for _, w in recs)
    wmean = lambda f: sum(f(r) * w for r, w in recs) / wsum
    coverage = wsum / max(1e-9, (b - a) / 1000)
    fmean = wmean(lambda r: r['cores'].get('foreign', 0.0))
    perf = [(r['host']['perf_pct'], w) for r, w in recs if r['host'].get('perf_pct') is not None]
    free = [r['host']['disk_free_bytes'] for r, _ in recs if r['host'].get('disk_free_bytes') is not None]
    ac = all(r['host'].get('battery_status') == 2 for r, _ in recs)
    top = {}
    for r, w in recs:
        for n, c in r.get('foreign_top', []):
            top[n] = top.get(n, 0) + c * w
    # Unrounded values: verdicts and sensitivity rules compare these, never rounded copies (review round 5).
    return {'samples': len(recs), 'coverage': coverage, 'ac': ac,
            'perf_pct_min': min((x for x, _ in perf), default=None),
            'perf_pct_mean': sum(x * w for x, w in perf) / sum(w for _, w in perf) if perf else None,
            'foreign_cores_mean': fmean, 'foreign_cores_max': max(r['cores'].get('foreign', 0.0) for r, _ in recs),
            'agent_cores_mean': wmean(lambda r: r['cores'].get('agent', 0.0)),
            'foreign_top': {n: round(c / wsum, 3) for n, c in sorted(top.items(), key=lambda kv: -kv[1])[:5]},
            'disk_free_bytes_min': min(free) if free else None,
            'host_ok': ac and fmean <= HOST_FOREIGN_LIMIT and coverage >= HOST_COVERAGE}


def host_legacy(allrecs, a, b):
    """Pilot-era probe records (top eight processes over a fixed 5 s): kept for re-reading old runs."""
    recs = [r for r in allrecs if a <= r['host']['t_ms'] <= b]
    if not recs:
        return {'samples': 0, 'host_ok': False}
    foreign = [sum(c for n, c in r.get('top_cpu_s', []) if n not in HOST_OURS) / 5 for r in recs if 'top_cpu_s' in r]
    fmean = sum(foreign) / len(foreign) if foreign else None
    perf = [r['host']['perf_pct'] for r in recs if r['host'].get('perf_pct') is not None]
    ac = all(r['host'].get('battery_status') == 2 for r in recs)
    coverage = 5.0 * len(foreign) / max(1e-9, (b - a) / 1000)
    return {'samples': len(recs), 'coverage': coverage, 'ac': ac, 'perf_pct_min': min(perf, default=None),
            'perf_pct_mean': sum(perf) / len(perf) if perf else None, 'foreign_cores_mean': fmean,
            'foreign_cores_max': max(foreign) if foreign else None, 'agent_cores_mean': None, 'disk_free_bytes_min': None,
            'host_ok': ac and fmean is not None and fmean <= HOST_FOREIGN_LIMIT and coverage >= HOST_COVERAGE}


def requests(d, a, b, timeout):
    out = {'w': [], 'r': []}
    outcomes = {'w': {}, 'r': {}}
    tokens = {}
    rows = []
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        s = int(r['sched_ns'])
        if not a <= s < b:
            continue
        k = r['kind']
        outcomes[k][r['outcome']] = outcomes[k].get(r['outcome'], 0) + 1
        if r['outcome'] == 'ok':
            out[k].append(min(int(r['end_ns']) - s, timeout))
            if k == 'w':
                rows.append(int(r['rows']))
                if r['token']:
                    tokens[r['token']] = int(r['end_ns'])
        else:
            out[k].append(timeout)  # censored at the timeout (plan v2.1 §2)
    return out, outcomes, tokens, rows


def lag(d, tokens):
    ends = {}
    for p in sorted(glob.glob(f'{d}/lag-*.csv')):
        if p.endswith('-C2s.csv'):
            continue  # a sham replays another block's tokens
        for row in csv.reader(open(p)):
            if len(row) == 2:
                ends.setdefault(row[0], int(row[1]))
    if not ends:
        return [], None  # no collector in this block
    v = [ends[t] - e for t, e in tokens.items() if t in ends]
    return v, len(tokens) - len(v)


def samples(d, a, b):
    p = f'{d}/samples.jsonl.gz'
    if not os.path.exists(p):
        return None
    ss = [s for s in (json.loads(l) for l in gzip.open(p, 'rt')) if a <= s['mono_ns'] <= b]
    slow = [s for s in ss if s['slow']]
    if len(slow) < 2:
        return {'samples': len(ss)}
    f, l = slow[0], slow[-1]
    dt = (l['mono_ns'] - f['mono_ns']) / 1e9
    cpu = lambda s, c: (s['cgroups'].get(c) or {}).get('cpuacct_usage_ns', -1)
    res = {'samples': len(ss), 'gap_max_s': max((y['mono_ns'] - x['mono_ns']) / 1e9 for x, y in zip(ss, ss[1:])),  # unrounded
           'errors': sum(1 for s in ss for n, v in s.items() if isinstance(v, dict) and n != 'cgroups'
                         for q in v.values() if isinstance(q, dict) and 'error' in q),
           'cpu_cores': {c: round((cpu(l, c) - cpu(f, c)) / dt / 1e9, 3) for c in sorted(l['cgroups'])
                         if cpu(l, c) >= 0 and cpu(f, c) >= 0},
           'throttled_ns': {c: (l['cgroups'][c].get('cpu_stat') or {}).get('throttled_time', 0)
                                - ((f['cgroups'].get(c) or {}).get('cpu_stat') or {}).get('throttled_time', 0)
                            for c in l['cgroups']}}
    disk = lambda s: {x['dev']: x for x in (s.get('vm_diskstats') or [])}
    df, dl = disk(f), disk(l)
    if dl:
        res['disk'] = {dev: {'write_MBps': round((x['sectors_written'] - df[dev]['sectors_written']) * 512 / dt / 1e6, 3),
                             'w_await_ms': round((x['write_ms'] - df[dev]['write_ms']) / max(1, x['writes'] - df[dev]['writes']), 3)}
                       for dev, x in dl.items() if dev in df and x['writes'] > df[dev]['writes']}
    # PostgreSQL resource evidence, from every usable sample: one failed query at the window's end must
    # not drop the rest (review round 6). Null values are unknown, never zero.
    if any('waldir' in (smp.get('primary') or {}) for smp in slow):
        ok = lambda smp, node, q: isinstance((smp.get(node) or {}).get(q), list) and bool(smp[node][q])
        val = lambda smp, node: smp[node]['waldir'][0].get('bytes') if ok(smp, node, 'waldir') else None
        slot_vals = lambda smp, n: [r['retained_bytes'] for r in ((smp.get(n) or {}).get('slots')
                                                                  if isinstance((smp.get(n) or {}).get('slots'), list) else [])
                                    if r.get('slot_type') == 'logical' and r.get('retained_bytes') is not None]
        retained = [v for smp in slow for n in ('primary', 'standby') for v in slot_vals(smp, n)]
        wal_b = lambda node: [v for v in (val(smp, node) for smp in slow) if v is not None]
        # Usable observations per query over the slow samples the window should hold (one per 5 s),
        # and how far the first and last sample sit inside 'measure'..'stop' (v3.4 §6.1). A retained-WAL
        # observation is a sample with a logical slot row whose retained_bytes is not null.
        expected = max(1, int((b - a) / 1e9 // SLOW_PERIOD_S))
        res['raw'] = {  # bytes, unrounded: resource verdicts use these (v3.4 §6.3)
            'primary_waldir_bytes_max': max(wal_b('primary'), default=None),
            'standby_waldir_bytes_max': max(wal_b('standby'), default=None),
            'logical_retained_bytes_max': max(retained) if retained else None,
            'boundary_gap_s': max(f['mono_ns'] - a, b - l['mono_ns']) / 1e9,
            'obs': {'primary_waldir': min(1.0, len(wal_b('primary')) / expected),
                    'standby_waldir': min(1.0, len(wal_b('standby')) / expected),
                    **{f'{n}_retained': min(1.0, sum(1 for smp in slow if slot_vals(smp, n)) / expected)
                       for n in ('primary', 'standby')}}}
        mb = lambda v, k=1: None if v is None else round(v / 1e6, k)
        try:
            wal_rate = (int(l['primary']['wal'][0]['wal_bytes']) - int(f['primary']['wal'][0]['wal_bytes'])) / dt / 1e6
        except (KeyError, IndexError, TypeError, ValueError):
            wal_rate = None  # optional diagnostic: needs both window-end samples
        try:
            ck = lambda smp: smp['primary']['bgwriter'][0]['checkpoints_timed'] + smp['primary']['bgwriter'][0]['checkpoints_req']
            checkpoints = ck(l) - ck(f)
        except (KeyError, IndexError, TypeError, ValueError):
            checkpoints = None
        tables = (l.get('primary') or {}).get('tables')
        res['pg'] = {'wal_MBps': None if wal_rate is None else round(wal_rate, 3), 'checkpoints': checkpoints,
                     'waldir_MB_max': mb(res['raw']['primary_waldir_bytes_max']),
                     'standby_waldir_MB_max': mb(res['raw']['standby_waldir_bytes_max']),
                     'logical_retained_MB_max': mb(res['raw']['logical_retained_bytes_max'], 2),
                     'dead_tup_end': {t['relname']: t['n_dead_tup'] for t in tables} if isinstance(tables, list) else None}
    return res


def schedule_check(d, a, b, rate):
    """Requests scheduled in the window vs rate x window length (v3.3 §6.1), and whether the request
    log holds every id from 1 to the number the load generator allocated (its 'allocated' marker), so
    a lost tail is detected as well as a gap."""
    ids, in_window = [], 0
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        ids.append(int(r['id']))
        if a <= int(r['sched_ns']) < b:
            in_window += 1
    alloc = next((m.get('requests') for m in map(json.loads, open(f'{d}/markers.jsonl')) if m['label'] == 'allocated'), None)
    expected = rate * (b - a) / 1e9
    return {'scheduled': in_window, 'expected': round(expected, 1), 'allocated': alloc,
            'scheduled_ok': abs(in_window - expected) <= 0.001 * expected,
            'ids_complete': alloc is not None and len(ids) == alloc and len(set(ids)) == alloc and max(ids, default=0) == alloc}


def summarize(d):
    meta = json.load(open(f'{d}/block.json'))
    timeout = meta['load']['timeout']
    a, b = window(d)
    lat, outcomes, tokens, rows = requests(d, a, b, timeout)
    lags, unmatched = lag(d, tokens)
    late = [int(h['late_us']) for h in csv.DictReader(gzip.open(f'{d}/heartbeat.csv.gz', 'rt')) if a <= int(h['expected_ns']) < b]
    ms = lambda v: None if v is None else round(v / 1e6, 3)
    n_w = sum(outcomes['w'].values())
    res = {'block': os.path.basename(d), 'condition': meta['condition'], 'rate': meta['load']['rate'],
           'window_s': round((b - a) / 1e9, 1),
           'writes': n_w, 'reads': sum(outcomes['r'].values()), 'outcomes_w': outcomes['w'], 'outcomes_r': outcomes['r'],
           'write_p50_ms': ms(pct(lat['w'], .5)), 'write_p90_ms': ms(pct(lat['w'], .9)), 'write_p95_ms': ms(pct(lat['w'], .95)),
           'write_p99_ms': ms(pct(lat['w'], .99)), 'write_max_ms': ms(max(lat['w'], default=None)),
           'read_p50_ms': ms(pct(lat['r'], .5)), 'read_p99_ms': ms(pct(lat['r'], .99)),
           'write_fail_rate': round(1 - outcomes['w'].get('ok', 0) / n_w, 6) if n_w else None,
           'rows_per_write_mean': round(sum(rows) / len(rows), 3) if rows else None,
           'hb_late_p99_ms': None if not late else round(pct(late, .99) / 1e3, 3),
           'hb_late_max_ms': None if not late else round(max(late) / 1e3, 3),
           'hb_late_over_ms': {t: sum(1 for x in late if x > t * 1000) for t in (5, 20, 50, 100, 1000)},
           'lag_p50_ms': ms(pct(lags, .5)), 'lag_p99_ms': ms(pct(lags, .99)), 'lag_unmatched': unmatched,
           'sampler': samples(d, a, b), 'host': host(d), 'schedule': schedule_check(d, a, b, meta['load']['rate'])}
    for k in ('w', 'r'):  # deadline-exceed counts for plan v2.1 §2 / P11
        res[f'{k}_over_ms'] = {t: sum(1 for x in lat[k] if x > t * 1e6) for t in (50, 100, 250, 500, 1000)}
    return res


if __name__ == '__main__':
    for d in sys.argv[1:]:
        print(json.dumps(summarize(d), ensure_ascii=False))
