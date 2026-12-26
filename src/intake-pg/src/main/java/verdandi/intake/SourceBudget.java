package verdandi.intake;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

/**
 * Source-read permit and budget of the collector's snapshots (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 2
 * and 3). An initial sync, a resync and an approval-change snapshot read approved tables in full: before one starts
 * the collector holds the controller's source-read lease (verdandi-fanout /source-permit), and while it runs every
 * snapshot row is charged against the granted rate, capped by the configuration's source_read_rate. The handler
 * charges a row before it takes the next one, so Debezium's queue fills and its snapshot cursor stops reading: the
 * source is read at the budget, ahead of it by at most the fetch size and the queue.
 *
 * Without VERDANDI_CONTROL_URL the collector runs alone and source_read_rate is its budget. A configuration without
 * a budget refuses to start, unless VERDANDI_ALLOW_UNBUDGETED=1 (measurement only).
 *
 * The trade-off: a budgeted snapshot keeps its one source transaction open longer (rows / rate); vacuum on the
 * source cannot remove rows that transaction may still see until it ends. A refusal while a snapshot runs is
 * waited out for at most holdSeconds; then the collector stops (exit 76, PERMIT_LOST: collector-supervise starts it
 * again, and the next start waits for the permit with no source transaction open), which ends the transaction instead
 * of holding it open without bound. Exit 75 (Main.RESTART) is reserved for work to take at the next start.
 *
 * The lease is kept only until its own deadline: the moment the granting ask was sent plus the TTL the controller
 * states (lease_ms). A renewal that does not come back in time (a stalled renewal thread, a controller that does
 * not answer) therefore pauses the snapshot like a refusal, before the controller can grant the lease to another
 * holder (docs/LEASE-READ-CONTRACT-20261114.md).
 *
 * The deadline stops the handler, not Debezium's snapshot reader, which runs on its own thread ahead of the handler
 * and keeps its snapshot query open. Rows already read wait in the handler's batch (max.batch.size), the queue
 * (max.queue.size) and the JDBC driver's buffer (snapshot.fetch.size, a hint to the driver); once the handler stops
 * taking rows, the reader fetches more only while the queue has room, then blocks on it until the lease is held again
 * or the collector stops (holdSeconds, exit 76). So after the lease ends the collector still reads some rows and its
 * snapshot query stays open on the source; how many rows, and how much work the database does for them, depends on
 * the connector and the driver and is not measured. This is backpressure, not a bound on the overlap with the next
 * holder.
 */
final class SourceBudget {
    static final int PERMIT_LOST = 76;

    final double local;      // source_read_rate; 0: none
    final String url;        // VERDANDI_CONTROL_URL or null
    final String holder;
    final long holdSeconds;
    volatile double rate;    // the granted budget in rows per second; <= 0: no wait (unbudgeted run)
    private volatile boolean permitted, held, lapsed;
    private volatile long leaseUntilNanos;  // System.nanoTime() at which the held lease ends; 0: no lease (local budget)
    private volatile String denied = "";
    private long nextNanos, rows, progressNanos, progressRows;
    private final ObjectMapper json = new ObjectMapper();
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofMillis(500)).build();

    SourceBudget(double local, String url, String holder, long holdSeconds) {
        this.local = local;
        this.url = url == null || url.isEmpty() ? null : url;
        this.holder = holder;
        this.holdSeconds = holdSeconds;
    }

    /** null when the collector may start; otherwise why it may not. */
    String refusal() {
        if (url == null && local <= 0 && !"1".equals(System.getenv("VERDANDI_ALLOW_UNBUDGETED"))) {
            return "BUDGET_NOT_SET: set source_read_rate in the configuration or VERDANDI_CONTROL_URL"
                    + " (VERDANDI_ALLOW_UNBUDGETED=1 for measurement only)";
        }
        return null;
    }

    /** {allowed, rate, reason, governor_mode, lease_ms, asked_nanos} from the controller, or the local budget. */
    Object[] ask() {
        long asked = System.nanoTime();
        if (url == null) return new Object[]{true, local, "LOCAL_BUDGET", "", 0L, asked};
        try {
            HttpRequest q = HttpRequest.newBuilder(URI.create(url + "/source-permit")).timeout(Duration.ofMillis(500))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(java.util.Map.of("holder", holder, "kind", "snapshot")))).build();
            HttpResponse<String> r = http.send(q, HttpResponse.BodyHandlers.ofString());
            if (r.statusCode() != 200) return new Object[]{false, 0.0, "CONTROLLER_UNREACHABLE", "", 0L, asked};
            JsonNode n = json.readTree(r.body());
            return new Object[]{n.path("allowed").asBoolean(false), n.path("rate_rows_per_s").asDouble(0),
                    n.path("reason").asText(""), n.path("governor_mode").asText(""), n.path("lease_ms").asLong(0), asked};
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Object[]{false, 0.0, "CONTROLLER_UNREACHABLE", "", 0L, asked};
        } catch (Exception e) {
            return new Object[]{false, 0.0, "CONTROLLER_UNREACHABLE", "", 0L, asked};
        }
    }

    /** The permit is held and its lease has not passed its own deadline. */
    boolean holds() {
        long until = leaseUntilNanos;
        return permitted && (until == 0 || System.nanoTime() - until < 0);
    }

    private boolean take(Object[] a) {
        if (!(boolean) a[0]) {
            if (!a[2].equals(denied)) {
                Main.event("snapshot_permit_denied", Main.kv("reason", a[2], "governor_mode", a[3]));
                denied = (String) a[2];
            }
            permitted = false;
            leaseUntilNanos = 0;
            return false;
        }
        long leaseMs = (long) a[4];
        leaseUntilNanos = leaseMs > 0 ? (long) a[5] + leaseMs * 1_000_000L : 0;
        lapsed = false;
        double r = (double) a[1];
        if (local > 0 && (r <= 0 || local < r)) r = local;
        if (!permitted || r != rate) {
            Main.event("snapshot_permit_granted", Main.kv("rate", r, "reason", a[2], "governor_mode", a[3], "after", denied));
        }
        rate = r;
        denied = "";
        permitted = true;
        return true;
    }

    /** Before a snapshot starts: waits, with no source transaction open, until the permit is held; then renews the
     *  lease every 2 s from its own thread until release. */
    void acquire() throws InterruptedException {
        while (!take(ask())) Thread.sleep(1000);
        held = true;
        Thread t = new Thread(() -> {
            while (held) {
                try {
                    Thread.sleep(2000);
                } catch (InterruptedException e) {
                    return;
                }
                if (held) take(ask());
            }
        }, "verdandi-source-permit");
        t.setDaemon(true);
        t.start();
    }

    /** One snapshot row: waits until the budget has paid for the rows before it and while the permit is not held
     *  (refused or past its own deadline; at most holdSeconds, then the collector stops), checked before and after the
     *  budget wait, so a low rate cannot sleep across the lease's end and then hand on the row. Waits shorter than
     *  5 ms are carried to the next row, so the average rate holds although the clock's sleep is coarse. Every 5 s it
     *  reports the rows taken (snapshot_progress). */
    void charge() throws InterruptedException {
        awaitHold();
        pace();
        awaitHold();
    }

    private void awaitHold() throws InterruptedException {
        if (!holds()) {
            if (permitted && !lapsed) {  // granted, but no renewal came back before the lease's own deadline
                lapsed = true;
                Main.event("snapshot_permit_lapsed", Main.kv("holder", holder));
            }
            long since = System.nanoTime();
            while (!holds()) {
                if (System.nanoTime() - since > holdSeconds * 1_000_000_000L) {
                    Main.event("snapshot_permit_lost", Main.kv("reason", denied, "held_s", holdSeconds));
                    Runtime.getRuntime().halt(PERMIT_LOST);  // ends the snapshot's source transaction
                }
                Thread.sleep(200);
            }
        }
    }

    private void pace() throws InterruptedException {
        rows++;
        long now = System.nanoTime();
        if (now - progressNanos >= 5_000_000_000L) {
            if (progressNanos != 0) {
                Main.event("snapshot_progress", Main.kv("rows", rows, "rate", rate,
                        "rows_per_s", Math.round((rows - progressRows) * 1e9 / (now - progressNanos))));
            }
            progressNanos = now;
            progressRows = rows;
        }
        double r = rate;
        if (r <= 0) return;
        // Idle time is banked for at most 50 ms: enough to absorb a sleep that wakes late, not a burst.
        if (now - nextNanos > 50_000_000L) nextNanos = now - 50_000_000L;
        nextNanos += (long) (1e9 / r);
        long d = nextNanos - now;
        if (d > 5_000_000L) Thread.sleep(d / 1_000_000, (int) (d % 1_000_000));
    }

    /** After the snapshot's last row: ends the lease at once (best effort; an unrenewed lease lapses anyway). */
    void release() {
        if (!held) return;
        held = false;
        Main.event("snapshot_permit_released", Main.kv("holder", holder));
        if (url == null) return;
        try {
            HttpRequest q = HttpRequest.newBuilder(URI.create(url + "/source-permit/release")).timeout(Duration.ofMillis(500))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(java.util.Map.of("holder", holder)))).build();
            http.send(q, HttpResponse.BodyHandlers.discarding());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception ignored) {
        }
    }
}
