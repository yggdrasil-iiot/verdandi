"""S2 gate of the vertical slice: point-in-time copies (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.3, §5).

  python s2_cut.py <out-dir> --bin-dir <dir with verdandi-fanout.exe and sqlite3.dll> [--writer-seconds 90]
                  [--engine pgmes|mysqlmes|oraclemes|mssqlmes]

One run on the primary of the MES source (mes_env.py up first), collector src/intake-pg; with --engine mysqlmes on
the MySQL MES source (mes_env_mysql.py up first, node source), where the lost slot of step 3 is binary logs purged past
the stopped collector's position; with --engine oraclemes on the Oracle MES source (mes_env_oracle.py up and tls first,
node source), where it is the online redo groups switched past the stopped collector's restart SCN and the archived redo
deleted with RMAN; with --engine mssqlmes on the SQL Server MES source (mes_env_mssql.py up first, node primary), where
it is the change rows the CDC cleanup removed past the stopped collector's position (engine_mssqlmes stall_until_lost):
  1. live cuts every 15 s while the writer runs at 50 tx/s; each is checked against the change history
     replayed up to its position (verdandi-cdc verify-cut, no source);
  2. after the writer stops and the sink has caught up: one cut checked against the source as well, and a
     second cut of the unchanged sink that must return the registered snapshot (cut_exists);
  3. the replication slot is lost (stall_until_lost) and the restarted collector dies during the resync, so
     the GAP stays open: the cut must be refused (open_gap) and register nothing;
  4. after the resync: one cut checked against the source; then every earlier cut is checked again
     (files and history) to show that later changes, the GAP and the resync left them intact. On MySQL a resync
     with no new transaction ends at the quiesced cut's position, so its cut would be that registered snapshot;
     a 3 s writer run first moves the position (on PostgreSQL the new slot already does). SQL Server likewise: its
     CDC maximum LSN moves only with a captured change, so the same writer run follows the resync.
"""
import argparse, json, sys, time

from vslice import engine_arg, slice_for


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--writer-seconds', type=int, default=90)
    ap.add_argument('--rate', type=float, default=50)
    engine_arg(ap)
    a = ap.parse_args()
    s = slice_for(a.engine, a.out, a.bin_dir, 'vs_s2')
    cuts = []
    s.reset()
    s.note('source_before', counts=s.source_counts())
    try:
        s.start()
        s.note('initial_sync_done', seconds=s.wait_started())

        # 1. live cuts under the writer
        w = s.writer(a.writer_seconds, a.rate)
        end = time.time() + a.writer_seconds
        while time.time() < end - 10:
            time.sleep(15)
            ev = s.cut()
            ev['phase'] = 'live'
            if ev['type'] == 'cut':
                ev['verify'] = s.verify_cut(ev['manifest'], False)
                cuts.append(ev)
            s.note('cut', **ev)
        s.note('writer_done', writer=s.writer_result(w))

        # 2. quiesced cut against the source, then a repeated cut of the unchanged sink
        v, sec = s.catch_up()
        s.note('caught_up', seconds=sec, verify=v)
        ev = s.cut()
        ev['phase'] = 'quiesced'
        ev['verify'] = s.verify_cut(ev['manifest'], True)
        cuts.append(ev)
        s.note('cut', **ev)
        again = s.cut()
        s.note('cut_again', **again)
        repeat_ok = again['type'] == 'cut_exists' and again['id'] == ev['id']

        # 3. open GAP: slot lost, restart dies inside the resync
        s.stop()
        s.note('slot_lost', gap=s.engine.stall_until_lost(s.node, s.slot, []))
        p = s.start('during_resync:1')
        p.wait(timeout=900)
        state = s.coverage()
        s.note('resync_crashed', exit=p.returncode, coverage=state)
        before = s.catalog_count()
        refused = s.cut()
        leftovers = sorted(x.name for x in (s.store / 'snapshots').iterdir() if x.name.endswith('.part'))
        after = s.catalog_count()
        s.note('cut_open_gap', **refused, catalog_before=before, catalog_after=after, part_dirs=leftovers)
        refuse_ok = (p.returncode == 77 and state == 'GAP' and refused['type'] == 'cut_refused' and refused.get('reason') == 'open_gap'
                     and refused['exit'] == 3 and after == before and not leftovers)

        # 4. after the resync
        s.start()
        v, sec = s.catch_up(resyncs=1)
        s.note('resynced', seconds=sec, verify=v)
        if a.engine in ('mysqlmes', 'mssqlmes'):
            s.note('writer_after_resync', writer=s.writer_result(s.writer(3, a.rate)))
            v2, sec2 = s.catch_up()
            s.note('caught_up_after_resync', seconds=sec2, verify=v2)
        ev = s.cut()
        ev['phase'] = 'after_resync'
        ev['verify'] = s.verify_cut(ev['manifest'], True)
        cuts.append(ev)
        s.note('cut', **ev)
        recheck = [s.verify_cut(c['manifest'], False) for c in cuts]
        s.note('recheck', results=recheck)
    finally:
        s.close()
    s.note('source_after', counts=s.source_counts())

    live = [c for c in cuts if c['phase'] == 'live']
    res = {
        'cuts': len(cuts), 'live_cuts': len(live),
        'all_cuts_equal': all(c['verify']['equal'] for c in cuts),
        'source_checked': [c['phase'] for c in cuts if 'source_missing' in c['verify']],
        'repeat_returns_registered': repeat_ok,
        'open_gap_refused': refuse_ok,
        'gap_resynced': v['gap_resynced'],
        'recheck_equal': all(r['equal'] for r in recheck),
        'catalog_snapshots': s.catalog_count(),
        # A quiesced cut at the position of the last live one (the writer ended before the quiesce) returns that
        # registered cut (cut_exists), so the catalog holds one snapshot per distinct cut id, not per request.
        'distinct_cuts': len({c['id'] for c in cuts}),
    }
    res['pass'] = (res['all_cuts_equal'] and len(res['source_checked']) == 2 and len(live) >= 3 and repeat_ok and refuse_ok
                   and v['gap_resynced'] >= 1 and res['recheck_equal'] and res['catalog_snapshots'] == res['distinct_cuts'])
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    s.note('result', **res)
    sys.exit(0 if res['pass'] else 1)


if __name__ == '__main__':
    main()
