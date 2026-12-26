"""P5 (plan v2.1 §10): periodic phenomena, warm-up and washout in one long block.

Per minute of the block: write p50/p95/p99 (censored), request count, lag p50/p99 when a
collector ran; and from the sampler the times of checkpoints, autovacuum runs on cdc_src, and
the WAL directory size, so the block length can be chosen to contain several cycles.

  python analyze_p5.py BLOCK_DIR
"""
import csv, gzip, json, sys

from blockstats import pct


def main(d):
    meta = json.load(open(f'{d}/block.json'))
    timeout = meta['load']['timeout']
    marks = {json.loads(l)['label']: json.loads(l)['mono_ns'] for l in open(f'{d}/markers.jsonl')}
    t0 = marks['measure']
    minute = lambda t: int((t - t0) // 60_000_000_000)
    lat, end = {}, {}
    for r in csv.DictReader(gzip.open(f'{d}/requests.csv.gz', 'rt')):
        if r['kind'] != 'w':
            continue
        s = int(r['sched_ns'])
        if s < t0 or s >= marks['stop']:
            continue
        v = min(int(r['end_ns']) - s, timeout) if r['outcome'] == 'ok' else timeout
        lat.setdefault(minute(s), []).append(v)
        if r['outcome'] == 'ok' and r['token']:
            end[r['token']] = int(r['end_ns'])
    lag = {}
    try:
        for tok, ns in csv.reader(open(f'{d}/lag-C2.csv')):
            if tok in end:
                lag.setdefault(minute(end[tok]), []).append(int(ns) - end[tok])
    except FileNotFoundError:
        pass
    ss = [s for s in (json.loads(l) for l in gzip.open(f'{d}/samples.jsonl.gz', 'rt')) if s['slow']]
    events = []
    prev = None
    for s in ss:
        p = s['primary']
        cp = p['bgwriter'][0]['checkpoints_timed'] + p['bgwriter'][0]['checkpoints_req']
        av = {t['relname']: t['autovacuum_count'] for t in p['tables']}
        if prev:
            if cp > prev[0]:
                events.append((minute(s['mono_ns']), 'checkpoint'))
            for rel, n in av.items():
                if n > prev[1].get(rel, 0):
                    events.append((minute(s['mono_ns']), f'autovacuum {rel}'))
        prev = (cp, av)
    waldir = {}
    for s in ss:
        waldir.setdefault(minute(s['mono_ns']), []).append(s['primary']['waldir'][0]['bytes'] / 1e6)
    ms = lambda v: None if v is None else round(v / 1e6, 2)
    print(f"{'min':>4} {'n':>6} {'p50':>7} {'p95':>8} {'p99':>8} {'lag50':>8} {'lag99':>9} {'walMB':>7}  events")
    for m in sorted(lat):
        ev = ', '.join(e for mm, e in events if mm == m)
        lg = lag.get(m, [])
        wd = waldir.get(m, [0])
        print(f"{m:>4} {len(lat[m]):>6} {ms(pct(lat[m], .5)):>7} {ms(pct(lat[m], .95)):>8} {ms(pct(lat[m], .99)):>8} "
              f"{str(ms(pct(lg, .5))):>8} {str(ms(pct(lg, .99))):>9} {max(wd):>7.0f}  {ev}")


if __name__ == '__main__':
    main(sys.argv[1])
