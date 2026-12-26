"""Summary of rehearsal 4 (ledger I-30, I-31) from the procedure logs, observations and component logs.
  python summary.py <rehearsal-folder>   writes <rehearsal-folder>/observations/summary.txt
"""
import json, re, sys
from pathlib import Path

root = Path(sys.argv[1])
out = []
for kit in ('pg', 'mysql', 'conflict'):
    log = root / kit / 'procedure.log'
    if not log.exists():
        continue
    text = log.read_text(encoding='utf-8-sig')
    steps = re.findall(r'^## (\S+) verdandi\.ps1 (\w+)\n(.*?)^## exit (-?\d+) after ([\d.]+) s', text, re.M | re.S)
    out.append(f'[{kit}]')
    for utc, cmd, body, code, secs in steps:
        fails = [l for l in body.splitlines() if l.startswith(('FAIL', 'WARN'))]
        out.append(f'  {utc} {cmd:8} exit {code} {secs} s' + (f'  {fails[0][:110]}' if fails else ''))

def events(path, kind):
    n = 0
    for f in [path] + sorted(path.parent.glob('*/' + path.name)):
        if f.exists():
            for line in f.read_text(encoding='utf-8', errors='replace').splitlines():
                if line.startswith('{'):
                    try:
                        if json.loads(line).get('type') == kind:
                            n += 1
                    except ValueError:
                        pass
    return n

out.append('[component events, all starts of each kit]')
for kit in ('pg', 'mysql'):
    logs = root / kit / 'state' / 'logs'
    out.append(f'  {kit}: controller_ready {events(logs / "controller.out.log", "controller_ready")}, '
               f'capture_started {events(logs / "collector.out.log", "capture_started")}, '
               f'resync {events(logs / "collector.out.log", "resync")}, '
               f'reconcile_pass {events(logs / "reconciler.out.log", "reconcile_pass")}, '
               f'reconcile_diverged {events(logs / "reconciler.out.log", "reconcile_diverged")}')
    for f in [logs / 'controller.out.log'] + sorted(logs.glob('*/controller.out.log')):
        for line in f.read_text(encoding='utf-8', errors='replace').splitlines():
            if '"controller_ready"' in line:
                out.append(f'    controller_ready url {json.loads(line)["url"]} ({f.parent.name})')

obs = root / 'observations'
out.append('[command lines]')
out += ['  ' + l for l in (obs / 'cmdlines.txt').read_text(encoding='utf-8-sig').splitlines() if l.startswith(('## ', 'processes:'))]
out.append('[DSN folders]')
acl = (obs / 'acl.txt').read_text(encoding='utf-8-sig').splitlines()
for i, l in enumerate(acl):
    if l.startswith('## ') and 'secrets_file' not in l:
        nxt = acl[i + 1] if i + 1 < len(acl) else ''
        out.append('  ' + l[3:] + ' -> ' + ('absent' if nxt == 'absent' else nxt.split(' ', 1)[-1].strip() if 'secrets' in nxt else nxt))
out.append('[reconcile wait]')
out += ['  ' + l for l in (obs / 'reconcile.txt').read_text(encoding='utf-8-sig').splitlines() if not l.startswith('##')]
(obs / 'summary.txt').write_text('\n'.join(out) + '\n', encoding='utf-8', newline='\n')
print('\n'.join(out))
