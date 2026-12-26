"""Schedules of the v4 fast design (plan v4 draft §2-§5) for one engine.

  python v4_schedule.py main ENGINE SEED RATE DELTA_P50 DELTA_P99 OUT.json   the main test (at freeze)
  python v4_schedule.py pilot ENGINE SEED RATE OUT.json                      the pilot

RATE is the engine's test load: half its C0 capacity from v4_capacity.py (PostgreSQL: 400/s).
  python v4_schedule.py hash SCHEDULE.json                              canonical hash

Main test: multi-condition sets in Latin-square rounds, so at every look each condition sits in each
slot equally often (four conditions: rounds of 4 sets, looks 8/12/16/20; three conditions: rounds of
3 sets, looks 9/12/15/18). Six set-type embedded A/A pairs (two blocks of the base condition,
orientation three each way) are placed after the first six sets, so all of them run before the first
look. One C4 and one C5 event block come last; the runner reaches them after the sets stop. The
margins are part of the schedule, so its hash fixes them.

Pilot: six A/A pairs and one round of sets, warm-up 240 s (to see when p50 and p99 settle).
"""
import json, random, sys

from main_test import canonical_hash
from v4_engines import ENGINES

LOOKS = {4: [8, 12, 16, 20], 3: [9, 12, 15, 18]}
AA_PAIRS = 6
ALPHA_LOOK = 0.00625  # one-sided level of every look (0.025 / 4), plan v4 draft §3
MINUTES = {'C0': 12.5, 'C1': 12.5, 'C1b': 12.5, 'C2': 13.0, 'C3': 13.0, 'C4': 34.0, 'C5': 43.5}


def latin_round(conds, rng):
    """k sets in which every condition takes every slot once: a cyclic Latin square with shuffled
    symbols, rows and columns."""
    k = len(conds)
    sym = conds[:]
    rng.shuffle(sym)
    rows = [[sym[(i + j) % k] for j in range(k)] for i in range(k)]
    rng.shuffle(rows)
    cols = list(range(k))
    rng.shuffle(cols)
    return [[r[c] for c in cols] for r in rows]


def seeds(units, seed):
    for n, u in enumerate(units):
        u['load_seeds'] = [seed * 1000 + n * 10 + j for j in range(len(u['blocks']))]


def main_schedule(engine, seed, delta_p50, delta_p99, rate=400):
    rng = random.Random(seed)
    conds = ENGINES[engine]['conditions']
    base = ENGINES[engine]['base']
    looks = LOOKS[len(conds)]
    sets = [row for _ in range(looks[-1] // len(conds)) for row in latin_round(conds, rng)]
    signs = [1, 1, 1, -1, -1, -1]
    rng.shuffle(signs)
    units = []
    for i, blocks in enumerate(sets):
        units.append({'id': f'S{i:02d}', 'kind': 'set', 'rate': rate, 'blocks': blocks, 'restart': False})
        if i < AA_PAIRS:
            units.append({'id': f'A{i:02d}', 'kind': 'aa', 'aa_type': 'set', 'rate': rate, 'blocks': [base, base],
                          'restart': False, 'aa_sign': signs[i]})
    units += [{'id': 'E00', 'kind': 'C4', 'rate': rate, 'blocks': ['C2'], 'restart': False},
              {'id': 'E01', 'kind': 'C5', 'rate': rate, 'blocks': ['C2'], 'restart': False}]
    seeds(units, seed)
    return {'plan': f'PROTECTION-TEST-PLAN-v4-{engine}', 'engine': engine, 'seed': seed, 'conditions': conds, 'base': base,
            'looks': looks, 'alpha_look': ALPHA_LOOK, 'delta': {'write_p50_ms': delta_p50, 'write_p99_ms': delta_p99},
            'warmup_min_s': 120, 'window_s': 600, 'units': units,
            'minutes_max': round(sum(MINUTES[b] if u['kind'] not in ('C4', 'C5') else MINUTES[u['kind']]
                                     for u in units for b in u['blocks']), 1)}


def pilot_schedule(engine, seed, rate=400):
    rng = random.Random(seed)
    conds = ENGINES[engine]['conditions']
    base = ENGINES[engine]['base']
    units = [{'id': f'Q{i:02d}', 'kind': 'aa', 'aa_type': 'set', 'rate': rate, 'blocks': [base, base], 'restart': False,
              'aa_sign': 1} for i in range(AA_PAIRS)]
    units += [{'id': f'R{i:02d}', 'kind': 'set', 'rate': rate, 'blocks': b, 'restart': False}
              for i, b in enumerate(latin_round(conds, rng)[:1])]
    seeds(units, seed)
    return {'plan': f'PROTECTION-PILOT-v4-{engine}', 'engine': engine, 'seed': seed, 'conditions': conds, 'base': base,
            'warmup_min_s': 240, 'window_s': 600, 'units': units}


def balanced(sched):
    """For every look: how often each condition sits in each slot over the first n sets (equal counts
    mean the look is position-balanced)."""
    sets = [u['blocks'] for u in sched['units'] if u['kind'] == 'set']
    out = {}
    for n in sched['looks']:
        counts = {c: [sum(1 for s in sets[:n] if s[j] == c) for j in range(len(sched['conditions']))] for c in sched['conditions']}
        out[n] = all(len(set(v)) == 1 for v in counts.values())
    return out


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'hash':
        print(canonical_hash(json.load(open(sys.argv[2]))))
        sys.exit()
    if cmd == 'main':
        engine, seed, rate, d50, d99, out = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5]),             float(sys.argv[6]), sys.argv[7]
        sch = main_schedule(engine, seed, d50, d99, rate)
    elif cmd == 'pilot':
        engine, seed, rate, out = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
        sch = pilot_schedule(engine, seed, rate)
    else:
        sys.exit(__doc__)
    with open(out, 'w', newline='\n') as f:
        json.dump(sch, f, indent=1)
    print(json.dumps({'units': len(sch['units']), 'balanced_at_looks': balanced(sch) if cmd == 'main' else None,
                      'canonical_sha256': canonical_hash(sch)}))
