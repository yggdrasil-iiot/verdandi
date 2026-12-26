"""Rehearsal 9 (ledger I-39): from the kit's reconciler and collector logs, the reconciler's waits for the sink per
batch (wait_ms is reported on the first chunk of a batch), the pass times after capture_started, the event counts,
and the gaps between the collector's reconcile_quiet events (each one a mined database commit that reached a wait).
  python analyze.py"""
import json, statistics as st
from collections import Counter
from pathlib import Path
here = Path(__file__).resolve().parent
logs = here / 'oracle' / 'state' / 'logs'
rec = [json.loads(l) for l in (logs / 'reconciler.out.log').read_text(encoding='utf-8').splitlines() if l.startswith('{')]
col = [json.loads(l) for l in (logs / 'collector.out.log').read_text(encoding='utf-8').splitlines() if l.startswith('{')]
start = next(e['utc'] for e in col if e['type'] == 'capture_started')
out = ['# reconciler of kit 9d30a11 on the idle Oracle source (rehearsal 9)',
       'reconciler events: ' + json.dumps(dict(Counter(e['type'] for e in rec)), sort_keys=True),
       'collector events: ' + json.dumps(dict(Counter(e['type'] for e in col)), sort_keys=True)]
for e in rec:
    if e['type'] == 'reconcile_pass':
        out.append(f"reconcile_pass {e['pass']} at {(e['utc'] - start) / 1e9:.1f} s after capture_started")
ch = [e for e in rec if e['type'] == 'reconcile_chunk']
for p in sorted({e['pass'] for e in ch}):
    c = [e for e in ch if e['pass'] == p]
    out.append(f"pass {p}: chunks {len(c)}, rows {sum(e['rows'] for e in c)}, batch sizes {dict(Counter(e['batch'] for e in c))}")
w = [e['wait_ms'] for e in ch if e['wait_ms'] > 0]
ws = sorted(w)
out.append(f"waits with wait_ms > 0: {len(w)}; median {st.median(w):.0f} ms, p95 {ws[int(0.95 * len(ws)) - 1]} ms, max {ws[-1]} ms, sum {sum(w)} ms; via {dict(Counter(e['via'] for e in ch if e['wait_ms'] > 0))}")
out.append('reconcile_chunk wait_ms in log order (batch first chunks with a wait): ' + ' '.join(str(x) for x in w))
q = [e['utc'] / 1e9 for e in col if e['type'] == 'reconcile_quiet']
g = sorted(round(b - a, 1) for a, b in zip(q, q[1:]))
out.append(f"gaps between reconcile_quiet events: n {len(g)}, min {g[0]} s, median {g[len(g) // 2]} s, max {g[-1]} s")
out.append('sorted gaps: ' + ' '.join(map(str, g)))
(here / 'observations' / 'r9-waits.txt').write_text('\n'.join(out) + '\n', encoding='utf-8')
print('\n'.join(out))
