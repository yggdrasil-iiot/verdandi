package verdandi.intake;

import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;

/**
 * SourceBudget keeps a granted lease only until its own deadline (lease_ms from the ask). From src/intake-pg after
 * mvn compile:
 *   javac -cp "target/classes;target/lib/*" -d <out> ../../experiments/vslice/lease_check/LeaseCheck.java
 *   java -cp "<out>;target/classes;target/lib/*" verdandi.intake.LeaseCheck
 */
public class LeaseCheck {
    public static void main(String[] a) throws Exception {
        HttpServer s = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        final int[] asks = {0};
        final double[] rate = {1000};
        s.createContext("/source-permit", x -> {
            asks[0]++;
            byte[] b = ("{\"allowed\":true,\"reason\":\"GRANTED\",\"rate_rows_per_s\":" + rate[0] + ",\"lease_ms\":400}").getBytes(StandardCharsets.UTF_8);
            x.sendResponseHeaders(200, b.length);
            x.getResponseBody().write(b);
            x.close();
        });
        s.start();
        SourceBudget g = new SourceBudget(0, "http://127.0.0.1:" + s.getAddress().getPort(), "intake-check", 60);
        g.ask(); // warm the HTTP client: a cold first ask can outlast a 400 ms lease
        g.acquire();
        boolean early = g.holds();
        Thread.sleep(700);   // past the 400 ms lease; the renewal thread asks again only at 2 s
        boolean late = g.holds();
        Thread.sleep(1600);  // the renewal at about 2 s grants again
        boolean renewed = g.holds();
        SourceBudget local = new SourceBudget(500, null, "intake-local", 60);
        local.acquire();
        Thread.sleep(500);
        boolean localHolds = local.holds();
        g.release();
        local.release();
        // At 1 row per second the first row's budget wait (about 0.95 s) runs past the 400 ms lease: charge() must not
        // hand on the row before the renewal at about 2 s grants the lease again.
        rate[0] = 1;
        SourceBudget slow = new SourceBudget(0, "http://127.0.0.1:" + s.getAddress().getPort(), "intake-slow", 60);
        slow.acquire();
        long t0 = System.nanoTime();
        slow.charge();
        long rowMs = (System.nanoTime() - t0) / 1_000_000;
        boolean heldAfterPace = slow.holds();
        boolean rechecked = rowMs >= 1500;
        slow.release();
        s.stop(0);
        System.out.println("early=" + early + " late=" + late + " renewed=" + renewed + " local=" + localHolds
                + " row_ms=" + rowMs + " held_after_pace=" + heldAfterPace + " asks=" + asks[0]);
        System.exit(early && !late && renewed && localHolds && rechecked && heldAfterPace ? 0 : 1);
    }
}
