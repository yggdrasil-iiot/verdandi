package verdandi.intake;

import java.nio.file.Path;
import java.util.function.Function;

public class SecretsCheck {
    static void parse(String label, Function<String, ?> f, String dsn, String secret) {
        try {
            f.apply(dsn);
            System.out.println(label + ": parsed");
        } catch (IllegalArgumentException e) {
            System.out.println(label + ": " + e.getMessage() + (e.getMessage().contains(secret) ? "  LEAK" : "  no secret in message"));
        }
    }

    public static void main(String[] x) {
        String d = x[0];
        System.out.println("plain=" + Secrets.resolve("postgres://u:p@h/d"));
        System.out.println("file=" + Secrets.resolve("@" + Path.of(d, "a.dsn")));
        for (String r : new String[]{"@a.dsn", "@" + Path.of(d, "none.dsn"), "@" + Path.of(d, "e.dsn")}) {
            try {
                Secrets.resolve(r);
                System.out.println("NO ERROR " + r);
            } catch (IllegalArgumentException e) {
                System.out.println("err=" + e.getMessage().replace(d, "<dir>"));
            }
        }
        parse("Main bad URI", Main.Dsn::parse, "postgres://u:se cret@h:5432/d", "se cret");
        parse("Oracle bad escape", OracleMain.Dsn::parse, "oracle://u:se%zzcret@h:1521/s?pdb=X", "cret");
        parse("SqlServer no database", SqlServerMain.Dsn::parse, "sqlserver://u:secret@h:1433", "secret");
        parse("MySQL no user info", MySqlMain.Dsn::parse, "mysql://h:3306/d", "zzz");
        parse("Main valid", Main.Dsn::parse, "postgres://u:secret@h:5432/d", "secret");
    }
}
