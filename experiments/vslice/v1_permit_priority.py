"""Snapshot priority of the source-read lease through the real controller (verdandi-fanout control-only, HTTP
/source-permit), with two scripted holders on real time instead of database timing.

The reconciler holder asks as src/cdc/reconcile_permit.go does: before every read, once a second while refused, and
back to back when its chunks do not wait for the collector (the MySQL R3 starvation, 3,600 s). The snapshot holder
asks as src/intake-pg/.../SourceBudget.java does: once a second while waiting, every 2 s while it holds the lease,
and releases at the end. Seven cases, a lease TTL (10 s by default) apart:

  S1 priority   the reconciler reads back to back; a snapshot asks, holds 8 s and releases.
  S2 abandoned  a snapshot asks once and goes away; the reconciler must not be kept out for long.
  S3 repeated   three snapshots one after another; the reconciler resumes after the last.
  S4 lapsed     a snapshot takes the lease and stops renewing without a release (a collector whose renewals fail):
                the controller audits one EXPIRED row about one TTL after its last ask, and the reconciler reads again.
  S5 starved    three 8 s snapshots back to back keep the reconciler out past VERDANDI_RECONCILE_STARVE_S (20 s):
                one STARVED row, then the reconciler is granted.
  S6 restart    a snapshot holds the lease and renews; the controller process is stopped and a new one started (lease
                state is never replayed, so a new process on a fresh journal is what a restart knows); the reconciler
                asks from the new start: every ask is refused CONTROLLER_STARTING for one TTL, so no grant overlaps the
                lease the old process granted.
  S7 shorter    as S6, but both processes share one journal and the new one runs a 5 s TTL after the old one's 10 s:
                the new process quarantines for the 10 s the journal last stated, not its own 5 s.

Checks, from the holders' answers and the controller's audit (admission.jsonl): the snapshot is granted within 3 s
of its first ask; the reconciler is refused SNAPSHOT_WAITING at least once (S1, S2); no holder is granted while another
holds an unexpired, unreleased, unrevoked lease; the reconciler is granted again within 2 s of the last release
(S1, S3) and within the priority window plus 2.5 s of the abandoned ask (S2). Audit format 2: every SOURCE_PERMIT row
carries "v": 2 and every tenure but the last ends with one RELEASED, REVOKED or EXPIRED row; the per-holder ask counts
in /status equal the holders' own counts.

  python v1_permit_priority.py <out> <bin-dir> [--lease-s 10]

The cases are timed from the lease TTL; --lease-s 5 runs them on a shorter lease.
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import vslice  # noqa: E402
from vslice import Controller, api  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--lease-s', type=float, default=10.0, help='VERDANDI_SOURCE_LEASE_S given to the controller')
a = ap.parse_args()
import os  # noqa: E402
os.environ['VERDANDI_VS_BIN'] = a.bin_dir  # vslice.healthy_stats reads frozen-limits.json there
OUT = Path(a.out)
OUT.mkdir(parents=True, exist_ok=False)
TTL, WINDOW, STARVE = a.lease_s, 3.0, 20.0
T0 = time.monotonic()
log, log_lock = [], threading.Lock()


def now():
    return time.monotonic() - T0


def ask(holder, kind):
    try:
        r = api('/source-permit', {'holder': holder, 'kind': kind}, 2)
    except Exception as e:  # noqa: BLE001
        r = {'allowed': False, 'reason': 'UNREACHABLE:' + type(e).__name__}
    with log_lock:
        log.append({'t': round(now(), 3), 'holder': holder, 'kind': kind, 'op': 'ask',
                    'allowed': r['allowed'], 'reason': r['reason'], 'lease_ms': r.get('lease_ms')})
    return r


def release(holder):
    api('/source-permit/release', {'holder': holder}, 2)
    with log_lock:
        log.append({'t': round(now(), 3), 'holder': holder, 'op': 'release'})


def reconciler(stop, holder='reconciler-s'):
    while not stop.is_set():
        if ask(holder, 'reconcile')['allowed']:
            time.sleep(.3)   # one chunk read
            time.sleep(.2)   # VERDANDI_RECONCILE_GAP_MS; the next chunk does not wait for the collector
        else:
            time.sleep(1)


def snapshot(holder, hold_s, abandon=False, lapse=False):
    while not ask(holder, 'snapshot')['allowed']:
        if abandon:
            return
        time.sleep(1)
    if lapse:
        return  # holds the lease and goes silent: no renewal, no release
    end = time.monotonic() + hold_s
    while time.monotonic() < end:
        time.sleep(min(2, max(0, end - time.monotonic())))
        if time.monotonic() < end:
            ask(holder, 'snapshot')
    release(holder)


def judge_lapse(events, audit):
    snap = [e for e in events if e['holder'] == 'intake-s4' and e['op'] == 'ask']
    last = max(e['t'] for e in snap)
    rec = [e['t'] for e in events if e['holder'] == 'reconciler-s' and e['op'] == 'ask' and e['allowed'] and e['t'] > last]
    expired = [e for e in audit if e['type'] == 'SOURCE_PERMIT_EXPIRED' and e['data']['holder'] == 'intake-s4']
    released = [e for e in audit if e['type'] == 'SOURCE_PERMIT_RELEASED' and e['data']['holder'] == 'intake-s4']
    out = {'reconciler_back_s': round(rec[0] - last, 3) if rec else None, 'expired_rows': len(expired),
           'expired_held_ms': expired[0]['data']['held_ms'] if expired else None, 'overlaps': overlaps(events)}
    out['checks'] = {'no_overlap': not out['overlaps'], 'one_expired_row': len(expired) == 1 and not released,
                     # held from its grant to one TTL after its last renewal: it asked once, so held_ms is about the TTL
                     'expired_after_ttl': bool(expired) and abs(expired[0]['data']['held_ms'] / 1000 - TTL) <= 1,
                     'reconciler_back_after_lapse': bool(rec) and rec[0] - last <= TTL + 2}
    return out


def judge_starved(events, audit):
    starved = [e for e in audit if e['type'] == 'SOURCE_PERMIT_STARVED']
    rec = [e['t'] for e in events if e['holder'] == 'reconciler-s' and e['op'] == 'ask' and e['allowed']]
    releases = [e['t'] for e in events if e['holder'].startswith('intake-s5') and e['op'] == 'release']
    after = [t for t in rec if releases and t > max(releases)]
    out = {'starved_rows': len(starved), 'waited_s': starved[0]['data']['waited_s'] if starved else None,
           'reconciler_back_s': round(after[0] - max(releases), 3) if after else None, 'overlaps': overlaps(events)}
    out['checks'] = {'no_overlap': not out['overlaps'], 'one_starved_row': len(starved) == 1,
                     'starved_after_threshold': bool(starved) and starved[0]['data']['waited_s'] >= STARVE,
                     'reconciler_resumes_2s': bool(after) and after[0] - max(releases) <= 2}
    return out


def read_audit():
    return [json.loads(l) for l in (OUT / 'control' / 'admission.jsonl').read_text().splitlines() if l.strip()]


def case(name, body):
    stop = threading.Event()
    th = threading.Thread(target=reconciler, args=(stop,), daemon=True)
    start = now()
    th.start()
    time.sleep(3)
    body()
    time.sleep(6)
    stop.set()
    th.join()
    end = now()
    time.sleep(TTL + 1)  # the reconciler's last lease lapses before the next case
    return {'name': name, 'start': start, 'end': end}


def overlaps(events):
    """Grants to one holder while another holds an unexpired lease it has not released and that was not revoked."""
    held, bad = {}, []
    for e in events:
        h = e['holder']
        if e['op'] == 'release' or (e['op'] == 'ask' and e['reason'] == 'SNAPSHOT_WAITING'):
            held.pop(h, None)
        elif e['op'] == 'ask' and e['allowed']:
            for o, until in held.items():
                if o != h and e['t'] < until - .5:  # .5 s: client-side times trail the controller's
                    bad.append({'t': e['t'], 'granted': h, 'held_by': o, 'until': round(until, 3)})
            held[h] = e['t'] + TTL
    return bad


def judge(events, priority, abandoned=False):
    snap = [e for e in events if e['holder'].startswith('intake')]
    rec = [e for e in events if e['holder'] == 'reconciler-s' and e['op'] == 'ask']
    first = min(e['t'] for e in snap if e['op'] == 'ask')
    granted = [e['t'] for e in snap if e['op'] == 'ask' and e['allowed']]
    releases = [e['t'] for e in snap if e['op'] == 'release']
    waiting = [e for e in rec if e['reason'] == 'SNAPSHOT_WAITING']
    out = {'snapshot_first_ask': first, 'snapshot_grants': len(granted), 'snapshot_releases': len(releases),
           'reconciler_snapshot_waiting': len(waiting),
           'reconciler_refusals': {r: sum(1 for e in rec if e['reason'] == r) for r in {e['reason'] for e in rec if not e['allowed']}},
           'overlaps': overlaps(events)}
    checks = {'no_overlap': not out['overlaps']}
    if priority:
        checks['snapshot_waiting_fired'] = len(waiting) >= 1
    if abandoned:
        after = [e['t'] for e in rec if e['allowed'] and e['t'] > first]
        out['reconciler_back_s'] = round(after[0] - first, 3) if after else None
        checks['reconciler_back'] = bool(after) and after[0] - first <= WINDOW + 2.5
    else:
        waits = []  # each snapshot holder: its first ask to its first grant
        for h in sorted({e['holder'] for e in snap}):
            asks = [e for e in snap if e['holder'] == h and e['op'] == 'ask']
            g = [e['t'] for e in asks if e['allowed']]
            waits.append(round(g[0] - asks[0]['t'], 3) if g else None)
        out['snapshot_wait_s'] = waits
        checks['snapshot_granted_3s'] = all(w is not None and w <= 3 for w in waits)
        checks['snapshots_released'] = len(releases) == len(waits)
        last = max(releases) if releases else None
        after = [e['t'] for e in rec if e['allowed'] and last is not None and e['t'] > last]
        out['reconciler_back_s'] = round(after[0] - last, 3) if after else None
        checks['reconciler_resumes_2s'] = bool(after) and after[0] - last <= 2
    out['checks'] = checks
    return out


ctl = Controller(OUT / 'control', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_RECONCILE_STARVE_S': str(int(STARVE)), 'VERDANDI_SOURCE_LEASE_S': str(TTL)})
res = {'ttl_s': TTL, 'window_s': WINDOW, 'starve_s': STARVE, 'cases': {}}
try:
    if not ctl.ready:
        raise RuntimeError('controller not ready')
    time.sleep(TTL + 1)  # metrics fresh, and the controller's start quarantine (one TTL) over
    cases = [
        ('S1_priority', lambda: snapshot('intake-s1', 8), True, False),
        ('S2_abandoned', lambda: snapshot('intake-s2', 0, abandon=True), True, True),
        ('S3_repeated', lambda: [snapshot(f'intake-s3-{i}', 4) for i in range(3)], False, False),
        ('S4_lapsed', lambda: snapshot('intake-s4', 0, lapse=True) or time.sleep(TTL + 2), 'lapse', None),
        ('S5_starved', lambda: [snapshot(f'intake-s5-{i}', 8) for i in range(3)], 'starved', None),
    ]
    for name, body, priority, abandoned in cases:
        span = case(name, body)
        with log_lock:
            ev = [e for e in log if span['start'] <= e['t'] <= span['end']]
        if priority == 'lapse':
            got = judge_lapse(ev, read_audit())
        elif priority == 'starved':
            got = judge_starved(ev, read_audit())
        else:
            got = judge(ev, priority, abandoned)
        res['cases'][name] = {**got, 'events': len(ev)}
        print(name, json.dumps(res['cases'][name]['checks']), flush=True)
    status = api('/status')['source_permit']
finally:
    ctl.close()
audit = read_audit()
with log_lock:
    own = {}
    for e in log:
        if e['op'] == 'ask':
            own[e['holder']] = own.get(e['holder'], 0) + 1
res['status_asks'] = {h: v['asks'] for h, v in status['holders'].items()}
res['own_asks'] = own
permit = [e for e in audit if e['type'].startswith('SOURCE_PERMIT')]
grants = sum(1 for e in permit if e['type'] == 'SOURCE_PERMIT_GRANTED')
ends = sum(1 for e in permit if e['type'] in ('SOURCE_PERMIT_RELEASED', 'SOURCE_PERMIT_REVOKED', 'SOURCE_PERMIT_EXPIRED'))
res['tenures'] = {'granted': grants, 'ended': ends}
res['audit'] = {}
for e in audit:
    if 'PERMIT' in e['type']:
        k = f"{e['type']}:{e['data'].get('kind', '')}:{e['data'].get('reason', '')}"
        res['audit'][k] = res['audit'].get(k, 0) + 1
res['audit_snapshot_waiting'] = res['audit'].get('SOURCE_PERMIT_DENIED:reconcile:SNAPSHOT_WAITING', 0)
res['checks'] = {f'{n}.{k}': v for n, c in res['cases'].items() for k, v in c['checks'].items()}
res['checks']['audit_has_snapshot_waiting'] = res['audit_snapshot_waiting'] >= 2
res['checks']['audit_format_2'] = bool(permit) and all(e['data'].get('v') == 2 for e in permit)
res['checks']['every_tenure_ended'] = grants - ends in (0, 1)  # the reconciler's last lease lapses after the last ask
res['checks']['status_asks_match'] = res['status_asks'] == own
res['checks']['answers_state_lease'] = all(e['lease_ms'] == TTL * 1000 for e in log if e['op'] == 'ask' and 'UNREACHABLE' not in e['reason'])

# S6: restart while a snapshot holds the lease
stop6, events6 = threading.Event(), []


def renewing(holder):
    granted = ask(holder, 'snapshot')['allowed']
    while not stop6.is_set():
        time.sleep(2)
        ask(holder, 'snapshot')
    return granted


with log_lock:
    mark6 = len(log)
th6 = threading.Thread(target=renewing, args=('intake-s6',), daemon=True)
ctl = Controller(OUT / 'control-s6a', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_LEASE_S': str(TTL)})
try:
    time.sleep(TTL + 1)
    th6.start()
    time.sleep(3)
finally:
    ctl.close()
ctl = Controller(OUT / 'control-s6b', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_LEASE_S': str(TTL)})
try:
    started = now()
    rec6 = threading.Thread(target=reconciler, args=(stop6,), daemon=True)
    rec6.start()
    time.sleep(TTL + 6)
    stop6.set()
    rec6.join()
    th6.join()
finally:
    ctl.close()
with log_lock:
    ev6 = log[mark6:]
after = [e for e in ev6 if e['op'] == 'ask' and e['t'] >= started]
early = [e for e in after if e['t'] < started + TTL - 3]  # 3 s: the quarantine starts before controller_ready
grants = [e['t'] for e in after if e['allowed']]
res['cases']['S6_restart'] = {'started': started, 'asks_in_quarantine': len(early),
                              'first_grant_after_start_s': round(grants[0] - started, 3) if grants else None,
                              'overlaps': overlaps(ev6)}
res['cases']['S6_restart']['checks'] = c6 = {
    'no_overlap': not res['cases']['S6_restart']['overlaps'],
    'refused_starting': bool(early) and all(not e['allowed'] and e['reason'] == 'CONTROLLER_STARTING' for e in early),
    'granted_after_ttl': bool(grants) and TTL - 3 <= grants[0] - started <= TTL + 3}
print('S6_restart', json.dumps(c6), flush=True)
res['checks'].update({f'S6_restart.{k}': v for k, v in c6.items()})

# S7: restart on the same journal from a 10 s TTL to a 5 s one while a snapshot holds the lease
stop7 = threading.Event()


def renewing7(holder):
    ask(holder, 'snapshot')
    while not stop7.is_set():
        time.sleep(2)
        ask(holder, 'snapshot')


with log_lock:
    mark7 = len(log)
th7 = threading.Thread(target=renewing7, args=('intake-s7',), daemon=True)
ctl = Controller(OUT / 'control-s7', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_LEASE_S': '10'})
try:
    time.sleep(11)
    th7.start()
    time.sleep(3)
finally:
    ctl.close()
ctl = Controller(OUT / 'control-s7', a.bin_dir, vslice.healthy_metrics(), env={'VERDANDI_SOURCE_LEASE_S': '5'})
try:
    started7 = now()
    rec7 = threading.Thread(target=reconciler, args=(stop7,), daemon=True)
    rec7.start()
    time.sleep(16)
    stop7.set()
    rec7.join()
    th7.join()
finally:
    ctl.close()
with log_lock:
    ev7 = log[mark7:]
after7 = [e for e in ev7 if e['op'] == 'ask' and e['t'] >= started7]
early7 = [e for e in after7 if e['t'] < started7 + 10 - 3]
grants7 = [e['t'] for e in after7 if e['allowed']]
rows7 = [json.loads(l) for l in (OUT / 'control-s7' / 'admission.jsonl').read_text().splitlines() if l.strip()]
q7 = [r['data'] for r in rows7 if r['type'] == 'SOURCE_PERMIT_QUARANTINE']
res['cases']['S7_shorter'] = {'started': started7, 'asks_in_quarantine': len(early7), 'quarantine_rows': q7,
                              'first_grant_after_start_s': round(grants7[0] - started7, 3) if grants7 else None,
                              'overlaps': overlaps(ev7)}
res['cases']['S7_shorter']['checks'] = c7 = {
    'no_overlap': not res['cases']['S7_shorter']['overlaps'],
    'refused_starting': bool(early7) and all(not e['allowed'] and e['reason'] == 'CONTROLLER_STARTING' for e in early7),
    'quarantine_previous_ttl': len(q7) == 2 and q7[1].get('lease_ms') == 10000 and q7[1].get('own_lease_ms') == 5000,
    'granted_after_previous_ttl': bool(grants7) and 10 - 3 <= grants7[0] - started7 <= 10 + 3}
print('S7_shorter', json.dumps(c7), flush=True)
res['checks'].update({f'S7_shorter.{k}': v for k, v in c7.items()})
res['passed'] = all(res['checks'].values())
(OUT / 'answers.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in log))
(OUT / 'summary.json').write_text(json.dumps(res, indent=1))
print(json.dumps({'checks': res['checks'], 'passed': res['passed']}, indent=1))
