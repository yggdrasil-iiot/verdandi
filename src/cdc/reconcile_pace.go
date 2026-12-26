package main

import (
	"context"
	"errors"
	"fmt"
	"time"
)

// Read-rate budget of the reconciler (docs/PROTECTION-RECONCILE-RESULT-PG-20261111.md §7, follow-up 1): a
// sustained source read rate in rows per second, kept apart from the chunk size (the read burst). It paces every
// source read the reconciler issues, chunk reads and their retries, chunks read again after a wait timeout or a
// snapshot entry, and the recheck of found keys alike. Engine-neutral: it wraps any sourceAdapter.

// pacedSource charges each read the rows it asked for (n for a chunk, the key count for a recheck; a failed read
// costs as much as a successful one) and makes the next read wait until the budget has paid for the last one.
// The wait is returned in chunkRead.paced, so read timings stay the source's own.
//
// permit takes the source-read lease after the budget wait and right before the read, for every read alike: a read
// never starts on a lease that lapsed while the reconciler waited for the budget, for the sink (waitApplied, up to
// VERDANDI_RECONCILE_WAIT_S) or for a skip reason, and the reconciler does not renew the lease while it is not
// reading (a lease it holds then lapses at its TTL or is released). Each statement of a read is bounded by the
// statement timeout (VERDANDI_RECONCILE_TIMEOUT_MS, default 2 s), and the gate refuses every grant whose lease does
// not hold two of them plus leaseMargin. Near the lease's end the read is bounded tighter: the whole adapter call
// (position statements, transaction, data statement, commit) runs under a context that ends leaseMargin before the
// lease does (the cut point), and each adapter gives its data statement the engine-side timeout left until then,
// computed right before that statement (statementMS: PostgreSQL SET LOCAL statement_timeout, MySQL's
// MAX_EXECUTION_TIME hint; Oracle and SQL Server rely on the driver's cancel at the context's end), and does not
// start it with less than minStatementMS left. A read still running at the cut point is cancelled
// (reconcile_read_cut_at_lease); its physical session is then discarded at once and a new one opened
// (reconcile_source_reset, with reset_ms); opening it may take longer than the margin, and a session that cannot
// be replaced is replaced before the next read. A read that ends past the lease is still reported
// (reconcile_read_overran_lease). These are the engines' timeouts and the drivers' cancels, with their own
// termination latency, not a hard bound on the server's work.
type pacedSource struct {
	sourceAdapter
	rate   float64 // rows per second; <= 0: no wait
	next   time.Time
	now    func() time.Time
	sleep  func(time.Duration)
	permit func() // waits for the source-read permit (reconcile_permit.go), which sets rate; nil: none
	// leaseEnd: when the held lease ends (zero: no lease); the read is cancelled then. nil: none.
	leaseEnd func() time.Time
	broken   bool // a read was cut at the lease end: reset the session before the next read
}

// resetter: an adapter that can replace its source session: discard the physical connection (never return it to a
// pool) and open a new one with the same settings; the adapter's table metadata stays.
type resetter interface {
	reset(ctx context.Context) error
}

// paced wraps src with the budget rate (rows per second); rate <= 0 reads without waiting. The source-read
// permit (reconcile_permit.go) sets rate before each read; the permit wait counts as paced time.
func paced(src sourceAdapter, rate float64) *pacedSource {
	return &pacedSource{sourceAdapter: src, rate: rate, now: time.Now, sleep: time.Sleep}
}

func (p *pacedSource) read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	t0 := p.now()
	if d := p.next.Sub(t0); d > 0 {
		p.sleep(d)
	}
	if p.permit != nil {
		p.permit()
	}
	start := p.now()
	waited := start.Sub(t0)
	if p.next.After(start) {
		start = p.next // sleep returned early: charge from the planned time
	}
	rows := n
	if keys != nil {
		rows = len(keys)
	}
	if p.rate > 0 {
		p.next = start.Add(time.Duration(float64(rows) / p.rate * float64(time.Second)))
	} else {
		p.next = start
	}
	var end time.Time
	if p.leaseEnd != nil {
		end = p.leaseEnd()
	}
	if p.broken && !p.resetSource(t) {
		return chunkRead{paced: waited}, errors.New("SOURCE_RESET_FAILED: the session cut at the last lease end is not replaced")
	}
	rctx, cancel := ctx, context.CancelFunc(func() {})
	if !end.IsZero() {
		rctx, cancel = context.WithTimeout(ctx, end.Add(-leaseMargin).Sub(p.now())) // to the cut point, on the wall clock
	}
	r, e := p.sourceAdapter.read(rctx, t, after, keys, n, timeoutMS)
	cut := e != nil && !end.IsZero() && errors.Is(rctx.Err(), context.DeadlineExceeded)
	cancel()
	r.paced = waited // the caller's read_ms leaves the budget's wait out
	if !end.IsZero() {
		done := p.now()
		if cut {
			event("reconcile_read_cut_at_lease", map[string]any{"table": t.name, "rows": rows,
				"read_ms": done.Sub(start).Milliseconds(), "error": e.Error()})
			p.broken = true
			p.resetSource(t) // at once; a failure is retried before the next read
		}
		if done.After(end) {
			event("reconcile_read_overran_lease", map[string]any{"table": t.name, "rows": rows,
				"read_ms": done.Sub(start).Milliseconds(), "over_ms": done.Sub(end).Milliseconds()})
		}
	}
	return r, e
}

// resetSource discards and replaces the adapter's source session; false when it could not be replaced.
func (p *pacedSource) resetSource(t reconTable) bool {
	rs, ok := p.sourceAdapter.(resetter)
	if !ok {
		p.broken = false
		return true
	}
	ctx, cancel := context.WithTimeout(context.Background(), resetTimeout)
	defer cancel()
	t0 := time.Now()
	if e := rs.reset(ctx); e != nil {
		event("reconcile_source_reset_failed", map[string]any{"table": t.name, "error": e.Error(),
			"reset_ms": time.Since(t0).Milliseconds()})
		return false
	}
	event("reconcile_source_reset", map[string]any{"table": t.name, "reset_ms": time.Since(t0).Milliseconds()})
	p.broken = false
	return true
}

// leaseMargin: a read is cut this long before its lease ends, and leaseFits keeps it free for two full statement
// timeouts. resetTimeout bounds discarding and replacing a cut session. minStatementMS: a data statement is not
// started with less time left before the cut point.
const (
	leaseMargin    = time.Second
	resetTimeout   = 5 * time.Second
	minStatementMS = 100
)

// statementMS is the engine-side timeout for a statement starting now: timeoutMS, or less when ctx ends sooner (the
// cut point). It refuses with too little time left, so the statement is not started.
func statementMS(ctx context.Context, timeoutMS int) (int, error) {
	d, ok := ctx.Deadline()
	if !ok {
		return timeoutMS, nil
	}
	left := int(time.Until(d).Milliseconds())
	if left < minStatementMS {
		return 0, fmt.Errorf("LEASE_TIME_LEFT: %d ms before the cut point, under %d ms", left, minStatementMS)
	}
	return min(left, timeoutMS), nil
}
