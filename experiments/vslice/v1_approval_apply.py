"""Applying a new approval version without a hand step (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4.5),
on the live primary or, with --node standby, from a logical slot on the standby (changes are made on the primary).
The collector runs under verdandi-fanout collector-supervise, which writes its configuration from
the catalog's latest approval and restarts it when a newer version is recorded; the restarted collector reads the
tables whose approved columns changed again with a Debezium blocking snapshot (in-process signal channel, the slot
is kept) and records the version in sink_approval. The controller runs the schema check every --every ticks.
The writer runs at 50 tx/s while the column is added (40 s), at 2 tx/s while version 2 is applied (a plant's steady
traffic; the idle source is spike_quiet.py), and at 50 tx/s again while version 3 is applied:

  baseline      approval version 1 (lot, inspection, defect); the sink records version 1; a cut is served
  added         as postgres, lot gains a column v1new with a value in every row: drift fences lot, cut refused
                (schema_drift), no retained row carries v1new (the collector filter)
  approved      schema-approve version 2: the next cut is refused with approval_not_applied until the supervisor
                restarted the collector and the snapshot committed; the first apply crashes inside the snapshot's
                sink transaction (VERDANDI_CDC_FAULT during_approval_resync:1) and the restarted collector requests the
                snapshot again; then every lot row carries v1new, the sink equals the source, a cut is served
  removed       v1new is dropped and version 3 approved: the snapshot rewrites lot without it

Throughout: no GAP, no sink transaction inside a range the collector's idle check found empty, every audited
transaction streamed, no sink_keys drift before the drop (the drop itself is the sink-side detection path), statement
logging on, and no statement of verdandi_capture writes to the source.

  python v1_approval_apply.py <out-dir> --bin-dir <dir> [--every 10] [--poll 15] [--node primary|standby]
"""
import argparse, json, os, re, subprocess, threading, time
from pathlib import Path

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice, Controller, SourceLog, api
from s6_least_privilege import NODE, JOB_MIB
from v1_schema import PUB, sql, schema_state, vslice_time

SLOT = 'vs_v1apply'
TABLES = 'public.defect,public.inspection,public.lot'
COL = 'v1new'
FAULT = 'during_approval_resync:1'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--every', type=int, default=10)
    ap.add_argument('--poll', type=int, default=15)
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
    a = ap.parse_args()
    out = Path(a.out)
    os.environ['VERDANDI_VS_BIN'] = a.bin_dir
    s = Slice(out, a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.supervise = (catalog, a.poll)
    s.reset()
    sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

    def sink(q):
        return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)

    def sink_version():
        v = sink(f"SELECT version FROM sink_approval WHERE slot='{SLOT}'")
        return int(v) if v else None

    def events(kind):
        return [json.loads(l) for l in (s.out / 'collector.jsonl').read_text().splitlines()
                if l.startswith('{') and f'"type":"{kind}"' in l]

    approvals = []

    def approve(note):
        r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'v1-harness', TABLES],
                           capture_output=True, text=True)
        ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        if r.returncode != 0 or not ev:
            raise RuntimeError(f'schema-approve failed: {r.stderr[-1500:]}')
        approvals.append(dict(ev[-1], note=note, t=round(time.time() - s.t0, 1)))
        s.note('approved', **approvals[-1])
        return ev[-1]['version']

    def cut():
        ev = s.cut()
        return {'exit': ev['exit'], 'type': ev.get('type'), 'reason': ev.get('reason'), 'id': ev.get('id'),
                'sink_version': ev.get('sink_version'), 'approval_version': ev.get('approval_version'),
                't': round(time.time() - s.t0, 1)}

    def cut_when_consistent(timeout=180):
        """The first cut served after an apply; refusals until then (approval_catching_up while the cursor is
        before the position read after the snapshot)."""
        refused, t = [], time.time()
        while time.time() - t < timeout:
            c = cut()
            if c['exit'] == 0:
                return c, refused
            refused.append(c)
            time.sleep(1)
        return c, refused

    restarts = []

    def keep_running():
        """The supervisor exits with the collector's code when the collector ends by itself (the fault): start it
        again without the fault, as a service manager would."""
        if s.p.poll() is not None:
            restarts.append({'exit': s.p.returncode, 't': round(time.time() - s.t0, 1)})
            s.note('supervisor_exit', **restarts[-1])
            s.start()

    def wait_applied(version, timeout=300):
        t = time.time()
        while time.time() - t < timeout:
            keep_running()
            if sink_version() == version:
                return round(time.time() - t, 1)
            time.sleep(.5)
        return None

    def wait_drift(kind, since, timeout):
        t = time.time()
        while time.time() - t < timeout:
            try:
                _, sc = schema_state()
                at = sc.get('at')
                if at and vslice_time(at) > since and any(d['table'] == 'public.lot' and d['kind'] == kind for d in sc.get('drift') or []):
                    return round(vslice_time(at) - since, 1)
            except Exception:
                pass
            time.sleep(.3)
        return None

    timeline, stop = [], threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st, sc = schema_state()
                cs = st.get('capture_state') or {}
                timeline.append({'t': round(time.time() - s.t0, 1), 'mode': st.get('mode'), 'verdict': cs.get('verdict'),
                                 'version': sc.get('approval_version'), 'error': sc.get('error'),
                                 'drift': [(d['table'], d['kind']) for d in sc.get('drift') or []], 'fenced': sc.get('fenced')})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'error': 'status: ' + str(e)})

    limit = 2 * a.every + 10
    steps, cuts, writers = {}, {}, []
    srclog, ctl, w = SourceLog(f'verdandi-cdc-{a.node}'), None, None
    t_log = time.time()
    try:
        approve('initial')
        srclog.enable()
        t_log = time.time()
        s.start()
        steps['initial_sync_s'] = s.wait_started()
        steps['baseline_sink_version'] = sink_version()
        env = dict(vslice.capture_env(s), VERDANDI_SCHEMA_CATALOG=str(catalog), VERDANDI_SCHEMA_EVERY=str(a.every))
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=env)
        ctl.wait_mode('NORMAL', 60)
        threading.Thread(target=sample, daemon=True).start()
        time.sleep(a.every + 3)
        cuts['baseline'] = cut()

        # added: an unapproved column with a value in every row, while the writer runs
        w = s.writer(40)
        time.sleep(10)
        since = time.time()
        sql(f"ALTER TABLE public.lot ADD COLUMN {COL} text NOT NULL DEFAULT 'v1new-' || floor(random() * 1000)::text")
        steps['added_detected_s'] = wait_drift('column_added', since, limit)
        cuts['added'] = cut()
        steps['added_sink_rows_with_col'] = int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='public.lot' AND row ? '{COL}'") or 0)
        writers.append(Slice.writer_result(w))  # version 2 is applied on an idle source, version 3 under the writer
        w = None

        # approved: version 2; the first apply crashes inside the snapshot transaction
        s.stop()
        s.start(fault=FAULT)
        s.wait_started()
        # A slow writer stands for a plant's steady traffic while the snapshot runs and the cursor catches up.
        w = s.writer(150, rate=2, seed=13)
        t_approve = time.time()
        approve('column_added')
        cuts['approved_not_applied'] = cut()
        steps['approved_applied_s'] = wait_applied(2)
        cuts['approved_applied'], cuts['approved_refused_after_apply'] = cut_when_consistent()
        writers.append(Slice.writer_result(w))
        w = None
        v, took = s.catch_up()
        steps['approved_verify'], steps['approved_catch_up_s'] = v, took
        steps['approved_lot_rows'] = int(sink("SELECT count(*) FROM state_rows WHERE tbl='public.lot' AND NOT deleted") or 0)
        steps['approved_lot_rows_with_col'] = int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='public.lot' AND NOT deleted AND row ? '{COL}'") or 0)
        steps['approved_s_from_approval'] = round(time.time() - t_approve, 1)

        # removed: the column goes, version 3 drops it from the sink rows
        w = s.writer(60, seed=11)
        time.sleep(5)
        since = time.time()
        steps['removed_t'] = round(since - s.t0, 1)
        sql(f'ALTER TABLE public.lot DROP COLUMN {COL}')
        steps['removed_detected_s'] = wait_drift('column_removed', since, limit)
        approve('column_removed')
        steps['removed_applied_s'] = wait_applied(3)
        cuts['removed_during_writer'], cuts['removed_refused_after_apply'] = cut_when_consistent()
        writers.append(Slice.writer_result(w))
        w = None
        v, took = s.catch_up()
        steps['removed_verify'], steps['removed_catch_up_s'] = v, took
        steps['removed_lot_rows_with_col'] = int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='public.lot' AND NOT deleted AND row ? '{COL}'") or 0)
        cuts['removed_applied'] = cut()
        time.sleep(a.every + 3)
    finally:
        stop.set()
        if w:
            w.kill()
        t_end = time.time()
        if ctl:
            ctl.close()
        srclog.disable()
        s.stop()
        s.close()
        sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

    applied = events('approval_applied')
    # The collector's idle check (Handler.quiet) is wrong if a sink transaction committed in (cursor, consistent]
    # arrived after it.
    quiet = events('approval_consistent')
    inside = [int(sink(f"SELECT count(*) FROM sink_txns WHERE slot='{SLOT}' AND src_pos > decode('{e['cursor']}','hex') "
                       f"AND src_pos <= decode('{e['consistent']}','hex')") or 0) for e in quiet]
    coverage = [r.split('|') for r in sink(f"SELECT state, coalesce(detail,''), encode(from_pos,'hex'), encode(to_pos,'hex') "
                                           f"FROM sink_coverage WHERE slot='{SLOT}' ORDER BY seq").splitlines()]
    final = sink(f"SELECT a.version, encode(a.consistent_pos,'hex'), encode(c.src_pos,'hex') FROM sink_approval a "
                 f"JOIN sink_cursor c USING (slot) WHERE slot='{SLOT}'").split('|')
    lines = srclog.lines(t_log, t_end)
    capture = [l for l in lines if 'user=verdandi_capture' in l]
    stmt = re.compile(r'LOG:\s+(?:statement|execute [^:]*):\s*(.*)')
    writes = sorted({m.group(1)[:160] for l in capture for m in [stmt.search(l)] if m and re.match(
        r'(?i)\s*(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|GRANT|LOCK)\b', m.group(1))})
    repl = sorted({l.split('received replication command:', 1)[1].strip()[:200] for l in capture if 'received replication command' in l})
    # Until the column is dropped the sink rows must always match the version they were written under; the drop
    # itself is the sink-side detection path (b) and may report sink_keys until version 3 applies.
    sink_keys = [x for x in timeline if x['t'] < steps.get('removed_t', 1e9) and any(k == 'sink_keys' for _, k in x.get('drift') or [])]
    checks = {
        'baseline_version_1_and_cut': steps['baseline_sink_version'] == 1 and cuts['baseline']['exit'] == 0,
        'added_fenced_and_filtered': steps['added_detected_s'] is not None and cuts['added']['reason'] == 'schema_drift'
            and steps['added_sink_rows_with_col'] == 0,
        'cut_refused_until_applied': cuts['approved_not_applied']['exit'] == 3 and cuts['approved_not_applied']['reason'] == 'approval_not_applied'
            and cuts['approved_applied']['exit'] == 0,
        'cut_after_apply_only_waits_for_consistency': all(
            c['reason'] == 'approval_catching_up' for k in ('approved_refused_after_apply', 'removed_refused_after_apply') for c in cuts[k])
            and cuts['removed_during_writer']['exit'] == 0,
        'resync_spans_cursor_to_consistent': all(c[2] < c[3] for c in coverage if c[0] == 'APPROVAL_RESYNCED')
            and final[0] == '3' and final[1] <= final[2],
        'fault_inside_snapshot_then_reapplied': [r['exit'] for r in restarts] == [77]
            and [e['version'] for e in applied if e.get('snapshot') == 'true' or e.get('snapshot') is True] == [2, 3],
        'every_lot_row_has_new_column': steps['approved_lot_rows'] > 0 and steps['approved_lot_rows_with_col'] == steps['approved_lot_rows'],
        'sink_equals_source_after_each_apply': all(steps[k]['state_equal'] and steps[k]['audit_txns_not_in_stream'] == 0
                                                   for k in ('approved_verify', 'removed_verify')),
        'removed_column_gone': steps['removed_applied_s'] is not None and steps['removed_lot_rows_with_col'] == 0
            and cuts['removed_applied']['exit'] == 0,
        'idle_check_holds': all(n == 0 for n in inside),
        'no_gap': not [c for c in coverage if c[0] == 'GAP'] and [c[0] for c in coverage].count('APPROVAL_RESYNCED') == 2,
        'no_sink_keys_drift': not sink_keys,
        'writer_without_failures': all(x['failures'] == 0 for x in writers),
        'no_capture_writes': not writes,
        'replication_commands_pgoutput_and_publication_only': bool(repl) and all(
            'test_decoding' not in c and ('START_REPLICATION' not in c or PUB in c) for c in repl),
    }
    summary = {'node': a.node, 'checks': checks, 'passed': all(checks.values()), 'every': a.every, 'poll': a.poll, 'steps': steps,
               'cuts': cuts, 'approvals': approvals, 'restarts': restarts, 'approval_applied': applied, 'approval_consistent': quiet,
               'txns_inside_checked_range': inside, 'coverage': coverage,
               'sink_approval_final': final,
               'writers': writers, 'capture_writes': writes, 'replication_commands': repl, 'sink_keys_samples': sink_keys[:5],
               'samples': len(timeline)}
    (s.out / 'timeline.json').write_text(json.dumps(timeline, indent=1))
    (s.out / 'summary.json').write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps({'checks': checks, 'passed': summary['passed']}, indent=1))


if __name__ == '__main__':
    main()
