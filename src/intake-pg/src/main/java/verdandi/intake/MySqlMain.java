package verdandi.intake;

import io.debezium.engine.DebeziumEngine;
import io.debezium.engine.RecordChangeEvent;
import io.debezium.engine.format.ChangeEventFormat;
import io.debezium.embedded.Connect;
import org.apache.kafka.connect.data.Struct;
import org.apache.kafka.connect.source.SourceRecord;

import java.io.Reader;
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import static verdandi.intake.Main.Change;
import static verdandi.intake.Main.Sink;
import static verdandi.intake.Main.event;
import static verdandi.intake.Main.hex;
import static verdandi.intake.Main.kv;
import static verdandi.intake.Main.literal;

/**
 * MySQL intake collector (step 7 of docs/DIRECTION-CORE-CLAIMS-20261112.md; docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md
 * §5): Debezium's MySQL connector reads the binlog of the source or of a replica with log_replica_updates, and the
 * retained sink of Main (raw_changes, state_rows, coverage, approval, quiet_pos) keeps its contract: one source
 * transaction is one sink transaction carrying its changes, its key and the cursor, and records are marked processed
 * only after that sink commit.
 *
 * <pre>java -cp "target/classes;target/lib/*" verdandi.intake.MySqlMain SOURCE_DSN SINK_DSN SLOT SECONDS</pre>
 *
 * SOURCE_DSN is mysql://user:password@host:port/db (the node read, account verdandi_capture). Positions are GTID
 * numbers of one source UUID, 8 bytes big-endian; txn_key is mysql:&lt;uuid&gt;:&lt;gno&gt; and the cursor's resume text
 * the GTID set uuid:1-gno, the encoding of src/cdc/mysql.go and the reconciler's rule (src/cdc/reconcile_rules_mysql.go).
 * The source's gtid_executed must be one UUID numbered from 1.
 *
 * A gap: MySQL keeps no slot, so the binlog the cursor needs can be purged. At start, a cursor whose restart set (the
 * resume set without its last transaction, which Debezium reads again) does not contain the node's gtid_purged, or a cursor without Debezium's offsets or schema history, is recorded as
 * GAP and rebuilt from a new snapshot that tombstones rows it lacks (Sink.resync); a crash during it redoes it.
 * Snapshots take no lock (snapshot.locking.mode none: the account has no RELOAD) and are paced by the source-read
 * budget (SourceBudget) as in Main.
 *
 * Idle proof (Sink.reconcileQuiet, the reconciler's wait position W): a heartbeat's offset carries the GTID set the
 * connector has read through; when it holds 1..W and no transaction is open here, every captured transaction up to
 * W is applied. The source is not queried for it. With transaction metadata Debezium also emits BEGIN/END for a
 * transaction without captured changes (one outside the captured database included), so on this source the cursor
 * itself reaches W in the observed runs (experiments/vslice/m2_mysql_collector.py, step idle); the heartbeat proof
 * remains the fallback when no END arrives.
 *
 * A restart resumes inside the transaction of the last committed offset: Debezium skips its processed events and
 * emits only its END, which is skipped here (event resume_end_skipped) because records are marked processed only
 * after the sink commit.
 *
 * Operator re-collection (verdandi-cdc reconcile-resync, sink_resync_request) as in OracleMain: at a start with approved
 * columns the requested tables that have rows are read by a blocking snapshot, signalled through the in-process
 * channel (no signal table on the source) while the stream keeps its offsets, and applied by Sink.approvalResync,
 * which tombstones the sink rows the snapshot lacks; requested tables empty at the source are tombstoned at the
 * current gtid_executed (Sink.resyncEmpty). The sink is consistent again once the stream proves the GTID number read
 * after the snapshot. A request arriving while streaming stops the collector with exit code 75 so that the next start
 * takes it, and so does a re-collection snapshot that sends no record for VERDANDI_SNAPSHOT_STALL_S
 * (Main.snapshotWatchdog).
 *
 * A new approval version whose columns differ from the recorded ones (schema-approve, collector-supervise) is applied
 * as in Main and OracleMain: the changed tables that have rows join the same blocking snapshot, which reads them with
 * the new columns and records the version (Sink.approvalResync); a changed table empty at the source needs no
 * snapshot, the stream after the cursor carries its new columns. The offsets and the schema history are kept, as in
 * OracleMain: the binlog resumes at the stored GTID set and the snapshot starts once streaming pauses; on an idle
 * source it was applied 7.1 s after the signal (experiments/vslice/v1_resync_approval_mysql.py, idle_resync). A version with
 * unchanged columns is recorded at start without a snapshot (Sink.approvalUnchanged).
 *
 * Configuration (VERDANDI_INTAKE_CONFIG) as Main: tables (db.table), audit_table, columns, approval_version,
 * source_read_rate; server_id (the replication client id, default 5401); ssl_mode (default required) and
 * allow_public_key_retrieval (default false), see SSL_MODES. Environment as Main: VERDANDI_CDC_FAULT,
 * VERDANDI_DBZ_STATE, VERDANDI_DBZ_POLL_MS, VERDANDI_DBZ_HEARTBEAT_MS, VERDANDI_DBZ_SNAPSHOT_FETCH,
 * VERDANDI_DBZ_MAX_BATCH, VERDANDI_DBZ_MAX_QUEUE, VERDANDI_DBZ_FLUSH_MS.
 */
public final class MySqlMain {
    static final Pattern GTID = Pattern.compile("^([0-9a-fA-F-]{36}):(\\d+)$");
    static final Pattern SET = Pattern.compile("^([0-9a-fA-F-]{36}):1(?:-(\\d+))?$");

    static byte[] gnoBytes(long gno) { return ByteBuffer.allocate(8).putLong(gno).array(); }

    /** {uuid, highest gno} of a single-UUID set uuid:1-N, or null for an empty set. */
    static Object[] parseSet(String set) {
        String s = set == null ? "" : set.replace("\n", "").trim();
        if (s.isEmpty()) return null;
        Matcher m = SET.matcher(s);
        if (!m.matches()) throw new IllegalStateException("unsupported GTID set " + s + " (expected one source uuid:1-N)");
        return new Object[]{m.group(1).toLowerCase(), m.group(2) == null ? 1L : Long.parseLong(m.group(2))};
    }

    static final java.time.format.DateTimeFormatter RFC3339 =
            java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSSSS'Z'").withZone(java.time.ZoneOffset.UTC);

    /** Debezium's integer DATETIME and DATE values as text: timestamps in RFC 3339 UTC with six fraction digits (the
     *  form the reconciler's MySQL adapter reads them in, src/cdc/reconcile_mysql.go), dates as yyyy-MM-dd. DATETIME
     *  has no zone; Debezium counts its wall time from the epoch as UTC, and so does the rendering. */
    static Object time(org.apache.kafka.connect.data.Field f, Object x) {
        String name = f.schema().name();
        if (name == null || x == null) return x;
        return switch (name) {
            case "io.debezium.time.Timestamp" -> RFC3339.format(java.time.Instant.ofEpochMilli((Long) x));
            case "io.debezium.time.MicroTimestamp" -> RFC3339.format(java.time.Instant.EPOCH.plus((Long) x, java.time.temporal.ChronoUnit.MICROS));
            case "io.debezium.time.NanoTimestamp" -> RFC3339.format(java.time.Instant.EPOCH.plusNanos((Long) x));
            case "io.debezium.time.Date" -> java.time.LocalDate.ofEpochDay((Integer) x).toString();
            default -> x;
        };
    }

    record Dsn(String host, int port, String user, String pass, String db) {
        /** Secrets.parseDsn: a parse error never shows the DSN, which holds the password. */
        static Dsn parse(String s) { return Secrets.parseDsn(s, Dsn::parseRaw); }
        static Dsn parseRaw(String s) {
            URI u = URI.create(s);
            String[] ui = u.getUserInfo().split(":", 2);
            return new Dsn(u.getHost(), u.getPort(), ui[0], ui[1], u.getPath().substring(1));
        }
        String jdbc() {
            return "jdbc:mysql://" + host + ":" + port + "/" + db + "?sslMode=" + sslMode.toUpperCase()
                    + "&allowPublicKeyRetrieval=" + publicKeyRetrieval;
        }
    }

    // TLS of both source connections (JDBC queries and the connector): ssl_mode, default required, so the password is
    // never sent in clear and no server RSA key is fetched; verify_ca or verify_identity need a trust store (JVM
    // javax.net.ssl.trustStore). preferred or disabled, and allow_public_key_retrieval=true, are explicit opt-ins for
    // local containers only: a downgrade or a forged key would expose the capture account's password.
    static final java.util.Set<String> SSL_MODES = java.util.Set.of("disabled", "preferred", "required", "verify_ca", "verify_identity");
    static String sslMode = "required";
    static boolean publicKeyRetrieval = false;

    static String query(Dsn d, String sql, String arg) throws SQLException {
        try (Connection c = DriverManager.getConnection(d.jdbc(), d.user(), d.pass());
             PreparedStatement p = c.prepareStatement(sql)) {
            if (arg != null) p.setString(1, arg);
            try (ResultSet r = p.executeQuery()) {
                r.next();
                return r.getString(1);
            }
        }
    }

    static final class Handler implements DebeziumEngine.ChangeConsumer<RecordChangeEvent<SourceRecord>> {
        final Sink sink;
        final String auditTable, gapReason;
        final byte[] gapFrom;
        boolean snapshotting, started;
        String txId;
        final List<Change> changes = new ArrayList<>();
        final List<RecordChangeEvent<SourceRecord>> txRecords = new ArrayList<>();
        SourceBudget budget;
        byte[] catchUp;  // sink_approval.consistent_pos while the cursor is before it
        volatile String resyncTables;  // the blocking snapshot requested (re-collection, changed columns), or null
        volatile long snapRecordMs = System.currentTimeMillis();  // the last blocking-snapshot record, or the signal
        Dsn source;
        long nextResyncCheck;
        final java.util.concurrent.atomic.AtomicBoolean signaling = new java.util.concurrent.atomic.AtomicBoolean();

        Handler(Sink sink, String auditTable, boolean snapshotting, String gapReason, byte[] gapFrom) {
            this.sink = sink; this.auditTable = auditTable; this.snapshotting = snapshotting; this.gapReason = gapReason; this.gapFrom = gapFrom;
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

        /** The highest gno the connector has read through, from an offset's GTID set, or -1. */
        static long readThrough(Map<String, ?> off) {
            Object g = off == null ? null : off.get("gtids");
            if (g == null) return -1;
            Object[] s = parseSet(g.toString());
            return s == null ? -1 : (long) s[1];
        }

        /** On a heartbeat with no open transaction: positions proven applied (see the class comment). */
        void idle(Map<String, ?> off) throws SQLException {
            long through = readThrough(off);
            if (through < 0) return;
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
                if (through >= ByteBuffer.wrap(catchUp).getLong() && sink.approvalQuiet(catchUp)) {
                    event("approval_consistent", kv("consistent", hex(catchUp), "read_through", through));
                }
                catchUp = sink.catchingUp();
                return;
            }
            byte[] w = sink.reconcileWait();
            if (w != null && through >= ByteBuffer.wrap(w).getLong()) {
                sink.reconcileQuiet(w);
                event("reconcile_quiet", kv("wait_pos", hex(w), "read_through", through));
            }
        }

        @Override
        public void handleBatch(List<RecordChangeEvent<SourceRecord>> batch,
                                DebeziumEngine.RecordCommitter<RecordChangeEvent<SourceRecord>> committer) throws InterruptedException {
            try {
                for (RecordChangeEvent<SourceRecord> ev : batch) {
                    SourceRecord r = ev.record();
                    Struct v = (Struct) r.value();
                    if (v == null) {
                        committer.markProcessed(ev);
                        continue;
                    }
                    if (r.topic().startsWith("__debezium-heartbeat")) {
                        // Not marked processed: its offset can lie inside a source transaction still open here. Not
                        // while a blocking snapshot fills the open sink transaction (idle commits).
                        if (txRecords.isEmpty() && !snapshotting && sink.snapInsert == null) idle(r.sourceOffset());
                        continue;
                    }
                    if (r.topic().endsWith(".transaction")) {
                        String status = v.getString("status");
                        if (status.equals("BEGIN")) {
                            txId = v.getString("id");
                            changes.clear();
                            txRecords.clear();
                            txRecords.add(ev);
                        } else if (txId == null && changes.isEmpty()) {
                            // After a restart Debezium resumes inside the transaction of the last committed offset,
                            // skips its already processed events and emits only its END. Records are marked processed
                            // only after sink.apply, so this transaction is in the sink already.
                            committer.markProcessed(ev);
                            txRecords.clear();
                            event("resume_end_skipped", kv("id", v.getString("id")));
                        } else {
                            txRecords.add(ev);
                            Matcher m = GTID.matcher(txId == null ? "" : txId);
                            if (!m.matches()) throw new SQLException("transaction id is not a GTID: " + txId);
                            String uuid = m.group(1).toLowerCase();
                            long gno = Long.parseLong(m.group(2));
                            sink.apply("mysql:" + uuid + ":" + gno, gnoBytes(gno), uuid + ":1-" + gno, changes);
                            if (catchUp != null && gno >= ByteBuffer.wrap(catchUp).getLong()) catchUp = null;
                            for (RecordChangeEvent<SourceRecord> t : txRecords) committer.markProcessed(t);
                            txRecords.clear();
                            changes.clear();
                            txId = null;
                            started(uuid + ":1-" + gno);
                        }
                        continue;
                    }
                    Struct src = v.getStruct("source");
                    String table = src.getString("db") + "." + src.getString("table");
                    String snap = src.getString("snapshot");
                    String op = v.getString("op");
                    if (op.equals("r") && !snapshotting) {
                        // A blocking snapshot while streaming (re-collection, changed columns). None of its records is
                        // marked processed: the offsets stay at the last applied transaction, so a crash before the sink
                        // commit resumes the stream there and the pending request is taken again.
                        if (resyncTables == null) throw new SQLException("snapshot record while streaming without a request");
                        snapRecordMs = System.currentTimeMillis();
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            sink.approvalResync(resyncTables, currentGno(source));
                            catchUp = sink.catchingUp();
                            resyncTables = null;
                            budget.release();
                        }
                        continue;
                    }
                    if (op.equals("r")) {
                        if (!snapshotting) throw new SQLException("snapshot record while streaming without a request");
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            Object g = r.sourceOffset().get("gtids");
                            Object[] set = parseSet(g == null ? "" : g.toString());
                            if (set == null) throw new SQLException("snapshot offset without a GTID set: " + r.sourceOffset());
                            long point = (long) set[1];
                            String resume = set[0] + ":1-" + point;
                            sink.resync(gnoBytes(point), resume, gapReason, gapFrom);
                            committer.markProcessed(ev);  // marks the snapshot complete, only after the sink commit
                            snapshotting = false;
                            budget.release();
                            started(resume);
                        } else {
                            committer.markProcessed(ev);
                        }
                        continue;
                    }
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
            System.err.println("usage: VERDANDI_INTAKE_CONFIG=<file.properties> MySqlMain SOURCE_DSN SINK_DSN SLOT SECONDS");
            System.exit(2);
        }
        a = Secrets.resolveAll(a);
        Properties cfg = new Properties();
        try (Reader r = Files.newBufferedReader(Path.of(System.getenv("VERDANDI_INTAKE_CONFIG")))) { cfg.load(r); }
        List<String> tables = List.of(cfg.getProperty("tables").split("\\s*,\\s*"));
        sslMode = cfg.getProperty("ssl_mode", "required").trim();
        if (!SSL_MODES.contains(sslMode)) {
            System.err.println("ssl_mode must be one of " + SSL_MODES + " in " + System.getenv("VERDANDI_INTAKE_CONFIG"));
            System.exit(2);
        }
        publicKeyRetrieval = Boolean.parseBoolean(cfg.getProperty("allow_public_key_retrieval", "false").trim());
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
        List<String> dbs = new ArrayList<>();
        List<String> include = new ArrayList<>();
        for (String t : tables) {
            include.add(literal(t, 2));
            String db = t.substring(0, t.indexOf('.'));
            if (!dbs.contains(db)) dbs.add(db);
        }
        if (!auditTable.isEmpty()) include.add(literal(auditTable, 2));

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
            String resume = (String) cursor[1];
            // Debezium restarts inside the last applied transaction (it skips that transaction's events, see
            // resume_end_skipped), so it reads that transaction's binlog again: the restart set is the cursor's set
            // without its last gno. Purged into it is a gap, even when nothing is lost (the resync then tombstones
            // nothing); otherwise the connector would refuse to start without a GAP being recorded.
            Object[] set = parseSet(resume);
            String restart = set == null || (long) set[1] <= 1 ? "" : set[0] + ":1-" + ((long) set[1] - 1);
            String purged = query(source, "SELECT @@GLOBAL.gtid_purged", null);
            boolean covered = "1".equals(query(source, "SELECT GTID_SUBSET(@@GLOBAL.gtid_purged, ?)", restart));
            if (!covered) {
                reason = "binlog purged: gtid_purged " + purged.replace("\n", "") + " not within the restart set " + restart
                        + " (cursor " + resume + ")";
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
        // A new approval version and operator re-collection, as in OracleMain: the tables whose approved columns changed
        // and that have rows, and the requested tables that have rows, are read again by one blocking snapshot over the
        // in-process signal channel; an initial sync or resync (reason set) reads every table with the configured
        // columns and records the version itself. A blocking snapshot of an empty table emits no record, so a changed
        // table that is empty now is not requested (the stream after the cursor carries the new columns), and a
        // requested table empty at the source is tombstoned now. The offsets stay (see the class comment).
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
                byte[] head = currentGno(source);  // before the emptiness check: a row inserted later is after head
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
                    sink.resyncEmpty(none, head);  // marks the request done when nothing is left to read
                } else if (read.isEmpty()) {  // only tables not approved now: nothing to read, the request is done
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
                // Rows of a table found empty may still be in the sink, their deletes not streamed yet: the sink is
                // consistent once the cursor passes the GTID number read after the check.
                sink.approvalUnchanged(empty.isEmpty() ? null : currentGno(source));
            }
        }

        Properties p = new Properties();
        p.setProperty("name", "verdandi-intake-" + slot);
        p.setProperty("connector.class", "io.debezium.connector.mysql.MySqlConnector");
        p.setProperty("offset.storage", "org.apache.kafka.connect.storage.FileOffsetBackingStore");
        p.setProperty("offset.storage.file.filename", offsets.toString());
        p.setProperty("offset.flush.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_FLUSH_MS", "1000"));
        p.setProperty("schema.history.internal", "io.debezium.storage.file.history.FileSchemaHistory");
        p.setProperty("schema.history.internal.file.filename", history.toString());
        // false: with snapshot.include.collection.list limited to the data tables, "captured" would leave the audit
        // table's structure out and its binlog events would stop the stream; the account sees only its granted tables.
        p.setProperty("schema.history.internal.store.only.captured.tables.ddl", "false");
        p.setProperty("schema.history.internal.store.only.captured.databases.ddl", "true");
        p.setProperty("include.schema.changes", "false");
        p.setProperty("database.hostname", source.host());
        p.setProperty("database.port", String.valueOf(source.port()));
        p.setProperty("database.user", source.user());
        p.setProperty("database.password", source.pass());
        p.setProperty("database.server.id", cfg.getProperty("server_id", "5401").trim());
        p.setProperty("database.ssl.mode", sslMode);
        p.setProperty("database.allowPublicKeyRetrieval", String.valueOf(publicKeyRetrieval));
        p.setProperty("topic.prefix", "verdandi");
        p.setProperty("database.include.list", String.join(",", dbs.stream().map(d -> literal(d, 1)).toList()));
        p.setProperty("table.include.list", String.join(",", include));
        p.setProperty("snapshot.include.collection.list", String.join(",", tables.stream().map(t -> literal(t, 2)).toList()));
        if (columnInclude != null) p.setProperty("column.include.list", columnInclude);
        p.setProperty("poll.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_POLL_MS", "100"));
        p.setProperty("heartbeat.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_HEARTBEAT_MS", "1000"));
        // The source's binlog dump thread notices a gone collector only when it writes to it: with no new binlog
        // events, only the server heartbeat it is asked for, whose period Debezium derives from this interval (60 s by
        // default). Short, so a killed collector's dump thread ends soon (v2_inventory_withdraw_mysql.py, stop).
        p.setProperty("connect.keep.alive.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_KEEPALIVE_MS", "5000"));
        p.setProperty("snapshot.mode", reason != null ? "initial" : "no_data");
        p.setProperty("snapshot.locking.mode", "none");
        p.setProperty("provide.transaction.metadata", "true");
        p.setProperty("tombstones.on.delete", "false");
        p.setProperty("snapshot.fetch.size", System.getenv().getOrDefault("VERDANDI_DBZ_SNAPSHOT_FETCH", "1000"));
        p.setProperty("max.batch.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_BATCH", "500"));
        p.setProperty("max.queue.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_QUEUE", "2000"));
        if (resyncTables != null) p.setProperty("signal.enabled.channels", "in-process");
        if (reason != null || resyncTables != null) {
            event("snapshot_permit_wait", kv("holder", budget.holder, "reason", reason == null ? "operator resync" : reason,
                    "local_rate", budget.local));
            budget.acquire();
        }

        Handler h = new Handler(sink, auditTable, reason != null, reason, gapFrom);
        h.budget = budget;
        h.source = source;
        h.resyncTables = resyncTables;
        String snapshotTables = resyncTables;
        List<DebeziumEngine<RecordChangeEvent<SourceRecord>>> built = new ArrayList<>(1);
        if (approvalVersion > 0 && reason == null) h.catchUp = sink.catchingUp();
        DebeziumEngine<RecordChangeEvent<SourceRecord>> engine = DebeziumEngine.create(ChangeEventFormat.of(Connect.class))
                .using(p)
                .notifying(h)
                .using((success, message, error) -> {
                    if (!success) Main.armOutOfMemoryHalt(error, message);
                    event("engine_stopped", kv("success", success, "message", message == null ? "" : message));
                    if (!success) Main.engineFailed(error, message);
                })
                .using(new DebeziumEngine.ConnectorCallback() {
                    @Override
                    public void taskStarted() {
                        if (!h.snapshotting) h.started(cursor == null ? "" : (String) cursor[1]);
                        if (snapshotTables != null && h.signaling.compareAndSet(false, true)) {  // once, also over task restarts
                            new Thread(() -> {
                                requestSnapshot(built.get(0), snapshotTables);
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
        if (seconds > 0) {
            Thread.sleep(seconds * 1000L);
            engine.close();
            ex.shutdown();
            event("capture_stopped", kv("applied", sink.applied, "duplicates_skipped", sink.duplicates));
            System.exit(0);
        }
    }

    /** Signals the blocking snapshot once, after the signal processor has started (as OracleMain.requestSnapshot). The
     *  data collections are the connector's table ids, db.table (plain identifiers). */
    static void requestSnapshot(DebeziumEngine<?> engine, String tables) {
        List<String> ids = new ArrayList<>();
        for (String t : tables.split(",")) ids.add(OracleMain.plain(t, 2));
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

    /** The highest GTID number of the node's gtid_executed now, 8 bytes big-endian (the capture account reads the
     *  variable at start already). */
    static byte[] currentGno(Dsn d) throws SQLException {
        Object[] set = parseSet(query(d, "SELECT @@GLOBAL.gtid_executed", null));
        return gnoBytes(set == null ? 0 : (long) set[1]);
    }

    /** Whether the table (db.table, a plain name) has a row now. */
    static boolean hasRows(Dsn d, String table) throws SQLException {
        OracleMain.plain(table, 2);
        try (Connection c = DriverManager.getConnection(d.jdbc(), d.user(), d.pass());
             java.sql.Statement s = c.createStatement();
             ResultSet r = s.executeQuery("SELECT 1 FROM " + table + " LIMIT 1")) {
            return r.next();
        }
    }

    private MySqlMain() {}
}
