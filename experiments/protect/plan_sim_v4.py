"""Planning simulation of the v4 fast design (plan v4 draft §3, §5): overall verdict, wrong-pass rate and
expected number of sets for one engine's design, with block noise from the pilot's A/A pairs.

  python plan_sim_v4.py SCHEDULE.json PILOT_RUN [REPS]

Noise model (as plan_sim.py): each A/A pair difference, centred on its Hodges-Lehmann estimate, is
the difference of two blocks, so one block's noise is a resampled centred difference over sqrt(2)
(p50 and p99 drawn together). Every condition of a set gets its own block noise, so comparisons that
share the base block keep their covariance. Looks, alpha_look and margins come from the schedule.
Scenarios are true effects in units of the margin.
"""
import json, os, random, sys

from analyze_p4 import wilcoxon_ci
from main_test import canonical_hash
from v4_engines import comparisons
from v4_rules import look_verdict
from v4_schedule import MINUTES

M = ('write_p50_ms', 'write_p99_ms')


def pilot_noise(run):
    """Centred (p50, p99) differences of the pilot's completed A/A pairs (second - first)."""
    state = json.load(open(f'{run}/state.json'))
    rows = []
    for uid, st in sorted(state['units'].items()):
        if not uid.startswith('Q'):
            continue
        a = next((a for a in st['attempts'] if a.get('status') == 'complete' and all(b.get('valid') for b in a['blocks'])
                  and not state['invocations'][a['invocation']].get('invalid')), None)
        if a:
            s = [json.load(open(f"{b['dir']}/summary.json")) for b in a['blocks']]
            rows.append(tuple(s[1][m] - s[0][m] for m in M))
    if len(rows) < 3:
        sys.exit(f'only {len(rows)} usable pilot A/A pairs')
    centre = [wilcoxon_ci([r[i] for r in rows])[0] for i in (0, 1)]
    return [(r[0] - centre[0], r[1] - centre[1]) for r in rows]


def simulate(sched, noise, scen, reps, seed=29):
    rng = random.Random(seed)
    looks, delta, alpha = sched['looks'], sched['delta'], sched['alpha_look']
    comps = comparisons(sched['engine'])
    tally, nsum = {}, 0
    r2 = 2 ** 0.5
    for _ in range(reps):
        sets = []
        for _ in range(looks[-1]):
            e = {c: tuple(x / r2 for x in rng.choice(noise)) for c in sched['conditions']}
            sets.append(e)
        decided, used = {}, looks[-1]
        for n in looks:
            for a, b in comps:
                key = f'{b}-{a}'
                if key in decided:
                    continue
                f = scen.get(key, (0, 0))
                rows = [(s[b][0] - s[a][0] + f[0] * delta[M[0]], s[b][1] - s[a][1] + f[1] * delta[M[1]]) for s in sets[:n]]
                v = look_verdict(rows, delta, alpha)['verdict']
                if v:
                    decided[key] = v
            if 'NOT_PROTECTED' in decided.values() or len(decided) == len(comps):
                used = n
                break
        v = 'NOT_PROTECTED' if 'NOT_PROTECTED' in decided.values() else ('PROTECTED' if len(decided) == len(comps) else 'UNKNOWN')
        tally[v] = tally.get(v, 0) + 1
        nsum += used
    return {k: round(x / reps, 3) for k, x in tally.items()} | {'E[sets]': round(nsum / reps, 1)}


def main(schedule_path, run, reps=2000):
    sched = json.load(open(schedule_path))
    noise = pilot_noise(run)
    comps = [f'{b}-{a}' for a, b in comparisons(sched['engine'])]
    scen = {'all 0': {}, 'all 0.5 delta': {c: (0.5, 0.5) for c in comps}}
    for c in comps:
        scen[f'{c} p50 at delta'] = {c: (1, 0)}
        scen[f'{c} p99 at delta'] = {c: (0, 1)}
        scen[f'{c} 1.5 delta'] = {c: (1.5, 1.5)}
    set_min = sum(MINUTES[c] for c in sched['conditions'])
    out = {'schedule_sha256': canonical_hash(sched), 'pilot_pairs': len(noise), 'set_minutes': set_min, 'scenarios': {}}
    for name, s in scen.items():
        r = simulate(sched, noise, s, reps)
        r['set_hours'] = round(r['E[sets]'] * set_min / 60, 1)
        out['scenarios'][name] = r
    wrong = [v.get('PROTECTED', 0) for k, v in out['scenarios'].items() if 'at delta' in k]
    out['max_wrong_pass'] = max(wrong)
    print(json.dumps(out, indent=1))
    return out


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2], *(int(x) for x in sys.argv[3:]))
