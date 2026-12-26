package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"time"
)

// Source-read permit of the reconciler (docs/DIRECTION-CORE-CLAIMS-20261112.md §3, promises 2 and 3). Before each
// read the reconciler holds the controller's source-read lease (verdandi-fanout /source-permit) and reads at no more
// than the rate it grants, capped by VERDANDI_RECONCILE_RATE when that is set. It no longer follows the compute mode
// in /status, which with streaming follows the host and capture state, not the source.
//
// Lease and read time (docs/LEASE-READ-CONTRACT-20261114.md). The controller states its lease TTL in every answer
// (lease_ms). At every grant the reconciler refuses to run (LEASE_TOO_SHORT) unless two statement timeouts plus
// one second fit in the lease: a read is a position statement and a data statement, and a restarted controller may
// state a shorter lease than the one before. Each grant sets leaseUntil from the moment the ask was sent; pacedSource
// cancels a read still running then (reconcile_read_cut_at_lease) and reports one that ended past it. While the reconciler waits for the sink it releases the lease
// (sinkSide.yield) instead of keeping it until it lapses, so a waiting snapshot gets it at its next ask.
//
// Without VERDANDI_CONTROL_URL the reconciler runs alone: VERDANDI_RECONCILE_RATE is then its budget and is required.
// An unbudgeted run needs VERDANDI_ALLOW_UNBUDGETED=1 and is for measurement only (protection plan main).

type permitAnswer struct {
	Allowed bool    `json:"allowed"`
	Reason  string  `json:"reason"`
	Rate    float64 `json:"rate_rows_per_s"`
	LeaseMS int64   `json:"lease_ms"` // the controller's lease TTL; 0: no lease (local budget)
	Mode    string  `json:"governor_mode"`
	Breaker struct {
		Mode       string  `json:"mode"`
		Multiplier float64 `json:"multiplier"`
		Share      float64 `json:"share"`
	} `json:"breaker"`
}

// sourceGate obtains the permit before each read and sets the budget of pace.
type sourceGate struct {
	url, holder string
	local       float64 // VERDANDI_RECONCILE_RATE; 0: none
	pace        *pacedSource
	ask         func() permitAnswer
	sleep       func(time.Duration)
	denied      string  // the refusal last reported, so a wait does not flood the log
	shadow      float64 // the shadow breaker multiplier last reported; recorded, not applied
	timeoutMS   int     // VERDANDI_RECONCILE_TIMEOUT_MS, checked against the lease at every grant
	now         func() time.Time
	leaseUntil  time.Time // the held lease ends no later than this; zero: no lease held
}

// leaseFits: two statement timeouts (position and data statement) plus one second of margin fit in the lease.
func leaseFits(timeoutMS int, leaseMS int64) bool {
	return int64(2*timeoutMS)+leaseMargin.Milliseconds() < leaseMS
}

// newSourceGate fails when the reconciler would read without any budget and no unbudgeted run was asked for.
func newSourceGate(cfg reconcileConfig, pace *pacedSource, holder string) (*sourceGate, error) {
	g := &sourceGate{url: os.Getenv("VERDANDI_CONTROL_URL"), holder: holder, local: cfg.rate, pace: pace, sleep: time.Sleep, shadow: 1,
		timeoutMS: cfg.timeoutMS, now: time.Now}
	pace.leaseEnd = func() time.Time { return g.leaseUntil }
	if g.url == "" && cfg.rate <= 0 && os.Getenv("VERDANDI_ALLOW_UNBUDGETED") != "1" {
		return nil, fmt.Errorf("BUDGET_NOT_SET: set VERDANDI_RECONCILE_RATE or VERDANDI_CONTROL_URL (VERDANDI_ALLOW_UNBUDGETED=1 for measurement only)")
	}
	g.ask = g.askController
	if g.url == "" {
		g.ask = func() permitAnswer { return permitAnswer{Allowed: true, Reason: "LOCAL_BUDGET", Rate: cfg.rate} }
	}
	return g, nil
}

func (g *sourceGate) askController() permitAnswer {
	body, _ := json.Marshal(map[string]string{"holder": g.holder, "kind": "reconcile"})
	r, e := (&http.Client{Timeout: 500 * time.Millisecond}).Post(g.url+"/source-permit", "application/json", bytes.NewReader(body))
	if e != nil {
		return permitAnswer{Reason: "CONTROLLER_UNREACHABLE"}
	}
	defer r.Body.Close()
	var a permitAnswer
	if r.StatusCode != 200 || json.NewDecoder(r.Body).Decode(&a) != nil {
		return permitAnswer{Reason: "CONTROLLER_UNREACHABLE"}
	}
	return a
}

// wait returns once the permit is held, with the granted budget set on pace.
func (g *sourceGate) wait() {
	for {
		asked := g.now()
		a := g.ask()
		if a.Allowed {
			if a.LeaseMS > 0 && !leaseFits(g.timeoutMS, a.LeaseMS) {
				event("reconcile_lease_too_short", map[string]any{"lease_ms": a.LeaseMS, "timeout_ms": g.timeoutMS})
				g.release()
				panic(fmt.Sprintf("LEASE_TOO_SHORT: 2 x VERDANDI_RECONCILE_TIMEOUT_MS (%d) + 1000 ms must be under the lease (%d ms)",
					g.timeoutMS, a.LeaseMS))
			}
			g.leaseUntil = time.Time{}
			if a.LeaseMS > 0 {
				g.leaseUntil = asked.Add(time.Duration(a.LeaseMS) * time.Millisecond)
			}
			rate := a.Rate
			if g.local > 0 && (rate <= 0 || g.local < rate) {
				rate = g.local
			}
			if g.denied != "" || g.pace.rate != rate {
				event("reconcile_permit_granted", map[string]any{"rate": rate, "reason": a.Reason, "governor_mode": a.Mode,
					"after": g.denied})
			}
			if a.Breaker.Mode == "SHADOW" && a.Breaker.Multiplier != g.shadow {
				event("reconcile_breaker_shadow", map[string]any{"multiplier": a.Breaker.Multiplier, "share": a.Breaker.Share,
					"rate": rate, "would_rate": rate * a.Breaker.Multiplier, "applied": false})
				g.shadow = a.Breaker.Multiplier
			}
			g.denied = ""
			g.pace.rate = rate
			return
		}
		g.leaseUntil = time.Time{}
		if a.Reason != g.denied {
			event("reconcile_permit_denied", map[string]any{"reason": a.Reason, "governor_mode": a.Mode})
			g.denied = a.Reason
		}
		g.sleep(time.Second)
	}
}

// release ends the lease at once (best effort; an unrenewed lease lapses anyway).
func (g *sourceGate) release() {
	g.leaseUntil = time.Time{}
	if g.url == "" {
		return
	}
	body, _ := json.Marshal(map[string]string{"holder": g.holder})
	if r, e := (&http.Client{Timeout: 500 * time.Millisecond}).Post(g.url+"/source-permit/release", "application/json",
		bytes.NewReader(body)); e == nil {
		r.Body.Close()
	}
}
