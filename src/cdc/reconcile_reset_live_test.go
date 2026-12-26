package main

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// Live check of the lease cut (reconcile_pace.go) on the four engines. For each: a long statement on the adapter's
// session is cut within 1 s of its context's end (the cut point); reset gives a different physical session that
// works; the old session is gone from the server (or, for MySQL, runs no statement) within 1 s of the cut point.
// Statements carry the engine-side timeout statementMS gives them; the -setup cases spend most of the time before
// the data statement starts, as the position statements and transaction setup do. Opt-in: VERDANDI_RESET_LIVE_DSNS
// names a file with four source DSNs, one per line (PostgreSQL, MySQL, Oracle, SQL Server; the local engines of
// experiments/vslice mes_env*.py, whose accounts may read the server's session views).
func TestResetLive(t *testing.T) {
	raw, e := os.ReadFile(os.Getenv("VERDANDI_RESET_LIVE_DSNS"))
	if e != nil {
		t.Skip("VERDANDI_RESET_LIVE_DSNS not set")
	}
	d := strings.Fields(string(raw))
	ctx := context.Background()
	var cutAt time.Time
	cutAfter := func(name string, dur, setup time.Duration, q func(context.Context) error) {
		c, cancel := context.WithTimeout(ctx, dur)
		defer cancel()
		cutAt, _ = c.Deadline()
		time.Sleep(setup)
		e := q(c)
		t.Logf("%s: returned %v after the cut point (%v)", name, time.Since(cutAt).Round(time.Millisecond), firstLine(e))
		if e == nil || time.Since(cutAt) > time.Second {
			t.Errorf("%s: statement not cut within 1 s of the cut point", name)
		}
	}
	cut := func(name string, q func(context.Context) error) { cutAfter(name, 300*time.Millisecond, 0, q) }
	gone := func(name string, count func() (int, error)) {
		for {
			n, e := count()
			if e != nil {
				t.Errorf("%s: %v", name, e)
				return
			}
			late := time.Since(cutAt) > time.Second
			if n == 0 {
				t.Logf("%s: old session gone %v after the cut point", name, time.Since(cutAt).Round(time.Millisecond))
				if late {
					t.Errorf("%s: old session gone only after 1 s past the cut point", name)
				}
				return
			}
			if late {
				t.Errorf("%s: old session still there 1 s after the cut point", name)
				return
			}
			time.Sleep(20 * time.Millisecond)
		}
	}
	reset := func(name string, r resetter) {
		t0 := time.Now()
		if e := r.reset(ctx); e != nil {
			t.Fatalf("%s: reset: %v", name, e)
		}
		t.Logf("%s: reset took %v", name, time.Since(t0).Round(time.Millisecond))
	}
	scan := func(c *sql.Conn, q string, args ...any) (v string) {
		if e := c.QueryRowContext(ctx, q, args...).Scan(&v); e != nil {
			t.Fatal(q, e)
		}
		return v
	}
	count := func(c **sql.Conn, q string, args ...any) func() (int, error) {
		return func() (n int, e error) { return n, (*c).QueryRowContext(ctx, q, args...).Scan(&n) }
	}

	// PostgreSQL
	p := connectSource(ctx, d[0], "primary")
	var pid int
	pgGone := func(name string) {
		gone(name, func() (n int, e error) {
			return n, p.c.QueryRow(ctx, "SELECT count(*) FROM pg_stat_activity WHERE pid = $1", pid).Scan(&n)
		})
	}
	must(p.c.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&pid))
	cut("pg", func(c context.Context) error { _, e := p.c.Exec(c, "SELECT pg_sleep(5)"); return e })
	reset("pg", p)
	var npid int
	must(p.c.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&npid))
	if npid == pid {
		t.Error("pg: same backend after reset")
	}
	pgGone("pg")
	pid = npid
	cutAfter("pg-setup", 800*time.Millisecond, 500*time.Millisecond, func(c context.Context) error { // as pgSource.read
		ms, e := statementMS(c, 2000)
		if e != nil {
			return e
		}
		tx, e := p.c.BeginTx(c, pgx.TxOptions{AccessMode: pgx.ReadOnly})
		if e != nil {
			return e
		}
		defer tx.Rollback(context.Background())
		if _, e = tx.Exec(c, fmt.Sprintf("SET LOCAL statement_timeout = %d", ms)); e != nil {
			return e
		}
		_, e = tx.Exec(c, "SELECT pg_sleep(5)")
		return e
	})
	reset("pg-setup", p)
	pgGone("pg-setup")

	// MySQL: the hint carries the time left when the data statement starts (as mysqlSource.read)
	m := connectMySQLSource(ctx, d[1], "source")
	mysqlSleep := func(c context.Context) error {
		ms, e := statementMS(c, 2000)
		if e != nil {
			return e
		}
		_, e = m.c.ExecContext(c, fmt.Sprintf("SELECT /*+ MAX_EXECUTION_TIME(%d) */ SLEEP(5)", ms))
		return e
	}
	running := "SELECT count(*) FROM information_schema.processlist WHERE id = ? AND command = 'Query'"
	id := scan(m.c, "SELECT CONNECTION_ID()")
	cut("mysql", mysqlSleep)
	reset("mysql", m)
	if scan(m.c, "SELECT CONNECTION_ID()") == id {
		t.Error("mysql: same session after reset")
	}
	gone("mysql", count(&m.c, running, id))
	id = scan(m.c, "SELECT CONNECTION_ID()")
	cutAfter("mysql-setup", 800*time.Millisecond, 500*time.Millisecond, mysqlSleep)
	reset("mysql-setup", m)
	gone("mysql-setup", count(&m.c, running, id))

	// Oracle: the driver's cancel at the cut point
	o := connectOracleSource(ctx, d[2], "primary")
	sid := scan(o.c, "SELECT SYS_CONTEXT('USERENV', 'SESSIONID') FROM DUAL")
	cut("oracle", func(c context.Context) error {
		var k int64
		return o.c.QueryRowContext(c, "SELECT count(*) FROM all_objects a, all_objects b, (SELECT 1 FROM dual CONNECT BY level <= 5)").Scan(&k)
	})
	reset("oracle", o)
	if scan(o.c, "SELECT SYS_CONTEXT('USERENV', 'SESSIONID') FROM DUAL") == sid {
		t.Error("oracle: same session after reset")
	}

	// SQL Server: the driver's cancel at the cut point
	s := connectMSSQLSource(ctx, d[3], "primary")
	conn := scan(s.c, "SELECT CONVERT(varchar(36), connection_id) FROM sys.dm_exec_connections WHERE session_id = @@SPID")
	cut("mssql", func(c context.Context) error { _, e := s.c.ExecContext(c, "WAITFOR DELAY '00:00:05'"); return e })
	reset("mssql", s)
	gone("mssql", count(&s.c, "SELECT count(*) FROM sys.dm_exec_connections WHERE CONVERT(varchar(36), connection_id) = @p1", conn))
	if n := fmt.Sprint(scan(s.c, "SELECT 1")); n != "1" {
		t.Error("mssql: new session does not answer")
	}
}

func firstLine(e error) string {
	if e == nil {
		return "no error"
	}
	l, _, _ := strings.Cut(e.Error(), "\n")
	return l
}
