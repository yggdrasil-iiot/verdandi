"""P4 / P4b (plan v2.1 §3, §10): A/A noise, sample size and a check of the interval method.

P4: for each A/A pair (blocks NNa, NNb, both C1) the difference b - a of a block metric. Reports
the SD s, its 80% upper confidence limit s_u, the lag-1 autocorrelation of the differences in run
order, and the sample size n = ceil(((z_{1-a}+z_{1-b}) s_u / (delta - delta0))^2 / 0.864) for
candidate deltas (delta0 = delta/2), for write p99 (the planned primary metric), p95 and p50.

P4b: resampling. Pair differences are drawn with replacement from the observed ones, centred to
a true pseudomedian of 0 (or shifted by delta0 / delta), and the Wilcoxon signed-rank exact
interval on the Hodges-Lehmann estimate is computed for each draw: its coverage of the true value
and how often it lies wholly below delta (the non-inferiority decision).

  python analyze_p4.py RUN_DIR [PREFIX]
"""
import glob, json, math, os, random, statistics, sys
from statistics import NormalDist

Z = NormalDist().inv_cdf


def signed_rank_cdf(n):
    """P(T+ <= t) for the Wilcoxon signed-rank statistic with n untied pairs, t = 0..n(n+1)/2."""
    counts = [1]
    for k in range(1, n + 1):
        nxt = counts + [0] * k
        for t, c in enumerate(counts):
            nxt[t + k] += c
        counts = nxt
    total, acc, out = 2 ** n, 0, []
    for c in counts:
        acc += c
        out.append(acc / total)
    return out


_CDF = {}


def wilcoxon_ci(d, conf=0.95):
    """Exact Walsh-average interval and Hodges-Lehmann estimate for paired differences d."""
    n = len(d)
    if n not in _CDF:
        _CDF[n] = signed_rank_cdf(n)
    cdf = _CDF[n]
    alpha = (1 - conf) / 2
    k = max(t for t in range(len(cdf)) if cdf[t] <= alpha) + 1 if cdf[0] <= alpha else 0  # k-th smallest
    w = sorted((d[i] + d[j]) / 2 for i in range(n) for j in range(i, n))
    hl = statistics.median(w)
    if k == 0:
        return hl, float('-inf'), float('inf')
    return hl, w[k - 1], w[len(w) - k]


def chi2_ppf(p, df):
    """Wilson-Hilferty approximation of the chi-square quantile."""
    z = Z(p)
    return df * (1 - 2 / (9 * df) + z * math.sqrt(2 / (9 * df))) ** 3


def main(run, prefix='p4'):
    rows = [json.loads(l) for l in open(f'{run}/blocks.jsonl')]
    by = {r['block']: r for r in rows if r['block'].startswith(prefix + '-')}
    pairs = sorted({b[:-1] for b in by if b[:-1] + 'a' in by and b[:-1] + 'b' in by})
    # A pair is usable only if both blocks ran on a valid host (blockstats host_ok); runs made
    # before the host probe existed have no host record and are all kept.
    valid = lambda b: (by[b].get('host') or {}).get('host_ok', True) is not False
    dropped = [p for p in pairs if not (valid(p + 'a') and valid(p + 'b'))]
    pairs = [p for p in pairs if p not in dropped]
    print(f'pairs: {len(pairs)} (dropped for host state: {dropped})')
    out = {'pairs': len(pairs), 'dropped_pairs': dropped}
    for metric in ('write_p99_ms', 'write_p95_ms', 'write_p50_ms'):
        d = [by[p + 'b'][metric] - by[p + 'a'][metric] for p in pairs]
        lvl = [by[p + s][metric] for p in pairs for s in 'ab']
        n = len(d)
        s = statistics.stdev(d)
        s_u = s * math.sqrt((n - 1) / chi2_ppf(0.2, n - 1))  # 80% upper confidence limit
        mean = statistics.mean(d)
        r1 = (sum((d[i] - mean) * (d[i + 1] - mean) for i in range(n - 1)) / sum((x - mean) ** 2 for x in d)) if n > 2 else None
        hl, lo, hi = wilcoxon_ci(d)
        med = statistics.median(lvl)
        res = {'block_median_ms': round(med, 3), 'block_min_ms': round(min(lvl), 3), 'block_max_ms': round(max(lvl), 3),
               'diff_sd_ms': round(s, 3), 'diff_sd_u80_ms': round(s_u, 3), 'lag1_autocorr': None if r1 is None else round(r1, 3),
               'hl_ms': round(hl, 3), 'ci95_ms': [round(lo, 3), round(hi, 3)], 'n_needed': {}}
        for frac in (0.05, 0.10, 0.20, 0.30, 0.50):
            delta = frac * med
            nn = math.ceil(((Z(0.975) + Z(0.8)) * s_u / (delta - delta / 2)) ** 2 / 0.864)
            res['n_needed'][f'delta={int(frac * 100)}%({delta:.2f}ms)'] = nn
        # P4b: resampled coverage and decision probability at the cap of 20 pairs and at n observed
        rng = random.Random(4)
        centred = [x - hl for x in d]
        sim = {}
        for m in sorted({n, 20}):
            for label, shift, delta in (('true=0', 0.0, 0.2 * med), ('true=delta0', 0.1 * med, 0.2 * med),
                                        ('true=delta', 0.2 * med, 0.2 * med)):
                cover = below = 0
                reps = 2000
                for _ in range(reps):
                    x = [rng.choice(centred) + shift for _ in range(m)]
                    _, l, h = wilcoxon_ci(x)
                    cover += l <= shift <= h
                    below += h < delta
                sim[f'n={m} {label}'] = {'coverage': round(cover / reps, 3), 'p_noninferior(delta=20%)': round(below / reps, 3)}
        res['p4b'] = sim
        out[metric] = res
        print(metric, json.dumps(res, ensure_ascii=False, indent=1))
    with open(f'{run}/{prefix}_analysis.json', 'w') as f:
        json.dump(out, f, indent=1, ensure_ascii=False)


if __name__ == '__main__':
    main(*sys.argv[1:3])
