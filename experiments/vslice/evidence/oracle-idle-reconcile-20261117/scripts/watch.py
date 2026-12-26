"""Rehearsal 9: wait until the reconciler logged `passes` reconcile_pass events or `limit_s` passed, then print the
event counts. python watch.py <passes> <limit_s>"""
import json, sys, time
from pathlib import Path
log = Path(__file__).resolve().parent / 'oracle' / 'state' / 'logs' / 'reconciler.out.log'
want, limit = int(sys.argv[1]), float(sys.argv[2])
t0 = time.time()
while True:
    ev = [json.loads(l) for l in log.read_text(encoding='utf-8').splitlines() if l.startswith('{')]
    n = sum(e['type'] == 'reconcile_pass' for e in ev)
    if n >= want or time.time() - t0 > limit:
        break
    time.sleep(30)
from collections import Counter
print('passes', n, 'after', round(time.time() - t0), 's;', dict(Counter(e['type'] for e in ev)))
