package control

import "time"

// Source-read permit (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 2 and 3).
//
// Every heavy read of approved source tables (the reconciler's chunks, the collector's initial sync, resync and
// approval-change snapshots) holds the source's one lease and reads at no more than the budget the lease grants.
// The permit is its own contract, apart from the compute mode consumers follow: it is refused only for reasons
// that are certain (no budget, controller failed, its inputs stale, the source down, a capture verdict that asks
// readers to yield, another holder's lease). The Governor's source-latency mode is reported with every answer but
// does not decide it: its one-second p99 signal held a source reader most of the time with no reader present
// (docs/GOVERNOR-REPLAY-NOTE-PG-20261112.md). It becomes an input only as a breaker validated by replay and shadow
// mode; the breaker (breaker.go) now runs in shadow mode and is reported with every answer, not applied.
//
// Two kinds of reader ask. A reconciler (kind "reconcile") also yields to the capture verdict: verifying a sink
// that is behind, has a GAP or whose metrics are stale tells nothing. A collector snapshot (kind "snapshot") does
// not: an initial sync or resync is what ends a GAP or a missing slot, so it is refused only for the budget, the
// controller, a source that fresh capture metrics report down, and another holder's lease.
//
// A holder renews its lease by asking again; a lease not renewed within SourceLeaseTTL lapses, so a holder that
// dies frees the source without a release.
//
// A snapshot goes before the reconciler. The reconciler asks before every chunk and runs passes back to back, so its
// lease never lapsed and an operator re-collection waited behind it without end (MySQL, 3600 s, 6467 chunks). A
// snapshot refused only because a reconciler holds the lease is recorded (snapWaiting); a reconciler ask within
// SnapshotPriorityWindow of that is refused with SNAPSHOT_WAITING, and its own lease ends there: it asks between
// reads on its one source connection, so it is not reading. The snapshot takes the lease at its next ask (it asks
// every second while waiting) and keeps it until its release or lapse.
//
// Audit (format "v": 2 in every SOURCE_PERMIT_* row). Each tenure starts with GRANTED and ends with exactly one of
// RELEASED (the holder released it), REVOKED (SNAPSHOT_WAITING ended a reconciler's lease) or EXPIRED (not renewed
// within the TTL; written at the next ask or release, carrying the true expiry time). Renewals are not journaled
// (every row is an fsync under the controller's lock and the reconciler asks before every read): the ending row
// carries the tenure's renewals and held_ms instead. DENIED is audited when that holder's refusal reason changes.
// Exact per-holder ask, grant, renewal and refusal counts are kept in memory and shown in Status (lost on restart).
// A reconciler refused for another holder's lease (SOURCE_READ_BUSY, SNAPSHOT_WAITING) longer than StarveAfter is
// audited once per episode as STARVED: snapshots go first by design, so this is a signal, not a fairness rule.

// Restart. Lease state is not journaled or replayed, so a restarted controller does not know who held the lease.
// From its start (StartLeaseQuarantine) it refuses every ask with CONTROLLER_STARTING for the longer of its own TTL
// and the TTL the journal last stated (a GRANTED row's lease_ms, or the previous quarantine's, so a process stopped
// inside its quarantine passes the bound on): by then a lease granted or renewed by the previous process has ended,
// as its holder keeps it only until its own lease deadline (the reconciler's gate, the collector's SourceBudget), and
// a collector that is refused its renewals pauses its snapshot. A restart with a shorter TTL thus waits out the
// longer one once. A restart on a new, empty journal knows no previous TTL and waits its own.

// StartLeaseQuarantine refuses every source-read ask from now (the process start) for max(own TTL, previous TTL).
func (c *Controller) StartLeaseQuarantine(now time.Time) {
	c.mu.Lock()
	defer c.mu.Unlock()
	d := c.sourceLeaseTTL()
	if c.previousLeaseTTL > d {
		d = c.previousLeaseTTL
	}
	c.quarantineUntil = now.Add(d)
	c.audit("SOURCE_PERMIT_QUARANTINE", map[string]any{"v": 2, "until_utc": c.quarantineUntil.UnixNano(),
		"lease_ms": d.Milliseconds(), "own_lease_ms": c.sourceLeaseTTL().Milliseconds(),
		"previous_lease_ms": c.previousLeaseTTL.Milliseconds()})
}

// permitStats counts one holder's asks; Denied by refusal reason.
type permitStats struct {
	Kind     string         `json:"kind"`
	Asks     int            `json:"asks"`
	Grants   int            `json:"grants"`
	Renewals int            `json:"renewals"`
	Denied   map[string]int `json:"denied"`
}

// maxPermitHolders bounds the per-holder maps: /source-permit accepts any holder name.
const maxPermitHolders = 32

// SourcePermit grants or renews the source-read lease for holder.
func (c *Controller) SourcePermit(holder, kind string) map[string]any {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := time.Now()
	c.endLapsedLease(now)
	st := c.permitStatsFor(holder, kind)
	st.Asks++
	advisory, _, _, advisoryReason := c.Gov.Current(now)
	reason := c.sourcePermitRefusal(holder, kind, now)
	if reason == "SOURCE_READ_BUSY" && kind == "snapshot" && c.permitKind == "reconcile" {
		c.snapWaiting = now
	}
	if reason == "" && kind == "reconcile" && now.Sub(c.snapWaiting) <= SnapshotPriorityWindow {
		reason = "SNAPSHOT_WAITING"
		if c.permitHolder == holder {
			c.endLease("SOURCE_PERMIT_REVOKED", now, nil)
		}
	}
	out := map[string]any{"allowed": false, "reason": reason, "rate_rows_per_s": 0.0,
		"lease_ms": c.sourceLeaseTTL().Milliseconds(), "governor_mode": advisory, "governor_reason": advisoryReason,
		"breaker": c.breakerStatus()}
	if reason != "" {
		st.Denied[reason]++
		if c.permitDenied == nil {
			c.permitDenied = map[string]string{}
		}
		if c.permitDenied[holder] != reason && (len(c.permitDenied) < maxPermitHolders || c.permitDenied[holder] != "") {
			c.permitDenied[holder] = reason
			c.audit("SOURCE_PERMIT_DENIED", map[string]any{"v": 2, "holder": holder, "kind": kind, "reason": reason})
		}
		if kind == "reconcile" && (reason == "SOURCE_READ_BUSY" || reason == "SNAPSHOT_WAITING") {
			c.noteReconcileWait(holder, now)
		}
		return out
	}
	if c.permitHolder != holder {
		if !c.audit("SOURCE_PERMIT_GRANTED", map[string]any{"v": 2, "holder": holder, "kind": kind, "rate_rows_per_s": c.SourceBudget,
			"lease_ms": c.sourceLeaseTTL().Milliseconds(), "governor_mode": advisory, "breaker": c.breakerStatus()}) {
			out["reason"] = "AUDIT_UNAVAILABLE"
			return out
		}
		c.permitHolder, c.permitSince, c.permitRenewals = holder, now, 0
		st.Grants++
	} else {
		c.permitRenewals++
		st.Renewals++
	}
	c.permitKind = kind
	if kind == "snapshot" {
		c.snapWaiting = time.Time{}
	}
	if kind == "reconcile" {
		c.reconcileWaitingSince, c.starveAudited = time.Time{}, false
	}
	delete(c.permitDenied, holder)
	c.permitUntil = now.Add(c.sourceLeaseTTL())
	out["allowed"], out["reason"], out["rate_rows_per_s"] = true, "GRANTED", c.SourceBudget
	return out
}

// endLapsedLease ends a lease whose TTL passed without a renewal, auditing EXPIRED at its true expiry time.
func (c *Controller) endLapsedLease(now time.Time) {
	if c.permitHolder != "" && now.After(c.permitUntil) {
		c.endLease("SOURCE_PERMIT_EXPIRED", c.permitUntil, map[string]any{"expired_utc": c.permitUntil.UnixNano()})
	}
}

// endLease audits the end of the current tenure (RELEASED, REVOKED or EXPIRED) and clears it.
func (c *Controller) endLease(kind string, at time.Time, extra map[string]any) {
	d := map[string]any{"v": 2, "holder": c.permitHolder, "kind": c.permitKind, "renewals": c.permitRenewals,
		"held_ms": at.Sub(c.permitSince).Milliseconds()}
	for k, v := range extra {
		d[k] = v
	}
	c.audit(kind, d)
	c.permitHolder, c.permitUntil, c.permitSince, c.permitRenewals = "", time.Time{}, time.Time{}, 0
}

func (c *Controller) permitStatsFor(holder, kind string) *permitStats {
	if c.permitStats == nil {
		c.permitStats = map[string]*permitStats{}
	}
	st := c.permitStats[holder]
	if st == nil {
		st = &permitStats{Kind: kind, Denied: map[string]int{}}
		if len(c.permitStats) < maxPermitHolders {
			c.permitStats[holder] = st
		} else {
			key := "(other)"
			if c.permitStats[key] == nil {
				c.permitStats[key] = &permitStats{Kind: "mixed", Denied: map[string]int{}}
			}
			st = c.permitStats[key]
		}
	}
	return st
}

// noteReconcileWait starts or continues a reconciler's wait for another holder's lease, and audits STARVED once
// when it passes StarveAfter.
func (c *Controller) noteReconcileWait(holder string, now time.Time) {
	if c.reconcileWaitingSince.IsZero() {
		c.reconcileWaitingSince = now
	}
	if after := c.starveAfter(); !c.starveAudited && now.Sub(c.reconcileWaitingSince) > after {
		c.starveAudited = true
		c.audit("SOURCE_PERMIT_STARVED", map[string]any{"v": 2, "holder": holder,
			"waited_s": now.Sub(c.reconcileWaitingSince).Seconds(), "starve_after_s": after.Seconds()})
	}
}

func (c *Controller) starveAfter() time.Duration {
	if c.StarveAfter > 0 {
		return c.StarveAfter
	}
	return time.Hour
}

// sourcePermitStatus is the lease block of Status.
func (c *Controller) sourcePermitStatus(now time.Time) map[string]any {
	holders := map[string]permitStats{}
	for h, st := range c.permitStats {
		cp := *st
		cp.Denied = map[string]int{}
		for k, v := range st.Denied {
			cp.Denied[k] = v
		}
		holders[h] = cp
	}
	out := map[string]any{"lease_ms": c.sourceLeaseTTL().Milliseconds(), "holder": nil, "holders": holders,
		"starve_after_s": c.starveAfter().Seconds(), "reconcile_waiting_s": 0.0}
	if c.permitHolder != "" && now.Before(c.permitUntil) {
		out["holder"] = map[string]any{"name": c.permitHolder, "kind": c.permitKind, "renewals": c.permitRenewals,
			"held_ms": now.Sub(c.permitSince).Milliseconds(), "expires_in_ms": c.permitUntil.Sub(now).Milliseconds()}
	}
	if !c.reconcileWaitingSince.IsZero() {
		out["reconcile_waiting_s"] = now.Sub(c.reconcileWaitingSince).Seconds()
	}
	if now.Before(c.quarantineUntil) {
		out["starting_ms"] = c.quarantineUntil.Sub(now).Milliseconds()
	}
	return out
}

// SnapshotPriorityWindow: how long a refused snapshot keeps the reconciler away (a waiting snapshot asks every second).
const SnapshotPriorityWindow = 3 * time.Second

// ReleaseSourcePermit ends holder's lease; another holder's lease is left alone.
func (c *Controller) ReleaseSourcePermit(holder string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	now := time.Now()
	c.endLapsedLease(now)
	if c.permitHolder == holder {
		c.endLease("SOURCE_PERMIT_RELEASED", now, nil)
	}
}

func (c *Controller) sourceLeaseTTL() time.Duration {
	if c.SourceLeaseTTL > 0 {
		return c.SourceLeaseTTL
	}
	return defaultSourceLeaseTTL
}

// defaultSourceLeaseTTL: the TTL without VERDANDI_SOURCE_LEASE_S, and the only one before audit format 2.
const defaultSourceLeaseTTL = 10 * time.Second

// sourcePermitRefusal names why holder may not read the source now, or "".
func (c *Controller) sourcePermitRefusal(holder, kind string, now time.Time) string {
	switch {
	case c.SourceBudget <= 0:
		return "BUDGET_NOT_SET"
	case c.Failed:
		return "CONTROLLER_FAILED"
	case c.Reconciling:
		return "CONTROLLER_RECONCILING"
	case now.Before(c.quarantineUntil):
		return "CONTROLLER_STARTING"
	}
	switch {
	case kind == "snapshot":
		fresh := c.Streaming && !c.Capture.At.IsZero() && now.Sub(c.Capture.At) <= c.CapturePolicy.Stale
		if fresh && !c.Capture.SourceOK {
			return "SOURCE_DOWN"
		}
	case c.Streaming:
		if v := c.captureVerdict(now); v != "" {
			return v
		}
		if !c.Capture.SourceOK {
			return "SOURCE_DOWN"
		}
	case c.Gov.At.IsZero() || now.Sub(c.Gov.At) > 2*time.Second:
		return "METRICS_STALE"
	}
	if c.permitHolder != "" && c.permitHolder != holder && now.Before(c.permitUntil) {
		return "SOURCE_READ_BUSY"
	}
	return ""
}
