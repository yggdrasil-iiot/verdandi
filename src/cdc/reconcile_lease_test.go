package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

// captureEvents runs f with os.Stdout redirected and returns the event types it wrote.
func captureEvents(t *testing.T, f func()) []string {
	r, w, e := os.Pipe()
	if e != nil {
		t.Fatal(e)
	}
	old := os.Stdout
	os.Stdout = w
	done := make(chan []string)
	go func() {
		var out []string
		sc := bufio.NewScanner(r)
		for sc.Scan() {
			var m map[string]any
			if json.Unmarshal(sc.Bytes(), &m) == nil {
				out = append(out, m["type"].(string))
			}
		}
		done <- out
	}()
	func() {
		defer func() { os.Stdout = old; w.Close() }()
		f()
	}()
	return <-done
}

// slowSource: a read that takes d on the fake clock.
type slowSource struct {
	countingSource
	clk *fakeClock
	d   time.Duration
}

func (s *slowSource) read(ctx context.Context, t reconTable, a string, k []string, n, ms int) (chunkRead, error) {
	s.clk.t = s.clk.t.Add(s.d)
	return s.countingSource.read(ctx, t, a, k, n, ms)
}

func TestLeaseFits(t *testing.T) {
	for _, c := range []struct {
		timeout int
		lease   int64
		ok      bool
	}{{2000, 10000, true}, {4500, 10000, false}, {4400, 10000, true}, {2000, 5000, false}, {1500, 5000, true}} {
		if leaseFits(c.timeout, c.lease) != c.ok {
			t.Fatal(c)
		}
	}
}

// A read that ends past the held lease is reported; one inside it is not.
func TestPacedReportsReadPastLease(t *testing.T) {
	clk := &fakeClock{t: time.Unix(1000, 0)}
	src := &slowSource{clk: clk, d: 3 * time.Second}
	p := paced(src, 0)
	p.now, p.sleep = clk.now, clk.sleep
	until := time.Unix(1005, 0)
	p.leaseEnd = func() time.Time { return until }
	got := captureEvents(t, func() {
		p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) // ends at 1003
		p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) // ends at 1006, past 1005
	})
	if strings.Join(got, ",") != "reconcile_read_overran_lease" {
		t.Fatal(got)
	}
	until = time.Time{} // no lease (local budget): never reported
	if got := captureEvents(t, func() { p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) }); len(got) != 0 {
		t.Fatal(got)
	}
}

// The gate dates the lease from the moment it asked, clears it on a refusal and a release, and refuses to run
// when two statement timeouts and a second do not fit in the lease.
func TestGateLeaseFromAnswer(t *testing.T) {
	answers := []permitAnswer{{Allowed: true, Reason: "GRANTED", Rate: 100, LeaseMS: 10000}, {Reason: "SOURCE_READ_BUSY", LeaseMS: 10000},
		{Allowed: true, Reason: "GRANTED", Rate: 100, LeaseMS: 10000}}
	i := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/source-permit" {
			json.NewEncoder(w).Encode(answers[i%len(answers)])
			i++
		}
	}))
	defer srv.Close()
	t.Setenv("VERDANDI_CONTROL_URL", srv.URL)
	g, e := newSourceGate(reconcileConfig{timeoutMS: 2000}, paced(&countingSource{}, 0), "r")
	if e != nil {
		t.Fatal(e)
	}
	t0 := time.Unix(2000, 0)
	g.now = func() time.Time { return t0 }
	var during []time.Time
	g.sleep = func(time.Duration) { during = append(during, g.leaseUntil) }
	captureEvents(t, func() { g.wait() })
	if !g.leaseUntil.Equal(t0.Add(10 * time.Second)) {
		t.Fatal(g.leaseUntil)
	}
	if !g.pace.leaseEnd().Equal(g.leaseUntil) {
		t.Fatal("pace does not see the lease")
	}
	captureEvents(t, func() { g.wait() }) // refused once, then granted
	if len(during) != 1 || !during[0].IsZero() {
		t.Fatal("lease kept through a refusal", during)
	}
	g.release()
	if !g.leaseUntil.IsZero() {
		t.Fatal("lease kept after release")
	}

	g2, _ := newSourceGate(reconcileConfig{timeoutMS: 4500}, paced(&countingSource{}, 0), "r")
	defer func() {
		if r := recover(); r == nil || !strings.Contains(r.(string), "LEASE_TOO_SHORT") {
			t.Fatal("ran with a lease shorter than two statement timeouts", r)
		}
	}()
	i = 0
	captureEvents(t, func() { g2.wait() })
}

// hangSource: a read that runs until its context ends; resets are counted.
type hangSource struct {
	countingSource
	hang, failReset bool
	resets, lastMS  int
}

func (s *hangSource) read(ctx context.Context, t reconTable, a string, k []string, n, ms int) (chunkRead, error) {
	s.lastMS = ms
	if s.hang {
		<-ctx.Done()
		return chunkRead{}, ctx.Err()
	}
	return s.countingSource.read(ctx, t, a, k, n, ms)
}

func (s *hangSource) reset(context.Context) error {
	if s.failReset {
		return errors.New("refused")
	}
	s.resets++
	return nil
}

// A read still running leaseMargin before the lease ends is cancelled and its session is replaced at once; a session
// that could not be replaced is replaced before the next read, which otherwise fails.
func TestPacedCutsReadBeforeLeaseEnd(t *testing.T) {
	src := &hangSource{hang: true}
	p := paced(src, 0)
	until := time.Now().Add(leaseMargin + 150*time.Millisecond)
	p.leaseEnd = func() time.Time { return until }
	t0 := time.Now()
	var e error
	got := captureEvents(t, func() { _, e = p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) })
	if e == nil || time.Since(t0) > time.Second || time.Now().After(until) {
		t.Fatal("read not cut before the lease end", e, time.Since(t0))
	}
	if strings.Join(got, ",") != "reconcile_read_cut_at_lease,reconcile_source_reset" || p.broken || src.resets != 1 {
		t.Fatal(got, p.broken, src.resets)
	}
	src.hang = false
	until = time.Now().Add(10 * time.Second)
	got = captureEvents(t, func() { _, e = p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) })
	if e != nil || src.resets != 1 || src.reads != 1 || len(got) != 0 || src.lastMS != 2000 {
		t.Fatal(e, src.resets, src.reads, got, src.lastMS)
	}
	src.failReset, p.broken = true, true
	got = captureEvents(t, func() { _, e = p.read(context.Background(), reconTable{name: "t"}, "", nil, 10, 2000) })
	if e == nil || !strings.Contains(e.Error(), "SOURCE_RESET_FAILED") || src.reads != 1 || strings.Join(got, ",") != "reconcile_source_reset_failed" {
		t.Fatal(e, src.reads, got)
	}
}

// Every grant is checked against the lease rule: a restarted controller stating a shorter lease stops the reconciler.
func TestGateChecksEveryGrant(t *testing.T) {
	answers := []permitAnswer{{Allowed: true, Reason: "GRANTED", Rate: 100, LeaseMS: 10000},
		{Allowed: true, Reason: "GRANTED", Rate: 100, LeaseMS: 4000}}
	i := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/source-permit" {
			json.NewEncoder(w).Encode(answers[i])
			i++
		}
	}))
	defer srv.Close()
	t.Setenv("VERDANDI_CONTROL_URL", srv.URL)
	g, _ := newSourceGate(reconcileConfig{timeoutMS: 2000}, paced(&countingSource{}, 0), "r")
	captureEvents(t, func() { g.wait() })
	defer func() {
		if r := recover(); r == nil || !strings.Contains(r.(string), "LEASE_TOO_SHORT") {
			t.Fatal("a shorter lease at a later grant was accepted", r)
		}
	}()
	captureEvents(t, func() { g.wait() })
}

// statementMS gives a statement the time left before the context's end (the cut point), at most the statement
// timeout, and refuses with less than minStatementMS left.
func TestStatementMS(t *testing.T) {
	if ms, e := statementMS(context.Background(), 2000); ms != 2000 || e != nil {
		t.Fatal(ms, e)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 600*time.Millisecond)
	defer cancel()
	if ms, e := statementMS(ctx, 2000); e != nil || ms < 500 || ms > 600 {
		t.Fatal(ms, e)
	}
	if ms, e := statementMS(ctx, 200); ms != 200 || e != nil {
		t.Fatal(ms, e)
	}
	time.Sleep(550 * time.Millisecond) // setup work before the data statement used the time
	if _, e := statementMS(ctx, 2000); e == nil || !strings.Contains(e.Error(), "LEASE_TIME_LEFT") {
		t.Fatal("started with too little time left", e)
	}
}
