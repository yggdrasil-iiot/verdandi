package control

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func permitted(t *testing.T) *Controller {
	c := streaming(t)
	c.SourceBudget = 3000
	c.UpdateCapture(healthyCapture())
	return c
}

func TestSourcePermitNeedsBudget(t *testing.T) {
	c := streaming(t)
	c.UpdateCapture(healthyCapture())
	if p := c.SourcePermit("r", "reconcile"); p["allowed"] != false || p["reason"] != "BUDGET_NOT_SET" {
		t.Fatal("permit without a budget", p)
	}
}

func TestSourcePermitGrantsBudgetDespiteGovernorLatency(t *testing.T) {
	c := permitted(t)
	now := time.Now()
	c.Gov.Update(metrics(5, 10, 1), now.Add(-time.Minute))
	c.Gov.Update(metrics(30, 10, 2), now) // the one-second p99 above hard: advisory only
	p := c.SourcePermit("reconciler", "reconcile")
	if p["allowed"] != true || p["rate_rows_per_s"] != 3000.0 || p["governor_mode"] != "PAUSED" {
		t.Fatal("permit refused on the advisory Governor mode, or budget not granted", p)
	}
}

func TestSourcePermitRefusals(t *testing.T) {
	cases := []struct {
		name   string
		change func(*Controller)
		reason string
	}{
		{"source down", func(c *Controller) { m := healthyCapture(); m.SourceOK = false; c.UpdateCapture(m) }, "SOURCE_DOWN"},
		{"capture stale", func(c *Controller) { m := healthyCapture(); m.At = time.Now().Add(-time.Hour); c.UpdateCapture(m) }, "CAPTURE_METRICS_STALE"},
		{"gap", func(c *Controller) { m := healthyCapture(); m.Coverage = "GAP"; c.UpdateCapture(m) }, "CAPTURE_GAP"},
		{"wal warning", func(c *Controller) { m := healthyCapture(); m.RetainedWALBytes = 250 << 20; c.UpdateCapture(m) }, "RETAINED_WAL_WARNING"},
		{"failed", func(c *Controller) { c.Failed = true }, "CONTROLLER_FAILED"},
		{"reconciling", func(c *Controller) { c.Reconciling = true }, "CONTROLLER_RECONCILING"},
	}
	for _, k := range cases {
		t.Run(k.name, func(t *testing.T) {
			c := permitted(t)
			k.change(c)
			if p := c.SourcePermit("r", "reconcile"); p["allowed"] != false || p["reason"] != k.reason {
				t.Fatal(p)
			}
		})
	}
}

func TestSourcePermitNotStreamingNeedsFreshMetrics(t *testing.T) {
	c := permitted(t)
	c.Streaming = false
	if p := c.SourcePermit("r", "reconcile"); p["allowed"] != false || p["reason"] != "METRICS_STALE" {
		t.Fatal("permit without fresh metrics", p)
	}
	c.Gov.Update(metrics(5, 10, 1), time.Now())
	if p := c.SourcePermit("r", "reconcile"); p["allowed"] != true {
		t.Fatal(p)
	}
}

func TestSourcePermitOneHolderAndLapse(t *testing.T) {
	c := permitted(t)
	c.SourceLeaseTTL = 50 * time.Millisecond
	if p := c.SourcePermit("snapshot", "reconcile"); p["allowed"] != true {
		t.Fatal(p)
	}
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != false || p["reason"] != "SOURCE_READ_BUSY" {
		t.Fatal("second holder admitted while the lease is held", p)
	}
	if p := c.SourcePermit("snapshot", "reconcile"); p["allowed"] != true {
		t.Fatal("holder could not renew", p)
	}
	time.Sleep(80 * time.Millisecond) // not renewed: the lease lapses without a release
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != true {
		t.Fatal("lapsed lease still held", p)
	}
	c.ReleaseSourcePermit("snapshot") // not the holder: no effect
	if p := c.SourcePermit("snapshot", "reconcile"); p["allowed"] != false {
		t.Fatal("release by a former holder freed another's lease", p)
	}
	c.ReleaseSourcePermit("reconciler")
	if p := c.SourcePermit("snapshot", "reconcile"); p["allowed"] != true {
		t.Fatal("released lease still held", p)
	}
}

func TestSourcePermitAuditsTransitionsOnly(t *testing.T) {
	c := permitted(t)
	for i := 0; i < 5; i++ {
		c.SourcePermit("r", "reconcile") // renewals
	}
	m := healthyCapture()
	m.SourceOK = false
	c.UpdateCapture(m)
	for i := 0; i < 5; i++ {
		c.SourcePermit("r", "reconcile") // a waiting holder
	}
	raw, e := os.ReadFile(c.Log.Name())
	if e != nil {
		t.Fatal(e)
	}
	s := string(raw)
	if n := strings.Count(s, "SOURCE_PERMIT_GRANTED"); n != 1 {
		t.Fatal("grants audited", n)
	}
	if n := strings.Count(s, "SOURCE_PERMIT_DENIED"); n != 1 {
		t.Fatal("refusals audited", n)
	}
}

// A snapshot ends a GAP or a missing slot: capture verdicts do not refuse it; a source reported down does.
func TestSourcePermitSnapshotIgnoresCaptureVerdict(t *testing.T) {
	c := permitted(t)
	m := healthyCapture()
	m.Coverage, m.WALStatus = "GAP", "missing"
	c.UpdateCapture(m)
	if p := c.SourcePermit("r", "reconcile"); p["allowed"] != false {
		t.Fatal("reconciler admitted over a GAP", p)
	}
	if p := c.SourcePermit("s", "snapshot"); p["allowed"] != true {
		t.Fatal("resync snapshot refused by the GAP it would end", p)
	}
	c.ReleaseSourcePermit("s")
	m.SourceOK = false
	c.UpdateCapture(m)
	if p := c.SourcePermit("s", "snapshot"); p["allowed"] != false || p["reason"] != "SOURCE_DOWN" {
		t.Fatal(p)
	}
	c2 := permitted(t)
	c2.Capture = CaptureMetrics{} // no capture metrics yet (before the first start): not a refusal
	if p := c2.SourcePermit("s", "snapshot"); p["allowed"] != true {
		t.Fatal("initial sync refused before capture metrics exist", p)
	}
}

// A snapshot refused because a reconciler holds the lease goes first: the reconciler's next ask is refused and its
// lease ends, the snapshot takes it, and the reconciler reads again once the snapshot is done and the window passed.
func TestSourcePermitSnapshotBeforeReconciler(t *testing.T) {
	c := permitted(t)
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != true {
		t.Fatal(p)
	}
	if p := c.SourcePermit("collector", "snapshot"); p["allowed"] != false || p["reason"] != "SOURCE_READ_BUSY" {
		t.Fatal("snapshot admitted over a held lease", p)
	}
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != false || p["reason"] != "SNAPSHOT_WAITING" {
		t.Fatal("reconciler renewed while a snapshot waits", p)
	}
	if p := c.SourcePermit("collector", "snapshot"); p["allowed"] != true {
		t.Fatal("reconciler's lease not ended for the waiting snapshot", p)
	}
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != false {
		t.Fatal("reconciler admitted during the snapshot", p)
	}
	c.ReleaseSourcePermit("collector")
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != true {
		t.Fatal("reconciler not admitted after the snapshot", p)
	}
}

// The priority lasts SnapshotPriorityWindow after the last refused ask, and only a reconciler's lease gives it: a
// snapshot behind another snapshot, or refused for another reason, does not hold the reconciler back.
func TestSourcePermitSnapshotPriorityScope(t *testing.T) {
	c := permitted(t)
	c.SourcePermit("reconciler", "reconcile")
	c.SourcePermit("collector", "snapshot")
	c.snapWaiting = time.Now().Add(-SnapshotPriorityWindow - time.Second) // the snapshot stopped asking
	if p := c.SourcePermit("reconciler", "reconcile"); p["allowed"] != true {
		t.Fatal("stale snapshot wait still refuses the reconciler", p)
	}
	c.ReleaseSourcePermit("reconciler")

	c2 := permitted(t)
	c2.SourcePermit("s1", "snapshot")
	if p := c2.SourcePermit("s2", "snapshot"); p["reason"] != "SOURCE_READ_BUSY" {
		t.Fatal(p)
	}
	if !c2.snapWaiting.IsZero() {
		t.Fatal("a snapshot behind another snapshot recorded a wait")
	}

	c3 := permitted(t)
	c3.SourcePermit("reconciler", "reconcile")
	m := healthyCapture()
	m.SourceOK = false
	c3.UpdateCapture(m)
	if p := c3.SourcePermit("collector", "snapshot"); p["reason"] != "SOURCE_DOWN" || !c3.snapWaiting.IsZero() {
		t.Fatal("a snapshot refused for the source recorded a wait", p)
	}
}

// permitRows reads the SOURCE_PERMIT_* audit rows.
func permitRows(t *testing.T, c *Controller) []map[string]any {
	raw, e := os.ReadFile(c.Log.Name())
	if e != nil {
		t.Fatal(e)
	}
	var out []map[string]any
	for _, l := range strings.Split(strings.TrimSpace(string(raw)), "\n") {
		var r map[string]any
		if e := json.Unmarshal([]byte(l), &r); e != nil {
			t.Fatal(e)
		}
		if strings.HasPrefix(r["type"].(string), "SOURCE_PERMIT") {
			out = append(out, r)
		}
	}
	return out
}

func permitTypes(rows []map[string]any) []string {
	var out []string
	for _, r := range rows {
		out = append(out, strings.TrimPrefix(r["type"].(string), "SOURCE_PERMIT_"))
	}
	return out
}

// Every tenure ends with exactly one row: EXPIRED (at its true expiry, written at the next ask or release),
// RELEASED or REVOKED, with its renewals; a release after the lapse is not a RELEASED.
func TestSourcePermitTenureEnds(t *testing.T) {
	c := permitted(t)
	c.SourceLeaseTTL = 50 * time.Millisecond
	c.SourcePermit("a", "snapshot")
	c.SourcePermit("a", "snapshot") // renewal
	time.Sleep(80 * time.Millisecond)
	c.ReleaseSourcePermit("a") // after the lapse
	c.SourcePermit("b", "reconcile")
	c.ReleaseSourcePermit("b")
	c.SourceLeaseTTL = time.Second
	c.SourcePermit("r", "reconcile")
	c.SourcePermit("s", "snapshot")  // busy: a snapshot waits
	c.SourcePermit("r", "reconcile") // SNAPSHOT_WAITING ends r's lease
	rows := permitRows(t, c)
	got := strings.Join(permitTypes(rows), ",")
	want := "GRANTED,EXPIRED,GRANTED,RELEASED,GRANTED,DENIED,REVOKED,DENIED"
	if got != want {
		t.Fatal(got)
	}
	for _, r := range rows {
		if d := r["data"].(map[string]any); d["v"] != float64(2) {
			t.Fatal("row without format 2", r)
		}
	}
	exp := rows[1]["data"].(map[string]any)
	if exp["holder"] != "a" || exp["renewals"] != float64(1) || exp["expired_utc"].(float64) >= rows[1]["utc"].(float64) {
		t.Fatal("expiry row", rows[1])
	}
	if h := exp["held_ms"].(float64); h < 40 || h > 70 {
		t.Fatal("held_ms is not grant to expiry", h)
	}
}

// Refusals are audited per holder: two waiting holders with the same reason each get a row.
func TestSourcePermitDeniedPerHolder(t *testing.T) {
	c := permitted(t)
	c.SourcePermit("s1", "snapshot")
	for i := 0; i < 3; i++ {
		c.SourcePermit("s2", "snapshot")
		c.SourcePermit("r", "reconcile")
	}
	if n := strings.Count(strings.Join(permitTypes(permitRows(t, c)), ","), "DENIED"); n != 2 {
		t.Fatal("denials audited", n)
	}
}

// Status shows the lease, exact per-holder counts and the reconciler's wait.
func TestSourcePermitStatusCounts(t *testing.T) {
	c := permitted(t)
	c.SourcePermit("s", "snapshot")
	c.SourcePermit("s", "snapshot")
	for i := 0; i < 4; i++ {
		c.SourcePermit("r", "reconcile")
		time.Sleep(5 * time.Millisecond)
	}
	sp := c.Status()["source_permit"].(map[string]any)
	h := sp["holders"].(map[string]permitStats)
	if h["s"].Asks != 2 || h["s"].Grants != 1 || h["s"].Renewals != 1 {
		t.Fatal(h["s"])
	}
	if h["r"].Asks != 4 || h["r"].Denied["SOURCE_READ_BUSY"] != 4 || h["r"].Grants != 0 {
		t.Fatal(h["r"])
	}
	if sp["holder"].(map[string]any)["name"] != "s" || sp["reconcile_waiting_s"].(float64) <= 0 {
		t.Fatal(sp)
	}
}

// A reconciler kept out by other holders' leases past StarveAfter is audited STARVED once per episode; its
// next grant ends the episode.
func TestSourcePermitStarved(t *testing.T) {
	c := permitted(t)
	c.StarveAfter = 30 * time.Millisecond
	c.SourcePermit("s", "snapshot")
	c.SourcePermit("r", "reconcile")
	time.Sleep(50 * time.Millisecond)
	c.SourcePermit("r", "reconcile")
	c.SourcePermit("r", "reconcile")
	c.ReleaseSourcePermit("s")
	if p := c.SourcePermit("r", "reconcile"); p["allowed"] != true {
		t.Fatal(p)
	}
	if c.Status()["source_permit"].(map[string]any)["reconcile_waiting_s"].(float64) != 0 {
		t.Fatal("wait not cleared by the grant")
	}
	if n := strings.Count(strings.Join(permitTypes(permitRows(t, c)), ","), "STARVED"); n != 1 {
		t.Fatal("starved rows", n)
	}
}

// A restarted controller does not know who held the lease: for one TTL from its start every ask is refused.
func TestSourcePermitQuarantineAfterStart(t *testing.T) {
	c := permitted(t)
	c.SourceLeaseTTL = 60 * time.Millisecond
	c.StartLeaseQuarantine(time.Now())
	for _, k := range []string{"snapshot", "reconcile"} {
		if p := c.SourcePermit("h-"+k, k); p["allowed"] != false || p["reason"] != "CONTROLLER_STARTING" {
			t.Fatal(k, p)
		}
	}
	if c.Status()["source_permit"].(map[string]any)["starting_ms"] == nil {
		t.Fatal("status does not show the quarantine")
	}
	time.Sleep(80 * time.Millisecond)
	if p := c.SourcePermit("h-snapshot", "snapshot"); p["allowed"] != true {
		t.Fatal("refused after the quarantine", p)
	}
	if got := strings.Join(permitTypes(permitRows(t, c)), ","); got != "QUARANTINE,DENIED,DENIED,GRANTED" {
		t.Fatal(got)
	}
}

// A restart with a shorter TTL quarantines for the TTL the journal last stated (a lease granted or renewed before the
// restart may run that long), passes that bound on when it is stopped inside its quarantine, and a format 1 grant
// (no lease_ms) counts as the fixed default.
func TestSourcePermitQuarantineCoversPreviousTTL(t *testing.T) {
	path := filepath.Join(t.TempDir(), "audit.jsonl")
	cap := Resources{768, 800, 4096, 3}
	a, e := New(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	a.Streaming, a.CapturePolicy, a.StartInterval, a.SourceBudget = true, DefaultCapturePolicy, 0, 3000
	a.UpdateCapture(healthyCapture())
	a.SourceLeaseTTL = 10 * time.Second
	if p := a.SourcePermit("snap", "snapshot"); p["allowed"] != true {
		t.Fatal(p)
	}
	a.Close()
	start := func(ttl time.Duration) (*Controller, time.Duration) {
		c, e := NewRecover(path, cap, nil)
		if e != nil {
			t.Fatal(e)
		}
		c.SourceLeaseTTL = ttl
		now := time.Now()
		c.StartLeaseQuarantine(now)
		c.Close()
		return c, c.quarantineUntil.Sub(now)
	}
	b, d := start(5 * time.Second) // 10 s -> 5 s
	if d != 10*time.Second {
		t.Fatal("quarantine shorter than the previous lease", d)
	}
	rows := permitRows(t, b)
	q := rows[len(rows)-1]["data"].(map[string]any)
	if q["lease_ms"] != 10000.0 || q["own_lease_ms"] != 5000.0 || q["previous_lease_ms"] != 10000.0 {
		t.Fatal(q)
	}
	if _, d = start(5 * time.Second); d != 10*time.Second { // stopped inside that quarantine
		t.Fatal("bound not passed on", d)
	}
	if _, d = start(20 * time.Second); d != 20*time.Second { // a longer own TTL
		t.Fatal(d)
	}
	c, e := NewRecover(path, cap, nil)
	if e != nil {
		t.Fatal(e)
	}
	c.audit("SOURCE_PERMIT_GRANTED", map[string]any{"holder": "old"}) // format 1
	c.Close()
	if _, d = start(5 * time.Second); d != defaultSourceLeaseTTL {
		t.Fatal("format 1 grant", d)
	}
}
