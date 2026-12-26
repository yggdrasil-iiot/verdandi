package verdandi.intake;

import io.debezium.engine.DebeziumEngine;
import io.debezium.engine.RecordChangeEvent;
import io.debezium.engine.format.ChangeEventFormat;
import io.debezium.embedded.Connect;
import org.apache.kafka.connect.data.Struct;
import org.apache.kafka.connect.source.SourceRecord;

import java.io.Reader;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static verdandi.intake.Main.Change;
import static verdandi.intake.Main.Sink;
import static verdandi.intake.Main.event;
import static verdandi.intake.Main.hex;
import static verdandi.intake.Main.kv;
import static verdandi.intake.Main.literal;

/**
 * SQL Server intake collector (step 7 of docs/DIRECTION-CORE-CLAIMS-20261112.md; docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md
 * §3.3): Debezium's SQL Server connector reads the CDC change tables the SQL Server Agent's capture job fills, and the
 * retained sink of Main keeps its contract: one source transaction is one sink transaction carrying its changes, its key
 * and the cursor, and records are marked processed only after that sink commit.
 *
 * <pre>java -cp "target/classes;target/lib/*" verdandi.intake.SqlServerMain SOURCE_DSN SINK_DSN SLOT SECONDS</pre>
 *
 * SOURCE_DSN is sqlserver://user:password@host:port?database=DB, the form of the reconciler's go-mssqldb DSN. Positions
 * are commit LSNs, the 10 bytes of binary(10) as sys.fn_cdc_get_max_lsn() returns them (big-endian, the order the sink
 * compares bytea in); txn_key is mssql:&lt;commit LSN&gt; (Debezium's transaction id is the commit LSN) and the cursor's
 * resume text the LSN the last passing gap check proved (Handler.checked), as Debezium writes it (0000002a:00000be8:004c).
 * Table names are
 * schema.table, the reconciler's names (src/cdc/reconcile_mssql.go).
 *
 * Writes nothing on the source: no signal table, no heartbeat action query, no incremental snapshot. Snapshots read at
 * READ COMMITTED (snapshot.isolation.mode read_committed, owner decision 1 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md
 * §7): row locks for the read, no table lock and no ALLOW_SNAPSHOT_ISOLATION. The snapshot point is
 * sys.fn_cdc_get_max_lsn() read before the rows (Debezium); a commit the read saw is either at or below it or, as the
 * capture job reads the log in order, above it and streamed afterwards, so the stream redoes it behind the position
 * guard. Snapshots are paced by the source-read budget (SourceBudget) as in Main. The Agent status check Debezium
 * makes when no maximum LSN is recorded goes through database.sqlserver.agent.status.query, a function the source DBA
 * creates (owner decision 2; experiments/vslice/mes_env_mssql.py), so the account needs no VIEW SERVER STATE.
 *
 * Transactions: Debezium sends a transaction's END when the next one begins or, for the last one before an idle
 * stretch, once sys.dm_cdc_log_scan_sessions shows the capture job's last scan empty (SqlServerConnection
 * .didTransactionEnd). That view needs VIEW DATABASE PERFORMANCE STATE, a database-scoped grant the source DBA gives the
 * capture account (experiments/vslice/mes_env_mssql.py); without it the last transaction stays open here, unapplied.
 * A heartbeat does not end one: Debezium also sends heartbeats between the events of a transaction (observed: closing
 * on a heartbeat split transactions). The END is not marked processed: Debezium sends it on reading the next
 * transaction's first change, with that change's offset, from which a restart skips that change (observed: one row lost
 * across a kill). A transaction's last change is stored without the transaction context (Handler.commit), and only
 * heartbeats of iterations without data are marked processed.
 *
 * A gap: the CDC cleanup job removes change rows past the retention whatever the collector has read, and Debezium checks
 * that only at start, against the minimum of all change tables (docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3.4).
 * Here every captured table's sys.fn_cdc_get_min_lsn(capture instance) is compared with the position the stream has
 * proven (the cursor's resume text): at start, and every 5 s while streaming. A table whose low-water mark is past it
 * may have lost changes: the GAP is recorded, at start the sink is rebuilt from a new snapshot that tombstones rows it
 * lacks (Sink.resync; a crash during it redoes it), while streaming the collector stops with exit code 75 and the next
 * start resyncs. While streaming the low-water mark is compared with the position the previous check passed, not with
 * the latest read (see Handler.gapCheck). The cursor's resume text, which the start compares with, is that checked
 * position too, not the last applied commit LSN: a transaction applied after a skip moves the cursor's position past
 * it, and a resume text following it would let a crash in the up to 5 s before the next check pass the start's check
 * with the skipped changes lost (docs/MSSQL-GAP-WINDOW-20261116.md). A cursor without Debezium's offsets or schema
 * history is a gap too, and so is the connector stopping on a change stream "no longer available on the server".
 *
 * Idle proof (Sink.reconcileQuiet, the reconciler's wait position W after its read: the commit LSN of the last
 * transaction in cdc.lsn_time_mapping, src/cdc/reconcile_mssql.go): a heartbeat's offset commit_lsn is the LSN up to
 * which every change table has been read (Debezium 3.7 SqlServerStreamingChangeEventSource: an iteration without data
 * sets it to the iteration's upper bound, the same last transaction LSN); with no transaction open here every captured
 * transaction up to it is applied. sys.fn_cdc_get_max_lsn() is not a wait position the stream can reach: the capture
 * job adds entries without a transaction (tran_id 0x00) to cdc.lsn_time_mapping on an idle database (observed every
 * 5 min), and Debezium's upper bound leaves them out.
 *
 * Operator re-collection (verdandi-cdc reconcile-resync, sink_resync_request) and a new approval version as in
 * OracleMain: a blocking snapshot over the in-process signal channel while the stream keeps its offsets, applied by
 * Sink.approvalResync; requested tables empty at the source are tombstoned at the current maximum LSN
 * (Sink.resyncEmpty); a request arriving while streaming stops the collector with exit code 75, and so does a stalled
 * re-collection snapshot (Main.snapshotWatchdog). The position the sink is consistent at again is the last transaction
 * LSN read after the snapshot (currentLsn): a commit the snapshot saw that the capture job had not recorded yet lies
 * above it, so the sink can be marked consistent before that change streams (no upper bound without a DBA function
 * for log_end_lsn, docs/S1-MSSQL-LSN-VISIBILITY-20261113.md §5).
 *
 * Configuration (VERDANDI_INTAKE_CONFIG) as OracleMain: tables (schema.table), audit_table, columns, approval_version,
 * source_read_rate, agent_status_query; ssl_mode verify_identity (default: encrypt, the certificate checked against
 * ssl_truststore and its name against the DSN's host) or disabled (an explicit choice for local containers only),
 * ssl_truststore (relative to the configuration file), ssl_truststore_type (default PKCS12), ssl_truststore_password.
 * Environment as Main.
 */
public final class SqlServerMain {
    static final HexFormat HEX = HexFormat.of();

    /** Debezium's LSN text (8:8:4 hex digits, 0000002a:00000be8:004c) as the 10 bytes of binary(10); null if absent. */
    static byte[] lsn(Object x) {
        if (x == null) return null;
        String s = x.toString().trim();
        if (s.isEmpty() || s.equalsIgnoreCase("NULL")) return null;
        String[] p = s.split(":");
        if (p.length != 3 || p[0].length() != 8 || p[1].length() != 8 || p[2].length() != 4)
            throw new IllegalArgumentException("not an LSN: " + s);
        return HEX.parseHex(p[0] + p[1] + p[2]);
    }

    /** The 10 bytes as Debezium's text. */
    static String lsnText(byte[] b) {
        String h = HEX.formatHex(b);
        return h.substring(0, 8) + ":" + h.substring(8, 16) + ":" + h.substring(16, 20);
    }

    static int cmp(byte[] a, byte[] b) { return Arrays.compareUnsigned(a, b); }

    /** Messages of the connector when the change rows it needs are gone. */
    static boolean changesGone(String message) {
        String m = message == null ? "" : message.toLowerCase();
        return m.contains("no longer available on the server");
    }

    record Dsn(String host, int port, String user, String pass, String db) {
        /** Secrets.parseDsn: a parse error never shows the DSN, which holds the password. */
        static Dsn parse(String s) { return Secrets.parseDsn(s, Dsn::parseRaw); }
        static Dsn parseRaw(String s) {
            URI u = URI.create(s);
            String[] ui = u.getRawUserInfo().split(":", 2);
            String db = "";
            for (String q : (u.getRawQuery() == null ? "" : u.getRawQuery()).split("&")) {
                if (q.startsWith("database=")) db = q.substring(9);
            }
            if (db.isEmpty()) throw new IllegalArgumentException("source DSN needs ?database=<name>");
            literal(db, 1);
            return new Dsn(u.getHost(), u.getPort(), dec(ui[0]), dec(ui[1]), db);
        }
        static String dec(String x) { return URLDecoder.decode(x, StandardCharsets.UTF_8); }
        String jdbc() { return "jdbc:sqlserver://" + host + ":" + port + ";databaseName=" + db + ";applicationName=verdandi-intake"; }
    }

    // TLS of both source connections (the collector's JDBC queries and the connector, the same mssql-jdbc driver).
    static final List<String> SSL_MODES = List.of("verify_identity", "disabled");
    static String sslMode = "verify_identity";
    static final Properties tlsProps = new Properties();  // mssql-jdbc connection properties

    static Properties jdbcProps(Dsn d) {
        Properties p = new Properties();
        p.putAll(tlsProps);
        p.setProperty("user", d.user());
        p.setProperty("password", d.pass());
        return p;
    }

    static Connection connect(Dsn d) throws SQLException { return DriverManager.getConnection(d.jdbc(), jdbcProps(d)); }

    /** The connection of the collector's own periodic reads (the gap check every 5 s while streaming: minLsns, maxLsn,
     *  currentLsn), held open. A connection per read logged in and out of the source up to three times every 5 s
     *  (observed 2026-11-16 in the Extended Events record of the core check, docs/CORE-CHECK-MSSQL-20261116.md). */
    private static Connection held;

    interface Read<T> { T run(Connection c) throws SQLException; }

    /** q on the held connection; after an error the connection is closed and q runs once more on a new one (a held
     *  connection can be dead after the source restarted, where a new one succeeds), whose error is thrown. */
    static synchronized <T> T onHeld(Dsn d, Read<T> q) throws SQLException {
        for (int attempt = 0; ; attempt++) {
            try {
                if (held == null || held.isClosed()) held = connect(d);
                return q.run(held);
            } catch (SQLException e) {
                try {
                    if (held != null) held.close();
                } catch (SQLException ignored) {
                    // the connection is dropped either way
                }
                held = null;
                if (attempt > 0) throw e;
            }
        }
    }

    /** Per captured table (schema.table): its capture instance's low-water mark, sys.fn_cdc_get_min_lsn(). A table
     *  without a capture instance (CDC disabled on it) maps to null. */
    static Map<String, byte[]> minLsns(Dsn d, List<String> tables) throws SQLException {
        return onHeld(d, c -> {
          Map<String, byte[]> out = new java.util.LinkedHashMap<>();
          try (PreparedStatement p = c.prepareStatement("""
                     SELECT ct.capture_instance, sys.fn_cdc_get_min_lsn(ct.capture_instance)
                     FROM cdc.change_tables ct WHERE ct.source_object_id = OBJECT_ID(?)""")) {
            for (String t : tables) {
                String[] st = t.split("\\.");
                p.setString(1, "[" + st[0] + "].[" + st[1] + "]");
                byte[] min = null;
                try (ResultSet r = p.executeQuery()) {
                    while (r.next()) {  // a table can have two capture instances during a schema change: the newest
                        byte[] m = r.getBytes(2);
                        if (m != null && (min == null || cmp(m, min) < 0)) min = m;
                    }
                }
                out.put(t, min);
            }
          }
          return out;
        });
    }

    /** The first table whose change rows after `proven` may be gone, as "table min LSN", or null. A missing capture
     *  instance or an all-zero low-water mark (nothing captured yet) is a gap too: the change rows are not there. */
    static String lost(Map<String, byte[]> mins, byte[] proven) {
        for (Map.Entry<String, byte[]> e : mins.entrySet()) {
            byte[] m = e.getValue();
            if (m == null) return e.getKey() + " has no capture instance";
            if (cmp(m, proven) > 0) return e.getKey() + " min LSN " + lsnText(m) + " > " + lsnText(proven);
        }
        return null;
    }

    static final class Handler implements DebeziumEngine.ChangeConsumer<RecordChangeEvent<SourceRecord>> {
        final Sink sink;
        final String auditTable, gapReason;
        final byte[] gapFrom;
        final List<String> captured;  // the tables whose low-water marks the stream checks (with the audit table)
        boolean snapshotting, started;
        String txId;
        byte[] commitLsn;
        byte[] proven;   // the LSN every captured transaction up to which is applied (read back at start from the resume text)
        long tracedAt, nextGapCheck, nextResyncCheck;
        volatile long lastRecordMs;
        /** The offset of the last heartbeat idle() took, until a transaction or snapshot record arrives. */
        Map<String, ?> lastIdle;
        /** The proven position at the last passing gap check: no change up to it was lost (see gapCheck). */
        byte[] checked;
        final List<Change> changes = new ArrayList<>();
        final List<RecordChangeEvent<SourceRecord>> txRecords = new ArrayList<>();
        SourceBudget budget;
        byte[] catchUp;  // sink_approval.consistent_pos while the cursor is before it
        volatile String resyncTables;  // the blocking snapshot requested for operator re-collection, or null
        volatile long snapRecordMs = System.currentTimeMillis();
        Dsn source;
        final java.util.concurrent.atomic.AtomicBoolean signaling = new java.util.concurrent.atomic.AtomicBoolean();

        Handler(Sink sink, String auditTable, boolean snapshotting, String gapReason, byte[] gapFrom, List<String> captured) {
            this.sink = sink; this.auditTable = auditTable; this.snapshotting = snapshotting; this.gapReason = gapReason;
            this.gapFrom = gapFrom; this.captured = captured;
        }

        void started(String start) {
            if (!started) {
                started = true;
                event("capture_started", kv("slot", sink.slot, "start", start));
            }
        }

        Change change(String table, SourceRecord r, Struct v, boolean deleted) {
            Struct row = deleted ? v.getStruct("before") : v.getStruct("after");
            if (table.equals(auditTable)) return new Change(table, null, null, deleted, row.getString("token"));
            return new Change(table, Main.json((Struct) r.key(), MySqlMain::time), deleted ? null : Main.json(row, MySqlMain::time), deleted, null);
        }

        /** Every 5 s while streaming: a captured table whose low-water mark passed the position checked by the
         *  previous check stops the collector after recording the GAP; the next start resyncs (see the class comment).
         *  through: the heartbeat's position when called with no transaction open, else null.
         *
         *  Not against the proven position itself: Debezium reads a change table from its own position or the table's
         *  low-water mark, whichever is later, so after a cleanup past its position it skips the removed changes and
         *  its next heartbeat reports the iteration's upper bound as read (observed: a suspended collector resumed
         *  past a cleanup without a gap). Every read after the previous check started at or past the position checked
         *  then, and the low-water mark only rises, so a loss in those reads leaves it above that position now.
         *
         *  The proven position also passes the entries without a transaction (see currentLsn): with M =
         *  sys.fn_cdc_get_max_lsn() read first and X the last transaction LSN read after it, every transaction at or
         *  below M is at or below X, so X <= through proves every change up to M applied. Without this an idle
         *  source's cleanup would move the low-water mark onto such an entry past the last transaction and every
         *  check would find a gap where no change was lost. */
        void gapCheck(byte[] through) throws SQLException {
            if (proven == null || System.currentTimeMillis() < nextGapCheck) return;
            nextGapCheck = System.currentTimeMillis() + 5000;
            if (checked == null) checked = proven;  // set at start and by the snapshot; a fallback only
            String lost = lost(minLsns(source, captured), checked);
            if (lost != null) {
                Object[] c = sink.cursor();
                sink.gap(c == null ? new byte[0] : (byte[]) c[0], "CDC cleanup while streaming: " + lost);
                event("gap_while_streaming", kv("detail", lost));
                Runtime.getRuntime().halt(Main.RESTART);
            }
            if (through != null) {
                byte[] m = maxLsn(source), x = lastTxLsn(source);
                if (m != null && x != null && cmp(x, through) <= 0 && cmp(m, proven) > 0) proven = m;
            }
            checked = proven;
            traceProven();
        }

        /** The cursor's resume text follows the checked LSN without a captured change (the start's gap check reads
         *  it), every 10 s at most. */
        void traceProven() throws SQLException {
            if (checked == null || System.currentTimeMillis() - tracedAt < 10_000) return;
            tracedAt = System.currentTimeMillis();
            sink.resumeAt(lsnText(checked));
            event("heartbeat_lsn", kv("proven", lsnText(checked)));
        }

        /** On a heartbeat with no open transaction: positions proven applied (see the class comment). */
        void idle(Map<String, ?> off) throws SQLException {
            byte[] through = off == null ? null : lsn(off.get("commit_lsn"));
            if (through == null) return;
            if (proven == null || cmp(through, proven) > 0) proven = through;
            gapCheck(through);
            if (catchUp == null && resyncTables == null && sink.approvalVersion > 0
                    && System.currentTimeMillis() >= nextResyncCheck) {
                nextResyncCheck = System.currentTimeMillis() + 5000;
                Object[] rq = sink.resyncRequests();
                if (rq != null && (long) rq[0] > sink.resyncSeq) {
                    event("resync_restart", kv("seq", rq[0], "tables", rq[1]));
                    Runtime.getRuntime().halt(Main.RESTART);  // the next start takes the request
                }
            }
            if (catchUp != null) {
                if (cmp(through, catchUp) >= 0 && sink.approvalQuiet(catchUp)) {
                    event("approval_consistent", kv("consistent", hex(catchUp), "read_through", lsnText(through)));
                }
                catchUp = sink.catchingUp();
                return;
            }
            byte[] w = sink.reconcileWait();
            if (w != null && w.length == 10 && cmp(through, w) >= 0) {
                sink.reconcileQuiet(w);
                event("reconcile_quiet", kv("wait_pos", hex(w), "read_through", lsnText(through)));
            }
        }

        /** Applies the open transaction (one sink transaction) and marks its records processed after the commit. */
        void commit(DebeziumEngine.RecordCommitter<RecordChangeEvent<SourceRecord>> committer) throws SQLException, InterruptedException {
            if (!changes.isEmpty()) {
                if (commitLsn == null) throw new SQLException("transaction " + txId + " without a commit LSN");
                String resume = lsnText(commitLsn);
                // The resume text stays at the position the last gap check passed (see the class comment); the
                // next check moves it (traceProven).
                sink.apply("mssql:" + resume, commitLsn, checked == null ? resume : lsnText(checked), changes, 0);
                if (proven == null || cmp(commitLsn, proven) > 0) proven = commitLsn;
                if (catchUp != null && cmp(commitLsn, catchUp) >= 0) catchUp = null;
                started(resume);
            }
            for (int i = 0; i < txRecords.size() - 1; i++) committer.markProcessed(txRecords.get(i));
            if (!txRecords.isEmpty()) {
                // The last record's offset without the transaction context (transaction_id, the per-table orders):
                // restored from it, Debezium keeps the transaction open, and the END for the last transaction before an
                // idle stretch then ends it without a source time (observed: NullPointerException in
                // AbstractTransactionStructMaker after a restart). Its position and event_serial_no stay, so the
                // restart still skips the transaction's changes.
                markWithoutTx(committer, txRecords.get(txRecords.size() - 1));
            }
            txRecords.clear();
            changes.clear();
            txId = null;
            gapCheck(null);
        }

        /** Marks the record processed with its offset minus the transaction context (see commit). */
        static void markWithoutTx(DebeziumEngine.RecordCommitter<RecordChangeEvent<SourceRecord>> committer,
                                  RecordChangeEvent<SourceRecord> ev) throws InterruptedException {
            DebeziumEngine.Offsets o = committer.buildOffsets();
            for (Map.Entry<String, ?> e : ev.record().sourceOffset().entrySet())
                if (!e.getKey().startsWith("transaction_")) o.set(e.getKey(), e.getValue());
            committer.markProcessed(ev, o);
        }

        /** Every second from a timer: repeats the idle checks with the last idle heartbeat's offset while no record has
         *  arrived for 2 s. Debezium sends a heartbeat only when its offset moved, so on a source without transactions
         *  the stream goes silent after one (observed: an operator re-collection request was never seen). Nothing
         *  arrived since that heartbeat, so every change up to its position is still applied. */
        synchronized void idleTick() {
            if (lastIdle == null || !txRecords.isEmpty() || snapshotting || sink.snapInsert != null
                    || System.currentTimeMillis() - lastRecordMs < 2000) return;
            try {
                idle(lastIdle);
            } catch (SQLException e) {
                event("sink_error", kv("error", e.getMessage()));
                Runtime.getRuntime().halt(1);
            }
        }

        @Override
        public synchronized void handleBatch(List<RecordChangeEvent<SourceRecord>> batch,
                                DebeziumEngine.RecordCommitter<RecordChangeEvent<SourceRecord>> committer) throws InterruptedException {
            try {
                lastRecordMs = System.currentTimeMillis();
                for (RecordChangeEvent<SourceRecord> ev : batch) {
                    SourceRecord r = ev.record();
                    Struct v = (Struct) r.value();
                    if (v == null) {
                        committer.markProcessed(ev);
                        continue;
                    }
                    if (r.topic().startsWith("__debezium-heartbeat")) {
                        // With no transaction open here and no snapshot filling the sink transaction. The heartbeat of
                        // an iteration without data (offset change_lsn "NULL", commit_lsn the iteration's upper bound)
                        // proves positions and is marked processed (without the transaction context, see commit), so
                        // an idle capture does not keep an old offset. Any other heartbeat carries the position of the
                        // last change read, which can belong to a transaction whose BEGIN has not reached here yet
                        // (Debezium also sends heartbeats from inside its change loop): it is used only when that
                        // position is already applied, for the idle checks, and never marked processed.
                        Map<String, ?> hoff = r.sourceOffset();
                        byte[] hc = hoff == null ? null : lsn(hoff.get("commit_lsn"));
                        Object hcl = hoff == null ? null : hoff.get("change_lsn");
                        if (txRecords.isEmpty() && !snapshotting && sink.snapInsert == null && hc != null) {
                            if (hcl == null || "NULL".equals(hcl)) {
                                idle(hoff);
                                lastIdle = hoff;
                                markWithoutTx(committer, ev);
                            } else if (proven != null && cmp(hc, proven) <= 0) {
                                idle(hoff);
                                lastIdle = hoff;
                            }
                        }
                        continue;
                    }
                    lastIdle = null;  // a transaction or snapshot record: the idle offset no longer holds
                    if (r.topic().endsWith(".transaction")) {
                        String status = v.getString("status");
                        if (status.equals("BEGIN")) {
                            txId = v.getString("id");
                            commitLsn = null;
                            changes.clear();
                            txRecords.clear();
                            txRecords.add(ev);
                        } else if (txId == null && changes.isEmpty()) {
                            // A restart inside the transaction of the last committed offset (see OracleMain).
                            txRecords.clear();
                            event("resume_end_skipped", kv("id", v.getString("id")));
                        } else {
                            // The END is not marked processed: Debezium sends it on reading the first change of the
                            // next transaction, with that change's offset (observed: a restart from it skipped that
                            // change, one row lost). The transaction's last change carries its own offset.
                            commit(committer);
                        }
                        continue;
                    }
                    Struct src = v.getStruct("source");
                    String table = src.getString("schema") + "." + src.getString("table");
                    String snap = src.getString("snapshot");
                    String op = v.getString("op");
                    if (op.equals("r") && !snapshotting) {
                        // A blocking snapshot while streaming (operator re-collection), as OracleMain: nothing marked
                        // processed, so a crash before the sink commit resumes the stream and the request is pending.
                        if (resyncTables == null) throw new SQLException("snapshot record while streaming without a request");
                        snapRecordMs = System.currentTimeMillis();
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            sink.approvalResync(resyncTables, currentLsn(source));
                            catchUp = sink.catchingUp();
                            resyncTables = null;
                            budget.release();
                        }
                        continue;
                    }
                    if (op.equals("r")) {
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            byte[] point = lsn(src.get("commit_lsn"));
                            if (point == null) point = lsn(r.sourceOffset().get("commit_lsn"));
                            if (point == null) throw new SQLException("snapshot record without an LSN: " + r.sourceOffset());
                            String resume = lsnText(point);
                            event("snapshot_point", kv("lsn", resume, "offset", String.valueOf(r.sourceOffset())));
                            sink.resync(point, resume, gapReason, gapFrom);
                            proven = point;
                            checked = point;
                            committer.markProcessed(ev);  // marks the snapshot complete, only after the sink commit
                            snapshotting = false;
                            budget.release();
                            started(resume);
                        } else {
                            committer.markProcessed(ev);
                        }
                        continue;
                    }
                    byte[] cl = lsn(src.get("commit_lsn"));
                    if (cl == null) throw new SQLException("change without commit_lsn in " + table + ": " + src);
                    if (commitLsn != null && cmp(cl, commitLsn) != 0)
                        throw new SQLException("commit LSN changed inside " + txId + ": " + lsnText(commitLsn) + " -> " + lsnText(cl));
                    commitLsn = cl;
                    changes.add(change(table, r, v, op.equals("d")));
                    txRecords.add(ev);
                }
                committer.markBatchFinished();
            } catch (SQLException e) {
                event("sink_error", kv("error", e.getMessage()));
                Runtime.getRuntime().halt(1);
            }
        }
    }

    public static void main(String[] a) throws Exception {
        Main.exitOnOutOfMemory();
        if (a.length != 4 || System.getenv("VERDANDI_INTAKE_CONFIG") == null) {
            System.err.println("usage: VERDANDI_INTAKE_CONFIG=<file.properties> SqlServerMain SOURCE_DSN SINK_DSN SLOT SECONDS");
            System.exit(2);
        }
        a = Secrets.resolveAll(a);
        Properties cfg = new Properties();
        try (Reader r = Files.newBufferedReader(Path.of(System.getenv("VERDANDI_INTAKE_CONFIG")))) { cfg.load(r); }
        List<String> tables = List.of(cfg.getProperty("tables").split("\\s*,\\s*"));
        String auditTable = cfg.getProperty("audit_table", "");
        String columns = cfg.getProperty("columns", "").trim();
        if (columns.isEmpty()) {
            System.err.println("columns missing in " + System.getenv("VERDANDI_INTAKE_CONFIG")
                    + ": write it with verdandi-fanout schema-intake-config, or columns=* for all columns");
            System.exit(2);
        }
        String columnInclude = null;
        int approvalVersion = 0;
        List<String> approved = new ArrayList<>();
        if (!columns.equals("*")) {
            List<String> keep = new ArrayList<>();
            for (String c : columns.split("\\s*,\\s*")) {
                keep.add(literal(c, 3));
                approved.add(c);
            }
            if (!auditTable.isEmpty()) keep.add(literal(auditTable, 2) + "\\..*");
            columnInclude = String.join(",", keep);
            String v = cfg.getProperty("approval_version", "").trim();
            if (!v.matches("[1-9][0-9]{0,8}")) {
                System.err.println("approval_version missing or invalid in " + System.getenv("VERDANDI_INTAKE_CONFIG"));
                System.exit(2);
            }
            approvalVersion = Integer.parseInt(v);
            approved.sort(null);
        }
        List<String> include = new ArrayList<>();
        for (String t : tables) include.add(literal(t, 2));
        if (!auditTable.isEmpty()) include.add(literal(auditTable, 2));
        List<String> captured = new ArrayList<>(tables);
        if (!auditTable.isEmpty()) captured.add(auditTable);

        Dsn source = Dsn.parse(a[0]);
        Main.Dsn sinkDsn = Main.Dsn.parse(a[1]);
        String slot = a[2];
        int seconds = Integer.parseInt(a[3]);
        double readRate;
        try {
            readRate = Double.parseDouble(cfg.getProperty("source_read_rate", "0").trim());
        } catch (NumberFormatException e) {
            readRate = -1;
        }
        SourceBudget budget = new SourceBudget(Math.max(readRate, 0), System.getenv("VERDANDI_CONTROL_URL"), "intake-" + slot,
                Long.parseLong(System.getenv().getOrDefault("VERDANDI_SNAPSHOT_HOLD_S", "60")));
        String budgetRefusal = readRate < 0 ? "source_read_rate is not a number" : budget.refusal();
        if (budgetRefusal != null) {
            System.err.println(budgetRefusal + " (" + System.getenv("VERDANDI_INTAKE_CONFIG") + ")");
            System.exit(2);
        }
        String agentQuery = cfg.getProperty("agent_status_query", "").trim();
        if (agentQuery.isEmpty()) {
            System.err.println("agent_status_query missing in " + System.getenv("VERDANDI_INTAKE_CONFIG")
                    + ": the source DBA's Agent status function (no VIEW SERVER STATE for the capture account)");
            System.exit(2);
        }
        sslMode = cfg.getProperty("ssl_mode", "verify_identity").trim();
        if (!SSL_MODES.contains(sslMode)) {
            System.err.println("ssl_mode must be one of " + SSL_MODES + " in " + System.getenv("VERDANDI_INTAKE_CONFIG"));
            System.exit(2);
        }
        if (sslMode.equals("disabled")) {
            tlsProps.setProperty("encrypt", "false");
        } else {
            String ts = cfg.getProperty("ssl_truststore", "").trim();
            if (ts.isEmpty()) {
                System.err.println("ssl_mode " + sslMode + " needs ssl_truststore (the server's certificate or its CA) in "
                        + System.getenv("VERDANDI_INTAKE_CONFIG") + "; ssl_mode=disabled only for a local container");
                System.exit(2);
            }
            Path tsPath = Path.of(System.getenv("VERDANDI_INTAKE_CONFIG")).toAbsolutePath().getParent().resolve(ts).normalize();
            if (!Files.isReadable(tsPath)) {
                System.err.println("ssl_truststore " + tsPath + " is not readable");
                System.exit(2);
            }
            tlsProps.setProperty("encrypt", "strict".equals(cfg.getProperty("ssl_encrypt", "").trim()) ? "strict" : "true");
            tlsProps.setProperty("trustServerCertificate", "false");
            tlsProps.setProperty("hostNameInCertificate", source.host());
            tlsProps.setProperty("trustStore", tsPath.toString());
            tlsProps.setProperty("trustStoreType", cfg.getProperty("ssl_truststore_type", "PKCS12").trim());
            tlsProps.setProperty("trustStorePassword", cfg.getProperty("ssl_truststore_password", ""));
        }
        event("source_tls", kv("ssl_mode", sslMode, "truststore", tlsProps.getProperty("trustStore", "")));
        try (Connection c = connect(source); java.sql.Statement s = c.createStatement();
             ResultSet r = s.executeQuery(agentQuery.replace("#db", "[" + source.db() + "]"))) {
            event("agent_status", kv("running", r.next() ? r.getString(1) : "no row"));
        }
        Path state = Path.of(System.getenv().getOrDefault("VERDANDI_DBZ_STATE", "dbz-state"));
        Files.createDirectories(state);
        Path offsets = state.resolve("offsets-" + slot + ".dat"), history = state.resolve("schema-" + slot + ".dat");

        Sink sink = new Sink(sinkDsn.jdbc(), sinkDsn.user(), sinkDsn.pass(), slot, tables, approvalVersion, String.join(",", approved));
        Object[] cursor = sink.cursor();
        String reason = null;
        byte[] gapFrom = null;
        if (cursor == null) {
            reason = "initial sync";
        } else if (sink.openGap()) {
            event("unfinished_resync_restarted", kv("slot", slot));
            reason = "resync restarted after crash";
            gapFrom = (byte[]) cursor[0];
        } else {
            byte[] proven = null;
            try {
                proven = lsn(cursor[1]);
            } catch (IllegalArgumentException e) {
                // not an LSN: a gap below
            }
            String lost = proven == null ? "resume text " + cursor[1] + " is not an LSN" : lost(minLsns(source, captured), proven);
            if (lost != null) {
                reason = "change rows unavailable: " + lost;
            } else if (!Files.exists(offsets) || !Files.exists(history)) {
                reason = "collector state missing (" + (Files.exists(offsets) ? "schema history" : "offsets") + ")";
            }
            if (reason != null) {
                gapFrom = (byte[]) cursor[0];
                sink.gap(gapFrom, reason);
            }
        }
        if (reason != null) {
            Files.deleteIfExists(offsets);
            Files.deleteIfExists(history);
        }
        // A new approval version and operator re-collection, as OracleMain (the offsets stay).
        String resyncTables = null;
        if (approvalVersion > 0 && reason == null) {
            Object[] ap = sink.approval();
            String recorded = ap == null ? "" : (String) ap[1];
            Map<String, List<String>> now = Main.columnsByTable(approved), before = recorded.isEmpty() ? Map.of()
                    : Main.columnsByTable(List.of(recorded.split(",")));
            List<String> changed = new ArrayList<>(), empty = new ArrayList<>();
            for (String t : tables) {
                if (now.getOrDefault(t, List.of()).equals(before.getOrDefault(t, List.of()))) continue;
                (hasRows(source, t) ? changed : empty).add(t);
            }
            Object[] rq = sink.resyncRequests();
            if (rq != null) {
                List<String> asked = List.of(((String) rq[1]).split(",")), read = new ArrayList<>(), none = new ArrayList<>();
                byte[] head = currentLsn(source);  // before the emptiness check: a row inserted later is after head
                for (String t : tables) {
                    if (!asked.contains(t)) continue;
                    if (!hasRows(source, t)) { none.add(t); continue; }
                    read.add(t);
                    if (!changed.contains(t)) changed.add(t);
                }
                sink.resyncSeq = (long) rq[0];
                sink.resyncTables = read;
                event("resync_requested", kv("seq", rq[0], "tables", rq[1]));
                if (!none.isEmpty()) {
                    sink.resyncEmpty(none, head);
                } else if (read.isEmpty()) {
                    event("resync_ignored", kv("seq", rq[0], "tables", rq[1]));
                    sink.resyncDone(sink.resyncSeq);
                    sink.conn.commit();
                }
                if (read.isEmpty()) sink.resyncSeq = 0;
            }
            if (!changed.isEmpty()) {
                if (ap == null) sink.approvalPlaceholder();
                resyncTables = String.join(",", changed);
                if (ap == null || (int) ap[0] != approvalVersion)
                    event("approval_resync_requested", kv("version", approvalVersion, "from_version", ap == null ? 0 : ap[0],
                            "tables", resyncTables, "empty", String.join(",", empty)));
            } else if (ap == null || (int) ap[0] != approvalVersion) {
                sink.approvalUnchanged(empty.isEmpty() ? null : currentLsn(source));
            }
        }

        Properties p = new Properties();
        p.setProperty("name", "verdandi-intake-" + slot);
        p.setProperty("connector.class", "io.debezium.connector.sqlserver.SqlServerConnector");
        p.setProperty("offset.storage", "org.apache.kafka.connect.storage.FileOffsetBackingStore");
        p.setProperty("offset.storage.file.filename", offsets.toString());
        p.setProperty("offset.flush.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_FLUSH_MS", "1000"));
        p.setProperty("schema.history.internal", "io.debezium.storage.file.history.FileSchemaHistory");
        p.setProperty("schema.history.internal.file.filename", history.toString());
        p.setProperty("schema.history.internal.store.only.captured.tables.ddl", "true");
        p.setProperty("include.schema.changes", "false");
        p.setProperty("database.hostname", source.host());
        p.setProperty("database.port", String.valueOf(source.port()));
        p.setProperty("database.user", source.user());
        p.setProperty("database.password", source.pass());
        p.setProperty("database.names", source.db());
        for (String k : tlsProps.stringPropertyNames()) p.setProperty("driver." + k, tlsProps.getProperty(k));
        p.setProperty("database.encrypt", tlsProps.getProperty("encrypt"));
        p.setProperty("database.applicationName", "verdandi-intake");
        p.setProperty("database.sqlserver.agent.status.query", agentQuery);
        p.setProperty("topic.prefix", "verdandi");
        p.setProperty("table.include.list", String.join(",", include));
        p.setProperty("snapshot.include.collection.list", String.join(",", tables.stream()
                .map(t -> literal(source.db() + "." + t, 3)).toList()));
        if (columnInclude != null) p.setProperty("column.include.list", columnInclude);
        p.setProperty("poll.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_POLL_MS", "100"));
        p.setProperty("heartbeat.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_HEARTBEAT_MS", "1000"));
        p.setProperty("snapshot.mode", reason != null ? "initial" : "no_data");
        p.setProperty("snapshot.isolation.mode", "read_committed");
        // Change rows through cdc.fn_cdc_get_all_changes_<instance>, which the gating role grants (no SELECT on the
        // change tables); the function refuses a range below the instance's low-water mark instead of skipping it.
        p.setProperty("data.query.mode", "function");
        p.setProperty("provide.transaction.metadata", "true");
        p.setProperty("tombstones.on.delete", "false");
        p.setProperty("snapshot.fetch.size", System.getenv().getOrDefault("VERDANDI_DBZ_SNAPSHOT_FETCH", "1000"));
        // mssql-jdbc reads a result set with selectMethod=direct (its default) as fast as the network takes it and
        // ignores the fetch size: the source sent each table's first ~5 MB (about 10 s of a 10,000 rows/s budget) at
        // once and its 10 s peak reached 2.1x the budget while the handler took rows at the budget (core check,
        // docs/CORE-CHECK-MSSQL-20261116.md). With selectMethod=cursor the driver opens a server cursor and fetches the
        // fetch size per round trip, so the source produces rows as the reader asks for them.
        p.setProperty("driver.selectMethod", System.getenv().getOrDefault("VERDANDI_MSSQL_SELECT_METHOD", "cursor"));
        p.setProperty("max.batch.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_BATCH", "500"));
        p.setProperty("max.queue.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_QUEUE", "2000"));
        if (resyncTables != null) p.setProperty("signal.enabled.channels", "in-process");
        if (reason != null || resyncTables != null) {
            event("snapshot_permit_wait", kv("holder", budget.holder, "reason", reason == null ? "operator resync" : reason,
                    "local_rate", budget.local));
            budget.acquire();
        }

        Handler h = new Handler(sink, auditTable, reason != null, reason, gapFrom, captured);
        h.budget = budget;
        h.source = source;
        h.resyncTables = resyncTables;
        if (reason == null && cursor != null) {
            try {
                h.proven = lsn(cursor[1]);
                h.checked = h.proven;
            } catch (IllegalArgumentException e) {
                h.proven = null;
            }
        }
        String snapshotTables = resyncTables;
        List<DebeziumEngine<RecordChangeEvent<SourceRecord>>> built = new ArrayList<>(1);
        if (approvalVersion > 0 && reason == null) h.catchUp = sink.catchingUp();
        DebeziumEngine<RecordChangeEvent<SourceRecord>> engine = DebeziumEngine.create(ChangeEventFormat.of(Connect.class))
                .using(p)
                .notifying(h)
                .using((success, message, error) -> {
                    if (!success) Main.armOutOfMemoryHalt(error, message);
                    String detail = (message == null ? "" : message) + (error == null ? "" : " " + error);
                    event("engine_stopped", kv("success", success, "message", detail));
                    if (!success) {
                        if (changesGone(detail) && !h.snapshotting) {
                            try {
                                Object[] c = sink.cursor();
                                sink.gap(c == null ? new byte[0] : (byte[]) c[0], "SQL Server CDC: " + detail);
                            } catch (SQLException e) {
                                event("sink_error", kv("error", e.getMessage()));
                            }
                        }
                        Main.engineFailed(error, detail);
                    }
                })
                .using(new DebeziumEngine.ConnectorCallback() {
                    @Override
                    public void taskStarted() {
                        if (!h.snapshotting) h.started(cursor == null ? "" : (String) cursor[1]);
                        if (snapshotTables != null && h.signaling.compareAndSet(false, true)) {
                            new Thread(() -> {
                                requestSnapshot(built.get(0), source.db(), snapshotTables);
                                h.snapRecordMs = System.currentTimeMillis();
                                Main.snapshotWatchdog(() -> h.resyncTables != null, () -> h.snapRecordMs, snapshotTables);
                            }).start();
                        }
                    }
                })
                .build();
        built.add(engine);
        ExecutorService ex = Executors.newSingleThreadExecutor();
        ex.execute(engine);
        java.util.concurrent.ScheduledExecutorService tick = Executors.newSingleThreadScheduledExecutor(t -> {
            Thread th = new Thread(t, "verdandi-idle-tick");
            th.setDaemon(true);
            return th;
        });
        tick.scheduleWithFixedDelay(h::idleTick, 1, 1, java.util.concurrent.TimeUnit.SECONDS);
        if (seconds > 0) {
            Thread.sleep(seconds * 1000L);
            engine.close();
            ex.shutdown();
            event("capture_stopped", kv("applied", sink.applied, "duplicates_skipped", sink.duplicates));
            System.exit(0);
        }
    }

    /** Signals the blocking snapshot once (as OracleMain.requestSnapshot); the data collections are db.schema.table. */
    static void requestSnapshot(DebeziumEngine<?> engine, String db, String tables) {
        List<String> ids = new ArrayList<>();
        for (String t : tables.split(",")) {
            literal(db + "." + t, 3);
            ids.add(db + "." + t);
        }
        String data = "{\"type\":\"blocking\",\"data-collections\":[\"" + String.join("\",\"", ids) + "\"]}";
        try {
            Thread.sleep(5000);
            engine.getSignaler().signal(new DebeziumEngine.Signal("verdandi-resync-" + System.currentTimeMillis(),
                    "execute-snapshot", data, Map.of()));
            event("resync_snapshot_signaled", kv("tables", tables));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** sys.fn_cdc_get_max_lsn(): the highest LSN in cdc.lsn_time_mapping, entries without a transaction included; null
     *  before any. */
    static byte[] maxLsn(Dsn d) throws SQLException {
        return onHeld(d, c -> {
            try (PreparedStatement p = c.prepareStatement("SELECT sys.fn_cdc_get_max_lsn()"); ResultSet r = p.executeQuery()) {
                r.next();
                return r.getBytes(1);
            }
        });
    }

    /** The last transaction LSN (currentLsn), or null before any. */
    static byte[] lastTxLsn(Dsn d) throws SQLException {
        byte[] b = currentLsn(d);
        return Arrays.equals(b, new byte[10]) ? null : b;
    }

    /** The commit LSN of the last transaction the capture job recorded (cdc.lsn_time_mapping without the entries of
     *  tran_id 0x00 it adds on an idle database), 10 bytes; all zeros before any. This is the upper bound Debezium
     *  streams to (SqlServerConnection.getMaxTransactionLsn), so the stream can prove it on an idle source;
     *  sys.fn_cdc_get_max_lsn() also counts the entries without a transaction, which the stream never reaches. Every
     *  change the capture job had recorded when it is read is at or below it. */
    static byte[] currentLsn(Dsn d) throws SQLException {
        return onHeld(d, c -> {
            try (PreparedStatement p = c.prepareStatement("SELECT MAX(start_lsn) FROM cdc.lsn_time_mapping WHERE tran_id <> 0x00");
                 ResultSet r = p.executeQuery()) {
                r.next();
                byte[] b = r.getBytes(1);
                return b == null ? new byte[10] : b;
            }
        });
    }

    /** Whether the table (schema.table, plain names) has a row now. */
    static boolean hasRows(Dsn d, String table) throws SQLException {
        literal(table, 2);
        String[] st = table.split("\\.");
        try (Connection c = connect(d); java.sql.Statement s = c.createStatement();
             ResultSet r = s.executeQuery("SELECT TOP (1) 1 FROM [" + st[0] + "].[" + st[1] + "]")) {
            return r.next();
        }
    }

    private SqlServerMain() {}
}
