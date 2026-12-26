"""Summarise the two rehearsal runs from the committed logs into observations/summary.txt.

python experiments/vslice/evidence/pilot-kit-20261117/scripts/summary.py
"""
import json
import re
from pathlib import Path

B = Path(__file__).resolve().parents[1]
out = []


def events(f):
    return [json.loads(l) for l in f.read_text(encoding='utf-8', errors='replace').splitlines() if l.startswith('{')]


for eng in ('pg', 'mysql'):
    r = B / 'runs' / eng
    out.append(f'== {eng}')
    proc = r.joinpath('procedure.log').read_text(encoding='utf-8-sig')
    for cmd, code, secs in re.findall(r'verdandi\.ps1 (\w+)\n(?:.*\n)*?## exit (\S*) after ([\d.]+) s', proc):
        out.append(f'step {cmd}: exit {code}, {secs} s')
    logs = r / 'state' / 'logs'
    first = sorted(p for p in logs.iterdir() if p.is_dir())[0]
    for label, d in (('first start', first), ('restart', logs)):
        ev = events(d / 'collector.out.log')
        kinds = sorted({e.get('type') for e in ev})
        resync = [e for e in ev if e.get('type') == 'resync']
        granted = [e for e in ev if e.get('type') == 'snapshot_permit_granted']
        line = f'{label}: collector events {", ".join(k for k in kinds if k != "snapshot_progress")}'
        if resync and granted:
            line += (f'; initial sync {resync[0]["rows"]} rows, {(resync[0]["utc"] - granted[0]["utc"]) / 1e9:.1f} s from permit'
                     f' to resync committed; permit governor_mode {granted[0].get("governor_mode")}')
        out.append(line)
        rev = events(d / 'reconciler.out.log')
        out.append(f'{label}: reconciler passes {sum(e.get("type") == "reconcile_pass" for e in rev)}, '
                   f'diverged {sum(e.get("type") == "reconcile_diverged" for e in rev)}')
    for f in ('sink-1.txt', 'sink-2.txt', 'inventory-running.txt', 'inventory-stopped.txt'):
        out += [f'{f}: {l}' for l in r.joinpath(f).read_text(encoding='utf-8-sig').splitlines() if l.strip()]
(B / 'observations' / 'summary.txt').write_text('\n'.join(out) + '\n', encoding='utf-8', newline='\n')
print('\n'.join(out))
