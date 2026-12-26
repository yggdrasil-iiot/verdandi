"""Collector column filter of the approval scope (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §5.4, §10) and
the registered poll.interval.ms 100 (docs/PROTECTION-DBZ-RESULT-PG-20261029.md), on the live primary.

The approval covers lot, inspection and defect. As postgres the harness then adds an unapproved column v1secret to
lot, with a value in every row, and starts the collector from an empty sink:

  snapshot   the initial sync reads lot by JDBC; no retained lot row may carry v1secret
  stream     an UPDATE sets v1secret on one row; the streamed row may not carry it either
  flow       the column is dropped, the writer runs, and the sink catches up with the source (S1 check),
             audit tokens included

--variant unfiltered starts the collector with the plain mes.properties (no columns) as the negative control: the
column reaches the sink in both paths.

  python v1_intake_columns.py <out-dir> --bin-dir <dir> [--variant filtered|unfiltered]
"""
import argparse, json, os, re, subprocess, time

import vslice
import cdc_matrix as cm  # on the path once vslice is imported
from vslice import Slice
from s6_least_privilege import JOB_MIB
from v1_schema import PUB, sql

SLOT = 'vs_v1cols'
TABLES = 'public.defect,public.inspection,public.lot'
COL = 'v1secret'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--variant', choices=('filtered', 'unfiltered'), default='filtered')
    ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
    a = ap.parse_args()
    os.environ['VERDANDI_VS_BIN'] = a.bin_dir
    s = Slice(a.out, a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
    catalog = s.store / 'catalog.sqlite'
    s.store.mkdir(parents=True, exist_ok=True)
    s.reset()
    sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

    def fanout(*args):
        r = subprocess.run([str(s.fanout), *args], capture_output=True, text=True)
        ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
        if r.returncode != 0 or not ev:
            raise RuntimeError(f'{args[0]} failed: {r.stderr[-1500:]}')
        s.note(args[0], **ev[-1])
        return ev[-1]

    def sink(q):
        return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)

    def lot_keys(where):
        """Distinct keys of the retained lot rows matching where, and how many rows matched."""
        n = int(sink(f"SELECT count(*) FROM raw_changes WHERE tbl='public.lot' AND row IS NOT NULL AND {where}") or 0)
        k = sink(f"SELECT string_agg(DISTINCT k, ',' ORDER BY k) FROM (SELECT jsonb_object_keys(row) k FROM raw_changes "
                 f"WHERE tbl='public.lot' AND row IS NOT NULL AND {where}) x")
        return n, sorted((k or '').split(',')) if k else []

    steps, w = {}, None
    try:
        fanout('schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'v1-harness', TABLES)
        approved = sorted(sql("SELECT string_agg(attname, ',') FROM pg_attribute WHERE attrelid='public.lot'::regclass "
                              "AND attnum > 0 AND NOT attisdropped").split(','))
        sql(f"ALTER TABLE public.lot ADD COLUMN {COL} text NOT NULL DEFAULT 'secret-snapshot'")
        if a.variant == 'filtered':
            cfg = s.out / 'intake.properties'
            steps['config'] = fanout('schema-intake-config', str(catalog), str(cm.INTAKE / 'mes.properties'), str(cfg))
            s.config = cfg
            steps['config']['text'] = cfg.read_text()

        s.start()
        steps['started_s'] = s.wait_started()
        n, keys = lot_keys("txn_key LIKE 'snapshot:%'")
        steps['snapshot'] = {'rows': n, 'keys': keys, 'secret_rows': int(sink(
            f"SELECT count(*) FROM raw_changes WHERE tbl='public.lot' AND row ? '{COL}'") or 0),
            'state_secret_rows': int(sink(f"SELECT count(*) FROM state_rows WHERE tbl='public.lot' AND row ? '{COL}'") or 0)}
        s.note('snapshot', **steps['snapshot'])

        seq = int(sink('SELECT coalesce(max(seq), 0) FROM raw_changes') or 0)
        sql(f"UPDATE public.lot SET {COL} = 'secret-stream' WHERE lot_id = (SELECT min(lot_id) FROM public.lot)")
        t = time.time()
        while int(sink(f"SELECT count(*) FROM raw_changes WHERE tbl='public.lot' AND seq > {seq}") or 0) == 0:
            if time.time() - t > 60:
                raise RuntimeError('streamed lot row did not arrive')
            time.sleep(.3)
        n, keys = lot_keys(f'seq > {seq}')
        steps['stream'] = {'arrived_s': round(time.time() - t, 1), 'rows': n, 'keys': keys,
                           'secret_values': int(sink(f"SELECT count(*) FROM raw_changes WHERE row::text LIKE '%secret-%'") or 0)}
        s.note('stream', **steps['stream'])

        if a.variant == 'filtered':
            sql(f'ALTER TABLE public.lot DROP COLUMN {COL}')
            w = s.writer(30)
            steps['writer'] = s.writer_result(w)
            w = None
            v, took = s.catch_up()
            steps['flow'] = {'catch_up_s': took, 'verify': v}
            s.note('flow', **steps['flow'])
    finally:
        if w:
            w.kill()
        s.stop()
        s.close()
        sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

    err = (s.out / 'collector.err').read_text(errors='replace')
    polls = sorted(set(re.findall(r'poll\.interval\.ms = (\d+)', err)))
    includes = sorted(set(re.findall(r'column\.include\.list = (\S*)', err)))
    snap, stream = steps['snapshot'], steps['stream']
    if a.variant == 'filtered':
        checks = {
            'snapshot_rows_present': snap['rows'] > 0,
            'snapshot_keys_are_approved_columns': snap['keys'] == approved,
            'snapshot_secret_absent': snap['secret_rows'] == 0 and snap['state_secret_rows'] == 0,
            'stream_keys_are_approved_columns': stream['rows'] > 0 and stream['keys'] == approved,
            'secret_values_absent': stream['secret_values'] == 0,
            'flow_caught_up': steps['flow']['verify']['state_equal'] and steps['flow']['verify']['audit_txns_not_in_stream'] == 0,
            'poll_interval_100': polls == ['100'],
        }
    else:
        checks = {
            'snapshot_secret_reached_sink': snap['secret_rows'] > 0,
            'stream_secret_reached_sink': COL in stream['keys'],
            'poll_interval_100': polls == ['100'],
        }
    summary = {'node': a.node, 'variant': a.variant, 'checks': checks, 'passed': all(checks.values()), 'approved_lot_columns': approved,
               'steps': steps, 'debezium_poll_interval_ms': polls, 'debezium_column_include_list': includes}
    (s.out / 'summary.json').write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps({'checks': checks, 'passed': summary['passed']}, indent=1))


if __name__ == '__main__':
    main()
