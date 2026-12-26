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
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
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
 * Oracle intake collector (step 7 of docs/DIRECTION-CORE-CLAIMS-20261112.md; docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md
 * §4.3): Debezium's Oracle connector mines the primary's redo with LogMiner (adapter logminer, buffered), and the retained
 * sink of Main keeps its contract: one source transaction is one sink transaction carrying its changes, its key and the
 * cursor, and records are marked processed only after that sink commit.
 *
 * <pre>java -cp "target/classes;target/lib/*" verdandi.intake.OracleMain SOURCE_DSN SINK_DSN SLOT SECONDS</pre>
 *
 * SOURCE_DSN is oracle://user:password@host:port/CDB?pdb=PDB: a common user (C##...) of the CDB root, as LogMiner runs
 * there, and the PDB holding the tables (database.pdb.name). Positions are commit SCNs, 8 bytes big-endian; txn_key is
 * oracle:&lt;commit SCN&gt;:&lt;transaction id&gt; and the cursor's resume text the connector's restart SCN (its offset scn: the
 * oldest SCN it still needs), the encoding of the reconciler's rule (src/cdc/reconcile_rules_oracle.go,
 * docs/O1-ORACLE-SCN-VISIBILITY-20261113.md). Table names are SCHEMA.TABLE as Oracle stores them.
 *
 * Writes nothing on the source: log.mining.read.only=true keeps the connector from creating and updating its
 * LOG_MINING_FLUSH table, log.mining.strategy=hybrid reads the dictionary in place (no DBMS_LOGMNR_D.BUILD into the
 * redo), no signal table and no heartbeat action query. hybrid rather than online_catalog: with online_catalog a DDL on a
 * captured table (ALTER TABLE ADD while rows of the table were still to be mined) left an UPDATE LogMiner could not
 * reconstruct, and every start stopped at the same SCN (experiments/vslice/v1_approval_apply_oracle.py, first run);
 * hybrid reconstructs such events from the connector's schema history (Debezium: "supports interleaved schema
 * changes"). It is not compatible with lob.enabled, which the collector does not set. The account therefore needs no CREATE TABLE, CREATE
 * SEQUENCE or tablespace quota (experiments/vslice/mes_env_oracle.py).
 *
 * A gap: LogMiner needs the archived or online redo from the restart SCN on, and the archived redo is removed by RMAN or
 * the DBA's cleanup whatever the collector has read. At start, a cursor whose restart SCN is older than the oldest redo
 * still present (V$ARCHIVED_LOG not deleted, V$LOG), or a cursor without Debezium's offsets or schema history, is
 * recorded as GAP and rebuilt from a new snapshot that tombstones rows it lacks (Sink.resync); a crash during it redoes
 * it. Should the connector itself stop on missing redo ("has been deleted", "do not contain the offset scn") the GAP is
 * recorded then and the next start resyncs. Snapshots are Flashback queries AS OF the snapshot SCN without a lock
 * (snapshot.locking.mode none: no LOCK ANY TABLE) and are paced by the source-read budget (SourceBudget) as in Main; a
 * paced snapshot longer than the source's undo retention risks ORA-01555: before it reads, undoCheck compares the
 * paced read time (NUM_ROWS / rate) with the retention and writes snapshot_undo_warning (a warning, the snapshot goes
 * on; docs/ORACLE-UNDO-CHECK-20261116.md).
 *
 * Idle proof (Sink.reconcileQuiet, the reconciler's wait position W = s): a heartbeat's offset scn is the connector's
 * restart SCN, the highest mined commit SCN with no transaction buffered, else just below the oldest buffered one
 * (Debezium 3.7 BufferedLogMinerStreamingChangeEventSource); with no transaction open here every commit at or below it
 * has been emitted, so every captured transaction up to W is applied once it reaches W. The source is not queried for
 * it. It moves only with commits mined after W, of any transaction: on a source with no commit at all the wait lasts
 * until the database's next commit.
 *
 * Operator re-collection (verdandi-cdc reconcile-resync, sink_resync_request) as in Main: at a start with approved columns
 * the requested tables that have rows are read by a blocking snapshot, signalled through the in-process channel (no
 * signal table on the source) while the stream keeps its offsets, and applied by Sink.approvalResync, which tombstones
 * the sink rows the snapshot lacks; requested tables empty at the source are tombstoned at the current SCN
 * (Sink.resyncEmpty). The sink is consistent again once the stream proves the SCN read after the snapshot. A request
 * arriving while streaming stops the collector with exit code 75 so that the next start takes it, and so does a
 * re-collection snapshot that sends no record for VERDANDI_SNAPSHOT_STALL_S (Main.snapshotWatchdog).
 *
 * A new approval version whose columns differ from the recorded ones (schema-approve, collector-supervise) is applied
 * as in Main: the changed tables that have rows join the same blocking snapshot, which reads them with the new columns
 * and records the version (Sink.approvalResync); a changed table empty at the source needs no snapshot, the stream
 * after the cursor carries its new columns. Unlike Main the offsets and the schema history are kept: LogMiner resumes
 * at the stored SCN, and the snapshot starts with the next mined record (an idle Oracle database still commits now and
 * then). A version with unchanged columns is recorded at start without a snapshot (Sink.approvalUnchanged).
 *
 * Configuration (VERDANDI_INTAKE_CONFIG) as MySqlMain: tables (SCHEMA.TABLE), audit_table, columns, approval_version,
 * source_read_rate; ssl_mode (default verify_identity, see SSL_MODES), ssl_truststore (a path relative to the
 * configuration file), ssl_truststore_type (default PKCS12), ssl_truststore_password. Environment as Main: VERDANDI_CDC_FAULT, VERDANDI_DBZ_STATE, VERDANDI_DBZ_POLL_MS,
 * VERDANDI_DBZ_HEARTBEAT_MS, VERDANDI_DBZ_SNAPSHOT_FETCH, VERDANDI_DBZ_MAX_BATCH, VERDANDI_DBZ_MAX_QUEUE,
 * VERDANDI_DBZ_FLUSH_MS.
 */
public final class OracleMain {
    static byte[] scnBytes(long scn) { return ByteBuffer.allocate(8).putLong(scn).array(); }

    /** A plain identifier name of n parts, as it is (Main.literal checks it). log.mining.query.filter.mode=in puts the
     *  schema and table include lists into the LogMiner query's IN lists as literal names: quoted regular expressions
     *  there match nothing, and the stream is silently empty (observed). */
    static String plain(String name, int n) {
        literal(name, n);
        return name;
    }

    /** The leading SCN of a Debezium SCN text ("12345", or a commit_scn of the form "12345:1:xid,..."), or -1. */
    static long scn(Object x) {
        if (x == null) return -1;
        Matcher m = LEAD.matcher(x.toString());
        return m.find() ? Long.parseLong(m.group(1)) : -1;
    }
    static final Pattern LEAD = Pattern.compile("^\\s*(\\d+)");

    /** Messages of the connector when the redo it needs is gone. */
    static boolean redoGone(String message) {
        String m = message == null ? "" : message.toLowerCase();
        return m.contains("has been deleted") || m.contains("do not contain the offset scn")
                || m.contains("ora-01291") || m.contains("ora-01292") || m.contains("ora-00308");
    }

    record Dsn(String host, int port, String user, String pass, String cdb, String pdb) {
        /** Secrets.parseDsn: a parse error never shows the DSN, which holds the password. */
        static Dsn parse(String s) { return Secrets.parseDsn(s, Dsn::parseRaw); }
        static Dsn parseRaw(String s) {
            URI u = URI.create(s);
            String[] ui = u.getRawUserInfo().split(":", 2);
            String pdb = "";
            for (String q : (u.getRawQuery() == null ? "" : u.getRawQuery()).split("&")) {
                if (q.startsWith("pdb=")) pdb = q.substring(4);
            }
            if (pdb.isEmpty()) throw new IllegalArgumentException("source DSN needs ?pdb=<PDB name>");
            return new Dsn(u.getHost(), u.getPort(), dec(ui[0]), dec(ui[1]), u.getPath().substring(1), pdb);
        }
        static String dec(String x) { return URLDecoder.decode(x, StandardCharsets.UTF_8); }
        /** TCPS unless ssl_mode is disabled; SSL_SERVER_DN_MATCH checks the host name against the certificate. */
        String jdbc() {
            if (sslMode.equals("disabled")) return "jdbc:oracle:thin:@//" + host + ":" + port + "/" + cdb;
            return "jdbc:oracle:thin:@(DESCRIPTION=(ADDRESS=(PROTOCOL=TCPS)(HOST=" + host + ")(PORT=" + port + "))"
                    + "(CONNECT_DATA=(SERVICE_NAME=" + cdb + "))(SECURITY=(SSL_SERVER_DN_MATCH="
                    + (sslMode.equals("verify_identity") ? "TRUE" : "FALSE") + ")))";
        }
    }

    // TLS of both source connections (the start check's JDBC query and the connector, which mines over the same
    // driver): ssl_mode verify_identity (default: TCPS, the listener's certificate checked against ssl_truststore and
    // its name against the DSN's host), verify_ca (TCPS, certificate checked, name not), or disabled (plain TCP, an
    // explicit choice for local containers only). Oracle's thin driver has no TLS mode without a trust store, so there
    // is no unverified "required"; there is no fallback to plain TCP either.
    static final List<String> SSL_MODES = List.of("verify_identity", "verify_ca", "disabled");
    static String sslMode = "verify_identity";
    static final Properties tlsProps = new Properties();  // javax.net.ssl.trustStore* for the driver

    static Properties jdbcProps(Dsn d) {
        Properties p = new Properties();
        p.putAll(tlsProps);
        p.setProperty("user", d.user());
        p.setProperty("password", d.pass());
        return p;
    }

    static String query(Dsn d, String sql) throws SQLException {
        try (Connection c = DriverManager.getConnection(d.jdbc(), jdbcProps(d));
             PreparedStatement p = c.prepareStatement(sql);
             ResultSet r = p.executeQuery()) {
            r.next();
            return r.getString(1);
        }
    }

    /** The oldest SCN still covered by redo LogMiner can read: archived logs not deleted, and the online groups. */
    static final String OLDEST_REDO = """
            SELECT MIN(f) FROM (
              SELECT FIRST_CHANGE# f FROM V$ARCHIVED_LOG WHERE NAME IS NOT NULL AND DELETED = 'NO' AND STATUS = 'A'
              UNION ALL SELECT FIRST_CHANGE# FROM V$LOG)""";

    static final class Handler implements DebeziumEngine.ChangeConsumer<RecordChangeEvent<SourceRecord>> {
        final Sink sink;
        final String auditTable, gapReason;
        final byte[] gapFrom;
        boolean snapshotting, started;
        String txId;
        long commitScn = -1;
        // Transactions can share a commit SCN. Their changes continue one src_seq sequence there, in the order
        // Debezium emits them (commit order), so the state guard keeps the later one: lastScn and seqNext follow the
        // transaction applied last; at or below keptScn (the cursor at start, or the snapshot point) the sink may
        // already hold transactions at the SCN and is asked (Sink.seqAfter); above it nothing was kept yet.
        long lastScn = -1, keptScn = -1;
        long traced = -1, tracedAt;
        int seqNext;
        final List<Change> changes = new ArrayList<>();
        final List<RecordChangeEvent<SourceRecord>> txRecords = new ArrayList<>();
        SourceBudget budget;
        byte[] catchUp;  // sink_approval.consistent_pos while the cursor is before it
        volatile String resyncTables;  // the blocking snapshot requested for operator re-collection, or null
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
            if (table.equals(auditTable)) return new Change(table, null, null, deleted, row.getString("TOKEN"));
            return new Change(table, Main.json((Struct) r.key(), MySqlMain::time), deleted ? null : Main.json(row, MySqlMain::time), deleted, null);
        }

        /** On a heartbeat with no open transaction: positions proven applied (see the class comment). */
        void idle(Map<String, ?> off) throws SQLException {
            long through = off == null ? -1 : scn(off.get("scn"));
            if (through < 0) return;
            if (through > traced && System.currentTimeMillis() - tracedAt >= 10_000) {
                // The cursor's resume text follows the restart SCN without a captured change (the start's redo
                // check reads it), every 10 s at most. The offset scn moves only with mined commits of any
                // transaction (docs/ORACLE-COLLECTOR-20261113.md).
                traced = through;
                tracedAt = System.currentTimeMillis();
                sink.resumeAt(String.valueOf(through));
                event("heartbeat_scn", kv("read_through", through));
            }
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
            if (w != null && w.length >= 8 && through >= ByteBuffer.wrap(w).getLong()) {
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
                        // With no transaction open here every emitted transaction is in the sink, and the offset is
                        // the connector's restart point, so it is marked processed (as Debezium itself would): an idle
                        // capture otherwise keeps an old offset and, once its archived redo is removed, a needless GAP.
                        // Not while a blocking snapshot fills the open sink transaction (idle commits).
                        if (txRecords.isEmpty() && !snapshotting && sink.snapInsert == null) {
                            idle(r.sourceOffset());
                            committer.markProcessed(ev);
                        }
                        continue;
                    }
                    if (r.topic().endsWith(".transaction")) {
                        String status = v.getString("status");
                        if (status.equals("BEGIN")) {
                            txId = v.getString("id");
                            commitScn = -1;
                            changes.clear();
                            txRecords.clear();
                            txRecords.add(ev);
                        } else if (txId == null && changes.isEmpty()) {
                            // A restart inside the transaction of the last committed offset: its events were skipped,
                            // only its END arrives, and it is in the sink already (records are marked processed only
                            // after sink.apply).
                            committer.markProcessed(ev);
                            txRecords.clear();
                            event("resume_end_skipped", kv("id", v.getString("id")));
                        } else {
                            txRecords.add(ev);
                            if (!changes.isEmpty()) {
                                if (commitScn < 0) throw new SQLException("transaction " + txId + " without a commit SCN");
                                String resume = String.valueOf(scn(r.sourceOffset().get("scn")));
                                byte[] pos = scnBytes(commitScn);
                                int base = commitScn == lastScn ? seqNext : commitScn <= keptScn ? sink.seqAfter(pos) : 0;
                                boolean dup = sink.apply("oracle:" + commitScn + ":" + txId, pos, resume, changes, base);
                                lastScn = commitScn;
                                seqNext = dup ? sink.seqAfter(pos) : base + changes.size();
                                if (catchUp != null && commitScn >= ByteBuffer.wrap(catchUp).getLong()) catchUp = null;
                                started(resume);
                            }
                            for (RecordChangeEvent<SourceRecord> t : txRecords) committer.markProcessed(t);
                            txRecords.clear();
                            changes.clear();
                            txId = null;
                        }
                        continue;
                    }
                    Struct src = v.getStruct("source");
                    String table = src.getString("schema") + "." + src.getString("table");
                    String snap = src.getString("snapshot");
                    String op = v.getString("op");
                    if (op.equals("r") && !snapshotting) {
                        // A blocking snapshot while streaming (operator re-collection). None of its records is marked
                        // processed: the offsets stay at the last applied transaction, so a crash before the sink
                        // commit resumes the stream there and the pending request is taken again.
                        if (resyncTables == null) throw new SQLException("snapshot record while streaming without a request");
                        snapRecordMs = System.currentTimeMillis();
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            sink.approvalResync(resyncTables, currentScn(source));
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
                            Map<String, ?> off = r.sourceOffset();
                            long point = scn(src.get("scn"));
                            if (point < 0) point = scn(off.get("snapshot_scn"));
                            if (point < 0) throw new SQLException("snapshot record without an SCN: " + off);
                            long restart = scn(off.get("scn"));
                            String resume = String.valueOf(restart < 0 ? point : restart);
                            event("snapshot_point", kv("scn", point, "offset", String.valueOf(off)));
                            sink.resync(scnBytes(point), resume, gapReason, gapFrom);
                            keptScn = point;
                            committer.markProcessed(ev);  // marks the snapshot complete, only after the sink commit
                            snapshotting = false;
                            budget.release();
                            started(resume);
                        } else {
                            committer.markProcessed(ev);
                        }
                        continue;
                    }
                    long cs = scn(src.get("commit_scn"));
                    if (cs < 0) throw new SQLException("change without commit_scn in " + table + ": " + src);
                    if (commitScn >= 0 && cs != commitScn) throw new SQLException("commit SCN changed inside " + txId + ": " + commitScn + " -> " + cs);
                    commitScn = cs;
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
            System.err.println("usage: VERDANDI_INTAKE_CONFIG=<file.properties> OracleMain SOURCE_DSN SINK_DSN SLOT SECONDS");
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
        List<String> schemas = new ArrayList<>();
        List<String> include = new ArrayList<>();
        for (String t : tables) {
            include.add(plain(t, 2));
            String s = t.substring(0, t.indexOf('.'));
            if (!schemas.contains(s)) schemas.add(s);
        }
        if (!auditTable.isEmpty()) include.add(plain(auditTable, 2));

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
        sslMode = cfg.getProperty("ssl_mode", "verify_identity").trim();
        if (!SSL_MODES.contains(sslMode)) {
            System.err.println("ssl_mode must be one of " + SSL_MODES + " in " + System.getenv("VERDANDI_INTAKE_CONFIG"));
            System.exit(2);
        }
        if (!sslMode.equals("disabled")) {
            String ts = cfg.getProperty("ssl_truststore", "").trim();
            if (ts.isEmpty()) {
                System.err.println("ssl_mode " + sslMode + " needs ssl_truststore (the listener's certificate or its CA) in "
                        + System.getenv("VERDANDI_INTAKE_CONFIG") + "; ssl_mode=disabled only for a local container");
                System.exit(2);
            }
            Path tsPath = Path.of(System.getenv("VERDANDI_INTAKE_CONFIG")).toAbsolutePath().getParent().resolve(ts).normalize();
            if (!Files.isReadable(tsPath)) {
                System.err.println("ssl_truststore " + tsPath + " is not readable");
                System.exit(2);
            }
            tlsProps.setProperty("javax.net.ssl.trustStore", tsPath.toString());
            tlsProps.setProperty("javax.net.ssl.trustStoreType", cfg.getProperty("ssl_truststore_type", "PKCS12").trim());
            tlsProps.setProperty("javax.net.ssl.trustStorePassword", cfg.getProperty("ssl_truststore_password", ""));
        }
        event("source_tls", kv("ssl_mode", sslMode, "truststore", tlsProps.getProperty("javax.net.ssl.trustStore", "")));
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
            long restart = scn(cursor[1]);
            String oldest = query(source, OLDEST_REDO);
            long avail = oldest == null ? -1 : Long.parseLong(oldest.trim());
            if (restart < 0 || avail < 0 || avail > restart) {
                reason = "redo unavailable: restart SCN " + cursor[1] + ", oldest redo SCN " + oldest;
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
        // A new approval version (as in Main): the tables whose approved columns changed and that have rows are read
        // again by a blocking snapshot over the in-process signal channel; an initial sync or resync (reason set)
        // reads every table with the configured columns and records the version itself. A blocking snapshot of an
        // empty table emits no record, so a changed table that is empty now is not requested: the stream after the
        // cursor carries the new columns. Operator re-collection (docs/RECONCILIATION-DESIGN-20261030.md §4) joins the
        // same snapshot; requested tables empty at the source are tombstoned now. The offsets stay (see the class
        // comment).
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
                byte[] head = currentScn(source);  // before the emptiness check: a row inserted later is after head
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
                // consistent once the cursor passes the SCN read after the check.
                sink.approvalUnchanged(empty.isEmpty() ? null : currentScn(source));
            }
        }

        Properties p = new Properties();
        p.setProperty("name", "verdandi-intake-" + slot);
        p.setProperty("connector.class", "io.debezium.connector.oracle.OracleConnector");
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
        p.setProperty("database.dbname", source.cdb());
        p.setProperty("database.pdb.name", source.pdb());
        p.setProperty("database.url", source.jdbc());  // TCPS descriptor (hostname and port stay for the connector's names)
        for (String k : tlsProps.stringPropertyNames()) p.setProperty("driver." + k, tlsProps.getProperty(k));
        p.setProperty("database.connection.adapter", "logminer");
        p.setProperty("log.mining.strategy", "hybrid");
        p.setProperty("log.mining.read.only", "true");
        p.setProperty("log.mining.query.filter.mode", "in");
        p.setProperty("topic.prefix", "verdandi");
        p.setProperty("schema.include.list", String.join(",", schemas.stream().map(s -> plain(s, 1)).toList()));
        p.setProperty("table.include.list", String.join(",", include));
        p.setProperty("snapshot.include.collection.list", String.join(",", tables.stream()
                .map(t -> literal(source.pdb() + "." + t, 3)).toList()));
        if (columnInclude != null) p.setProperty("column.include.list", columnInclude);
        p.setProperty("poll.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_POLL_MS", "100"));
        p.setProperty("heartbeat.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_HEARTBEAT_MS", "1000"));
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
            undoCheck(source, reason != null ? tables : List.of(resyncTables.split(",")), budget.rate);
        }

        Handler h = new Handler(sink, auditTable, reason != null, reason, gapFrom);
        h.budget = budget;
        h.source = source;
        h.resyncTables = resyncTables;
        String snapshotTables = resyncTables;
        List<DebeziumEngine<RecordChangeEvent<SourceRecord>>> built = new ArrayList<>(1);
        if (approvalVersion > 0 && reason == null) h.catchUp = sink.catchingUp();
        if (cursor != null && ((byte[]) cursor[0]).length >= 8) h.keptScn = ByteBuffer.wrap((byte[]) cursor[0]).getLong();
        DebeziumEngine<RecordChangeEvent<SourceRecord>> engine = DebeziumEngine.create(ChangeEventFormat.of(Connect.class))
                .using(p)
                .notifying(h)
                .using((success, message, error) -> {
                    if (!success) Main.armOutOfMemoryHalt(error, message);
                    String detail = (message == null ? "" : message) + (error == null ? "" : " " + error);
                    event("engine_stopped", kv("success", success, "message", detail));
                    if (!success) {
                        if (redoGone(detail) && !h.snapshotting) {
                            // The connector found its redo gone after the start check passed (removed in between).
                            try {
                                Object[] c = sink.cursor();
                                sink.gap(c == null ? new byte[0] : (byte[]) c[0], "LogMiner: " + detail);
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
                        if (snapshotTables != null && h.signaling.compareAndSet(false, true)) {  // once, also over task restarts
                            new Thread(() -> {
                                requestSnapshot(built.get(0), source.pdb(), snapshotTables);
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

    /** Signals the blocking snapshot once, after the signal processor has started (as Main.requestSnapshot). The data
     *  collections are the connector's table ids, PDB.SCHEMA.TABLE (plain identifiers). */
    static void requestSnapshot(DebeziumEngine<?> engine, String pdb, String tables) {
        List<String> ids = new ArrayList<>();
        for (String t : tables.split(",")) ids.add(plain(pdb + "." + t, 3));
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

    /** UNDO_RETENTION, the latest TUNED_UNDORETENTION (V$UNDOSTAT, the row with the latest END_TIME: Oracle decides
     *  with the latest value whether committed undo can be recycled) and the undo tablespaces' RETENTION
     *  (GUARANTEE / NOGUARANTEE), read in the PDB; SELECT_CATALOG_ROLE covers these views. */
    static final String UNDO = """
            SELECT (SELECT VALUE FROM V$PARAMETER WHERE NAME = 'undo_retention'),
                   (SELECT TO_CHAR(MAX(TUNED_UNDORETENTION) KEEP (DENSE_RANK LAST ORDER BY END_TIME)) FROM V$UNDOSTAT),
                   (SELECT LISTAGG(DISTINCT RETENTION, ',') FROM DBA_TABLESPACES WHERE CONTENTS = 'UNDO')
            FROM DUAL""";

    /** The verdict of the undo check: {estimate_s, retention_s, warning}. A snapshot reads
     *  each table AS OF the snapshot SCN (Flashback), so undo of changes after that SCN must outlive the paced read;
     *  the estimate is rows / rate at the start. The retention compared is the smaller of UNDO_RETENTION and the tuned
     *  retention (conservative: the warning may come when the source would have kept enough). warning: "" (none, also
     *  for a run without a rate, which does not pace), "estimate_over_retention", or "no_statistics" (a table without
     *  NUM_ROWS: no estimate). */
    static Object[] undoVerdict(long rows, boolean statsMissing, double rate, long undoRetention, long tuned) {
        long retention = tuned > 0 ? Math.min(undoRetention, tuned) : undoRetention;
        if (statsMissing) return new Object[]{-1L, retention, "no_statistics"};
        if (rate <= 0) return new Object[]{-1L, retention, ""};
        long estimate = (long) Math.ceil(rows / rate);
        return new Object[]{estimate, retention, estimate > retention ? "estimate_over_retention" : ""};
    }

    /** Before a budgeted snapshot reads (the permit held, its rate known): compares the paced read time of the
     *  snapshot tables with the source's undo retention and writes snapshot_undo_check, and snapshot_undo_warning
     *  when the read may outlive the undo (ORA-01555). A warning only: the snapshot goes on. The row count is the
     *  optimizer statistics' NUM_ROWS (DBA_TABLES), not a count of the tables. A failed read, or no answer
     *  within UNDO_CHECK_WAIT_MS (the read then goes on in a daemon thread and writes nothing), writes
     *  snapshot_undo_check_failed and the snapshot goes on. */
    /** Longest wait for the undo check before the snapshot goes on without it: the check's connection and reads have
     *  no deadline of their own beyond the statement's query timeout, and a stalled one must not hold the snapshot. */
    static final long UNDO_CHECK_WAIT_MS = 10_000;

    static void undoCheck(Dsn d, List<String> snapshotTables, double rate) {
        java.util.concurrent.atomic.AtomicBoolean late = new java.util.concurrent.atomic.AtomicBoolean();
        Thread t = new Thread(() -> undoRead(d, snapshotTables, rate, late), "undo-check");
        t.setDaemon(true);
        t.start();
        try {
            t.join(UNDO_CHECK_WAIT_MS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        if (t.isAlive() && late.compareAndSet(false, true)) {
            event("snapshot_undo_check_failed", kv("error", "no answer within " + UNDO_CHECK_WAIT_MS + " ms"));
        }
    }

    /** The check itself; writes nothing once undoCheck gave up waiting (late). */
    static void undoRead(Dsn d, List<String> snapshotTables, double rate, java.util.concurrent.atomic.AtomicBoolean late) {
        try (Connection c = DriverManager.getConnection(d.jdbc(), jdbcProps(d));
             java.sql.Statement s = c.createStatement()) {
            s.setQueryTimeout((int) (UNDO_CHECK_WAIT_MS / 1000));
            plain(d.pdb(), 1);
            s.execute("ALTER SESSION SET CONTAINER = " + d.pdb());
            long undoRetention, tuned;
            String guarantee;
            try (ResultSet r = s.executeQuery(UNDO)) {
                r.next();
                undoRetention = Long.parseLong(r.getString(1).trim());
                tuned = r.getString(2) == null ? 0 : Long.parseLong(r.getString(2).trim());
                guarantee = r.getString(3) == null ? "" : r.getString(3);
            }
            long rows = 0;
            List<String> noStats = new ArrayList<>();
            try (PreparedStatement p = c.prepareStatement("SELECT NUM_ROWS FROM DBA_TABLES WHERE OWNER = ? AND TABLE_NAME = ?")) {
                p.setQueryTimeout((int) (UNDO_CHECK_WAIT_MS / 1000));
                for (String t : snapshotTables) {
                    String[] ot = plain(t, 2).split("\\.");
                    p.setString(1, ot[0]);
                    p.setString(2, ot[1]);
                    try (ResultSet r = p.executeQuery()) {
                        if (r.next() && r.getObject(1) != null) rows += r.getLong(1);
                        else noStats.add(t);
                    }
                }
            }
            Object[] v = undoVerdict(rows, !noStats.isEmpty(), rate, undoRetention, tuned);
            if (!late.compareAndSet(false, true)) return;
            event("snapshot_undo_check", kv("tables", String.join(",", snapshotTables), "rows_estimate", rows,
                    "tables_without_statistics", String.join(",", noStats), "rate", rate, "estimate_s", v[0],
                    "undo_retention_s", undoRetention, "tuned_undo_retention_s", tuned, "retention_compared_s", v[1],
                    "retention_guarantee", guarantee, "warning", v[2]));
            if (!"".equals(v[2])) {
                event("snapshot_undo_warning", kv("warning", v[2], "estimate_s", v[0], "retention_compared_s", v[1],
                        "remedy", "raise UNDO_RETENTION and the undo tablespace above the snapshot read time (rows / rate), "
                                + "or raise source_read_rate; gather table statistics for an estimate"));
            }
        } catch (SQLException | RuntimeException e) {
            if (late.compareAndSet(false, true)) event("snapshot_undo_check_failed", kv("error", String.valueOf(e.getMessage())));
        }
    }

    /** The source's current SCN (V$DATABASE, which the capture account reads for LogMiner), 8 bytes big-endian. */
    static byte[] currentScn(Dsn d) throws SQLException {
        return scnBytes(Long.parseLong(query(d, "SELECT TO_CHAR(CURRENT_SCN) FROM V$DATABASE").trim()));
    }

    /** Whether the table (SCHEMA.TABLE, a plain name) has a row now, read in the PDB. */
    static boolean hasRows(Dsn d, String table) throws SQLException {
        plain(table, 2);
        plain(d.pdb(), 1);
        try (Connection c = DriverManager.getConnection(d.jdbc(), jdbcProps(d));
             java.sql.Statement s = c.createStatement()) {
            s.execute("ALTER SESSION SET CONTAINER = " + d.pdb());
            try (ResultSet r = s.executeQuery("SELECT 1 FROM " + table + " WHERE ROWNUM = 1")) {
                return r.next();
            }
        }
    }

    private OracleMain() {}
}
