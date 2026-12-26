"""Replication slot watch of the Governor (vertical-slice result §7.4 follow-up), on the live primary. The
collector streams from its slot vs_slotwatch as verdandi_capture; the controller's capture metrics run as
verdandi_monitor with VERDANDI_CAPTURE_KNOWN_SLOTS=standby1:physical,verdandi_probe_known:physical (the standby's
physical slot and one more declared physical slot, as the source would declare them).
Then, as verdandi_capture, the statements S6 observed the REPLICATION attribute to allow:

  foreign_logical   a logical slot with the output plugin test_decoding
  foreign_active    the same slot held by a pg_recvlogical session (the report names the session's user)
  foreign_physical  a physical slot created with an SQL function
  known_name_reused a logical test_decoding slot under the declared name verdandi_probe_known
  cleared           the three slots dropped again

After each step the controller must report exactly the expected unexpected slots in /status and audit the
change (UNEXPECTED_SLOTS_CHANGED in admission.jsonl); the capture verdict must stay unchanged throughout.

With --node standby the collector streams from a slot on the standby, the capture metrics read the standby
and the steps run there (PostgreSQL 16 allows logical and physical slots on a standby); the primary is nudged
for a running-transactions record so the logical slots can be created.

  python slot_watch.py <out-dir> --bin-dir <dir> [--node primary|standby]
"""
import argparse, json, os, subprocess, threading, time
from pathlib import Path

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice, Controller, api
from s6_least_privilege import as_role, JOB_MIB

SLOT, KNOWN = 'vs_slotwatch', 'standby1:physical,verdandi_probe_known:physical'
LOGICAL, PHYSICAL, IMPOSTOR = 'verdandi_probe_watch', 'verdandi_probe_watch_phys', 'verdandi_probe_known'


def unexpected():
    st = api('/status', timeout=2)
    cs = st.get('capture_state') or {}
    m = cs.get('metrics') or {}
    return st, cs, sorted((s['name'], s['type'], s['plugin'], s['active'], s['user']) for s in (cs.get('unexpected_slots') or [])), m


def wait_for(names, timeout=15):
    """Seconds until /status reports exactly these slot names, or None."""
    t = time.time()
    while time.time() - t < timeout:
        try:
            if [x[0] for x in unexpected()[2]] == sorted(names):
                return round(time.time() - t, 1)
        except Exception:
            pass
        time.sleep(.2)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary')
    a = ap.parse_args()
    out = Path(a.out)
    node = f'verdandi-cdc-{a.node}'
    os.environ['VERDANDI_VS_BIN'] = a.bin_dir  # vslice.healthy_stats reads the frozen limits there
    s = Slice(out, a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
    s.reset()
    for slot in (LOGICAL, PHYSICAL, IMPOSTOR):
        cm.psql(node, 'postgres', f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '{slot}'")
    timeline, stop = [], threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st, cs, slots, m = unexpected()
                timeline.append({'t': round(time.time() - s.t0, 1), 'mode': st.get('mode'), 'verdict': cs.get('verdict'),
                                 'slots_checked': m.get('slots_checked'), 'error': m.get('error'), 'slots': slots})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'error': str(e)})

    def nudge():
        while not stop.wait(1):
            try:
                s.engine.nudge(a.node)
            except Exception:
                pass

    steps, ctl, recv = [], None, None
    if a.node == 'standby':
        threading.Thread(target=nudge, daemon=True).start()
    try:
        s.start()
        s.wait_started()
        env = dict(vslice.capture_env(s), VERDANDI_CAPTURE_KNOWN_SLOTS=KNOWN)
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=env)
        ctl.wait_mode('NORMAL', 60)
        th = threading.Thread(target=sample, daemon=True)
        th.start()
        time.sleep(5)

        def step(name, sql, expect, **kv):
            ok, text = as_role('verdandi_capture', sql, node=node) if sql else (True, '')
            steps.append({'step': name, 'statement_ok': ok, 'statement_out': text, 'expect': expect,
                          'detected_s': wait_for(expect), 'status': unexpected()[2], **kv})
            s.note(name, **steps[-1])

        step('baseline', None, [])
        step('foreign_logical', f"SELECT pg_create_logical_replication_slot('{LOGICAL}', 'test_decoding')", [LOGICAL])
        recv = subprocess.Popen(['docker', 'exec', '-e', f'PGPASSWORD={cm.PW}', node, 'timeout', '20', 'pg_recvlogical',
                                 '-d', f'host={node} dbname=verdandimes user=verdandi_capture', '-S', LOGICAL, '--start', '-f', '/dev/null'],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        t = time.time()
        while time.time() - t < 15 and not any(x[3] for x in unexpected()[2]):
            time.sleep(.2)
        steps.append({'step': 'foreign_active', 'expect': [LOGICAL], 'detected_s': round(time.time() - t, 1), 'status': unexpected()[2]})
        s.note('foreign_active', **steps[-1])
        recv.wait(30)
        step('foreign_physical', f"SELECT pg_create_physical_replication_slot('{PHYSICAL}')", [LOGICAL, PHYSICAL])
        step('known_name_reused', f"SELECT pg_create_logical_replication_slot('{IMPOSTOR}', 'test_decoding')", [LOGICAL, PHYSICAL, IMPOSTOR])
        step('cleared', f"SELECT pg_drop_replication_slot('{LOGICAL}'), pg_drop_replication_slot('{PHYSICAL}'), "
                        f"pg_drop_replication_slot('{IMPOSTOR}')", [])
        time.sleep(3)
    finally:
        stop.set()
        if recv and recv.poll() is None:
            recv.kill()
        if ctl:
            ctl.close()
        s.stop()
        s.close()
        for slot in (LOGICAL, PHYSICAL, IMPOSTOR, SLOT):
            cm.psql(node, 'postgres', f"SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '{slot}' AND NOT active")

    audits = [json.loads(l) for l in (s.out / 'control' / 'admission.jsonl').read_text().splitlines() if l.strip()]
    changes = [{'slots': sorted(x['name'] for x in (e['data']['slots'] or [])), 'utc': e['utc']}
               for e in audits if e['type'] == 'UNEXPECTED_SLOTS_CHANGED']
    by = {x['step']: x for x in steps}
    active = [x for x in by['foreign_active']['status'] if x[0] == LOGICAL]
    checks = {
        'baseline_empty': by['baseline']['detected_s'] is not None,
        'foreign_logical_reported': by['foreign_logical']['statement_ok'] and by['foreign_logical']['detected_s'] is not None,
        'foreign_active_user_reported': bool(active) and active[0][3] and active[0][4] == 'verdandi_capture',
        'foreign_physical_reported': by['foreign_physical']['statement_ok'] and by['foreign_physical']['detected_s'] is not None,
        'known_name_reused_reported': by['known_name_reused']['statement_ok'] and by['known_name_reused']['detected_s'] is not None,
        'cleared_reported': by['cleared']['detected_s'] is not None,
        'audited_changes': [c['slots'] for c in changes] == [[LOGICAL], [LOGICAL, PHYSICAL], sorted([LOGICAL, PHYSICAL, IMPOSTOR]), []],
        'verdict_unchanged': all(x.get('verdict') == '' and x.get('mode') == 'NORMAL' for x in timeline if 'mode' in x),
        'slots_always_checked': all(x.get('slots_checked') for x in timeline if 'mode' in x),
        'no_metric_errors': not [x for x in timeline if x.get('error')],
    }
    summary = {'node': a.node, 'checks': checks, 'passed': all(checks.values()), 'steps': steps, 'audited': changes, 'samples': len(timeline)}
    (s.out / 'timeline.json').write_text(json.dumps(timeline, indent=1))
    (s.out / 'summary.json').write_text(json.dumps(summary, indent=1))
    print(json.dumps({'checks': checks, 'passed': summary['passed']}, indent=1))


if __name__ == '__main__':
    main()
