package verdandi.intake;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

/**
 * DSN arguments given by reference (ledger I-30): "@&lt;absolute path&gt;" stands for the trimmed UTF-8 content of
 * that file, so that a password need not appear on the collector's command line. Any other argument is kept as it is.
 * The content is read once, not expanded again, and must not be empty; errors name the path, never the content.
 * verdandi-fanout and verdandi-cdc resolve the same form (dsnRef in src/dsn_ref.go and src/cdc/dsn_ref.go).
 * collector-supervise passes the references unchanged, so each restarted collector reads the files again.
 */
final class Secrets {
    private Secrets() {}

    static String resolve(String s) {
        if (s.isEmpty() || s.charAt(0) != '@') return s;
        String p = s.substring(1);
        if (!Path.of(p).isAbsolute()) {
            throw new IllegalArgumentException("DSN reference \"" + p + "\": an absolute path is needed after @");
        }
        String v;
        try {
            v = Files.readString(Path.of(p), StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new IllegalArgumentException("DSN reference \"" + p + "\": cannot read (" + e.getClass().getSimpleName() + ")");
        }
        if (!v.isEmpty() && v.charAt(0) == '\uFEFF') v = v.substring(1);
        v = v.strip();
        if (v.isEmpty()) throw new IllegalArgumentException("DSN reference \"" + p + "\": empty file");
        return v;
    }

    /**
     * f applied to a DSN; any exception becomes one that names its type and keeps the message only when it is one of
     * the collector's own ("source DSN needs ..."), since URI and URL-decoding errors quote the input, password included.
     */
    static <T> T parseDsn(String dsn, java.util.function.Function<String, T> f) {
        try {
            return f.apply(dsn);
        } catch (RuntimeException e) {
            String m = e.getMessage();
            boolean own = m != null && m.startsWith("source DSN needs");
            throw new IllegalArgumentException("DSN cannot be parsed (" + e.getClass().getSimpleName()
                    + (own ? ": " + m : "") + ")");
        }
    }

    /** resolve applied to every argument; slot names and durations never start with @. */
    static String[] resolveAll(String[] a) {
        String[] r = new String[a.length];
        for (int i = 0; i < a.length; i++) r[i] = resolve(a[i]);
        return r;
    }
}
