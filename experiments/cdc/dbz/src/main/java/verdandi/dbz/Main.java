package verdandi.dbz;

import io.debezium.engine.DebeziumEngine;
import io.debezium.engine.RecordChangeEvent;
import io.debezium.engine.format.ChangeEventFormat;
import io.debezium.embedded.Connect;
import org.apache.kafka.connect.data.Struct;
import org.apache.kafka.connect.source.SourceRecord;

import java.io.BufferedWriter;
import java.io.IOException;
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Debezium Engine counterpart of {@code verdandi-cdc capture-pg} for the collector comparison
 * (docs/CDC-DEBEZIUM-COMPARISON-PLAN-20261027.md). Same arguments, same sink schema and rules,
 * same JSON events and fault points, so experiments/cdc/cdc_matrix.py drives both.
 *
 * <pre>java -cp "target/classes;target/lib/*" verdandi.dbz.Main REPL_DSN SOURCE_DSN SINK_DSN SLOT SECONDS</pre>
 *
 * Contract (as src/cdc): one source transaction is one sink transaction carrying its rows, its
 * key (sink_txns) and the cursor; records are marked processed only after that sink commit, so
 * Debezium commits offsets, and flushes the slot position, only for committed work. A lost or
 * missing slot is recorded as GAP and rebuilt from a new snapshot, tombstoning rows the snapshot
 * lacks; Debezium itself does neither, so this program owns that glue.
 *
 * Environment: VERDANDI_CDC_FAULT "point:n" exits with 77 at the n-th transaction reaching point;
 * VERDANDI_CDC_START=slot drops the Debezium offsets so streaming resumes at the slot position;
 * VERDANDI_DBZ_STATE is the directory for the offset files (default dbz-state).
 */
public final class Main {
    static final String SCHEMA = """
        CREATE TABLE IF NOT EXISTS sink_rows(id bigint PRIMARY KEY, val bigint, note text, ver bigint, deleted boolean NOT NULL,
          src_pos bytea NOT NULL, src_seq int NOT NULL);
        CREATE TABLE IF NOT EXISTS sink_audit(token text PRIMARY KEY, txn_key text NOT NULL, src_pos bytea NOT NULL);
        CREATE TABLE IF NOT EXISTS sink_txns(txn_key text PRIMARY KEY, src_pos bytea NOT NULL, events int NOT NULL,
          slot text NOT NULL, applied_utc timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS sink_cursor(slot text PRIMARY KEY, src_pos bytea NOT NULL, resume text NOT NULL DEFAULT '',
          resyncs int NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sink_coverage(seq bigserial PRIMARY KEY, slot text NOT NULL, state text NOT NULL,
          from_pos bytea, to_pos bytea, detail text, utc timestamptz NOT NULL DEFAULT now());""";
    static final String UPSERT = """
        INSERT INTO sink_rows AS s(id,val,note,ver,deleted,src_pos,src_seq) VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET val=EXCLUDED.val,note=EXCLUDED.note,ver=EXCLUDED.ver,deleted=EXCLUDED.deleted,
          src_pos=EXCLUDED.src_pos,src_seq=EXCLUDED.src_seq
        WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)""";

    // ------------------------------------------------------------------ events and faults

    static synchronized void event(String type, Map<String, Object> v) {
        StringBuilder b = new StringBuilder("{");
        for (Map.Entry<String, Object> e : v.entrySet()) {
            b.append('"').append(e.getKey()).append("\":");
            Object x = e.getValue();
            b.append(x instanceof Number || x instanceof Boolean ? x.toString() : '"' + String.valueOf(x).replace("\"", "'") + '"');
            b.append(',');
        }
        b.append("\"type\":\"").append(type).append("\",\"utc\":").append(System.currentTimeMillis() * 1_000_000L).append('}');
        System.out.println(b);
        System.out.flush();
    }

    static Map<String, Object> kv(Object... a) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < a.length; i += 2) m.put((String) a[i], a[i + 1]);
        return m;
    }

    static final String FAULT_POINT, FAULT_N;
    static {
        String f = System.getenv().getOrDefault("VERDANDI_CDC_FAULT", "");
        int i = f.indexOf(':');
        FAULT_POINT = i < 0 ? "" : f.substring(0, i);
        FAULT_N = i < 0 ? "0" : f.substring(i + 1);
    }
    static final Map<String, Integer> faultSeen = new LinkedHashMap<>();

    /** As src/cdc checkpoint: a crash without any shutdown work, so no offset flush either. */
    static void checkpoint(String point) {
        if (!point.equals(FAULT_POINT)) return;
        int n = faultSeen.merge(point, 1, Integer::sum);
        if (n == Integer.parseInt(FAULT_N)) {
            event("fault_exit", kv("point", point, "n", n));
            Runtime.getRuntime().halt(77);
        }
    }

    // ------------------------------------------------------------------ sink (as src/cdc/sink.go)

    record Change(String table, long id, long val, String note, long ver, String token, boolean deleted) {}

    /** VERDANDI_CDC_LAGLOG, as the Go collector (src/cdc/sink.go): one "token,sink_commit_mono_ns" line per applied
     *  audit row, written after the sink commit. System.nanoTime is CLOCK_MONOTONIC on Linux, the clock of the
     *  protection test's load generator (experiments/protect/dbz_protect.py). Flushed every 5 s, so the tail of
     *  an idle collector reaches the file, and at exit. */
    static final class LagLog {
        static BufferedWriter out;

        static void open() throws IOException {
            String path = System.getenv("VERDANDI_CDC_LAGLOG");
            if (path == null || path.isEmpty()) return;
            out = Files.newBufferedWriter(Path.of(path));
            Executors.newSingleThreadScheduledExecutor(r -> {
                Thread t = new Thread(r, "lag-log-flush");
                t.setDaemon(true);
                return t;
            }).scheduleAtFixedRate(LagLog::flush, 5, 5, TimeUnit.SECONDS);
            Runtime.getRuntime().addShutdownHook(new Thread(LagLog::flush));
        }

        static synchronized void write(List<Change> changes, long now) {
            if (out == null) return;
            try {
                for (Change c : changes) {
                    if (c.token() != null && !c.deleted()) out.write(c.token() + "," + now + "\n");
                }
            } catch (IOException e) {
                event("lag_log_error", kv("error", e.getMessage()));
            }
        }

        static synchronized void flush() {
            if (out == null) return;
            try {
                out.flush();
            } catch (IOException e) {
                event("lag_log_error", kv("error", e.getMessage()));
            }
        }
    }

    static final class Sink {
        final Connection conn;
        final String slot;
        int applied, duplicates;

        Sink(String jdbc, String user, String pass, String slot) throws SQLException {
            conn = DriverManager.getConnection(jdbc, user, pass);
            try (Statement s = conn.createStatement()) { s.execute(SCHEMA); }
            conn.setAutoCommit(false);
            this.slot = slot;
        }

        /** Returns {pos, resume} or null. */
        Object[] cursor() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("SELECT src_pos, resume FROM sink_cursor WHERE slot=?")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    Object[] out = r.next() ? new Object[]{r.getBytes(1), r.getString(2)} : null;
                    conn.commit();
                    return out;
                }
            }
        }

        boolean apply(String key, byte[] pos, String resume, List<Change> changes) throws SQLException {
            checkpoint("before_sink_commit");
            boolean dup;
            try {
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_txns(txn_key,src_pos,events,slot) VALUES(?,?,?,?) ON CONFLICT DO NOTHING")) {
                    p.setString(1, key); p.setBytes(2, pos); p.setInt(3, changes.size()); p.setString(4, slot);
                    dup = p.executeUpdate() == 0;
                }
                if (!dup) {
                    try (PreparedStatement up = conn.prepareStatement(UPSERT);
                         PreparedStatement au = conn.prepareStatement("INSERT INTO sink_audit VALUES(?,?,?) ON CONFLICT DO NOTHING")) {
                        for (int i = 0; i < changes.size(); i++) {
                            Change c = changes.get(i);
                            if (c.table().equals("cdc_audit")) {
                                if (!c.deleted()) {
                                    au.setString(1, c.token()); au.setString(2, key); au.setBytes(3, pos); au.executeUpdate();
                                }
                            } else {
                                up.setLong(1, c.id()); up.setLong(2, c.val()); up.setString(3, c.note()); up.setLong(4, c.ver());
                                up.setBoolean(5, c.deleted()); up.setBytes(6, pos); up.setInt(7, i); up.executeUpdate();
                            }
                        }
                    }
                }
                try (PreparedStatement p = conn.prepareStatement("""
                        INSERT INTO sink_cursor(slot,src_pos,resume) VALUES(?,?,?)
                        ON CONFLICT(slot) DO UPDATE SET src_pos=EXCLUDED.src_pos,resume=EXCLUDED.resume WHERE sink_cursor.src_pos<EXCLUDED.src_pos""")) {
                    p.setString(1, slot); p.setBytes(2, pos); p.setString(3, resume); p.executeUpdate();
                }
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
            if (dup) {
                duplicates++;
                event("duplicate_skipped", kv("txn", key));
            } else {
                applied++;
                LagLog.write(changes, System.nanoTime());
            }
            checkpoint("after_sink_commit_before_ack");
            return dup;
        }

        /** True when the latest coverage record is a GAP that no resync has closed yet. */
        boolean openGap() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("SELECT state FROM sink_coverage WHERE slot=? ORDER BY seq DESC LIMIT 1")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    boolean open = r.next() && "GAP".equals(r.getString(1));
                    conn.commit();
                    return open;
                }
            }
        }

        void gap(byte[] from, String reason) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("INSERT INTO sink_coverage(slot,state,from_pos,detail) VALUES(?,'GAP',?,?)")) {
                p.setString(1, slot); p.setBytes(2, from); p.setString(3, reason); p.executeUpdate();
            }
            conn.commit();
            event("gap_detected", kv("from", hex(from), "reason", reason));
        }

        PreparedStatement snapInsert;
        int snapRows, snapPending;

        /** Streams one snapshot row into the open resync transaction (a temp table dropped at commit), so a
         *  snapshot never has to fit in memory. */
        void snapAdd(Change c) throws SQLException {
            if (snapInsert == null) {
                try (Statement s = conn.createStatement()) {
                    s.execute("CREATE TEMP TABLE snap(id bigint PRIMARY KEY, val bigint, note text, ver bigint) ON COMMIT DROP");
                }
                snapInsert = conn.prepareStatement("INSERT INTO snap VALUES(?,?,?,?)");
            }
            snapInsert.setLong(1, c.id()); snapInsert.setLong(2, c.val()); snapInsert.setString(3, c.note()); snapInsert.setLong(4, c.ver());
            snapInsert.addBatch();
            snapRows++;
            if (++snapPending == 1000) snapFlush();
        }

        void snapFlush() throws SQLException {
            if (snapInsert != null && snapPending > 0) {
                snapInsert.executeBatch();
                snapPending = 0;
            }
        }

        /** Applies the streamed snapshot of cdc_src taken at point; tombstones rows it lacks. */
        void resync(byte[] point, String resume, String reason, byte[] gapFrom) throws SQLException {
            long tomb;
            int rows = snapRows;
            String state = gapFrom == null ? "INITIAL_SNAPSHOT" : "GAP_RESYNCED";
            try (Statement s = conn.createStatement()) {
                if (snapInsert == null) {
                    s.execute("CREATE TEMP TABLE snap(id bigint PRIMARY KEY, val bigint, note text, ver bigint) ON COMMIT DROP");
                }
                snapFlush();
                try (PreparedStatement p = conn.prepareStatement("""
                        INSERT INTO sink_rows AS s(id,val,note,ver,deleted,src_pos,src_seq) SELECT id,val,note,ver,false,?,0 FROM snap
                        ON CONFLICT(id) DO UPDATE SET val=EXCLUDED.val,note=EXCLUDED.note,ver=EXCLUDED.ver,deleted=false,src_pos=EXCLUDED.src_pos,src_seq=0
                        WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)""")) {
                    p.setBytes(1, point); p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement("""
                        UPDATE sink_rows s SET deleted=true,src_pos=?,src_seq=0 WHERE NOT s.deleted AND (s.src_pos,s.src_seq)<(?,0)
                        AND NOT EXISTS (SELECT 1 FROM snap WHERE snap.id=s.id)""")) {
                    p.setBytes(1, point); p.setBytes(2, point); tomb = p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_coverage(slot,state,from_pos,to_pos,detail) VALUES(?,?,?,?,?)")) {
                    p.setString(1, slot); p.setString(2, state); p.setBytes(3, gapFrom); p.setBytes(4, point);
                    p.setString(5, reason + "; snapshot rows=" + rows + " tombstoned=" + tomb); p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement("""
                        INSERT INTO sink_cursor(slot,src_pos,resume,resyncs) VALUES(?,?,?,1)
                        ON CONFLICT(slot) DO UPDATE SET src_pos=EXCLUDED.src_pos,resume=EXCLUDED.resume,resyncs=sink_cursor.resyncs+1""")) {
                    p.setString(1, slot); p.setBytes(2, point); p.setString(3, resume); p.executeUpdate();
                }
                checkpoint("during_resync");
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            } finally {
                if (snapInsert != null) snapInsert.close();
                snapInsert = null;
                snapRows = snapPending = 0;
            }
            event("resync", kv("state", state, "point", hex(point), "rows", rows, "tombstoned", tomb, "reason", reason));
        }
    }

    // ------------------------------------------------------------------ positions

    static byte[] lsnBytes(long lsn) { return ByteBuffer.allocate(8).putLong(lsn).array(); }

    static String lsnString(long lsn) { return Long.toHexString(lsn >>> 32).toUpperCase() + "/" + Long.toHexString(lsn & 0xffffffffL).toUpperCase(); }

    static String hex(byte[] b) {
        if (b == null) return "";
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x));
        return s.toString();
    }

    static long asLong(Object o) { return o == null ? 0 : ((Number) o).longValue(); }

    // ------------------------------------------------------------------ handler

    /** Groups streamed records into source transactions and applies each one to the sink. */
    static final class Handler implements DebeziumEngine.ChangeConsumer<RecordChangeEvent<SourceRecord>> {
        final Sink sink;
        final String gapReason;
        final byte[] gapFrom;
        boolean snapshotting;
        String txId;
        final List<Change> changes = new ArrayList<>();
        final List<RecordChangeEvent<SourceRecord>> txRecords = new ArrayList<>();
        boolean started;

        Handler(Sink sink, boolean snapshotting, String gapReason, byte[] gapFrom) {
            this.sink = sink; this.snapshotting = snapshotting; this.gapReason = gapReason; this.gapFrom = gapFrom;
        }

        void started(long lsn) {
            if (!started) {
                started = true;
                event("capture_started", kv("slot", sink.slot, "start", lsnString(lsn)));
            }
        }

        static Change change(String table, Struct row, boolean deleted) {
            if (table.equals("cdc_audit")) {
                return new Change(table, 0, 0, "", 0, row.getString("token"), deleted);
            }
            return new Change(table, row.getInt64("id"), deleted ? 0 : row.getInt64("val"), deleted ? "" : row.getString("note"),
                    deleted ? 0 : row.getInt64("ver"), "", deleted);
        }

        @Override
        public void handleBatch(List<RecordChangeEvent<SourceRecord>> batch,
                                DebeziumEngine.RecordCommitter<RecordChangeEvent<SourceRecord>> committer) throws InterruptedException {
            try {
                for (RecordChangeEvent<SourceRecord> ev : batch) {
                    SourceRecord r = ev.record();
                    Struct v = (Struct) r.value();
                    if (v == null) {  // tombstones are disabled; anything else carries no change
                        committer.markProcessed(ev);
                        continue;
                    }
                    if (r.topic().endsWith(".transaction")) {
                        String status = v.getString("status");
                        if (status.equals("BEGIN")) {
                            txId = v.getString("id");
                            changes.clear();
                            txRecords.clear();
                            txRecords.add(ev);
                        } else {
                            txRecords.add(ev);
                            Map<String, ?> off = r.sourceOffset();
                            if (System.getenv("VERDANDI_DBZ_DEBUG") != null) event("debug_end", kv("offset", off.toString()));
                            long commit = asLong(off.get("lsn_commit"));
                            if (commit == 0) commit = asLong(off.get("lsn"));
                            String key = "pg:" + lsnString(commit) + ":" + txId;
                            sink.apply(key, lsnBytes(commit), lsnString(commit), changes);
                            for (RecordChangeEvent<SourceRecord> t : txRecords) committer.markProcessed(t);
                            txRecords.clear();
                            changes.clear();
                            started(commit);
                        }
                        continue;
                    }
                    Struct src = v.getStruct("source");
                    String table = src.getString("table");
                    String snap = src.getString("snapshot");
                    String op = v.getString("op");
                    if (op.equals("r")) {
                        if (table.equals("cdc_src")) sink.snapAdd(change(table, v.getStruct("after"), false));
                        if ("last".equals(snap)) {
                            long point = asLong(src.get("lsn"));
                            sink.resync(lsnBytes(point), lsnString(point), gapReason, gapFrom);
                            committer.markProcessed(ev);  // marks the snapshot complete, only after the sink commit
                            snapshotting = false;
                            started(point);
                        } else {
                            // Offsets of earlier snapshot records say "snapshot in progress": after a crash Debezium
                            // repeats the whole snapshot, and the uncommitted resync transaction is gone with it.
                            committer.markProcessed(ev);
                        }
                        continue;
                    }
                    boolean del = op.equals("d");
                    changes.add(change(table, del ? v.getStruct("before") : v.getStruct("after"), del));
                    txRecords.add(ev);
                }
                committer.markBatchFinished();
            } catch (SQLException e) {
                event("sink_error", kv("error", e.getMessage()));
                Runtime.getRuntime().halt(1);
            }
        }
    }

    // ------------------------------------------------------------------ start (as pgCapturer.start)

    record Dsn(String host, int port, String user, String pass, String db) {
        static Dsn parse(String s) {
            URI u = URI.create(s);
            String[] ui = u.getUserInfo().split(":", 2);
            return new Dsn(u.getHost(), u.getPort(), ui[0], ui[1], u.getPath().substring(1));
        }
        String jdbc() { return "jdbc:postgresql://" + host + ":" + port + "/" + db; }
    }

    public static void main(String[] a) throws Exception {
        if (a.length != 5) {
            System.err.println("usage: Main REPL_DSN SOURCE_DSN SINK_DSN SLOT SECONDS");
            System.exit(2);
        }
        Dsn repl = Dsn.parse(a[0]), source = Dsn.parse(a[1]), sinkDsn = Dsn.parse(a[2]);
        String slot = a[3];
        int seconds = Integer.parseInt(a[4]);
        Path state = Path.of(System.getenv().getOrDefault("VERDANDI_DBZ_STATE", "dbz-state"));
        Files.createDirectories(state);
        Path offsets = state.resolve("offsets-" + slot + ".dat");

        Sink sink = new Sink(sinkDsn.jdbc(), sinkDsn.user(), sinkDsn.pass(), slot);
        LagLog.open();
        Object[] cursor = sink.cursor();
        boolean have = cursor != null;
        String walStatus = null;
        boolean found, conflicting = false;
        try (Connection c = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
             PreparedStatement p = c.prepareStatement("SELECT wal_status, conflicting FROM pg_replication_slots WHERE slot_name=?")) {
            p.setString(1, slot);
            try (ResultSet r = p.executeQuery()) {
                found = r.next();
                if (found) { walStatus = r.getString(1); conflicting = r.getBoolean(2); }
            }
        }
        boolean lost = found && ("lost".equals(walStatus) || conflicting);
        String snapshotMode = "no_data";
        String reason = null;
        byte[] gapFrom = null;
        if (!found && !have) {
            reason = "initial sync";
        } else if (!have) {
            dropSlot(source, slot);
            event("orphan_slot_dropped", kv("slot", slot));
            reason = "initial sync after orphan slot";
        } else if (sink.openGap()) {
            // Crash during a gap resync: the replacement slot starts ahead of the old cursor,
            // so resuming from the cursor would skip changes. Redo the resync.
            if (found) dropSlot(source, slot);
            event("unfinished_resync_restarted", kv("slot", slot));
            reason = "resync restarted after crash";
            gapFrom = (byte[]) cursor[0];
        } else if (!found || lost) {
            reason = lost ? "slot invalidated wal_status=" + walStatus + " conflicting=" + conflicting : "slot missing";
            if (lost) dropSlot(source, slot);
            gapFrom = (byte[]) cursor[0];
            sink.gap(gapFrom, reason);
        }
        if (reason != null) {
            snapshotMode = "initial";
            Files.deleteIfExists(offsets);  // a new slot: old offsets point into the old one
        } else if ("slot".equals(System.getenv("VERDANDI_CDC_START"))) {
            Files.deleteIfExists(offsets);  // test mode: resume at the slot position, forcing re-delivery
        }

        Properties p = new Properties();
        p.setProperty("name", "verdandi-dbz-" + slot);
        p.setProperty("connector.class", "io.debezium.connector.postgresql.PostgresConnector");
        p.setProperty("offset.storage", "org.apache.kafka.connect.storage.FileOffsetBackingStore");
        p.setProperty("offset.storage.file.filename", offsets.toString());
        p.setProperty("offset.flush.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_FLUSH_MS", "1000"));
        // Creating a slot on a standby waits for the primary to log a running-transactions record;
        // the engine's 40 s default stopped the first registered standby run.
        p.setProperty("internal.task.management.timeout.ms", "600000");
        p.setProperty("database.hostname", repl.host());
        p.setProperty("database.port", String.valueOf(repl.port()));
        p.setProperty("database.user", repl.user());
        p.setProperty("database.password", repl.pass());
        p.setProperty("database.dbname", repl.db());
        p.setProperty("topic.prefix", "verdandi");
        p.setProperty("plugin.name", "pgoutput");
        p.setProperty("slot.name", slot);
        p.setProperty("publication.name", "verdandi_pub");
        p.setProperty("publication.autocreate.mode", "disabled");
        p.setProperty("table.include.list", "public.cdc_src,public.cdc_audit");
        p.setProperty("snapshot.include.collection.list", "public.cdc_src");
        p.setProperty("snapshot.mode", snapshotMode);
        p.setProperty("snapshot.locking.mode", "none");
        p.setProperty("provide.transaction.metadata", "true");
        p.setProperty("tombstones.on.delete", "false");
        p.setProperty("slot.drop.on.stop", "false");
        // Batch wait of the engine's queue; unset keeps Debezium's default (500 ms).
        if (System.getenv("VERDANDI_DBZ_POLL_MS") != null) p.setProperty("poll.interval.ms", System.getenv("VERDANDI_DBZ_POLL_MS"));

        Handler h = new Handler(sink, reason != null, reason, gapFrom);
        DebeziumEngine<RecordChangeEvent<SourceRecord>> engine = DebeziumEngine.create(ChangeEventFormat.of(Connect.class))
                .using(p)
                .notifying(h)
                .using((success, message, error) -> {
                    event("engine_stopped", kv("success", success, "message", message == null ? "" : message));
                    if (!success) Runtime.getRuntime().halt(1);
                })
                .using(new DebeziumEngine.ConnectorCallback() {
                    @Override
                    public void taskStarted() {
                        if (!h.snapshotting) {
                            h.started(cursor == null ? 0 : ByteBuffer.wrap((byte[]) cursor[0]).getLong());
                        }
                    }
                })
                .build();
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

    static void dropSlot(Dsn source, String slot) throws SQLException {
        try (Connection c = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
             PreparedStatement p = c.prepareStatement("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name=?")) {
            p.setString(1, slot);
            p.executeQuery().close();
        }
    }
}
