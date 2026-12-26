"""Planning simulation for plan v3.2 §5 and §6.5, reproducible from the controlled-host A/A pairs.

  python plan_sim.py AA_RUN_DIR SCHEDULE.json [REPS]

Input: the 15 valid A/A pairs (p4-01..p4-15) of the controlled-host pilot, as (p50, p99) pair
differences, resampled jointly so the two metrics keep their correlation. The chronological shift
(second block minus first) is removed by centring each metric on its Hodges-Lehmann estimate and
put back as a position effect theta per slot of distance, with the sign the frozen schedule gives
each unit (C1-C0 pairs: +theta when C1 runs second; sets: theta times the slot distance of the two
conditions). Reports, for n = 16 pairs and 20 sets, the probability that each confirmatory
comparison and all three jointly reach non-inferiority on both metrics, when every true effect is
0 and when it is half the margin; the probability that the 6-pair embedded A/A bias gate fails
with no true effect; and the 95th percentile of the A/A interval width (the width diagnostic).
"""
import json, random, sys

from analyze_p4 import wilcoxon_ci

DELTA = (0.406, 6.33)


def main(aa_dir, schedule, reps=4000):
    by = {}
    for l in open(f'{aa_dir}/blocks.jsonl'):
        r = json.loads(l)
        by[r['block']] = r
    pairs = [f'p4-{i:02d}' for i in range(1, 16)]
    d = [(by[p + 'b']['write_p50_ms'] - by[p + 'a']['write_p50_ms'], by[p + 'b']['write_p99_ms'] - by[p + 'a']['write_p99_ms'])
         for p in pairs]
    theta = tuple(wilcoxon_ci([x[k] for x in d])[0] for k in (0, 1))
    c = [(x[0] - theta[0], x[1] - theta[1]) for x in d]
    sch = json.load(open(schedule))
    pair_sign = [1 if u['blocks'][1] == 'C1' else -1 for u in sch['units'] if u['kind'] == 'pair' and u['rate'] == 400]
    sets = [u['blocks'] for u in sch['units'] if u['kind'] == 'set']
    dist = {b: [s.index(b) - s.index('C1') for s in sets] for b in ('C2', 'C3')}
    aa_sign = [u['aa_sign'] for u in sch['units'] if u['kind'] == 'aa']
    rng = random.Random(31)
    r2 = 2 ** 0.5

    def pair_draw(signs, shift):
        rows = [rng.choice(c) for _ in signs]
        return [[r[k] + shift[k] + theta[k] * s for r, s in zip(rows, signs)] for k in (0, 1)]

    def set_draw(shift):
        """C2-C1 and C3-C1 of the same sets share the C1 block: block noise is a resampled centred
        difference over sqrt(2), so each difference keeps the A/A variance and the two comparisons
        keep their covariance (review round 4)."""
        out = {'C2': ([], []), 'C3': ([], [])}
        for i in range(len(sets)):
            r1, r2_, r3 = rng.choice(c), rng.choice(c), rng.choice(c)
            for b, rb in (('C2', r2_), ('C3', r3)):
                for k in (0, 1):
                    out[b][k].append((rb[k] - r1[k]) / r2 + shift[k] + theta[k] * dist[b][i])
        return out

    def aa_draw():
        # Analysis: (second - first) x sign. The position effect is +theta on (second - first); the sign
        # is applied once, so it cancels only through the 3/3 orientation (v3.2 §6.5).
        x = pair_draw([1] * len(aa_sign), (0.0, 0.0))
        return [[v * s for v, s in zip(x[k], aa_sign)] for k in (0, 1)]

    def gate(x):
        return all(abs(wilcoxon_ci(x[k])[0]) <= DELTA[k] / 2 for k in (0, 1))

    def ni(xs, k):
        hi = wilcoxon_ci(xs)[2]
        return hi < DELTA[k]

    out = {'theta_ms': theta, 'n_pairs': len(pair_sign), 'n_sets': len(sets)}
    for label, frac in (('true=0', 0.0), ('true=delta/2', 0.5)):
        shift = (frac * DELTA[0], frac * DELTA[1])
        hits = {'C1-C0': 0, 'C2-C1': 0, 'C3-C1': 0, 'all_three': 0, 'all_three_and_gate': 0}
        for _ in range(reps):
            ok = {}
            x = pair_draw(pair_sign, shift)
            ok['C1-C0'] = ni(x[0], 0) and ni(x[1], 1)
            sx = set_draw(shift)
            for b in ('C2', 'C3'):
                ok[f'{b}-C1'] = ni(sx[b][0], 0) and ni(sx[b][1], 1)
            for k, v in ok.items():
                hits[k] += v
            hits['all_three'] += all(ok.values())
            hits['all_three_and_gate'] += all(ok.values()) and gate(aa_draw())
        out[label] = {k: round(v / reps, 3) for k, v in hits.items()}
    fail = 0
    widths = ([], [])
    for _ in range(reps):
        x = aa_draw()
        for k in (0, 1):
            est, lo, hi = wilcoxon_ci(x[k])
            widths[k].append(hi - lo)
        fail += not gate(x)
    out['aa_gate_false_fail'] = round(fail / reps, 3)
    out['aa_width_p95_ms'] = [round(sorted(w)[int(0.95 * len(w))], 3) for w in widths]
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], *(int(x) for x in sys.argv[3:]))
