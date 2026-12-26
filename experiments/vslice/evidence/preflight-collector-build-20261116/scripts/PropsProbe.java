import java.io.*;
import java.nio.file.*;
import java.util.*;

public class PropsProbe {
    public static void main(String[] a) throws Exception {
        List<String> names = new ArrayList<>();
        for (String x : a) {  // @LIST: one file path per line (the Windows command line is too short for thousands)
            if (x.startsWith("@")) names.addAll(Files.readAllLines(Path.of(x.substring(1))));
            else names.add(x);
        }
        for (String f : names) {
            Properties p = new Properties();
            String out;
            try (Reader r = Files.newBufferedReader(Path.of(f))) {
                p.load(r);
                TreeMap<String, String> m = new TreeMap<>();
                for (String k : p.stringPropertyNames()) m.put(k, p.getProperty(k));
                StringBuilder b = new StringBuilder();
                for (var e : m.entrySet()) b.append(esc(e.getKey())).append('=').append(esc(e.getValue())).append(';');
                out = b.toString();
            } catch (IllegalArgumentException e) {
                out = "IllegalArgumentException";
            }
            System.out.println(Path.of(f).getFileName() + " " + out);
        }
    }
    static String esc(String s) {
        StringBuilder b = new StringBuilder();
        for (char c : s.toCharArray()) b.append(c < 0x20 || c > 0x7e ? String.format("%su%04x", (char) 92, (int) c) : String.valueOf(c));
        return b.toString();
    }
}
