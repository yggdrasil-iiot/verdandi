"""Test: the cut after an approval apply on an idle source (no writer anywhere), with the collector's idle check
(Handler.quiet: heartbeat plus the walsender's write_lsn and reply_time).

  idle     DDL, one commit past it, 15 s quiet, approval version 2; the sink applies it; then a cut every 2 s for
           up to 120 s, no source commit: the first served cut, the approval_consistent event, the walsender's
           sent/write/flush and the slot's confirmed_flush_lsn against L and the cursor
  verify   the sink equals the source and every audited transaction streamed
  commit   a writer (2 s): no sink transaction committed in (cursor, L] of any approval_consistent event arrives later

  python spike_quiet.py <out> <bin-dir> [--node primary|standby]
"""
import argparse, json, os, re, subprocess, time
from pathlib import Path

import vslice
import cdc_matrix as cm
from vslice import Slice, SourceLog, lsn_text
from s6_least_privilege import JOB_MIB
from v1_schema import PUB, sql

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--node', choices=('primary', 'standby'), default='primary')  # changes are made on the primary
a = ap.parse_args()
os.environ['VERDANDI_VS_BIN'] = a.bin_dir
SLOT, TABLES, COL = 'vs_quiet', 'public.defect,public.inspection,public.lot', 'v1new'
s = Slice(Path(a.out), a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
catalog = s.store / 'catalog.sqlite'
s.store.mkdir(parents=True, exist_ok=True)
s.supervise = (catalog, 5)
s.reset()
sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')
node = f'verdandi-cdc-{a.node}'
res = {'node': a.node}


def sink(q):
    return cm.psql('verdandi-cdc-sink', s.engine.sink_db, q)


def sink_version():
    v = sink(f"SELECT version FROM sink_approval WHERE slot='{SLOT}'")
    return int(v) if v else None


def approve(note):
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'spike', TABLES],
                       capture_output=True, text=True)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith('{')]
    s.note('approved', note=note, version=ev[-1].get('version'))


def events(kind):
    return [json.loads(l) for l in (s.out / 'collector.jsonl').read_text().splitlines()
            if l.startswith('{') and f'"type":"{kind}"' in l]


def lsn(b):  # sink bytea hex (8-byte big-endian) -> text
    return lsn_text(int(b, 16)) if b else None


def positions():
    rep = cm.psql(node, 'postgres',
                  "SELECT r.sent_lsn, r.write_lsn, r.flush_lsn, r.reply_time, s.confirmed_flush_lsn, "
                  "CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END "
                  f"FROM pg_replication_slots s LEFT JOIN pg_stat_replication r ON r.pid=s.active_pid "
                  f"WHERE s.slot_name='{SLOT}'").split('|')
    sk = sink(f"SELECT encode(a.consistent_pos,'hex'), encode(c.src_pos,'hex'), a.version FROM sink_approval a "
              f"JOIN sink_cursor c USING (slot) WHERE slot='{SLOT}'").split('|')
    p = dict(zip(['sent', 'write', 'flush', 'reply_time', 'confirmed_flush', 'wal_head'], rep))
    p.update(consistent=lsn(sk[0]) if len(sk) > 1 else None, cursor=lsn(sk[1]) if len(sk) > 1 else None,
             version=sk[2] if len(sk) > 2 else None, t=round(time.time() - s.t0, 1))
    return p


def wait_version(v, timeout):
    t = time.time()
    while time.time() - t < timeout:
        if sink_version() == v:
            return round(time.time() - t, 1)
        if a.node == 'standby':
            s.engine.nudge(a.node)
        time.sleep(.5)
    return None


srclog = SourceLog(node)
srclog.enable()
t_log = time.time()
try:
    approve('initial')
    s.start()
    res['initial_sync_s'] = s.wait_started()
    time.sleep(10)

    # The DDL, then one commit so the restarted collector finds a stored commit LSN past it and nothing pending.
    sql(f"ALTER TABLE public.lot ADD COLUMN {COL} text NOT NULL DEFAULT 'v1new-' || floor(random() * 1000)::text")
    res['pre_writer'] = Slice.writer_result(s.writer(2, rate=1, seed=19))
    time.sleep(15)
    res['before_approval'] = positions()
    t_approve = time.time()
    approve('column_added')
    res['applied_s'] = wait_version(2, 120)
    res['after_apply'] = positions()
    s.note('applied', applied_s=res['applied_s'], positions=res['after_apply'])

    rows, cuts, served, t = [], [], None, time.time()
    while time.time() - t < 120:
        rows.append(positions())
        c = s.cut()
        cuts.append({'t': round(time.time() - s.t0, 1), 'exit': c['exit'], 'reason': c.get('reason')})
        if c['exit'] == 0:
            served = round(time.time() - t, 1)
            break
        time.sleep(2)
    res['idle'] = {'positions': rows, 'cuts': cuts}
    res['cut_served_after_apply_s'] = served
    res['cut_served_after_approval_s'] = round(time.time() - t_approve, 1) if served is not None else None
    s.note('idle', served_s=served, last=rows[-1], refused=len([c for c in cuts if c['exit'] != 0]))
    res['verify_idle'] = s.verify()

    res['commit_writer'] = Slice.writer_result(s.writer(2, rate=1, seed=21))
    time.sleep(5)
    res['verify_after_commit'], res['catch_up_s'] = s.catch_up()
finally:
    t_end = time.time()
    srclog.disable()
    s.stop()
    s.close()
    sql(f'ALTER TABLE public.lot DROP COLUMN IF EXISTS {COL}')

res['approval_consistent'] = events('approval_consistent')
res['approval_quiet_error'] = events('approval_quiet_error')
res['approval_applied'] = events('approval_applied')
# A proof is wrong if a sink transaction committed in (cursor, consistent] arrived after it.
res['txns_inside_proven_range'] = [
    int(sink(f"SELECT count(*) FROM sink_txns WHERE slot='{SLOT}' AND src_pos > decode('{e['cursor']}','hex') "
             f"AND src_pos <= decode('{e['consistent']}','hex')") or 0) for e in res['approval_consistent']]
lines = srclog.lines(t_log, t_end)
capture = [l for l in lines if 'user=verdandi_capture' in l]
stmt = re.compile(r'LOG:\s+(?:statement|execute [^:]*):\s*(.*)')
res['capture_statements'] = sorted({m.group(1)[:160] for l in capture for m in [stmt.search(l)] if m})
res['capture_writes'] = [x for x in res['capture_statements']
                         if re.match(r'(?i)\s*(INSERT|UPDATE|DELETE|TRUNCATE|CREATE|ALTER|DROP|GRANT|LOCK)\b', x)]
res['checks'] = {
    'applied_without_commit': res['applied_s'] is not None,
    'cut_served_idle': served is not None,
    'consistent_event': len(res['approval_consistent']) >= 1,
    'sink_equals_source_idle': res['verify_idle']['state_equal'],
    'no_txn_inside_proven_range': all(n == 0 for n in res['txns_inside_proven_range']),
    'sink_equals_source_after_commit': res['verify_after_commit']['state_equal']
        and res['verify_after_commit']['audit_txns_not_in_stream'] == 0,
    'no_capture_writes': not res['capture_writes'],
}
res['passed'] = all(res['checks'].values())
(s.out / 'summary.json').write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({k: res[k] for k in ('checks', 'passed', 'applied_s', 'cut_served_after_apply_s',
                                      'cut_served_after_approval_s', 'approval_consistent', 'txns_inside_proven_range')},
                 indent=1, default=str))
