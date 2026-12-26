"""Oracle collector check (step 3 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §4): verdandi.intake.OracleMain on
the Oracle MES source keeps the retained sink's contract. Unregistered.

  python m2_oracle_collector.py <out-dir> --bin-dir <dir with verdandi-cdc.exe, verdandi-fanout.exe>
         [--steps initial,kill,redo,idle] [--without GRANT ...]

Steps (verdandi-prot-oracle started, mes_env_oracle.py up first; src/intake-pg built):
  initial  initial sync under the budget, then 30 s of MES load; the sink equals the source and every audit token
           streamed (verdandi-cdc verify oraclemes)
  kill     hard kill during load, start again: the stream resumes from the offsets, the sink equals the source again
  redo     collector stopped, load, the online groups switched past its restart SCN and the archived redo deleted with
           RMAN: the start records GAP and resyncs (GAP_RESYNCED), the sink equals the source again
  idle     the reconciler's wait position set to the source's CURRENT_SCN, then a transaction outside the captured
           tables: the sink reaches it within 60 s, through the cursor or through sink_cursor.quiet_pos (the
           heartbeat's restart SCN, which moves only with commits mined after it); `via` records which. The cursor's
           resume text follows the restart SCN without a captured change (it reaches the wait position too)
Every run also records what the collector's account owns on the source (log.mining.read.only=true: nothing) and,
with --without, runs with those grants removed from it (mes_env_oracle.py capture --without), restored at the end.
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
os.environ.setdefault('VERDANDI_VS_BIN', next((sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == '--bin-dir'), ''))
os.environ.setdefault('VERDANDI_CDC_BIN', str(Path(os.environ['VERDANDI_VS_BIN']) / 'verdandi-cdc.exe'))
os.environ.setdefault('MSYS_NO_PATHCONV', '1')
from vslice import Slice, cm  # noqa: E402
from engine_oraclemes import ORACLEMES  # noqa: E402
import mes_env_oracle as env  # noqa: E402

SLOT = 'oraclemes_m2'
IDLE_TABLE = f"""DECLARE n NUMBER;
BEGIN
  SELECT COUNT(*) INTO n FROM dba_tables WHERE owner = '{env.SCHEMA}' AND table_name = 'M2_IDLE';
  IF n = 0 THEN EXECUTE IMMEDIATE 'CREATE TABLE {env.SCHEMA}.m2_idle(n NUMBER)'; END IF;
END;
/
INSERT INTO {env.SCHEMA}.m2_idle VALUES (1);
COMMIT;"""


def load(s, name, seconds, rate=30):
    prof = {'dsn': s.engine.writer_dsn, 'conns': 4, 'max_ops': 5, 'seed': 7, 'queue_cap': 4000, 'timeout_ms': 10000,
            'phases': [{'name': name, 'seconds': seconds, 'rate': rate, 'read_frac': 0.0}], 'out': str(s.out / f'load-{name}')}
    p = s.out / f'profile-{name}.json'
    p.write_text(json.dumps(prof))
    return subprocess.Popen([str(cm.BIN), 'mes-load', str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def q(sql, pdb=False):
    return env.sysdba(env.Q + (f'ALTER SESSION SET CONTAINER = {env.PDB};\n' if pdb else '') + sql + '\nEXIT\n')


def rman(text):
    r = subprocess.run(['docker', 'exec', '-i', env.NAME, 'rman', 'target', '/'], capture_output=True, text=True,
                       input=text, timeout=600)
    if r.returncode or 'RMAN-' in r.stdout:
        raise RuntimeError(f'rman: {r.stdout[-2000:]} {r.stderr[-500:]}')
    return r.stdout


def sink(sql):
    return cm.psql('verdandi-cdc-sink', ORACLEMES.sink_db, sql)


def owned():
    """Objects the collector's account owns, in the root and the PDB (log.mining.read.only=true: none)."""
    sql = f"SELECT COUNT(*) FROM dba_objects WHERE owner = '{env.CAPTURE}';"
    return {'root': int(q(sql).split()[-1]), 'pdb': int(q(sql, pdb=True).split()[-1])}


def cursor_pos():
    c, qp = sink("SELECT ('x'||encode(src_pos,'hex'))::bit(64)::bigint || ',' || "
                 f"coalesce(('x'||encode(quiet_pos,'hex'))::bit(64)::bigint, 0) FROM sink_cursor WHERE slot='{SLOT}'").split(',')
    return int(c), int(qp)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--bin-dir', required=True)
    ap.add_argument('--steps', default='initial,kill,redo,idle')
    ap.add_argument('--without', action='append', default=[])
    a = ap.parse_args()
    steps = a.steps.split(',')
    s = Slice(a.out, a.bin_dir, SLOT, node='source', engine=ORACLEMES())
    env.capture(a.without)
    res = {'source': s.source_counts(), 'without': a.without, 'owned_before': owned()}
    s.reset()
    try:
        s.start()
        res['initial_sync_s'] = s.wait_started()
        if 'initial' in steps:
            w = load(s, 'initial', 30)
            w.wait()
            v, t = s.catch_up()
            res['initial'] = {'verify': v, 'catch_up_s': t}
            s.note('initial', **res['initial'])

        if 'kill' in steps:
            w = load(s, 'kill', 40)
            time.sleep(15)
            s.stop()
            s.note('killed')
            time.sleep(5)
            s.start()
            w.wait()
            v, t = s.catch_up()
            res['kill'] = {'verify': v, 'catch_up_s': t, 'starts': s.started_count()}
            s.note('kill', **res['kill'])

        if 'redo' in steps:
            s.stop()
            w = load(s, 'redo', 15)
            w.wait()
            restart = sink(f"SELECT resume FROM sink_cursor WHERE slot='{SLOT}'")
            groups = int(q('SELECT COUNT(*) FROM v$log;').split()[-1])
            q('ALTER SYSTEM ARCHIVE LOG CURRENT;\n' * (groups + 1))
            rman('DELETE NOPROMPT ARCHIVELOG ALL;\nEXIT;\n')
            oldest = q('SELECT MIN(first_change#) FROM v$log;').split()[-1]
            s.start()
            s.wait_started()
            v, t = s.catch_up(resyncs=1)
            res['redo'] = {'restart_scn': restart, 'oldest_online_scn': oldest, 'verify': v, 'catch_up_s': t,
                           'coverage': s.coverage(),
                           'states': sink(f"SELECT string_agg(state, ',' ORDER BY seq) FROM sink_coverage WHERE slot='{SLOT}'")}
            s.note('redo', **res['redo'])

        if 'idle' in steps:
            # a transaction outside the captured tables, committed after the wait position, without a captured change
            resume0 = sink(f"SELECT resume FROM sink_cursor WHERE slot='{SLOT}'")
            h = int(q('SELECT current_scn FROM v$database;').split()[-1])
            sink("CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL, "
                 "tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now())")
            sink(f"INSERT INTO sink_reconcile_progress(slot,version,pass,tbl,wait_pos) VALUES('{SLOT}',0,0,'',"
                 f"decode(lpad(to_hex({h}),16,'0'),'hex')) ON CONFLICT (slot) DO UPDATE SET wait_pos=EXCLUDED.wait_pos")
            q(IDLE_TABLE, pdb=True)
            t0, reached, via = time.time(), None, None
            while time.time() - t0 < 60:
                c, qp = cursor_pos()
                if c >= h or qp >= h:
                    reached, via = round(time.time() - t0, 1), 'cursor' if c >= h else 'quiet'
                    break
                time.sleep(1)
            time.sleep(15)  # the resume text is written every 10 s at most
            c, qp = cursor_pos()
            resume1 = sink(f"SELECT resume FROM sink_cursor WHERE slot='{SLOT}'")
            res['idle'] = {'head': h, 'cursor': c, 'quiet': qp, 'reached_s': reached, 'via': via,
                           'resume_before': resume0, 'resume_after': resume1}
            s.note('idle', **res['idle'])
    finally:
        s.close()
        res['owned_after'] = owned()
        if a.without:
            env.capture()
    res['checks'] = {'read_only': res['owned_before'] == res['owned_after'] == {'root': 0, 'pdb': 0}}
    for k in ('initial', 'kill'):
        if k in res:
            res['checks'][f'{k}_equal'] = res[k]['verify']['state_equal'] and res[k]['verify']['audit_txns_not_in_stream'] == 0
    if 'redo' in res:
        res['checks']['redo_gap_resynced'] = res['redo']['states'].endswith('GAP,GAP_RESYNCED') and res['redo']['verify']['state_equal']
    if 'idle' in res:
        res['checks']['idle_wait_reached'] = res['idle']['reached_s'] is not None
        res['checks']['idle_resume_moved'] = int(res['idle']['resume_after']) >= res['idle']['head']
    res['pass'] = all(res['checks'].values())
    (s.out / 'result.json').write_text(json.dumps(res, indent=1))
    print(json.dumps(res['checks']), res['pass'])


if __name__ == '__main__':
    main()
