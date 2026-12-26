"""Summarise a dry run per marker segment: request latency (timeouts censored at the timeout),
heartbeat lateness, end-to-end lag from the lag logs, and sampler coverage and source deltas.

  python analyze_dryrun.py RUN_DIR
"""
import csv, glob, gzip, json, os, sys


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def ms(ns):
    return None if ns is None else round(ns / 1e6, 2)


def main(d):
    cfg = json.load(open(f'{d}/load.json'))
    marks = [json.loads(l) for l in open(f'{d}/markers.jsonl')]
    marks = [m for m in marks if m['label'] not in ('start', 'end')] + [m for m in marks if m['label'] == 'end']
    bounds = [(m['label'], m['mono_ns'], n['mono_ns']) for m, n in zip(marks, marks[1:])]
    seg = lambda t: next((lab for lab, a, b in bounds if a <= t < b), None)

    reqs = list(csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')))
    hb = list(csv.DictReader(gzip.open(f'{d}/heartbeat.csv.gz', 'rt')))
    lag_end = {}
    # C2s replays C2's tokens without a source, so its sink times are not lag; reported separately.
    for p in sorted(p for p in glob.glob(f'{d}/lag-*.csv') if not p.endswith('-C2s.csv')):
        for row in csv.reader(open(p)):
            if len(row) == 2:
                lag_end.setdefault(row[0], int(row[1]))
    out = {}
    for lab, a, b in bounds:
        rs = [r for r in reqs if a <= int(r['sched_ns']) < b]
        lat = {'w': [], 'r': []}
        outcomes = {}
        lags, tokens = [], 0
        for r in rs:
            outcomes[r['outcome']] = outcomes.get(r['outcome'], 0) + 1
            if r['outcome'] == 'dropped':
                continue
            v = int(r['end_ns']) - int(r['sched_ns']) if r['outcome'] == 'ok' else cfg['timeout']
            lat[r['kind']].append(min(v, cfg['timeout']))
            if r['token'] and r['outcome'] == 'ok':
                tokens += 1
                if r['token'] in lag_end:
                    lags.append(lag_end[r['token']] - int(r['end_ns']))
        late = [int(h['late_us']) for h in hb if a <= int(h['expected_ns']) < b]
        out[lab] = {'seconds': round((b - a) / 1e9, 1), 'requests': len(rs), 'outcomes': outcomes,
                    'write_p50_ms': ms(pct(lat['w'], .5)), 'write_p99_ms': ms(pct(lat['w'], .99)),
                    'read_p99_ms': ms(pct(lat['r'], .99)), 'write_max_ms': ms(max(lat['w'], default=None)),
                    'hb_late_p99_ms': None if not late else round(pct(late, .99) / 1e3, 2),
                    'hb_late_max_ms': None if not late else round(max(late) / 1e3, 2),
                    'audit_tokens': tokens, 'lag_matched': len(lags),
                    'lag_p50_ms': ms(pct(lags, .5)), 'lag_p99_ms': ms(pct(lags, .99))}

    samples = [json.loads(l) for l in gzip.open(f'{d}/samples.jsonl.gz', 'rt')]
    gaps = [(b['mono_ns'] - a['mono_ns']) / 1e9 for a, b in zip(samples, samples[1:])]
    errors = sorted({f"{n}.{k}: {v['error'][:80]}" for s in samples for n in s if isinstance(s[n], dict) and n != 'cgroups'
                     for k, v in s.get(n, {}).items() if isinstance(v, dict)})
    slow = [s for s in samples if s['slow']]
    for lab, a, b in bounds:
        ss = [s for s in slow if a <= s['mono_ns'] < b]
        if len(ss) < 2:
            continue
        f, l = ss[0], ss[-1]
        dt = (l['mono_ns'] - f['mono_ns']) / 1e9
        cpu = lambda s, c: (s['cgroups'].get(c) or {}).get('cpuacct_usage_ns', -1)
        cores = {c: round((cpu(l, c) - cpu(f, c)) / dt / 1e9, 3) for c in sorted(l['cgroups'])
                 if cpu(l, c) >= 0 and cpu(f, c) >= 0}
        if not isinstance((l.get('primary') or {}).get('wal'), list):  # engine-specific details are PostgreSQL only here
            out[lab]['sampler'] = {'cpu_cores': cores}
            continue
        wal = lambda s: int(s['primary']['wal'][0]['wal_bytes'])
        retained = [r['retained_bytes'] or 0 for s in ss for n in ('primary', 'standby')
                    for r in (s[n]['slots'] if isinstance(s[n]['slots'], list) else []) if r['slot_type'] == 'logical']
        waits = {}
        for s in samples:
            if a <= s['mono_ns'] < b:
                for w in s['primary']['waits']:
                    if w['state'] == 'active' and w['backend_type'] == 'client backend':
                        k = f"{w['wait_event_type']}:{w['wait_event']}"
                        waits[k] = waits.get(k, 0) + w['n']
        out[lab]['sampler'] = {
            'wal_MBps': round((wal(l) - wal(f)) / dt / 1e6, 3),
            'cpu_cores': cores,
            'logical_retained_max_MB': round(max(retained) / 1e6, 2) if retained else None,
            'dead_tup_end': {t['relname']: t['n_dead_tup'] for t in l['primary']['tables']},
            'client_waits_top': sorted(waits.items(), key=lambda kv: -kv[1])[:5]}
    report = {'segments': out, 'samples': len(samples), 'sample_gap_max_s': round(max(gaps), 2) if gaps else None,
              'sampler_errors': errors, 'lag_rows': len(lag_end)}
    if os.path.exists(f'{d}/lag-C2s.csv'):
        # Replay fidelity: each token's sink-commit offset from the first one, C2s against C2.
        sham = {r[0]: int(r[1]) for r in csv.reader(open(f'{d}/lag-C2s.csv')) if len(r) == 2}
        orig = {r[0]: int(r[1]) for r in csv.reader(open(f'{d}/lag-C2.csv')) if len(r) == 2}
        both = sorted((orig[t], sham[t]) for t in sham if t in orig)
        if both:
            dev = [(s - both[0][1]) - (o - both[0][0]) for o, s in both]
            report['c2s_replay'] = {'tokens_replayed': len(sham), 'tokens_in_c2': len(orig), 'matched': len(both),
                                    'offset_dev_p50_ms': ms(pct(dev, .5)), 'offset_dev_p99_ms': ms(pct(dev, .99)),
                                    'offset_dev_max_ms': ms(max(dev)), 'offset_dev_min_ms': ms(min(dev))}
    print(json.dumps(report, indent=1, ensure_ascii=False))
    with open(f'{d}/summary.json', 'w') as f:
        json.dump(report, f, indent=1, ensure_ascii=False)


if __name__ == '__main__':
    main(sys.argv[1])
