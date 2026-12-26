"""SQL Server collector: a capture-instance schema change, then a restart from an idle offset (issue I-18).

  python v1_schema_restart_mssql.py <out-dir> [--joined] [--other-table]

Debezium 3.7.0 recovers the schema history on start with SqlServerConnectorConfig.getHistoryRecordComparator, which
compares only change_lsn: a missing LSN sorts before every available one, so against a stored offset whose
change_lsn is NULL every history record written while streaming with a change_lsn compares as later and is skipped;
the tables return to their snapshot structure (Debezium issue dbz#2867, fixed in 3.7.1.Final). SqlServerMain marks
the heartbeat of an iteration without data processed, and that offset has change_lsn "NULL" (SqlServerMain Handler,
see the class comment), so a collector stopped after such a heartbeat restarts from such an offset (an idle source
whose maximum LSN does not move sends none: run 1). This harness asks once whether that loses column values of real
changes:

  A  database verdandi_i18 with dbo.t(id, a) and capture instance dbo_t; the collector snapshots it; rows 1-5 streamed
  B  the online schema change of the Debezium SQL Server documentation: ALTER TABLE ADD b, a second capture
     instance dbo_t_v2 with b; rows 6-10 with b streamed (control: b reaches the sink before any restart)
  C  idle until the stored offset's change_lsn is NULL (up to 60 s); the schema history holds the streaming record
     of dbo_t_v2
  D  hard kill, start again; rows 11-15 inserted with b, row 6 updated (b changed)
Debezium 3.7.0 writes the streaming history record with the offset of the change read before the schema change (or,
at the start of an iteration, of the previous iteration: change_lsn NULL after an iteration without data); 3.7.1
writes it at the new capture instance's start LSN (withCaptureStartPosition). The defect needs
a record with a change_lsn and a stored offset without one, so two options:
  --joined       B runs as one batch that first changes row 5 through dbo_t, so the capture job records the old
                 instance's change, the schema change and the new instance's rows in one scan and Debezium reads
                 them in one iteration (the record gets row 5's change_lsn)
  --other-table  setup also enables CDC on dbo.u, which the collector does not capture; C writes a row to it every 2 s,
                 so the maximum LSN moves, Debezium's iteration finds no data of dbo.t and its heartbeat has
                 change_lsn NULL (SqlServerMain marks it processed)
Without them (the first run) the record and the offset fall as they come.
Outcome: per phase, the sink rows' keys and b values against the source. No judgment: `incomplete` when a step
timed out (the step C idle wait included), the collector exited, no stored offset with a commit_lsn was readable after the kill, b of rows 6-10 had
not reached the sink in step B, or target/lib holds other than exactly one Debezium version (Java loads every jar
there); `condition_not_met` when the stored offset after the kill has a change_lsn or no
streaming history record has one. Otherwise `column_values_lost` or `columns_kept`. Each step's stored offset and the schema
history records are saved. The collector logs in as sa (its own database; the comparator does not depend on the
account). The database is dropped at the end. Results: <out-dir>/result.json. Unregistered.
"""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cdc'))
import cdc_matrix as cm  # noqa: E402
import mes_env_mssql as env  # noqa: E402

DB, SLOT, SINK_DB = 'verdandi_i18', 'i18', 'verdandivs_i18'
SRC = f'sqlserver://sa:{env.SA_PW}@127.0.0.1:{env.PORT}?database={DB}'
SINK = f'postgres://postgres:{cm.PW}@127.0.0.1:58112/{SINK_DB}'
AGENT = ("SELECT CASE WHEN EXISTS (SELECT 1 FROM sys.dm_server_services WHERE servicename LIKE N'SQL Server Agent (%' "
         "AND status = 4) THEN 1 ELSE 0 END")


def q(text):
    return env.sql('SET NOCOUNT ON;\n' + text, db=DB)


def sink(sql):
    return cm.psql('verdandi-cdc-sink', SINK_DB, sql)


def setup(other):
    env.sql(f"""
IF DB_ID('{DB}') IS NOT NULL BEGIN ALTER DATABASE {DB} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE {DB}; END;
GO
CREATE DATABASE {DB};
GO
ALTER DATABASE {DB} SET RECOVERY SIMPLE;
GO
USE {DB};
CREATE TABLE dbo.t(id int PRIMARY KEY, a varchar(16) NOT NULL);
EXEC sys.sp_cdc_enable_db;
GO
EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N't', @role_name = NULL, @capture_instance = N'dbo_t';
EXEC sys.sp_cdc_change_job @job_type = N'capture', @pollinginterval = 1;
GO
""")
    if other:
        q("CREATE TABLE dbo.u(id int IDENTITY PRIMARY KEY, v int NOT NULL);\n"
          "EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'u', @role_name = NULL, "
          "@capture_instance = N'dbo_u';")
    if not cm.psql('verdandi-cdc-sink', 'postgres', f"SELECT 1 FROM pg_database WHERE datname='{SINK_DB}'"):
        cm.psql('verdandi-cdc-sink', 'postgres', f'CREATE DATABASE {SINK_DB}')
    sink('DROP TABLE IF EXISTS sink_rows, sink_audit, sink_txns, sink_cursor, sink_coverage, sink_approval, raw_changes, '
         'state_rows, sink_reconcile, sink_reconcile_progress, sink_reconcile_tables, sink_resync_request')


class Collector:
    def __init__(self, out):
        self.out = out
        self.state = out / 'dbz-state'
        self.config = out / 'i18.properties'
        self.config.write_text(f'tables=dbo.t\ncolumns=*\nsource_read_rate=20000\nagent_status_query={AGENT}\n'
                               'ssl_mode=disabled\n')
        self.log = (out / 'collector.jsonl').open('a')
        self.err = (out / 'collector.err').open('a')
        self.p = None

    def start(self):
        t = cm.INTAKE / 'target'
        cmd = [cm.java_exe(), '-Xmx256m', '-cp', f'{t / "classes"};{t / "lib" / "*"}', 'verdandi.intake.SqlServerMain',
               SRC, SINK, SLOT, '0']
        e = dict(os.environ, VERDANDI_DBZ_STATE=str(self.state), VERDANDI_INTAKE_CONFIG=str(self.config))
        self.log.flush()
        self.p = subprocess.Popen(cmd, stdout=self.log, stderr=self.err, env=e)

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.kill()
            self.p.wait()

    def events(self, kinds=None):
        self.log.flush()
        out = []
        for l in (self.out / 'collector.jsonl').read_text().splitlines():
            if l.startswith('{'):
                e = json.loads(l)
                if kinds is None or e.get('type') in kinds:
                    out.append(e)
        return out

    def offset(self):
        """The stored offset's JSON value (FileOffsetBackingStore keeps it serialized; the value is plain JSON)."""
        f = self.state / f'offsets-{SLOT}.dat'
        if not f.exists():
            return None
        m = re.findall(rb'\{"[a-z_]+":[^{}]*\}', f.read_bytes())
        vals = [json.loads(x) for x in m if b'commit_lsn' in x]
        return vals[-1] if vals else None

    def history(self):
        f = self.state / f'schema-{SLOT}.dat'
        if not f.exists():
            return []
        recs = []
        for l in f.read_text().splitlines():
            r = json.loads(l)
            cols = [[c['name'] for c in tc['table']['columns']] for tc in r.get('tableChanges', [])]
            recs.append({'position': r.get('position'), 'type': [tc['type'] for tc in r.get('tableChanges', [])],
                         'columns': cols})
        return recs


def wait(cond, timeout, step=0.5):
    t = time.time()
    while time.time() - t < timeout:
        v = cond()
        if v:
            return round(time.time() - t, 1)
        time.sleep(step)
    return None


def sink_rows():
    r = sink("SELECT coalesce(json_agg(json_build_object('pk', pk, 'row', row) ORDER BY (pk->>'id')::int), '[]') "
             "FROM state_rows WHERE tbl='dbo.t' AND NOT deleted")
    rows = json.loads(r or '[]')
    return {int(x['pk']['id']): x['row'] for x in rows}


def source_rows():
    r = q("SELECT id, a, ISNULL(b, '<null>') FROM dbo.t ORDER BY id") if has_b() else q("SELECT id, a FROM dbo.t ORDER BY id")
    out = {}
    for l in r.splitlines():
        parts = l.split()
        if parts:
            out[int(parts[0])] = {'a': parts[1], **({'b': None if parts[2] == '<null>' else parts[2]} if len(parts) > 2 else {})}
    return out


def has_b():
    return q("SELECT COUNT(*) FROM sys.columns WHERE object_id = OBJECT_ID('dbo.t') AND name = 'b'") == '1'


def compare(ids):
    s, k = source_rows(), sink_rows()
    rows = []
    for i in ids:
        sr, kr = s.get(i), k.get(i)
        rows.append({'id': i, 'source': sr, 'sink_keys': sorted(kr) if kr else None,
                     'sink_b': (kr or {}).get('b', '<absent>'),
                     'b_equal': kr is not None and sr is not None and kr.get('b', '<absent>') == sr.get('b')})
    return rows


def insert(ids, with_b):
    vals = ','.join(f"({i},'a{i}'" + (f",'b{i}')" if with_b else ')') for i in ids)
    q(f"INSERT INTO dbo.t(id,a{',b' if with_b else ''}) VALUES {vals};")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out')
    ap.add_argument('--joined', action='store_true')
    ap.add_argument('--other-table', action='store_true')
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    jars = sorted(f.name for f in (cm.INTAKE / 'target' / 'lib').glob('debezium-*.jar'))
    conn = [j[len('debezium-connector-sqlserver-'):-4] for j in jars if j.startswith('debezium-connector-sqlserver-')]
    versions = sorted({re.sub(r'^debezium-[a-z-]+-', '', j)[:-4] for j in jars})
    res = {'debezium': conn[0] if len(conn) == 1 else conn, 'debezium_versions': versions,
           'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
           'joined': a.joined, 'other_table': a.other_table, 'steps': []}
    if len(conn) != 1 or len(versions) != 1:
        res['outcome'] = 'incomplete'
        res['incomplete'] = 'target/lib must hold one Debezium version (clean it before mvn package)'
        (out / 'result.json').write_text(json.dumps(res, indent=1))
        sys.exit(res['incomplete'])

    def note(step, **kv):
        kv['step'] = step
        res['steps'].append(kv)
        print(json.dumps(kv), flush=True)
        (out / 'result.json').write_text(json.dumps(res, indent=1))

    setup(a.other_table)
    c = Collector(out)
    try:
        # A
        insert(range(1, 3), False)
        c.start()
        waits = {}
        waits['A_started'] = wait(lambda: c.events(('capture_started',)), 180)
        note('A_started', s=waits['A_started'])
        insert(range(3, 6), False)
        waits['A_streamed'] = wait(lambda: len(sink_rows()) >= 5, 60)
        note('A_streamed', s=waits['A_streamed'], rows=compare(range(1, 6)), offset=c.offset())
        # B: the online schema change (Debezium SQL Server documentation, "Schema evolution")
        change = ("ALTER TABLE dbo.t ADD b varchar(16) NULL;\nGO\n"
                  "EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N't', @role_name = NULL, "
                  "@capture_instance = N'dbo_t_v2';\nGO\n"
                  "INSERT INTO dbo.t(id,a,b) VALUES " + ','.join(f"({i},'a{i}','b{i}')" for i in range(6, 11)) + ";")
        if a.joined:
            q("UPDATE dbo.t SET a = 'a5j' WHERE id = 5;\nGO\n" + change)
        else:
            q(change)
        ok = wait(lambda: len(sink_rows()) >= 10 and all('b' in sink_rows().get(i, {}) for i in range(6, 11)), 90)
        waits['B_streamed'] = ok
        rows_b = compare(range(1, 11))
        note('B_streamed_new_instance', s=ok, rows=rows_b, offset=c.offset(),
             capture_instances=q("SELECT capture_instance FROM cdc.change_tables ORDER BY create_date"))
        # C: idle until an iteration without data has stored an offset with change_lsn NULL
        def idle_offset():
            if a.other_table:
                q("INSERT INTO dbo.u(v) VALUES (1);")
            o = c.offset()
            return o is not None and o.get('commit_lsn') not in (None, 'NULL') and o.get('change_lsn') in (None, 'NULL')
        idle = wait(idle_offset, 60, step=2)
        hist = c.history()
        note('C_idle_offset', s=idle, offset=c.offset(), history=hist)
        streaming = [h for h in hist if 'snapshot' not in (h['position'] or {})]
        c.stop()
        stored = c.offset()  # what the restart reads, after the kill
        res['condition'] = {'stored_change_lsn_null': stored is not None and stored.get('commit_lsn') not in (None, 'NULL')
                                                      and stored.get('change_lsn') in (None, 'NULL'),
                            'streaming_record_has_change_lsn': any(h['position'].get('change_lsn') not in (None, 'NULL')
                                                                   for h in streaming)}
        # D: start again from that offset (the collector was hard-killed above)
        n0 = len(c.events(('capture_started',)))
        c.start()
        started = wait(lambda: len(c.events(('capture_started',))) > n0 or c.p.poll() is not None, 180)
        waits['D_restarted'] = started if c.p.poll() is None else None
        note('D_restarted', s=started, offset_at_start=stored, exit=c.p.poll(),
             events=[e.get('type') for e in c.events()][-12:])
        time.sleep(3)
        insert(range(11, 16), True)
        q("UPDATE dbo.t SET b = 'b6-updated' WHERE id = 6;")
        got = wait(lambda: len(sink_rows()) >= 15
                   and int(sink("SELECT count(*) FROM raw_changes WHERE tbl='dbo.t' AND pk->>'id'='6'")) >= 2, 90)
        waits['D_after_restart'] = got
        rows = compare(range(1, 16))
        note('D_after_restart', s=got, rows=rows, offset=c.offset(), exit=c.p.poll(),
             errors=(out / 'collector.err').read_text()[-3000:],
             events=[e for e in c.events() if e.get('type') not in ('heartbeat_lsn',)][-20:])
        after = [r for r in rows if r['id'] >= 11 or r['id'] == 6]
        res['b_before_restart_equal'] = all(r['b_equal'] for r in rows_b if 6 <= r['id'] <= 10)  # phase B, before any restart
        missing = [k for k, v in waits.items() if v is None] + (['collector_exited'] if c.p.poll() is not None else [])
        if stored is None or stored.get('commit_lsn') in (None, 'NULL'):
            missing.append('no_stored_offset')
        if idle is None:
            missing.append('C_idle')
        if not res['b_before_restart_equal']:
            missing.append('b_not_in_sink_before_restart')
        if missing:
            res['outcome'], res['incomplete'] = 'incomplete', missing
        elif not all(res['condition'].values()):  # an offset after the kill with a change_lsn, or a record without one (run 1)
            res['outcome'] = 'condition_not_met'
        else:
            res['outcome'] = ('column_values_lost' if any(not r['b_equal'] for r in after) else 'columns_kept')
        note('outcome', outcome=res['outcome'])
    finally:
        c.stop()
        (out / 'result.json').write_text(json.dumps(res, indent=1))
        # The database's own CDC jobs would keep running on the shared container: dropped (the next run creates it).
        env.sql(f"IF DB_ID('{DB}') IS NOT NULL BEGIN ALTER DATABASE {DB} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                f"EXEC {DB}.sys.sp_cdc_disable_db; DROP DATABASE {DB}; END;")


if __name__ == '__main__':
    main()
