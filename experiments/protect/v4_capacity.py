"""C0 capacity ramp of one engine, the first step of the v4 pilot (plan v4 draft §5), with the method of
the PostgreSQL pilot P3 (pilot.py p3): one discarded 100/s block, two 100/s base blocks, then
increasing open-loop rates. A step is within capacity when every write succeeded and write p95 is at
most twice the base p95 (the mean of the two base blocks). The sustainable capacity is the last
step within capacity; the ramp stops after two consecutive steps over it. The test load of the
engine is half the capacity, rounded down to a multiple of 50 (PostgreSQL: 800/s -> 400/s).

A base block or step whose host check failed (host_ok false: other programs on the PC, battery, or
too few probe samples) is not judged: it runs again, up to MAX_TRIES times in all, and the ramp stops
without a capacity if it still fails. Other programs make writes slower, so judging such a step would
understate the capacity. The self-test (VERDANDI_SHORT=1) records host_ok but does not re-run.

  python v4_capacity.py ENGINE RUN [RATE,RATE,...]

Blocks are ordinary v4 C0 blocks (warm-up 30 s, window 120 s) under the host probe and preflight.
"""
import json, os, sys

import protect_env as pe
import v4_runner as vr

WARMUP_S, WINDOW_S = 30, 120
RATES = (200, 300, 400, 600, 800, 1200, 1600)
MAX_TRIES = 3  # attempts per base block or step whose host check failed


class HostNotClean(Exception):
    pass


def ramp(engine, root, rates, flags):
    os.makedirs(root, exist_ok=True)
    strict = not flags.get('short')
    steps, retries = [], []

    def block(name, rate, seed, judged=True):
        for t in range(MAX_TRIES if judged and strict else 1):
            meta, s = vr.run_block(engine, f'{root}/{name}' + (f'-try{t}' if t else ''), 'C0', rate, seed, WARMUP_S, WINDOW_S)
            if not judged or not strict or (s.get('host') or {}).get('host_ok'):
                return s
            retries.append({'block': name, 'rate': rate, 'try': t, 'host': s.get('host')})
            pe.event(action='capacity_host_retry', engine=engine, block=name, rate=rate, attempt=t)
        raise HostNotClean(f'{name} ({rate}/s): host check failed in {MAX_TRIES} attempts')

    over, capacity, aborted, base, bases = 0, None, None, None, []
    try:
        block('warm', 100, 399, judged=False)
        bases = [block(f'base{i}', 100, 390 + i)['write_p95_ms'] for i in range(2)]
        base = sum(bases) / len(bases)
        for i, rate in enumerate(rates):
            s = block(f'{i}-r{rate}', rate, 300 + i)
            ok = s['write_fail_rate'] == 0 and s['write_p95_ms'] <= 2 * base and bool((s.get('schedule') or {}).get('scheduled_ok'))
            steps.append({'rate': rate, 'write_p50_ms': s['write_p50_ms'], 'write_p95_ms': s['write_p95_ms'],
                          'write_p99_ms': s['write_p99_ms'], 'within': ok, 'host_ok': (s.get('host') or {}).get('host_ok'),
                          'outcomes_w': s['outcomes_w']})
            pe.event(action='capacity_step', engine=engine, **steps[-1])
            if ok:
                capacity, over = rate, 0
            else:
                over += 1
                if over == 2:
                    break
    except HostNotClean as e:
        aborted, capacity = str(e), None
    out = {'engine': engine, 'base_p95_ms': base, 'base_blocks_p95_ms': bases, 'steps': steps, 'capacity': capacity,
           'test_rate': None if capacity is None else max(50, capacity // 2 // 50 * 50), 'host_retries': retries,
           'aborted': aborted, 'flags': flags}
    vr.write_json(f'{root}/capacity.json', out)
    print(json.dumps(out, indent=1))
    vr.eng.env(engine).collector_stop()
    return out


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    engine, run = sys.argv[1], pe.host_path(sys.argv[2])
    rates = tuple(int(x) for x in sys.argv[3].split(',')) if len(sys.argv) > 3 else RATES
    res = vr.with_host_probe(run, lambda flags: ramp(engine, run, rates, flags))
    if res['aborted']:
        sys.exit(f"capacity ramp stopped: {res['aborted']}")
