package main

import (
	"testing"
	"time"
)

// Oracle's batch and wait defaults (ledger I-39) and the override rule: an explicit VERDANDI_RECONCILE_WAIT_S wins.
func TestOracleWaitDefaults(t *testing.T) {
	var o oracleSource
	if o.readBatch() != 16 {
		t.Fatalf("readBatch %d", o.readBatch())
	}
	var l waitLimiter = &o
	if l.waitLimit() != 900*time.Second {
		t.Fatalf("waitLimit %s", l.waitLimit())
	}
	t.Setenv("VERDANDI_RECONCILE_WAIT_S", "")
	if envSet("VERDANDI_RECONCILE_WAIT_S") {
		t.Fatal("empty counted as set")
	}
	t.Setenv("VERDANDI_RECONCILE_WAIT_S", "0")
	if envSet("VERDANDI_RECONCILE_WAIT_S") {
		t.Fatal("0 counted as set (reconcileSettings ignores it)")
	}
	t.Setenv("VERDANDI_RECONCILE_WAIT_S", "120")
	if !envSet("VERDANDI_RECONCILE_WAIT_S") || reconcileSettings().wait != 120*time.Second {
		t.Fatal("120 not taken")
	}
}

// A wait of idleSessionReset or more marks the paced source for a new session, whether or not the wait succeeded;
// a shorter one does not.
func TestMarkIdle(t *testing.T) {
	p := paced(&oracleSource{}, 0)
	markIdle(p, waited{ms: (idleSessionReset - time.Second).Milliseconds()})
	if p.broken {
		t.Fatal("short wait marked the session")
	}
	markIdle(p, waited{ms: idleSessionReset.Milliseconds()})
	if !p.broken {
		t.Fatal("long wait did not mark the session")
	}
	markIdle(&oracleSource{}, waited{ms: idleSessionReset.Milliseconds()}) // not paced: nothing to mark
}
