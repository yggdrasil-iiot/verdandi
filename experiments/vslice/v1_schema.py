"""Schema list and drift check, V1 of docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md (§4, §8), on the live
primary. The collector streams from its slot vs_v1schema; the controller's capture metrics run as verdandi_monitor
with VERDANDI_SCHEMA_CATALOG (the cut store's catalog.sqlite) and VERDANDI_SCHEMA_EVERY ticks between checks.

The approval scope is lot, inspection, defect and a probe table verdandi_probe_v1 that the harness creates and
publishes (the collector does not capture it). As postgres, each step makes one change, waits until /status
reports the expected drift, and records a new approval version (schema-approve), as an owner would:

  column_added, column_type, column_not_null, column_removed, primary_key   on verdandi_probe_v1
  replica_identity      on lot: cut refused while fenced, also after the change is undone, until approved
  publication_columns, publication_membership                               on verdandi_probe_v1
  unapproved_published  a second probe table verdandi_probe_v1b added to the publication: counted, never named
  check_timeout         an ACCESS EXCLUSIVE lock on pg_publication_rel holds the check past its 2 s deadline

Statement logging is on for the whole run, so the checks can count verdandi_monitor's statements.

  python v1_schema.py <out-dir> --bin-dir <dir> [--every 10]
"""
import argparse, json, os, re, sqlite3, subprocess, threading, time
from pathlib import Path

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice, Controller, SourceLog, api, activity
from s6_least_privilege import NODE, JOB_MIB

SLOT, PUB = 'vs_v1schema', 'verdandi_mes_pub'
PROBE, OTHER = 'verdandi_probe_v1', 'verdandi_probe_v1b'
TABLES = f'public.defect,public.inspection,public.lot,public.{PROBE}'
TAG = 'verdandi:schema-check'
SAMPLER = ('SELECT (CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END)::text,',
           "SELECT s.slot_name::text, s.slot_type, coalesce(s.plugin::text, ''),")


def sql(statement):
    return cm.psql(NODE, 'verdandimes', statement)


def schema_state():
    st = api('/status', timeout=2)
    return st, st.get('schema_state') or {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--every', type=int, default=10)
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
    a = ap.parse_args()
    out = Path(a.out)
    os.environ['VERDANDI_VS_BIN'] = a.bin_dir  # vslice.healthy_stats reads the frozen limits there
    s = Slice(out, a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.reset()

    def cleanup_probes():
        for t in (PROBE, OTHER):
            sql(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_publication_tables WHERE pubname='{PUB}' AND tablename='{t}') "
                f"THEN ALTER PUBLICATION {PUB} DROP TABLE public.{t}; END IF; END $$")
            sql(f'DROP TABLE IF EXISTS public.{t}')
        sql('ALTER TABLE public.lot REPLICA IDENTITY DEFAULT')

    cleanup_probes()
    sql(f'CREATE TABLE public.{PROBE}(id int PRIMARY KEY, a int NOT NULL DEFAULT 0, b text)')
    sql(f'ALTER PUBLICATION {PUB} ADD TABLE public.{PROBE}')

    approvals = []

    def approve(note):
        r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'v1-harness', TABLES],
                           capture_output=True, text=True)
        ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        if r.returncode != 0 or not ev:
            raise RuntimeError(f'schema-approve failed: {r.stderr[-1500:]}')
        approvals.append(dict(ev[-1], note=note))
        s.note('approved', **approvals[-1])
        return ev[-1]['version']

    timeline, peaks, stop = [], [], threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st, sc = schema_state()
                cs = st.get('capture_state') or {}
                timeline.append({'t': round(time.time() - s.t0, 1), 'mode': st.get('mode'), 'verdict': cs.get('verdict'),
                                 'schema_at': sc.get('at'), 'version': sc.get('approval_version'), 'error': sc.get('error'),
                                 'drift': [(d['table'], d['kind']) for d in sc.get('drift') or []], 'fenced': sc.get('fenced')})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'error': 'status: ' + str(e)})
            try:
                peaks.append(sum(int(r[3]) for r in activity(f'verdandi-cdc-{a.node}') if r[1] == 'verdandi_monitor'))
            except Exception:
                pass

    def wait_check(pred, since, timeout):
        """Seconds from `since` until a check made after `since` satisfies pred(schema_state), or None."""
        t = time.time()
        while time.time() - t < timeout:
            try:
                _, sc = schema_state()
                at = sc.get('at')
                if at and vslice_time(at) > since and pred(sc):
                    return round(vslice_time(at) - since, 1)
            except Exception:
                pass
            time.sleep(.3)
        return None

    limit = 2 * a.every + 10  # a check right after an approval may be skipped once (approval changed)
    steps = []

    def change(name, statement, table, kinds, reapprove=True):
        since = time.time()
        sql(statement)
        want = {(table, k) for k in kinds}
        detected = wait_check(lambda sc: want <= {(d['table'], d['kind']) for d in sc.get('drift') or []}, since, limit)
        _, sc = schema_state()
        steps.append({'step': name, 'statement': statement, 'expect': sorted(want), 'detected_s': detected,
                      'drift': sc.get('drift'), 'fenced': sc.get('fenced')})
        s.note(name, **steps[-1])
        if reapprove:
            approve(name)
            since = time.time()
            steps[-1]['cleared_s'] = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), since, limit)

    def cut():
        ev = s.cut()
        return {'exit': ev['exit'], 'type': ev.get('type'), 'reason': ev.get('reason'), 'tables': ev.get('tables'), 'id': ev.get('id')}

    srclog, ctl = SourceLog(f'verdandi-cdc-{a.node}'), None
    cuts, t_log = {}, time.time()
    try:
        approve('initial')
        s.start()
        s.wait_started()
        srclog.enable()
        t_log = time.time()
        env = dict(vslice.capture_env(s), VERDANDI_SCHEMA_CATALOG=str(catalog), VERDANDI_SCHEMA_EVERY=str(a.every))
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=env)
        ctl.wait_mode('NORMAL', 60)
        th = threading.Thread(target=sample, daemon=True)
        th.start()
        since = time.time()
        steps.append({'step': 'baseline', 'detected_s': wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), since - a.every, limit)})
        s.note('baseline', **steps[-1])
        cuts['baseline'] = cut()

        change('column_added', f'ALTER TABLE public.{PROBE} ADD COLUMN c int', f'public.{PROBE}', ['column_added', 'publication_columns'])
        change('column_type', f'ALTER TABLE public.{PROBE} ALTER COLUMN c TYPE bigint', f'public.{PROBE}', ['column_type'])
        change('column_not_null', f'ALTER TABLE public.{PROBE} ALTER COLUMN c SET NOT NULL', f'public.{PROBE}', ['column_not_null'])
        change('column_removed', f'ALTER TABLE public.{PROBE} DROP COLUMN c', f'public.{PROBE}', ['column_removed', 'publication_columns'])
        change('primary_key', f'ALTER TABLE public.{PROBE} DROP CONSTRAINT {PROBE}_pkey, ADD PRIMARY KEY (id, a)',
               f'public.{PROBE}', ['primary_key'])

        # Fence on an approved table of the cut spec: refused while fenced, still refused once the change is undone
        # (only a new approval lifts a fence), served again after the approval.
        change('replica_identity', 'ALTER TABLE public.lot REPLICA IDENTITY FULL', 'public.lot', ['replica_identity'], reapprove=False)
        cuts['fenced'] = cut()
        since = time.time()
        sql('ALTER TABLE public.lot REPLICA IDENTITY DEFAULT')
        steps[-1]['undone_s'] = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), since, limit)
        cuts['undone_not_approved'] = cut()
        approve('replica_identity')
        cuts['approved'] = cut()

        change('publication_columns', f'BEGIN; ALTER PUBLICATION {PUB} DROP TABLE public.{PROBE}; '
               f'ALTER PUBLICATION {PUB} ADD TABLE public.{PROBE} (id, a); COMMIT', f'public.{PROBE}', ['publication_columns'])
        change('publication_membership', f'ALTER PUBLICATION {PUB} DROP TABLE public.{PROBE}', f'public.{PROBE}',
               ['publication_membership'])
        change('unapproved_published', f'CREATE TABLE public.{OTHER}(id int PRIMARY KEY); ALTER PUBLICATION {PUB} ADD TABLE public.{OTHER}',
               '', ['unapproved_published_count'], reapprove=False)
        steps[-1]['fenced_none'] = not (steps[-1]['fenced'] or [])
        since = time.time()
        sql(f'ALTER PUBLICATION {PUB} DROP TABLE public.{OTHER}; DROP TABLE public.{OTHER}')
        steps[-1]['undone_s'] = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), since, limit)

        # The check statement waits on a lock past its deadline; the next check after the lock is released succeeds.
        # On the standby the lock arrives only with a running-transactions record, so the locking transaction logs one.
        hold = a.every + 6
        snapshot = 'SELECT pg_log_standby_snapshot(); ' if a.node == 'standby' else ''
        locker = subprocess.Popen(['docker', 'exec', NODE, 'psql', '-U', 'postgres', '-d', 'verdandimes', '-c',
                                   f'BEGIN; LOCK TABLE pg_catalog.pg_publication_rel IN ACCESS EXCLUSIVE MODE; {snapshot}'
                                   f'SELECT pg_sleep({hold}); COMMIT;'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        since = time.time()
        timed_out = wait_check(lambda sc: bool(sc.get('error')), since, hold + 5)
        _, sc = schema_state()
        err = sc.get('error')
        locker.wait(hold + 30)
        released = time.time()
        recovered = wait_check(lambda sc: not sc.get('error') and not sc.get('drift'), released, limit)
        steps.append({'step': 'check_timeout', 'hold_s': hold, 'error_s': timed_out, 'error': err, 'recovered_s': recovered,
                      'locker_err': locker.stderr.read()[-500:]})
        s.note('check_timeout', **steps[-1])
        time.sleep(3)
    finally:
        stop.set()
        t_end = time.time()
        if ctl:
            ctl.close()
        srclog.disable()
        s.stop()
        s.close()
        cleanup_probes()

    # verdandi_monitor's statements from the statement log, by kind.
    lines = srclog.lines(t_log, t_end)
    stmt = re.compile(r'user=verdandi_monitor db=\S* LOG:\s+(statement:|execute [^:]*:)\s*(.*)')
    kinds = {'schema_check': 0, 'sampler': 0, 'other': 0}
    others = []
    for l in lines:
        m = stmt.search(l)
        if not m:
            continue
        text = m.group(2)
        if text.startswith('/* ' + TAG):
            kinds['schema_check'] += 1
        elif text.startswith(SAMPLER):  # the log line holds the first line of the statement only
            kinds['sampler'] += 1
        else:
            kinds['other'] += 1
            others.append(text[:160])
    log = srclog.summary(t_log, t_end)
    monitor_reads = sum(v['table_reads'] for k, v in log.items() if k.split('|')[1] == 'verdandi_monitor')

    # Names in the catalog: approved tables only.
    con = sqlite3.connect(catalog)
    dump = '\n'.join(str(r) for t in ('schema_approvals', 'schema_observations', 'schema_fences')
                     for r in con.execute(f'SELECT * FROM {t}'))
    observations = con.execute('SELECT count(*) FROM schema_observations').fetchone()[0]
    snapshots = con.execute('SELECT count(*) FROM snapshots').fetchone()[0]
    fences_left = con.execute('SELECT tbl FROM schema_fences').fetchall()
    con.close()

    audits = [json.loads(l) for l in (s.out / 'control' / 'admission.jsonl').read_text().splitlines() if l.strip()]
    drift_audits = [{'utc': e['utc'], 'drift': [(d['table'], d['kind']) for d in e['data']['drift'] or []],
                     'fenced': e['data']['fenced']} for e in audits if e['type'] == 'SCHEMA_DRIFT_CHANGED']
    by = {x['step']: x for x in steps}
    change_steps = ['column_added', 'column_type', 'column_not_null', 'column_removed', 'primary_key', 'replica_identity',
                    'publication_columns', 'publication_membership', 'unapproved_published']
    window = a.every + 3  # one check interval, plus the time to read /status
    checks = {
        'baseline_clean': by['baseline']['detected_s'] is not None and cuts['baseline']['exit'] == 0,
        'each_change_within_one_interval': all(by[k]['detected_s'] is not None and by[k]['detected_s'] <= window for k in change_steps),
        'each_approval_cleared': all(by[k].get('cleared_s') is not None for k in change_steps if 'cleared_s' in by[k]),
        'cut_refused_while_fenced': cuts['fenced']['exit'] == 3 and cuts['fenced']['reason'] == 'schema_drift'
            and cuts['fenced']['tables'] == ['public.lot'],
        'cut_refused_after_undo_until_approved': cuts['undone_not_approved']['exit'] == 3 and cuts['approved']['exit'] == 0,
        'registered_copies_kept': snapshots >= 1 and not fences_left,
        'unapproved_count_fences_nothing': by['unapproved_published']['fenced_none'],
        'unapproved_names_never_stored': OTHER not in dump and 'mes_audit' not in dump,
        'monitor_statements_sampler_and_tagged_only': kinds['other'] == 0 and kinds['schema_check'] > 0,
        'monitor_no_table_reads': monitor_reads == 0,
        'monitor_sessions_at_most_2': max(peaks or [0]) <= 2,
        'no_capture_metrics_stale': not [x for x in timeline if x.get('verdict') == 'CAPTURE_METRICS_STALE'],
        'check_timeout_then_recovered': by['check_timeout']['error_s'] is not None and by['check_timeout']['recovered_s'] is not None,
    }
    summary = {'node': a.node, 'checks': checks, 'passed': all(checks.values()), 'every': a.every, 'steps': steps, 'cuts': cuts,
               'approvals': approvals, 'drift_audits': drift_audits, 'monitor_statements': kinds, 'monitor_other': others[:20],
               'monitor_table_reads': monitor_reads, 'monitor_peak_sessions': max(peaks or [0]), 'observations': observations,
               'samples': len(timeline)}
    (s.out / 'timeline.json').write_text(json.dumps(timeline, indent=1))
    (s.out / 'summary.json').write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps({'checks': checks, 'passed': summary['passed']}, indent=1))


def vslice_time(at):
    """Go's RFC 3339 time with nanoseconds and offset, as epoch seconds."""
    from datetime import datetime
    m = re.match(r'(.*T\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$', at)
    base, frac, tz = m.groups()
    frac = (frac or '.0')[:7]
    return datetime.fromisoformat(base + frac + ('+00:00' if tz == 'Z' else tz)).timestamp()


if __name__ == '__main__':
    main()
