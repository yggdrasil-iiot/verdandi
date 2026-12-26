package main

import (
	"bufio"
	"context"
	"database/sql"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"
)

// Live observation of what the source server does with a reconciler statement once the reconciler stops waiting
// for it, on Oracle and SQL Server, whose reads carry no engine-side statement timeout (reconcile_oracle.go,
// reconcile_mssql.go): only the driver's cancel at the context's end. Two ways the client goes away:
//
//	cut   the statement's context is cancelled (as at the lease's cut point); the driver cancels
//	kill  the process running the statement is killed (no cancel is sent; the OS closes the socket)
//
// and two statements: cpu (a cross join counted on the server: no row reaches the client before the end) and
// stream (the inspection table in key order, as a chunk read; the client reads its first row and then no more).
// The action comes at least 300 ms after the statement started and, for stream, after the first row arrived. Right before
// it, an account that may read the session views (VERDANDI_CANCEL_LIVE_DSNS line 2 / 4) records whether the
// session runs a statement then (executing_at_action: Oracle v$session STATUS 'ACTIVE', which means a database
// call is in progress, so a stream waiting for its next fetch reads false; SQL Server a sys.dm_exec_requests row).
// After the action it polls how long the session keeps a statement executing and, for kill, how long the session
// exists; each time is taken when the observer's answer has come back, so it is an upper bound. The loop sleeps
// 50 ms after each pair of queries and stops at 60 s; then the observer ends a session still executing
// (ALTER SYSTEM KILL SESSION / KILL, after checking the session is still the same one) so the next case starts
// clean. A cut case stops once the statement no longer executes: the reconciler's own session stays open until
// the case closes it, so session_gone_after_ms stays -1 there. It reports, it does not assert a bound.
//
// Sessions are identified so that a reused number does not match: Oracle "sid,audsid", SQL Server
// "spid,login_time" (both readable by the session itself, no view grant needed).
//
// Opt-in: VERDANDI_CANCEL_LIVE_DSNS names a file with four DSNs, one per line: Oracle reconciler, Oracle observer,
// SQL Server reconciler, SQL Server observer (the local engines of experiments/vslice mes_env_oracle.py and
// mes_env_mssql.py). Each result is one line "CANCEL_LIVE {json}" in the log.
func TestCancelServerLive(t *testing.T) {
	if os.Getenv("VERDANDI_CANCEL_CHILD") != "" {
		t.Skip("child process")
	}
	raw, e := os.ReadFile(os.Getenv("VERDANDI_CANCEL_LIVE_DSNS"))
	if e != nil {
		t.Skip("VERDANDI_CANCEL_LIVE_DSNS not set")
	}
	d := strings.Fields(string(raw))
	if len(d) != 4 {
		t.Fatal("VERDANDI_CANCEL_LIVE_DSNS: four DSNs expected")
	}
	for _, eng := range []cancelEngine{oracleCancel, mssqlCancel} {
		obs := openOne(t, eng.driver, d[eng.line+1])
		for _, kind := range []string{"cpu", "stream"} {
			for _, how := range []string{"cut", "kill"} {
				r := runCancelCase(t, eng, kind, how, d[eng.line], obs)
				t.Logf("CANCEL_LIVE {\"engine\":%q,\"statement\":%q,\"client\":%q,\"executing_at_action\":%t,"+
					"\"executing_after_ms\":%d,\"session_gone_after_ms\":%d,\"ended_by_observer\":%t,\"end_error\":%q,"+
					"\"client_error\":%q}",
					eng.name, kind, how, r.atAction, r.execMS, r.goneMS, r.killed, r.endErr, r.clientErr)
			}
		}
		obs.Close()
	}
}

type cancelEngine struct {
	name, driver string
	line         int
	init         string                        // run on the reconciler session first ("" none)
	id           string                        // the session's own identity (see the test's comment)
	cpu, stream  string                        // the two statements
	executing    func(*sql.Conn, string) int   // the session runs a statement now (1), not (0), error (-1)
	present      func(*sql.Conn, string) int   // the session exists (1), not (0), error (-1)
	end          func(*sql.Conn, string) error // the observer ends the session if it is still the same one
}

var oracleCancel = cancelEngine{
	name: "oracle", driver: "oracle", line: 0,
	init:   "ALTER SESSION SET NLS_SORT = BINARY NLS_COMP = BINARY",
	id:     "SELECT SYS_CONTEXT('USERENV','SID') || ',' || SYS_CONTEXT('USERENV','SESSIONID') FROM DUAL",
	cpu:    "SELECT count(*) FROM verdandimes.inspection a, verdandimes.inspection b",
	stream: "SELECT * FROM verdandimes.inspection ORDER BY insp_id",
	executing: func(c *sql.Conn, id string) int {
		sid, aud, _ := strings.Cut(id, ",")
		return countOf(c, "SELECT count(*) FROM v$session WHERE sid = :1 AND audsid = :2 AND status = 'ACTIVE'", sid, aud)
	},
	present: func(c *sql.Conn, id string) int {
		sid, aud, _ := strings.Cut(id, ",")
		return countOf(c, "SELECT count(*) FROM v$session WHERE sid = :1 AND audsid = :2", sid, aud)
	},
	end: func(c *sql.Conn, id string) error {
		sid, aud, _ := strings.Cut(id, ",")
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		var serial string
		if e := c.QueryRowContext(ctx, "SELECT serial# FROM v$session WHERE sid = :1 AND audsid = :2", sid, aud).Scan(&serial); e != nil {
			return e
		}
		_, e := c.ExecContext(ctx, fmt.Sprintf("ALTER SYSTEM KILL SESSION '%s,%s' IMMEDIATE", sid, serial))
		return e
	},
}

var mssqlCancel = cancelEngine{
	name: "mssql", driver: "sqlserver", line: 2,
	id: "SELECT CONVERT(varchar(12), @@SPID) + ',' + CONVERT(varchar(30), login_time, 126) " +
		"FROM sys.dm_exec_sessions WHERE session_id = @@SPID",
	cpu:    "SELECT COUNT_BIG(*) FROM dbo.inspection a CROSS JOIN dbo.inspection b",
	stream: "SELECT * FROM dbo.inspection ORDER BY insp_id",
	executing: func(c *sql.Conn, id string) int {
		spid, login, _ := strings.Cut(id, ",")
		return countOf(c, "SELECT count(*) FROM sys.dm_exec_requests r JOIN sys.dm_exec_sessions s "+
			"ON s.session_id = r.session_id WHERE r.session_id = @p1 AND CONVERT(varchar(30), s.login_time, 126) = @p2", spid, login)
	},
	present: func(c *sql.Conn, id string) int {
		spid, login, _ := strings.Cut(id, ",")
		return countOf(c, "SELECT count(*) FROM sys.dm_exec_sessions WHERE session_id = @p1 "+
			"AND CONVERT(varchar(30), login_time, 126) = @p2", spid, login)
	},
	end: func(c *sql.Conn, id string) error {
		spid, login, _ := strings.Cut(id, ",")
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		// KILL takes no parameter: check the number still belongs to the same session right before it.
		_, e := c.ExecContext(ctx, "IF EXISTS (SELECT 1 FROM sys.dm_exec_sessions WHERE session_id = "+spid+
			" AND CONVERT(varchar(30), login_time, 126) = @p1) KILL "+spid, login)
		return e
	},
}

type cancelResult struct {
	atAction       bool
	execMS, goneMS int64 // -1: not observed
	killed         bool
	endErr         string
	clientErr      string
}

func runCancelCase(t *testing.T, eng cancelEngine, kind, how, dsn string, obs *sql.Conn) cancelResult {
	var id string
	var start time.Time
	var r cancelResult
	switch how {
	case "cut":
		c := openOne(t, eng.driver, dsn)
		defer c.Close()
		if eng.init != "" {
			mustExec(t, c, eng.init)
		}
		id = scanOne(t, c, eng.id)
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		first := make(chan struct{}, 1)
		done := make(chan error, 1)
		begun := time.Now()
		go func() { done <- runStatement(ctx, c, eng, kind, func() { first <- struct{}{} }) }()
		if kind == "stream" {
			select {
			case <-first:
			case e := <-done:
				t.Fatalf("%s stream cut: no first row: %v", eng.name, e)
			case <-time.After(30 * time.Second):
				t.Fatalf("%s stream cut: no first row in 30 s", eng.name)
			}
		}
		time.Sleep(time.Until(begun.Add(300 * time.Millisecond)))
		select {
		case e := <-done:
			t.Fatalf("%s %s cut: the statement ended before the cut: %v", eng.name, kind, e)
		default:
		}
		r.atAction = mustState(t, eng, obs, id, kind, how)
		start = time.Now() // right before the cancel call
		cancel()
		select {
		case e := <-done:
			r.clientErr = firstLine(e)
		case <-time.After(5 * time.Second):
			r.clientErr = "statement still running 5 s after the cut"
		}
	case "kill":
		cmd := exec.Command(os.Args[0], "-test.run", "^TestCancelChild$", "-test.v")
		cmd.Env = append(os.Environ(), "VERDANDI_CANCEL_CHILD="+eng.name+":"+kind, "VERDANDI_CANCEL_DSN="+dsn)
		out, e := cmd.StdoutPipe()
		if e != nil {
			t.Fatal(e)
		}
		var stderr strings.Builder
		cmd.Stderr = &stderr
		if e = cmd.Start(); e != nil {
			t.Fatal(e)
		}
		// A case that fails before the kill must not leave the child (and its statement) running.
		t.Cleanup(func() { cmd.Process.Kill(); cmd.Wait() })
		lines := make(chan string, 64)
		go func() {
			sc := bufio.NewScanner(out)
			for sc.Scan() {
				lines <- sc.Text()
			}
			close(lines)
		}()
		var said []string
		var begun time.Time
		want := "CANCEL_CHILD_STARTED"
		if kind == "stream" {
			want = "CANCEL_CHILD_FIRST_ROW"
		}
	wait:
		for {
			select {
			case l, ok := <-lines:
				if !ok {
					t.Fatalf("%s %s kill: the child ended before %s: %s", eng.name, kind, want, strings.Join(said, " | "))
				}
				if v, ok := strings.CutPrefix(l, "CANCEL_CHILD_SESSION "); ok {
					id = v
				} else if l == "CANCEL_CHILD_STARTED" {
					begun = time.Now()
				} else {
					said = append(said, l)
				}
				if l == want {
					break wait
				}
			case <-time.After(30 * time.Second):
				cmd.Process.Kill()
				t.Fatalf("%s %s kill: no %s in 30 s: %s", eng.name, kind, want, strings.Join(said, " | "))
			}
		}
		time.Sleep(time.Until(begun.Add(300 * time.Millisecond)))
		r.atAction = mustState(t, eng, obs, id, kind, how)
		killErr := cmd.Process.Kill()
		if e := killErr; e != nil {
			r.clientErr = "kill: " + e.Error()
		} else {
			r.clientErr = "killed"
		}
		if e := cmd.Wait(); e != nil {
			r.clientErr += "; " + e.Error()
		}
		start = time.Now() // the killed process has exited
		for l := range lines {
			said = append(said, l)
		}
		if s := strings.TrimSpace(stderr.String()); s != "" {
			said = append(said, "stderr: "+strings.ReplaceAll(s, "\n", " / "))
		}
		if len(said) > 0 {
			r.clientErr += "; child said: " + strings.Join(said, " | ")
		}
		for _, l := range said {
			if strings.HasPrefix(l, "CANCEL_CHILD_ENDED") {
				killErr = fmt.Errorf("the statement ended before the kill")
			}
		}
		if killErr != nil {
			t.Fatalf("%s %s kill: the child was not killed while running: %s", eng.name, kind, r.clientErr)
		}
	}
	r.execMS, r.goneMS = -1, -1
	for time.Since(start) < 60*time.Second {
		if r.execMS < 0 && eng.executing(obs, id) == 0 {
			r.execMS = time.Since(start).Milliseconds()
		}
		if how == "kill" && r.goneMS < 0 && eng.present(obs, id) == 0 {
			r.goneMS = time.Since(start).Milliseconds()
		}
		if r.execMS >= 0 && (r.goneMS >= 0 || how == "cut") {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	if r.execMS < 0 || (how == "kill" && r.goneMS < 0) {
		r.killed = true
		if e := eng.end(obs, id); e != nil {
			r.endErr = firstLine(e)
		}
	}
	return r
}

// mustState reads, right before the action, whether the session runs a statement. An observer error fails the
// case (it must not count as executing here), and so does a cpu statement that is not executing: its result would
// not be about a running statement. A stream may be between fetches (Oracle), which is recorded, not failed.
func mustState(t *testing.T, eng cancelEngine, obs *sql.Conn, id, kind, how string) bool {
	switch eng.executing(obs, id) {
	case -1:
		t.Fatalf("%s %s %s: the observer could not read the session at the action", eng.name, kind, how)
	case 0:
		if kind == "cpu" {
			t.Fatalf("%s cpu %s: the statement was not executing at the action", eng.name, how)
		}
		return false
	}
	return true
}

// runStatement runs one of the two statements on c until ctx ends; stream reads its first row (calling first)
// and then waits.
func runStatement(ctx context.Context, c *sql.Conn, eng cancelEngine, kind string, first func()) error {
	if kind == "cpu" {
		var n int64
		return c.QueryRowContext(ctx, eng.cpu).Scan(&n)
	}
	rows, e := c.QueryContext(ctx, eng.stream)
	if e != nil {
		return e
	}
	defer rows.Close()
	if !rows.Next() {
		if e := rows.Err(); e != nil {
			return e
		}
		return fmt.Errorf("stream: no row")
	}
	first()
	// A timer, not a bare <-ctx.Done(): with context.Background() (the kill child) a goroutine blocked only on a
	// channel that never closes makes the Go runtime exit the process ("all goroutines are asleep"), which would end
	// the child before the kill.
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(10 * time.Minute):
		return fmt.Errorf("stream: still waiting after 10 min")
	}
}

// TestCancelChild is the process the kill case kills: it reports its session, then runs the statement.
func TestCancelChild(t *testing.T) {
	spec := os.Getenv("VERDANDI_CANCEL_CHILD")
	if spec == "" {
		t.Skip("run by TestCancelServerLive")
	}
	name, kind, _ := strings.Cut(spec, ":")
	eng := oracleCancel
	if name == "mssql" {
		eng = mssqlCancel
	}
	c := openOne(t, eng.driver, os.Getenv("VERDANDI_CANCEL_DSN"))
	if eng.init != "" {
		mustExec(t, c, eng.init)
	}
	fmt.Println("CANCEL_CHILD_SESSION " + scanOne(t, c, eng.id))
	fmt.Println("CANCEL_CHILD_STARTED")
	e := runStatement(context.Background(), c, eng, kind, func() { fmt.Println("CANCEL_CHILD_FIRST_ROW") })
	fmt.Println("CANCEL_CHILD_ENDED " + firstLine(e)) // reached only if the statement ends before the kill
}

func openOne(t *testing.T, driver, dsn string) *sql.Conn {
	db, e := sql.Open(driver, dsn)
	if e != nil {
		t.Fatal(e)
	}
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(0) // a closed Conn ends its session (the reconciler profile limits sessions per user)
	c, e := db.Conn(context.Background())
	if e != nil {
		t.Fatal(e)
	}
	return c
}

func mustExec(t *testing.T, c *sql.Conn, q string) {
	if _, e := c.ExecContext(context.Background(), q); e != nil {
		t.Fatal(q, e)
	}
}

func scanOne(t *testing.T, c *sql.Conn, q string) (v string) {
	if e := c.QueryRowContext(context.Background(), q).Scan(&v); e != nil {
		t.Fatal(q, e)
	}
	return v
}

// countOf answers within 5 s; -1 on error, which every caller counts as executing / present (the conservative side).
func countOf(c *sql.Conn, q string, args ...any) (n int) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if e := c.QueryRowContext(ctx, q, args...).Scan(&n); e != nil {
		return -1
	}
	return n
}
