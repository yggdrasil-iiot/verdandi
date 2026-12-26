package verdandi.intake;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.debezium.engine.DebeziumEngine;
import io.debezium.engine.RecordChangeEvent;
import io.debezium.engine.format.ChangeEventFormat;
import io.debezium.embedded.Connect;
import org.apache.kafka.connect.data.Field;
import org.apache.kafka.connect.data.Struct;
import org.apache.kafka.connect.source.SourceRecord;

import java.io.Reader;
import java.math.BigDecimal;
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Array;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * PostgreSQL intake collector of the vertical slice (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.2).
 * Debezium Engine decodes the WAL; this program keeps the retained sink and owns the glue Debezium lacks.
 * It generalizes the comparison program experiments/cdc/dbz (docs/CDC-DEBEZIUM-COMPARISON-20261028.md),
 * which stays as recorded evidence.
 *
 * <pre>java -cp "target/classes;target/lib/*" verdandi.intake.Main REPL_DSN SOURCE_DSN SINK_DSN SLOT SECONDS</pre>
 *
 * Contract (unchanged from the comparison): one source transaction is one sink transaction carrying its
 * changes, its key (sink_txns) and the cursor; records are marked processed only after that sink commit, so
 * the replication slot is acknowledged only for committed work. A lost or missing slot is recorded as GAP
 * and rebuilt from a new snapshot that tombstones rows it lacks; a crash during that resync redoes it.
 *
 * Retained sink: raw_changes is the append-only change history (snapshot rows and tombstones included),
 * state_rows the current state per (table, primary key) under the position-guarded upsert.
 *
 * Configuration (VERDANDI_INTAKE_CONFIG, a properties file): tables (schema.table, comma separated, each with a
 * primary key), audit_table (optional verification table with a token column; captured into sink_audit only),
 * publication, columns (required: the approved columns as schema.table.column, written by verdandi-fanout
 * schema-intake-config, or "*" for every column in the test harnesses; without it the collector does not start.
 * Debezium's column.include.list then keeps every other column of the tables out of the
 * sink, in the initial sync as in the stream, while the audit table keeps all its columns), approval_version (required
 * with approved columns: the approval version they come from; sink_approval records the version and columns the sink
 * rows carry, and a start under a new version reads the tables whose columns changed again with a blocking snapshot,
 * coverage APPROVAL_RESYNCED, without dropping the slot). Environment as the
 * comparison program: VERDANDI_CDC_FAULT "point:n" exits with 77 at the n-th
 * time point is reached; VERDANDI_CDC_START=slot drops the offsets so streaming resumes at the slot position;
 * VERDANDI_DBZ_STATE is the offset directory (default dbz-state); VERDANDI_DBZ_POLL_MS is Debezium's poll.interval.ms
 * (default 100, the setting the source-protection comparison was registered with,
 * docs/PROTECTION-DBZ-RESULT-PG-20261029.md); VERDANDI_DBZ_HEARTBEAT_MS is heartbeat.interval.ms (default 1000, no
 * action query: the heartbeats only time the idle check after an approval snapshot, Handler.quiet);
 * VERDANDI_DBZ_STATUS_MS is status.update.interval.ms when set (Debezium's default 10 s otherwise): how often the
 * walsender learns write_lsn and reply_time, which the idle checks read.
 */
public final class Main {
    static final String SCHEMA = """
        CREATE TABLE IF NOT EXISTS raw_changes(seq bigserial PRIMARY KEY, tbl text NOT NULL, pk jsonb NOT NULL, row jsonb,
          deleted boolean NOT NULL, src_pos bytea NOT NULL, src_seq int NOT NULL, txn_key text NOT NULL);
        CREATE INDEX IF NOT EXISTS raw_changes_key ON raw_changes(tbl, pk, src_pos, src_seq);
        CREATE TABLE IF NOT EXISTS state_rows(tbl text NOT NULL, pk jsonb NOT NULL, row jsonb, deleted boolean NOT NULL,
          src_pos bytea NOT NULL, src_seq int NOT NULL, PRIMARY KEY (tbl, pk));
        CREATE TABLE IF NOT EXISTS sink_audit(token text PRIMARY KEY, txn_key text NOT NULL, src_pos bytea NOT NULL);
        CREATE TABLE IF NOT EXISTS sink_txns(txn_key text PRIMARY KEY, src_pos bytea NOT NULL, events int NOT NULL,
          slot text NOT NULL, applied_utc timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS sink_cursor(slot text PRIMARY KEY, src_pos bytea NOT NULL, resume text NOT NULL DEFAULT '',
          resyncs int NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sink_coverage(seq bigserial PRIMARY KEY, slot text NOT NULL, state text NOT NULL,
          from_pos bytea, to_pos bytea, detail text, utc timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS sink_approval(slot text PRIMARY KEY, version int NOT NULL, columns text NOT NULL,
          applied_pos bytea NOT NULL, applied_seq bigint NOT NULL, consistent_pos bytea, utc timestamptz NOT NULL DEFAULT now());
        -- Also created by verdandi-cdc reconcile (src/cdc/reconcile.go reconcileSchema); change both together.
        ALTER TABLE sink_cursor ADD COLUMN IF NOT EXISTS quiet_pos bytea;
        CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL,
          tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS sink_resync_request(seq bigserial PRIMARY KEY, slot text NOT NULL, tables text NOT NULL,
          requested_utc timestamptz NOT NULL DEFAULT now(), done_utc timestamptz);""";
    static final String RAW = "INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) VALUES(?,?::jsonb,?::jsonb,?,?,?,?)";
    static final String UPSERT = """
        INSERT INTO state_rows AS s(tbl,pk,row,deleted,src_pos,src_seq) VALUES(?,?::jsonb,?::jsonb,?,?,?)
        ON CONFLICT(tbl,pk) DO UPDATE SET row=EXCLUDED.row,deleted=EXCLUDED.deleted,src_pos=EXCLUDED.src_pos,src_seq=EXCLUDED.src_seq
        WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)""";
    static final ObjectMapper JSON = new ObjectMapper();

    // ------------------------------------------------------------------ events and faults

    /** A JSON string body: double quotes become single quotes (as before); backslashes, as in a Windows path, and
     *  control characters are escaped so the line stays valid JSON. */
    static String text(String x) {
        StringBuilder o = new StringBuilder(x.length());
        for (char c : x.toCharArray()) {
            if (c == '"') o.append('\'');
            else if (c == '\\') o.append("\\\\");
            else if (c < 0x20) o.append(String.format("\\u%04x", (int) c));
            else o.append(c);
        }
        return o.toString();
    }

    static synchronized void event(String type, Map<String, Object> v) {
        StringBuilder b = new StringBuilder("{");
        for (Map.Entry<String, Object> e : v.entrySet()) {
            b.append('"').append(e.getKey()).append("\":");
            Object x = e.getValue();
            b.append(x instanceof Number || x instanceof Boolean ? x.toString() : '"' + text(String.valueOf(x)) + '"');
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

    /** Exit code asking collector-supervise for a new start that takes pending work: an operator re-collection
     *  request seen while streaming, or a re-collection snapshot that stalled (snapshotWatchdog). */
    static final int RESTART = 75;

    /** Exit code of a collector that ran out of Java heap (OutOfMemoryError). Debezium holds a source transaction in
     *  the heap until its commit (Oracle LogMiner: MemoryLogMinerTransactionCache) and the collector applies one source
     *  transaction as one sink transaction, so a start with the same heap meets the same transaction again:
     *  collector-supervise stops with this code instead of starting it again (raise -Xmx or split the transaction).
     *  Observed as exit 1 before (docs/ORACLE-APPROVAL-APPLY-20261113.md §8, R22). */
    static final int OUT_OF_MEMORY = 78;

    /** Cause-chain links followed by outOfMemory: bounded, so a cause cycle (a -> b -> a) cannot keep it looping. */
    static final int CAUSE_DEPTH = 32;

    /** Longest wait for the collector_out_of_memory event before the halt: the event takes Main's lock and writes
     *  stdout, either of which may block; the halt does not wait longer. */
    static final long OOM_EVENT_WAIT_MS = 2000;

    static boolean outOfMemory(Throwable e, String detail) {
        Throwable t = e;
        for (int i = 0; t != null && i < CAUSE_DEPTH; i++, t = t.getCause()) {
            if (t instanceof OutOfMemoryError) return true;
        }
        return detail != null && detail.contains("java.lang.OutOfMemoryError");
    }

    /** Longest time an engine completion callback that got a heap exhaustion may spend before engineFailed (its
     *  engine_stopped event, GAP handling) before a watchdog halts with OUT_OF_MEMORY: those steps take Main's lock and
     *  write stdout or the sink, which may block. */
    static final long OOM_HALT_GRACE_MS = 10_000;

    /** First step of an engine completion callback without success: for a heap exhaustion, arms a daemon watchdog that
     *  halts with OUT_OF_MEMORY after OOM_HALT_GRACE_MS, so the callback's later steps cannot hold off the exit code.
     *  If the watchdog cannot be started (no heap for the thread) it halts at once. */
    static void armOutOfMemoryHalt(Throwable error, String detail) {
        if (!outOfMemory(error, detail)) return;
        try {
            Thread w = new Thread(() -> {
                try {
                    Thread.sleep(OOM_HALT_GRACE_MS);
                } catch (Throwable ignored) {
                    // halt below either way
                } finally {
                    Runtime.getRuntime().halt(OUT_OF_MEMORY);
                }
            });
            w.setDaemon(true);
            w.start();
        } catch (Throwable e) {
            Runtime.getRuntime().halt(OUT_OF_MEMORY);
        }
    }

    /** Ends the collector after the engine stopped without success: OUT_OF_MEMORY for a heap exhaustion, 1 otherwise. */
    static void engineFailed(Throwable error, String detail) {
        if (outOfMemory(error, detail)) haltOutOfMemory(null, detail);
        Runtime.getRuntime().halt(1);
    }

    /** Writes collector_out_of_memory (waiting at most OOM_EVENT_WAIT_MS) and halts with OUT_OF_MEMORY. thread is null
     *  for the engine's completion callback. Every allocation (the text, the writer thread, the event) is inside the
     *  try, and the halt is in finally: a second OutOfMemoryError or a blocked write loses the event, not the code. */
    static void haltOutOfMemory(Thread thread, Object detail) {
        try {
            String where = thread == null ? "engine" : "thread " + thread.getName();
            String text = detail == null ? "" : String.valueOf(detail);
            String error = text.substring(0, Math.min(300, text.length()));
            Thread writer = new Thread(() -> event("collector_out_of_memory",
                    kv("where", where, "max_heap_mib", Runtime.getRuntime().maxMemory() >> 20, "error", error)));
            writer.setDaemon(true);
            writer.start();
            writer.join(OOM_EVENT_WAIT_MS);
        } catch (Throwable ignored) {
            // the event may not fit in the exhausted heap; the exit code still tells
        } finally {
            Runtime.getRuntime().halt(OUT_OF_MEMORY);
        }
    }

    /** An OutOfMemoryError that ends a thread without its own uncaught-exception handler (the default handler is not
     *  called for a thread that has one) stops the collector with OUT_OF_MEMORY; other uncaught exceptions keep the
     *  JVM's default handling. */
    static void exitOnOutOfMemory() {
        Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((t, e) -> {
            if (outOfMemory(e, null)) haltOutOfMemory(t, e);
            if (prev != null) {
                prev.uncaughtException(t, e);
            } else {  // what ThreadGroup.uncaughtException prints (calling it would come back to this handler)
                System.err.print("Exception in thread \"" + t.getName() + "\" ");
                e.printStackTrace(System.err);
            }
        });
    }

    /** A blocking snapshot that is pending (requested, not yet applied) and has sent no record for stallSeconds
     *  (VERDANDI_SNAPSHOT_STALL_S, default 600) stops the collector with RESTART: no record means the signal was lost
     *  or the tables emptied after the start's row check, and the permit would be held without end. The request is
     *  still pending in the sink (it is marked done only with the snapshot's sink commit), so the next start checks
     *  the tables again and signals anew; collector-supervise backs off restarts that repeat. A paced snapshot sends
     *  a record at least every 1/rate seconds and a refused permit ends it after holdSeconds, so a stall is longer. */
    static void snapshotWatchdog(java.util.function.BooleanSupplier pending, java.util.function.LongSupplier lastRecordMs,
                                 String what) {
        long stallMs = Long.parseLong(System.getenv().getOrDefault("VERDANDI_SNAPSHOT_STALL_S", "600")) * 1000L;
        Thread t = new Thread(() -> {
            while (true) {
                try {
                    Thread.sleep(5000);
                } catch (InterruptedException e) {
                    return;
                }
                if (!pending.getAsBoolean()) return;
                long idle = System.currentTimeMillis() - lastRecordMs.getAsLong();
                if (idle > stallMs) {
                    event("snapshot_stalled", kv("tables", what, "seconds_without_record", idle / 1000));
                    Runtime.getRuntime().halt(RESTART);
                }
            }
        }, "verdandi-snapshot-watchdog");
        t.setDaemon(true);
        t.start();
    }

    static final String FAULT_POINT, FAULT_N;
    static {
        String f = System.getenv().getOrDefault("VERDANDI_CDC_FAULT", "");
        int i = f.indexOf(':');
        FAULT_POINT = i < 0 ? "" : f.substring(0, i);
        FAULT_N = i < 0 ? "0" : f.substring(i + 1);
    }
    static final Map<String, Integer> faultSeen = new LinkedHashMap<>();

    /** A crash without any shutdown work, so no offset flush either. */
    static void checkpoint(String point) {
        if (!point.equals(FAULT_POINT)) return;
        int n = faultSeen.merge(point, 1, Integer::sum);
        if (n == Integer.parseInt(FAULT_N)) {
            event("fault_exit", kv("point", point, "n", n));
            Runtime.getRuntime().halt(77);
        }
    }

    // ------------------------------------------------------------------ rows as JSON

    /** One captured change: row is null for a delete (the key is all the source sends without REPLICA IDENTITY FULL). */
    record Change(String table, String pk, String row, boolean deleted, String token) {}

    static String json(Struct s) { return json(s, (f, x) -> x); }

    /** conv maps a field's value first (MySqlMain renders Debezium's integer timestamps as text). */
    static String json(Struct s, java.util.function.BiFunction<Field, Object, Object> conv) {
        if (s == null) return null;
        ObjectNode n = JSON.createObjectNode();
        for (Field f : s.schema().fields()) {
            Object x = conv.apply(f, s.get(f));
            switch (x) {
                case null -> n.putNull(f.name());
                case Integer v -> n.put(f.name(), v);
                case Long v -> n.put(f.name(), v);
                case Short v -> n.put(f.name(), v);
                case Byte v -> n.put(f.name(), v);
                case Double v -> n.put(f.name(), v);
                case Float v -> n.put(f.name(), v);
                case Boolean v -> n.put(f.name(), v);
                case BigDecimal v -> n.put(f.name(), v);
                case byte[] v -> n.put(f.name(), Base64.getEncoder().encodeToString(v));
                case ByteBuffer v -> n.put(f.name(), Base64.getEncoder().encodeToString(v.array()));
                default -> n.put(f.name(), x.toString());  // strings, and Debezium's string types (e.g. ZonedTimestamp)
            }
        }
        return n.toString();
    }

    // ------------------------------------------------------------------ sink

    static final class Sink {
        final Connection conn;
        final String slot;
        final List<String> tables;
        final int approvalVersion;    // 0 with columns=*: nothing is recorded
        final String approvalColumns; // the configured columns, sorted
        int applied, duplicates;

        Sink(String jdbc, String user, String pass, String slot, List<String> tables, int approvalVersion,
             String approvalColumns) throws SQLException {
            conn = DriverManager.getConnection(jdbc, user, pass);
            try (Statement s = conn.createStatement()) { s.execute(SCHEMA); }
            conn.setAutoCommit(false);
            this.slot = slot;
            this.tables = tables;
            this.approvalVersion = approvalVersion;
            this.approvalColumns = approvalColumns;
        }

        /** The approval version and columns the sink rows were written under, as {version, columns}, or null. */
        Object[] approval() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("SELECT version, columns FROM sink_approval WHERE slot=?")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    Object[] out = r.next() ? new Object[]{r.getInt(1), r.getString(2)} : null;
                    conn.commit();
                    return out;
                }
            }
        }

        /** Records, in the open transaction, the configured approval version: the rows up to pos carry it, the
         *  history after seqBefore was written with its columns, and the sink is consistent again once its cursor
         *  reaches consistent (cut refuses until then). */
        void recordApproval(byte[] pos, byte[] consistent, long seqBefore) throws SQLException {
            if (approvalVersion == 0) return;
            try (PreparedStatement p = conn.prepareStatement("""
                    INSERT INTO sink_approval(slot,version,columns,applied_pos,applied_seq,consistent_pos) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(slot) DO UPDATE SET version=EXCLUDED.version,columns=EXCLUDED.columns,
                      applied_pos=EXCLUDED.applied_pos,applied_seq=EXCLUDED.applied_seq,consistent_pos=CASE WHEN sink_approval.consistent_pos > EXCLUDED.consistent_pos
                        THEN sink_approval.consistent_pos ELSE EXCLUDED.consistent_pos END,utc=now()""")) {
                p.setString(1, slot); p.setInt(2, approvalVersion); p.setString(3, approvalColumns); p.setBytes(4, pos);
                p.setLong(5, seqBefore); p.setBytes(6, consistent);
                p.executeUpdate();
            }
        }

        /** The newest history seq, read before a snapshot writes its rows, so the rows it rewrites are compared too. */
        long lastSeq() throws SQLException {
            try (Statement s = conn.createStatement(); ResultSet r = s.executeQuery("SELECT coalesce(max(seq),0) FROM raw_changes")) {
                r.next();
                return r.getLong(1);
            }
        }

        /** Before a blocking snapshot is requested for a sink that recorded no version: version 0 holds cut until
         *  the snapshot is applied. */
        void approvalPlaceholder() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    INSERT INTO sink_approval(slot,version,columns,applied_pos,applied_seq) VALUES(?,0,'',?,0)
                    ON CONFLICT(slot) DO NOTHING""")) {
                p.setString(1, slot); p.setBytes(2, cursorPos()); p.executeUpdate();
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }

        byte[] cursorPos() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("SELECT src_pos FROM sink_cursor WHERE slot=?")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    if (!r.next()) throw new SQLException("no sink cursor for slot " + slot);
                    return r.getBytes(1);
                }
            }
        }

        /** A new approval version whose columns equal the recorded ones, or whose changed tables are empty, needs no
         *  snapshot: the stream after the cursor carries the new columns. consistent (null: the cursor) is where the
         *  sink is consistent again; recordApproval never moves a stored later position back. */
        void approvalUnchanged(byte[] consistent) throws SQLException {
            try {
                byte[] pos = cursorPos();
                recordApproval(pos, consistent == null ? pos : consistent, lastSeq());
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
            event("approval_applied", kv("version", approvalVersion, "snapshot", false));
        }

        /** sink_approval.consistent_pos while the cursor is before it, or null. */
        byte[] catchingUp() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    SELECT a.consistent_pos FROM sink_approval a JOIN sink_cursor c USING (slot)
                    WHERE a.slot=? AND c.src_pos < a.consistent_pos""")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    byte[] out = r.next() ? r.getBytes(1) : null;
                    conn.commit();
                    return out;
                }
            }
        }

        /** No captured commit lies between the cursor and consistent (Handler.quiet): the sink is consistent from the
         *  cursor already. Only the position checked is replaced, so a later one a next approval stored stays. */
        boolean approvalQuiet(byte[] consistent) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    UPDATE sink_approval a SET consistent_pos=c.src_pos FROM sink_cursor c
                    WHERE a.slot=? AND c.slot=a.slot AND a.consistent_pos=? AND c.src_pos < a.consistent_pos""")) {
                p.setString(1, slot); p.setBytes(2, consistent);
                boolean done = p.executeUpdate() == 1;
                conn.commit();
                return done;
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }

        /** The reconciler's wait position (sink_reconcile_progress.wait_pos) while neither the cursor nor quiet_pos
         *  has reached it, or null. */
        byte[] reconcileWait() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    SELECT r.wait_pos FROM sink_reconcile_progress r JOIN sink_cursor c USING (slot)
                    WHERE r.slot=? AND r.wait_pos > c.src_pos AND (c.quiet_pos IS NULL OR r.wait_pos > c.quiet_pos)""")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    byte[] out = r.next() ? r.getBytes(1) : null;
                    conn.commit();
                    return out;
                }
            }
        }

        /** Every captured transaction committed up to pos is applied (Handler.quiet); never moves back. */
        /** The cursor's resume text without a new position (OracleMain: the restart SCN of an idle capture). */
        void resumeAt(String resume) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("UPDATE sink_cursor SET resume=? WHERE slot=?")) {
                p.setString(1, resume); p.setString(2, slot);
                p.executeUpdate();
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }

        void reconcileQuiet(byte[] pos) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement(
                    "UPDATE sink_cursor SET quiet_pos=? WHERE slot=? AND (quiet_pos IS NULL OR quiet_pos < ?)")) {
                p.setBytes(1, pos); p.setString(2, slot); p.setBytes(3, pos);
                p.executeUpdate();
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }

        long resyncSeq;                      // the last sink_resync_request taken into this start's blocking snapshot, 0: none
        List<String> resyncTables = List.of();  // the tables an operator asked to read again in this start

        /** Pending operator re-collection requests (verdandi-cdc reconcile-resync) as {max seq, tables}, or null. */
        Object[] resyncRequests() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    SELECT max(seq), string_agg(tables, ',') FROM sink_resync_request WHERE slot=? AND done_utc IS NULL""")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    r.next();
                    long seq = r.getLong(1);
                    Object[] out = r.wasNull() ? null : new Object[]{seq, r.getString(2)};
                    conn.commit();
                    return out;
                }
            }
        }

        void resyncDone(long upTo) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement(
                    "UPDATE sink_resync_request SET done_utc=now() WHERE slot=? AND done_utc IS NULL AND seq<=?")) {
                p.setString(1, slot); p.setLong(2, upTo); p.executeUpdate();
            }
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
            return apply(key, pos, resume, changes, 0);
        }

        /** The src_seq base for the next transaction at pos: the changes of the transactions already kept there.
         *  Several source transactions can share one position (Oracle commit SCNs), and the state guard
         *  (src_pos, src_seq) must order them as they committed, so each continues the sequence of the one before. */
        int seqAfter(byte[] pos) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("SELECT coalesce(sum(events), 0) FROM sink_txns WHERE slot=? AND src_pos=?")) {
                p.setString(1, slot); p.setBytes(2, pos);
                try (ResultSet r = p.executeQuery()) {
                    r.next();
                    int n = r.getInt(1);
                    conn.commit();
                    return n;
                }
            }
        }

        /** seqBase: the first change's src_seq (0 unless the position is shared, see seqAfter). */
        boolean apply(String key, byte[] pos, String resume, List<Change> changes, int seqBase) throws SQLException {
            checkpoint("before_sink_commit");
            boolean dup;
            try {
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_txns(txn_key,src_pos,events,slot) VALUES(?,?,?,?) ON CONFLICT DO NOTHING")) {
                    p.setString(1, key); p.setBytes(2, pos); p.setInt(3, changes.size()); p.setString(4, slot);
                    dup = p.executeUpdate() == 0;
                }
                if (!dup) {
                    try (PreparedStatement raw = conn.prepareStatement(RAW);
                         PreparedStatement up = conn.prepareStatement(UPSERT);
                         PreparedStatement au = conn.prepareStatement("INSERT INTO sink_audit VALUES(?,?,?) ON CONFLICT DO NOTHING")) {
                        for (int i = 0; i < changes.size(); i++) {
                            Change c = changes.get(i);
                            if (c.token() != null) {
                                if (!c.deleted()) {
                                    au.setString(1, c.token()); au.setString(2, key); au.setBytes(3, pos); au.addBatch();
                                }
                                continue;
                            }
                            raw.setString(1, c.table()); raw.setString(2, c.pk()); raw.setString(3, c.row()); raw.setBoolean(4, c.deleted());
                            raw.setBytes(5, pos); raw.setInt(6, seqBase + i); raw.setString(7, key); raw.addBatch();
                            up.setString(1, c.table()); up.setString(2, c.pk()); up.setString(3, c.row()); up.setBoolean(4, c.deleted());
                            up.setBytes(5, pos); up.setInt(6, seqBase + i); up.addBatch();
                        }
                        raw.executeBatch();
                        up.executeBatch();
                        au.executeBatch();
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
        static final int APPROVAL_SEQ = Integer.MAX_VALUE;  // the src_seq of approval snapshot rows

        void snapOpen() throws SQLException {
            if (snapInsert == null) {
                try (Statement s = conn.createStatement()) {
                    s.execute("CREATE TEMP TABLE snap(tbl text, pk jsonb, row jsonb, PRIMARY KEY (tbl, pk)) ON COMMIT DROP");
                }
                snapInsert = conn.prepareStatement("INSERT INTO snap VALUES(?,?::jsonb,?::jsonb)");
            }
        }

        /** Streams one snapshot row into the open resync transaction (a temp table dropped at commit), so a
         *  snapshot never has to fit in memory. */
        void snapAdd(Change c) throws SQLException {
            snapOpen();
            snapInsert.setString(1, c.table()); snapInsert.setString(2, c.pk()); snapInsert.setString(3, c.row());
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

        /** Applies the streamed snapshot of the configured tables taken at point; tombstones rows it lacks.
         *  Snapshot rows and tombstones also enter the change history, under the key "snapshot:<point>". */
        void resync(byte[] point, String resume, String reason, byte[] gapFrom) throws SQLException {
            long tomb;
            int rows = snapRows;
            String state = gapFrom == null ? "INITIAL_SNAPSHOT" : "GAP_RESYNCED";
            String key = "snapshot:" + hex(point);
            try {
                snapOpen();
                snapFlush();
                long seqBefore = lastSeq();
                Array tbls = conn.createArrayOf("text", tables.toArray());
                try (PreparedStatement p = conn.prepareStatement("""
                        WITH up AS (
                          INSERT INTO state_rows AS s(tbl,pk,row,deleted,src_pos,src_seq) SELECT tbl,pk,row,false,?,0 FROM snap
                          ON CONFLICT(tbl,pk) DO UPDATE SET row=EXCLUDED.row,deleted=false,src_pos=EXCLUDED.src_pos,src_seq=0
                          WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)
                          RETURNING tbl,pk,row)
                        INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,row,false,?,0,? FROM up""")) {
                    p.setBytes(1, point); p.setBytes(2, point); p.setString(3, key); p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement("""
                        WITH t AS (
                          UPDATE state_rows s SET deleted=true,row=NULL,src_pos=?,src_seq=0
                          WHERE s.tbl = ANY(?) AND NOT s.deleted AND (s.src_pos,s.src_seq)<(?,0)
                          AND NOT EXISTS (SELECT 1 FROM snap WHERE snap.tbl=s.tbl AND snap.pk=s.pk)
                          RETURNING tbl,pk)
                        INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,NULL,true,?,0,? FROM t""")) {
                    p.setBytes(1, point); p.setArray(2, tbls); p.setBytes(3, point); p.setBytes(4, point); p.setString(5, key);
                    tomb = p.executeUpdate();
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
                recordApproval(point, point, seqBefore);  // the snapshot read every table with the configured columns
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

        /** Applies the blocking snapshot that a new approval version requested for the tables whose columns changed.
         *  Streaming paused for it, so every change after the sink cursor P is delivered after this commit: the
         *  snapshot rows are written at (P, APPROVAL_SEQ), after every change of the transaction at P and before any
         *  later one, and each later change overwrites them. A row the snapshot lacks was deleted after P, and its
         *  delete follows too, so nothing is tombstoned. The rows hold the source state at the snapshot S, not at P:
         *  the state is that of one source position again only once the cursor reaches consistent, a source WAL
         *  position read after the snapshot (L >= S). Coverage APPROVAL_RESYNCED spans P..L, and cut refuses until
         *  the cursor reaches L, or until Handler.quiet finds no captured commit left up to L on an idle source (the
         *  stream gives no position without a change, and nothing is written to the source to make one). The stream
         *  history is kept. */
        void approvalResync(String snapshotTables, byte[] consistent) throws SQLException {
            int rows = snapRows;
            byte[] pos;
            try {
                snapOpen();
                snapFlush();
                long seqBefore = lastSeq();
                pos = cursorPos();
                String key = "snapshot:" + hex(pos);
                try (PreparedStatement p = conn.prepareStatement("""
                        WITH up AS (
                          INSERT INTO state_rows AS s(tbl,pk,row,deleted,src_pos,src_seq) SELECT tbl,pk,row,false,?,? FROM snap
                          ON CONFLICT(tbl,pk) DO UPDATE SET row=EXCLUDED.row,deleted=false,src_pos=EXCLUDED.src_pos,src_seq=EXCLUDED.src_seq
                          WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)
                          RETURNING tbl,pk,row)
                        INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,row,false,?,?,? FROM up""")) {
                    p.setBytes(1, pos); p.setInt(2, APPROVAL_SEQ); p.setBytes(3, pos); p.setInt(4, APPROVAL_SEQ); p.setString(5, key);
                    p.executeUpdate();
                }
                // An operator re-collection reads tables whose sink already differs from the source: rows the snapshot
                // lacks are tombstoned at the same position (a delete streamed later is harmless behind the guard).
                long tomb = 0;
                if (!resyncTables.isEmpty()) {
                    try (PreparedStatement p = conn.prepareStatement("""
                            WITH t AS (
                              UPDATE state_rows s SET deleted=true,row=NULL,src_pos=?,src_seq=?
                              WHERE s.tbl = ANY(?) AND NOT s.deleted AND (s.src_pos,s.src_seq)<(?,?)
                              AND NOT EXISTS (SELECT 1 FROM snap WHERE snap.tbl=s.tbl AND snap.pk=s.pk)
                              RETURNING tbl,pk)
                            INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,NULL,true,?,?,? FROM t""")) {
                        p.setBytes(1, pos); p.setInt(2, APPROVAL_SEQ); p.setArray(3, conn.createArrayOf("text", resyncTables.toArray()));
                        p.setBytes(4, pos); p.setInt(5, APPROVAL_SEQ); p.setBytes(6, pos); p.setInt(7, APPROVAL_SEQ); p.setString(8, key);
                        tomb = p.executeUpdate();
                    }
                }
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_coverage(slot,state,from_pos,to_pos,detail) VALUES(?,'APPROVAL_RESYNCED',?,?,?)")) {
                    p.setString(1, slot); p.setBytes(2, pos); p.setBytes(3, consistent);
                    p.setString(4, (resyncTables.isEmpty() ? "approval version " + approvalVersion
                            : "operator resync " + String.join(",", resyncTables) + "; approval version " + approvalVersion)
                            + "; tables=" + snapshotTables + "; snapshot rows=" + rows + "; tombstoned=" + tomb);
                    p.executeUpdate();
                }
                recordApproval(pos, consistent, seqBefore);
                if (resyncSeq > 0) resyncDone(resyncSeq);
                checkpoint("during_approval_resync");
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            } finally {
                if (snapInsert != null) snapInsert.close();
                snapInsert = null;
                snapRows = snapPending = 0;
            }
            event("approval_applied", kv("version", approvalVersion, "snapshot", true, "tables", snapshotTables,
                    "rows", rows, "point", hex(pos), "consistent", hex(consistent)));
        }

        /** Operator re-collection of tables that are empty at the source: every live sink row is tombstoned at head
         *  (the source position read now), and the sink is consistent once the cursor reaches head. Only
         *  consistent_pos moves: the version and columns stay for a column snapshot still pending in this start. The
         *  request is marked done here only when no requested table is left to read (resyncTables empty); otherwise
         *  approvalResync marks it with the snapshot's sink commit, so a crash in between leaves it pending and the
         *  next start does it again (the tombstones again are a no-op behind the position guard). */
        void resyncEmpty(List<String> empty, byte[] head) throws SQLException {
            long tomb;
            try {
                String key = "snapshot:" + hex(head);
                try (PreparedStatement p = conn.prepareStatement("""
                        WITH t AS (
                          UPDATE state_rows s SET deleted=true,row=NULL,src_pos=?,src_seq=?
                          WHERE s.tbl = ANY(?) AND NOT s.deleted AND (s.src_pos,s.src_seq)<(?,?) RETURNING tbl,pk)
                        INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,NULL,true,?,?,? FROM t""")) {
                    p.setBytes(1, head); p.setInt(2, APPROVAL_SEQ); p.setArray(3, conn.createArrayOf("text", empty.toArray()));
                    p.setBytes(4, head); p.setInt(5, APPROVAL_SEQ); p.setBytes(6, head); p.setInt(7, APPROVAL_SEQ); p.setString(8, key);
                    tomb = p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_coverage(slot,state,from_pos,to_pos,detail) VALUES(?,'APPROVAL_RESYNCED',?,?,?)")) {
                    p.setString(1, slot); p.setBytes(2, cursorPos()); p.setBytes(3, head);
                    p.setString(4, "operator resync " + String.join(",", empty) + " (empty at the source); tombstoned=" + tomb);
                    p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement("""
                        UPDATE sink_approval SET consistent_pos=CASE WHEN consistent_pos > ? THEN consistent_pos ELSE ? END,
                          utc=now() WHERE slot=?""")) {
                    p.setBytes(1, head); p.setBytes(2, head); p.setString(3, slot); p.executeUpdate();
                }
                if (resyncSeq > 0 && resyncTables.isEmpty()) resyncDone(resyncSeq);
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
            event("resync_empty", kv("tables", String.join(",", empty), "tombstoned", tomb, "head", hex(head)));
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
        final String auditTable;
        final String gapReason;
        final byte[] gapFrom;
        boolean snapshotting;
        String txId;
        final List<Change> changes = new ArrayList<>();
        final List<RecordChangeEvent<SourceRecord>> txRecords = new ArrayList<>();
        boolean started;
        final String approvalTables;  // the blocking snapshot requested for a new approval version, or null
        final Dsn source;             // the replication connection's node: read for the WAL position after a snapshot
        final java.util.concurrent.atomic.AtomicBoolean signaling = new java.util.concurrent.atomic.AtomicBoolean();
        byte[] catchUp;               // sink_approval.consistent_pos while the cursor is before it
        Connection probe;             // to source, while catchUp or a reconciler wait position is set
        String replyVia;              // the reply statement's source on the open probe: "function" or "pg_stat_replication"
        SourceBudget budget;          // charged per snapshot row; released after the snapshot's last row
        long nextResyncCheck;         // when heartbeats look for a new sink_resync_request again
        volatile boolean snapPending; // the blocking snapshot is requested and not yet applied (snapshotWatchdog)
        volatile long snapRecordMs;   // the last blocking-snapshot record, or the signal

        Handler(Sink sink, String auditTable, boolean snapshotting, String gapReason, byte[] gapFrom, String approvalTables,
                Dsn source) {
            this.sink = sink; this.auditTable = auditTable; this.snapshotting = snapshotting; this.gapReason = gapReason; this.gapFrom = gapFrom;
            this.approvalTables = approvalTables; this.source = source;
            this.snapPending = approvalTables != null;
            this.snapRecordMs = System.currentTimeMillis();
        }

        void started(long lsn) {
            if (!started) {
                started = true;
                event("capture_started", kv("slot", sink.slot, "start", lsnString(lsn)));
            }
        }

        /** On a heartbeat while the cursor is before catchUp: whether every captured transaction committed up to
         *  catchUp is applied already. The walsender sends every transaction committed before the position it reports,
         *  and pgjdbc reports as written the last position it read, keepalives included. Debezium emits a heartbeat
         *  from the thread that reads the stream, after handing on what it read before, and this handler gets the
         *  records in that order. So a reply of this slot's walsender sent before the heartbeat (reply_time and ts_ms
         *  are both this process's clock) with write_lsn at or past catchUp leaves nothing to apply up to catchUp,
         *  once no transaction is open here. The source is only read (pg_stat_replication). */
        void quiet(long heartbeatMs) throws SQLException {
            long target = ByteBuffer.wrap(catchUp).getLong();
            long[] reply = reply("approval_quiet_error");
            if (reply == null || reply[0] < target || reply[1] >= heartbeatMs * 1000) return;
            byte[] cursorBefore = sink.cursorPos();
            if (sink.approvalQuiet(catchUp)) {
                event("approval_consistent", kv("consistent", hex(catchUp), "cursor", hex(cursorBefore),
                        "write_lsn", lsnString(reply[0]), "reply_us", reply[1], "heartbeat_ms", heartbeatMs));
            }
            catchUp = sink.catchingUp();
            if (catchUp == null) closeProbe();
        }

        /** This slot's walsender as {write_lsn, reply_time in µs}, or null (none yet, or the read failed: errorEvent,
         *  checked again with the next heartbeat). Read through the DBA's function verdandi_ops.walsender_reply(name)
         *  (pilot/sql/postgresql/accounts.sql: the two columns of the calling account's walsenders, without
         *  pg_read_all_stats for the capture account) when it exists, else from pg_stat_replication, which shows them
         *  only with pg_read_all_stats. A refused call of an existing function is an error, not a reason to fall back. */
        long[] reply(String errorEvent) {
            try {
                if (probe == null) {
                    probe = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
                    try (java.sql.Statement st = probe.createStatement();
                         ResultSet r = st.executeQuery("SELECT to_regprocedure('verdandi_ops.walsender_reply(name)') IS NOT NULL")) {
                        String via = r.next() && r.getBoolean(1) ? "function" : "pg_stat_replication";
                        if (!via.equals(replyVia)) event("walsender_reply_source", kv("via", via));
                        replyVia = via;
                    }
                }
                try (PreparedStatement p = probe.prepareStatement(replyVia.equals("function") ? """
                        SELECT (r.write_lsn - '0/0'::pg_lsn)::bigint, (extract(epoch FROM r.reply_time) * 1000000)::bigint
                        FROM verdandi_ops.walsender_reply(?::name) r
                        WHERE r.write_lsn IS NOT NULL AND r.reply_time IS NOT NULL""" : """
                        SELECT (r.write_lsn - '0/0'::pg_lsn)::bigint, (extract(epoch FROM r.reply_time) * 1000000)::bigint
                        FROM pg_replication_slots s JOIN pg_stat_replication r ON r.pid = s.active_pid
                        WHERE s.slot_name = ? AND r.write_lsn IS NOT NULL AND r.reply_time IS NOT NULL""")) {
                    p.setString(1, sink.slot);
                    try (ResultSet r = p.executeQuery()) {
                        return r.next() ? new long[]{r.getLong(1), r.getLong(2)} : null;
                    }
                }
            } catch (SQLException e) {
                event(errorEvent, kv("error", e.getMessage()));
                closeProbe();
                return null;
            }
        }

        /** On a heartbeat with no approval catch-up: the reconciler's wait position W
         *  (docs/RECONCILIATION-DESIGN-20261030.md §3) is proven applied the way quiet proves catchUp, and stored as
         *  sink_cursor.quiet_pos. The probe stays open only while a wait position is pending. */
        void reconcileQuiet(long heartbeatMs) throws SQLException {
            byte[] w = sink.reconcileWait();
            if (w == null) {
                closeProbe();
                return;
            }
            long[] reply = reply("reconcile_quiet_error");
            if (reply == null || reply[0] < ByteBuffer.wrap(w).getLong() || reply[1] >= heartbeatMs * 1000) return;
            sink.reconcileQuiet(w);
            event("reconcile_quiet", kv("wait_pos", hex(w), "write_lsn", lsnString(reply[0]), "reply_us", reply[1],
                    "heartbeat_ms", heartbeatMs));
        }

        void closeProbe() {
            if (probe == null) return;
            try {
                probe.close();
            } catch (SQLException ignored) {
            }
            probe = null;
        }

        Change change(String table, SourceRecord r, Struct v, boolean deleted) {
            Struct row = deleted ? v.getStruct("before") : v.getStruct("after");
            if (table.equals(auditTable)) return new Change(table, null, null, deleted, row.getString("token"));
            return new Change(table, json((Struct) r.key()), deleted ? null : json(row), deleted, null);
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
                    if (r.topic().startsWith("__debezium-heartbeat")) {
                        // Not marked processed: its offset can lie inside a source transaction still open here.
                        if (txRecords.isEmpty()) {
                            // Only with approved columns: a columns=* start does not take requests (no restart loop).
                            if (catchUp == null && sink.approvalVersion > 0 && !snapshotting && sink.snapInsert == null
                                    && System.currentTimeMillis() >= nextResyncCheck) {
                                nextResyncCheck = System.currentTimeMillis() + 5000;
                                Object[] rq = sink.resyncRequests();
                                if (rq != null && (long) rq[0] > sink.resyncSeq) {
                                    event("resync_restart", kv("seq", rq[0], "tables", rq[1]));
                                    Runtime.getRuntime().halt(RESTART);  // collector-supervise starts the collector again
                                }
                            }
                            if (catchUp != null) quiet(v.getInt64("ts_ms"));
                            // Not while a snapshot fills the open sink transaction (snap is dropped at its commit).
                            else if (!snapshotting && sink.snapInsert == null) reconcileQuiet(v.getInt64("ts_ms"));
                        }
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
                            long commit = asLong(off.get("lsn_commit"));
                            if (commit == 0) commit = asLong(off.get("lsn"));
                            String key = "pg:" + lsnString(commit) + ":" + txId;
                            sink.apply(key, lsnBytes(commit), lsnString(commit), changes);
                            if (catchUp != null && commit >= ByteBuffer.wrap(catchUp).getLong()) {
                                catchUp = null;
                                closeProbe();
                            }
                            for (RecordChangeEvent<SourceRecord> t : txRecords) committer.markProcessed(t);
                            txRecords.clear();
                            changes.clear();
                            started(commit);
                        }
                        continue;
                    }
                    Struct src = v.getStruct("source");
                    String table = src.getString("schema") + "." + src.getString("table");
                    String snap = src.getString("snapshot");
                    String op = v.getString("op");
                    if (op.equals("r") && !snapshotting) {
                        // A blocking snapshot while streaming. None of its records is marked processed: their offsets
                        // could point past the head of a source transaction still open in txRecords. The offsets stay
                        // at the last applied transaction; a crash before the sink commit finds the old version and
                        // requests the snapshot again, a crash after it resumes the stream from there.
                        if (approvalTables == null) throw new SQLException("snapshot record while streaming without a request");
                        snapRecordMs = System.currentTimeMillis();
                        budget.charge();
                        if (sink.snapInsert == null) closeProbe();  // the snapshot reads with the account's sessions
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            sink.approvalResync(approvalTables, sourceHead(source));
                            snapPending = false;
                            catchUp = sink.catchingUp();
                            budget.release();
                        }
                        continue;
                    }
                    if (op.equals("r")) {
                        budget.charge();
                        if (!table.equals(auditTable)) sink.snapAdd(change(table, r, v, false));
                        if ("last".equals(snap)) {
                            long point = asLong(src.get("lsn"));
                            sink.resync(lsnBytes(point), lsnString(point), gapReason, gapFrom);
                            committer.markProcessed(ev);  // marks the snapshot complete, only after the sink commit
                            snapshotting = false;
                            budget.release();
                            started(point);
                        } else {
                            // Offsets of earlier snapshot records say "snapshot in progress": after a crash Debezium
                            // repeats the whole snapshot, and the uncommitted resync transaction is gone with it.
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

    // ------------------------------------------------------------------ start

    record Dsn(String host, int port, String user, String pass, String db) {
        /** Secrets.parseDsn: a parse error never shows the DSN, which holds the password. */
        static Dsn parse(String s) { return Secrets.parseDsn(s, Dsn::parseRaw); }
        static Dsn parseRaw(String s) {
            URI u = URI.create(s);
            String[] ui = u.getUserInfo().split(":", 2);
            return new Dsn(u.getHost(), u.getPort(), ui[0], ui[1], u.getPath().substring(1));
        }
        String jdbc() { return "jdbc:postgresql://" + host + ":" + port + "/" + db; }
    }

    /** A dotted name of n plain identifiers as a Debezium regex that matches it alone; anything else stops the start. */
    static String literal(String name, int n) {
        String[] parts = name.split("\\.", -1);
        if (parts.length != n) throw new IllegalArgumentException("not a " + n + "-part name: " + name);
        List<String> q = new ArrayList<>();
        for (String p : parts) {
            if (!p.matches("[A-Za-z0-9_]+")) throw new IllegalArgumentException("not a plain identifier: " + name);
            q.add(java.util.regex.Pattern.quote(p));
        }
        return String.join("\\.", q);
    }

    public static void main(String[] a) throws Exception {
        exitOnOutOfMemory();
        if (a.length != 5 || System.getenv("VERDANDI_INTAKE_CONFIG") == null) {
            System.err.println("usage: VERDANDI_INTAKE_CONFIG=<file.properties> Main REPL_DSN SOURCE_DSN SINK_DSN SLOT SECONDS");
            System.exit(2);
        }
        a = Secrets.resolveAll(a);
        Properties cfg = new Properties();
        try (Reader r = Files.newBufferedReader(Path.of(System.getenv("VERDANDI_INTAKE_CONFIG")))) { cfg.load(r); }
        List<String> tables = List.of(cfg.getProperty("tables").split("\\s*,\\s*"));
        String auditTable = cfg.getProperty("audit_table", "");
        String publication = cfg.getProperty("publication");
        // Fail closed: without the approved columns the collector does not start; "*" keeps every column and is
        // for the test harnesses only. Names are checked here, before any connection.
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
                System.err.println("approval_version missing or invalid in " + System.getenv("VERDANDI_INTAKE_CONFIG")
                        + ": write the configuration with verdandi-fanout schema-intake-config");
                System.exit(2);
            }
            approvalVersion = Integer.parseInt(v);
            approved.sort(null);
        }

        Dsn repl = Dsn.parse(a[0]), source = Dsn.parse(a[1]), sinkDsn = Dsn.parse(a[2]);
        String slot = a[3];
        int seconds = Integer.parseInt(a[4]);
        // Source-read budget of the snapshots (SourceBudget): source_read_rate in rows per second, and the
        // controller's source-read permit when VERDANDI_CONTROL_URL is set.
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
        Path offsets = state.resolve("offsets-" + slot + ".dat");

        Sink sink = new Sink(sinkDsn.jdbc(), sinkDsn.user(), sinkDsn.pass(), slot, tables, approvalVersion, String.join(",", approved));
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
        // A new approval version while the slot resumes: the tables whose approved columns changed are read again
        // by a blocking snapshot, requested through the in-process signal channel (no signal table on the source).
        // An initial sync or resync reads every table with the configured columns and records the version itself.
        // A blocking snapshot of an empty table emits no record, so a changed table that is empty now is not requested:
        // the stream after the cursor carries the new columns.
        String approvalTables = null;
        if (approvalVersion > 0 && reason == null) {
            Object[] ap = sink.approval();
            String recorded = ap == null ? "" : (String) ap[1];
            Map<String, List<String>> now = columnsByTable(approved), before = recorded.isEmpty() ? Map.of()
                    : columnsByTable(List.of(recorded.split(",")));
            List<String> changed = new ArrayList<>(), empty = new ArrayList<>();
            for (String t : tables) {
                if (now.getOrDefault(t, List.of()).equals(before.getOrDefault(t, List.of()))) continue;
                (hasRows(repl, t) ? changed : empty).add(t);
            }
            // Operator re-collection (verdandi-cdc reconcile-resync, docs/RECONCILIATION-DESIGN-20261030.md §4): the
            // requested tables join the blocking snapshot; those empty at the source are tombstoned now.
            Object[] rq = sink.resyncRequests();
            if (rq != null) {
                List<String> asked = List.of(((String) rq[1]).split(",")), read = new ArrayList<>(), none = new ArrayList<>();
                byte[] head = sourceHead(repl);  // before the emptiness check: a row inserted later is after head
                for (String t : tables) {
                    if (!asked.contains(t)) continue;
                    if (!hasRows(repl, t)) { none.add(t); continue; }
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
                approvalTables = String.join(",", changed);
                // With a stored commit LSN Debezium first searches for the WAL resume position and checks for the
                // snapshot's stream pause only after it, so on an idle source the snapshot waits for the next message.
                // Without offsets it resumes at the slot position; transactions applied again are skipped by key.
                Files.deleteIfExists(offsets);
                event("approval_resync_requested", kv("version", approvalVersion, "from_version", ap == null ? 0 : ap[0],
                        "tables", approvalTables, "empty", String.join(",", empty)));
            } else if (ap == null || (int) ap[0] != approvalVersion) {
                // Rows of a table found empty may still be in the sink, their deletes not streamed yet: the sink is
                // consistent once the cursor passes the source position read after the check.
                sink.approvalUnchanged(empty.isEmpty() ? null : sourceHead(repl));
            }
        }

        Properties p = new Properties();
        p.setProperty("name", "verdandi-intake-" + slot);
        p.setProperty("connector.class", "io.debezium.connector.postgresql.PostgresConnector");
        p.setProperty("offset.storage", "org.apache.kafka.connect.storage.FileOffsetBackingStore");
        p.setProperty("offset.storage.file.filename", offsets.toString());
        p.setProperty("offset.flush.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_FLUSH_MS", "1000"));
        // Creating a slot on a standby waits for the primary to log a running-transactions record.
        p.setProperty("internal.task.management.timeout.ms", "600000");
        p.setProperty("database.hostname", repl.host());
        p.setProperty("database.port", String.valueOf(repl.port()));
        p.setProperty("database.user", repl.user());
        p.setProperty("database.password", repl.pass());
        p.setProperty("database.dbname", repl.db());
        p.setProperty("topic.prefix", "verdandi");
        p.setProperty("plugin.name", "pgoutput");
        p.setProperty("slot.name", slot);
        p.setProperty("publication.name", publication);
        p.setProperty("publication.autocreate.mode", "disabled");
        p.setProperty("table.include.list", String.join(",", tables) + (auditTable.isEmpty() ? "" : "," + auditTable));
        p.setProperty("snapshot.include.collection.list", String.join(",", tables));
        if (columnInclude != null) p.setProperty("column.include.list", columnInclude);
        p.setProperty("poll.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_POLL_MS", "100"));
        p.setProperty("heartbeat.interval.ms", System.getenv().getOrDefault("VERDANDI_DBZ_HEARTBEAT_MS", "1000"));
        String statusMs = System.getenv("VERDANDI_DBZ_STATUS_MS");
        if (statusMs != null) p.setProperty("status.update.interval.ms", statusMs);
        p.setProperty("snapshot.mode", snapshotMode);
        p.setProperty("snapshot.locking.mode", "none");
        p.setProperty("provide.transaction.metadata", "true");
        p.setProperty("tombstones.on.delete", "false");
        p.setProperty("slot.drop.on.stop", "false");
        if (approvalTables != null) p.setProperty("signal.enabled.channels", "in-process");

        // Debezium reads ahead of the handler by at most the fetch size and the queue: the burst over the budget.
        p.setProperty("snapshot.fetch.size", System.getenv().getOrDefault("VERDANDI_DBZ_SNAPSHOT_FETCH", "1000"));
        p.setProperty("max.batch.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_BATCH", "500"));
        p.setProperty("max.queue.size", System.getenv().getOrDefault("VERDANDI_DBZ_MAX_QUEUE", "2000"));
        if (reason != null || approvalTables != null) {
            event("snapshot_permit_wait", kv("holder", budget.holder, "reason", reason == null ? "approval" : reason,
                    "local_rate", budget.local));
            budget.acquire();  // no source transaction is open yet
        }

        Handler h = new Handler(sink, auditTable, reason != null, reason, gapFrom, approvalTables, repl);
        h.budget = budget;
        if (approvalVersion > 0 && reason == null) h.catchUp = sink.catchingUp();
        String snapshotTables = approvalTables;
        List<DebeziumEngine<RecordChangeEvent<SourceRecord>>> built = new ArrayList<>(1);
        DebeziumEngine<RecordChangeEvent<SourceRecord>> engine = DebeziumEngine.create(ChangeEventFormat.of(Connect.class))
                .using(p)
                .notifying(h)
                .using((success, message, error) -> {
                    if (!success) armOutOfMemoryHalt(error, message);
                    event("engine_stopped", kv("success", success, "message", message == null ? "" : message));
                    if (!success) engineFailed(error, message);
                })
                .using(new DebeziumEngine.ConnectorCallback() {
                    @Override
                    public void taskStarted() {
                        if (!h.snapshotting) {
                            h.started(cursor == null ? 0 : ByteBuffer.wrap((byte[]) cursor[0]).getLong());
                        }
                        if (snapshotTables != null && h.signaling.compareAndSet(false, true)) {  // once, also over task restarts
                            new Thread(() -> requestSnapshot(built.get(0), h, snapshotTables)).start();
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

    /** Signals the blocking snapshot once, after the signal processor has started. Debezium starts it with the next
     *  streamed message, so on an idle source it waits; signals are not repeated, since queued ones would run as
     *  back-to-back snapshots. A lost signal leaves the sink at the old version, cut refusing approval_not_applied,
     *  until the collector starts again. */
    static void requestSnapshot(DebeziumEngine<?> engine, Handler h, String tables) {
        String data = "{\"type\":\"blocking\",\"data-collections\":[\"" + tables.replace(",", "\",\"") + "\"]}";
        try {
            Thread.sleep(5000);
            engine.getSignaler().signal(new DebeziumEngine.Signal("verdandi-approval-" + h.sink.approvalVersion, "execute-snapshot",
                    data, Map.of()));
            h.snapRecordMs = System.currentTimeMillis();
            event("approval_snapshot_signaled", kv("tables", tables));
            snapshotWatchdog(() -> h.snapPending, () -> h.snapRecordMs, tables);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** The source's WAL position now (the replay position on a standby). */
    static byte[] sourceHead(Dsn source) throws SQLException {
        try (Connection c = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
             Statement s = c.createStatement();
             ResultSet r = s.executeQuery("SELECT ((CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() "
                     + "ELSE pg_current_wal_lsn() END) - '0/0'::pg_lsn)::bigint")) {
            r.next();
            return lsnBytes(r.getLong(1));
        }
    }

    /** Whether the table has a row now; the name is a plain schema.table, as the column names are. */
    static boolean hasRows(Dsn source, String table) throws SQLException {
        literal(table, 2);
        String[] p = table.split("\\.");
        try (Connection c = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
             Statement s = c.createStatement();
             ResultSet r = s.executeQuery("SELECT EXISTS (SELECT 1 FROM \"" + p[0] + "\".\"" + p[1] + "\")")) {
            r.next();
            return r.getBoolean(1);
        }
    }

    /** schema.table.column names grouped by schema.table, each list sorted. */
    static Map<String, List<String>> columnsByTable(List<String> cols) {
        Map<String, List<String>> m = new LinkedHashMap<>();
        for (String c : cols) {
            int i = c.lastIndexOf('.');
            m.computeIfAbsent(c.substring(0, i), k -> new ArrayList<>()).add(c.substring(i + 1));
        }
        m.values().forEach(l -> l.sort(null));
        return m;
    }

    static void dropSlot(Dsn source, String slot) throws SQLException {
        try (Connection c = DriverManager.getConnection(source.jdbc(), source.user(), source.pass());
             PreparedStatement p = c.prepareStatement("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name=?")) {
            p.setString(1, slot);
            p.executeQuery().close();
        }
    }
}
