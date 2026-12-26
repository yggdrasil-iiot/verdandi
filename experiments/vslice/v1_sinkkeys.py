"""Sink key comparison of the V1 schema check (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4, path b) on
the live primary, with the collector capturing public.lot. A column that exists only between two checks never shows
in the catalog; only the retained rows carry its key.

  transient   as postgres: ADD COLUMN v1probe on lot, UPDATE one row, DROP COLUMN, all between two checks. The
              sink row carries the key; expected drift sink_keys on public.lot only, the cut refused until approval.
  source_err  the same change while the source statement fails at once (SELECT on pg_publication_tables revoked
              from PUBLIC) and the sink read succeeds: the rows read by the failed check must still be compared
              by the next check (fixed in b615d2c; before it they were skipped).

--variant old runs a binary built from ab9a280 and expects source_err to miss the key (negative control).

  python v1_sinkkeys.py <out-dir> --bin-dir <dir> [--every 10] [--variant fixed|old]
"""
import argparse, json, os, sqlite3, subprocess, threading, time

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice, Controller, api
from s6_least_privilege import JOB_MIB
from v1_schema import PUB, sql, schema_state, vslice_time

SLOT = 'vs_v1sink'
TABLES = 'public.defect,public.inspection,public.lot'
COL = 'v1probe'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--every', type=int, default=10)
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
    ap.add_argument('--variant', choices=('fixed', 'old'), default='fixed')
    a = ap.parse_args()
    os.environ['VERDANDI_VS_BIN'] = a.bin_dir
    s = Slice(a.out, a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.reset()

    def restore():
        sql('GRANT SELECT ON pg_catalog.pg_publication_tables TO PUBLIC')
        sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

    restore()
    approvals = []

    def approve(note):
        r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'v1-harness', TABLES],
                           capture_output=True, text=True)
        ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        if r.returncode != 0 or not ev:
            raise RuntimeError(f'schema-approve failed: {r.stderr[-1500:]}')
        approvals.append(dict(ev[-1], note=note))
        s.note('approved', **approvals[-1])

    timeline, stop = [], threading.Event()

    def sample():
        while not stop.wait(1):
            try:
                st, sc = schema_state()
                timeline.append({'t': round(time.time() - s.t0, 1), 'verdict': (st.get('capture_state') or {}).get('verdict'),
                                 'schema_at': sc.get('at'), 'version': sc.get('approval_version'), 'error': sc.get('error'),
                                 'drift': [(d['table'], d['kind']) for d in sc.get('drift') or []], 'fenced': sc.get('fenced')})
            except Exception as e:
                timeline.append({'t': round(time.time() - s.t0, 1), 'error': 'status: ' + str(e)})

    def wait_check(pred, since, timeout):
        t = time.time()
        while time.time() - t < timeout:
            try:
                _, sc = schema_state()
                at = sc.get('at')
                if at and vslice_time(at) > since and pred(sc):
                    return round(vslice_time(at) - since, 1), sc
            except Exception:
                pass
            time.sleep(.3)
        return None, schema_state()[1]

    def landed(since_seq, timeout=60):
        """Seconds until a retained lot row after since_seq carries the probe key."""
        t = time.time()
        while time.time() - t < timeout:
            n = cm.psql('verdandi-cdc-sink', s.engine.sink_db,
                        f"SELECT count(*) FROM raw_changes WHERE seq > {since_seq} AND tbl='public.lot' AND row ? '{COL}'")
            if n and int(n) > 0:
                return round(time.time() - t, 1)
            time.sleep(.3)
        return None

    def sink_seq():
        return int(cm.psql('verdandi-cdc-sink', s.engine.sink_db, 'SELECT coalesce(max(seq),0) FROM raw_changes') or 0)

    def transient_column():
        seq = sink_seq()
        sql(f'ALTER TABLE public.lot ADD COLUMN {COL} int')
        sql(f'UPDATE public.lot SET {COL} = 1 WHERE lot_id = (SELECT min(lot_id) FROM public.lot)')
        sql(f'ALTER TABLE public.lot DROP COLUMN {COL}')
        return landed(seq)

    def cut():
        ev = s.cut()
        return {'exit': ev['exit'], 'type': ev.get('type'), 'reason': ev.get('reason'), 'tables': ev.get('tables'), 'id': ev.get('id')}

    def kinds(sc):
        return sorted({(d['table'], d['kind']) for d in sc.get('drift') or []})

    limit = 2 * a.every + 10
    want = [('public.lot', 'sink_keys')]
    steps, cuts, ctl = {}, {}, None
    try:
        approve('initial')
        s.start()
        s.wait_started()
        env = dict(vslice.capture_env(s), VERDANDI_SCHEMA_CATALOG=str(catalog), VERDANDI_SCHEMA_EVERY=str(a.every))
        ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics(), env=env)
        ctl.wait_mode('NORMAL', 60)
        threading.Thread(target=sample, daemon=True).start()
        since = time.time()
        clean, _ = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), since - a.every, limit)

        # Control: an ordinary row change on lot leaves the sink keys equal to the approved columns.
        seq = sink_seq()
        sql('UPDATE public.lot SET product = product WHERE lot_id = (SELECT min(lot_id) FROM public.lot)')
        t = time.time()
        while sink_seq() <= seq and time.time() - t < 60:
            time.sleep(.3)
        since = time.time()
        _, sc = wait_check(lambda sc: not sc.get('error'), since, limit)  # a check that read the row
        steps['control'] = {'baseline_clean': clean is not None, 'drift': kinds(sc)}
        s.note('control', **steps['control'])
        cuts['baseline'] = cut()

        # transient: between two checks, without an error.
        _, sc0 = wait_check(lambda sc: not sc.get('error'), time.time(), limit)  # start right after a check
        land = transient_column()
        since = time.time()
        det, sc = wait_check(lambda sc: set(want) <= set(kinds(sc)), since, limit)
        steps['transient'] = {'landed_s': land, 'detected_s': det, 'drift': kinds(sc), 'drift_detail': sc.get('drift'),
                              'fenced': sc.get('fenced')}
        s.note('transient', **steps['transient'])
        cuts['transient_fenced'] = cut()
        approve('transient')
        cleared, _ = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), time.time(), limit)
        steps['transient']['cleared_s'] = cleared
        cuts['transient_approved'] = cut()

        # source_err: the change lands while the source statement fails; the sink read of that check succeeds.
        sql('REVOKE SELECT ON pg_catalog.pg_publication_tables FROM PUBLIC')
        revoked = time.time()
        err_s, sc = wait_check(lambda sc: bool(sc.get('error')), revoked, limit)
        first_err = sc.get('error')
        land = transient_column()
        t_land = time.time()
        read_s, sc = wait_check(lambda sc: bool(sc.get('error')), t_land, limit)  # a failed check read the row
        read_err = sc.get('error')
        sql('GRANT SELECT ON pg_catalog.pg_publication_tables TO PUBLIC')
        granted = time.time()
        rec_s, sc = wait_check(lambda sc: not sc.get('error'), granted, limit)
        det, sc2 = wait_check(lambda sc: set(want) <= set(kinds(sc)), granted, limit)
        steps['source_err'] = {'error_s': err_s, 'first_error': first_err, 'landed_s': land, 'failed_read_s': read_s,
                               'failed_read_error': read_err, 'recovered_s': rec_s, 'drift_after_recovery': kinds(sc),
                               'detected_s': det, 'drift': kinds(sc2), 'drift_detail': sc2.get('drift'), 'fenced': sc2.get('fenced')}
        s.note('source_err', **steps['source_err'])
        cuts['source_err'] = cut()
        if det is not None:
            approve('source_err')
            steps['source_err']['cleared_s'], _ = wait_check(lambda sc: not sc.get('drift') and not sc.get('error'), time.time(), limit)
        time.sleep(2)
    finally:
        stop.set()
        if ctl:
            ctl.close()
        s.stop()
        s.close()
        restore()

    con = sqlite3.connect(catalog)
    fences_left = con.execute('SELECT tbl FROM schema_fences').fetchall()
    observations = con.execute('SELECT count(*) FROM schema_observations').fetchone()[0]
    con.close()
    tr, se = steps['transient'], steps['source_err']
    only_sink = lambda d: d == want
    checks = {
        'control_no_drift': steps['control']['baseline_clean'] and steps['control']['drift'] == [] and cuts['baseline']['exit'] == 0,
        'transient_landed': tr['landed_s'] is not None,
        'transient_sink_keys_only': tr['detected_s'] is not None and only_sink(tr['drift']),
        'transient_cut_refused_then_served': cuts['transient_fenced']['exit'] == 3 and cuts['transient_fenced']['reason'] == 'schema_drift'
            and cuts['transient_approved']['exit'] == 0,
        'transient_cleared_by_approval': tr.get('cleared_s') is not None,
        'source_err_failed_check_read_the_row': se['error_s'] is not None and se['landed_s'] is not None and se['failed_read_s'] is not None,
        'source_err_recovered': se['recovered_s'] is not None,
    }
    if a.variant == 'fixed':
        checks['source_err_sink_keys_kept'] = se['detected_s'] is not None and only_sink(se['drift'])
        checks['source_err_cut_refused'] = cuts['source_err']['exit'] == 3
        checks['no_fences_left'] = not fences_left
    else:
        checks['old_binary_missed_sink_keys'] = se['detected_s'] is None
    summary = {'node': a.node, 'variant': a.variant, 'checks': checks, 'passed': all(checks.values()), 'every': a.every, 'steps': steps,
               'cuts': cuts, 'approvals': approvals, 'observations': observations, 'samples': len(timeline),
               'fences_left': fences_left}
    (s.out / 'summary.json').write_text(json.dumps(summary, indent=1))
    (s.out / 'timeline.json').write_text(json.dumps(timeline))
    print(json.dumps({'checks': checks, 'passed': summary['passed']}, indent=1))


if __name__ == '__main__':
    main()
