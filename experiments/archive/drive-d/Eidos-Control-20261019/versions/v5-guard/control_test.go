package control

import (
	"encoding/json"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

func healthy(c *Controller) {
	c.mu.Lock()
	c.Gov.At = time.Now()
	c.Gov.HealthySince = time.Now().Add(-10 * time.Second)
	c.Gov.Mode = "NORMAL"
	c.Gov.Capture = "NORMAL"
	c.Gov.Compact = "NORMAL"
	c.StartInterval = 0
	c.mu.Unlock()
}
func TestAtomicConcurrentAdmissionAndJournal(t *testing.T) {
	p := filepath.Join(t.TempDir(), "audit.jsonl")
	c, e := New(p, Resources{384, 800, 4096, 2}, nil)
	if e != nil {
		t.Fatal(e)
	}
	healthy(c)
	var wg sync.WaitGroup
	for i := 0; i < 50; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			c.Admit(Request{ID: time.Unix(int64(i), 0).String(), Role: "compute", Resources: Resources{192, 400, 2048, 1}})
		}(i)
	}
	wg.Wait()
	if c.Admitted != 2 || c.Rejected != 48 || c.Used.MemoryMiB != 384 {
		t.Fatal(c.Status())
	}
	for id := range c.Active {
		if !c.Release(id) {
			t.Fatal("release")
		}
	}
	if c.Used != (Resources{}) {
		t.Fatal(c.Used)
	}
	c.Close()
	if _, e = New(p, Resources{384, 800, 4096, 2}, nil); e == nil {
		t.Fatal("must require reconciliation on restart")
	}
	b, _ := os.ReadFile(p)
	for _, l := range bytesLines(b) {
		var v map[string]any
		if json.Unmarshal(l, &v) != nil {
			t.Fatal("audit corrupt")
		}
	}
}
func bytesLines(b []byte) [][]byte {
	var ans [][]byte
	start := 0
	for i, v := range b {
		if v == '\n' {
			ans = append(ans, b[start:i])
			start = i + 1
		}
	}
	return ans
}
func TestFencingAndValidation(t *testing.T) {
	c, e := New(filepath.Join(t.TempDir(), "a"), Resources{384, 800, 4096, 2}, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	healthy(c)
	r := Request{"a", "compute", Resources{192, 400, 2048, 1}}
	if c.Admit(r).Outcome != "ADMITTED" || c.Admit(r).Reason != "IDEMPOTENT" || c.Used.MemoryMiB != 192 {
		t.Fatal("idempotency")
	}
	r.Resources.MemoryMiB = 96
	if c.Admit(r).Reason != "ID_CONFLICT" {
		t.Fatal("conflict")
	}
	if c.Admit(Request{"bad", "compute", Resources{-1, 0, 0, 0}}).Reason != "INVALID_REQUEST" {
		t.Fatal("negative")
	}
	c.Gov.At = time.Now().Add(-3 * time.Second)
	if c.Admit(Request{"new", "compute", Resources{96, 200, 0, 1}}).Reason != "METRICS_STALE" {
		t.Fatal("lease")
	}
	if c.Status()["operating_color"] != "RED" {
		t.Fatal("red")
	}
}
func TestGovernorLatencyRecoveryAndCheckpoint(t *testing.T) {
	v := 5.
	g := Governor{Limits: map[string]Limit{"windows/db-a": {10, 7, 15}}, HealthySince: time.Now().Add(-10 * time.Second)}
	now := time.Now()
	m := Metrics{Stats: map[string]Stat{"windows/db-a": {N: 20, TPS: 20, P99: &v, Scheduled: &v}}, DiskFreeMiB: 10000, WindowEnd: 1}
	g.Update(m, now)
	if g.Mode != "NORMAL" {
		t.Fatal(g)
	}
	m.Checkpoint = true
	m.WindowEnd++
	g.Update(m, now)
	if g.Compact != "PAUSED" || g.Capture != "NORMAL" {
		t.Fatal(g)
	}
	v = 16.
	m.WindowEnd++
	g.Update(m, now)
	if g.Mode != "PAUSED" {
		t.Fatal(g)
	}
	v = 5.
	m.WindowEnd++
	g.Update(m, now.Add(time.Second))
	if g.Mode != "PAUSED" {
		t.Fatal("hysteresis")
	}
	m.WindowEnd++
	g.Update(m, now.Add(11*time.Second))
	if g.Mode != "NORMAL" {
		t.Fatal(g)
	}
	if a, _, _, _ := g.Current(now.Add(14 * time.Second)); a != "PAUSED" {
		t.Fatal("ttl")
	}
}

func TestPausedAvailabilityIsZero(t *testing.T) {
	c, e := New(filepath.Join(t.TempDir(), "a"), Resources{768, 800, 4096, 2}, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	if c.Status()["estimated_additional_join"] != 0 {
		t.Fatal(c.Status())
	}
}

func TestSharedCreditsAndAuditFailure(t *testing.T) {
	c, e := New(filepath.Join(t.TempDir(), "a"), Resources{768, 800, 4096, 2}, nil)
	if e != nil {
		t.Fatal(e)
	}
	healthy(c)
	c.StartInterval = time.Second
	if c.Credit("startup")["allowed"] != true || c.Credit("startup")["allowed"] != false {
		t.Fatal("start credit")
	}
	if c.Credit("source")["allowed"] != true || c.Credit("source")["allowed"] != false {
		t.Fatal("source credit")
	}
	c.Log.Close()
	c.lastSource = time.Time{}
	if c.Credit("source")["allowed"] != false {
		t.Fatal("audit fail closed")
	}
	a, _, _, reason := c.Modes()
	if a != "PAUSED" || reason != "AUDIT_UNAVAILABLE" {
		t.Fatal(a, reason)
	}
}

func TestSnapshotAndLatestDecision(t *testing.T) {
	c, e := New(filepath.Join(t.TempDir(), "a"), Resources{384, 800, 4096, 2}, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	healthy(c)
	before := c.Status()["active"].(map[string]Request)
	c.Admit(Request{"big", "compute", Resources{999, 400, 2048, 1}})
	if c.Status()["request_color"] != "RED" {
		t.Fatal("red missing")
	}
	c.Admit(Request{"a", "compute", Resources{192, 400, 2048, 1}})
	if len(before) != 0 {
		t.Fatal("mutable status snapshot")
	}
	if c.Status()["request_color"] != "GREEN" {
		t.Fatal("last success must clear request red")
	}
}

func TestHeadroomStopsBeforeHardAndWarningSlowsSource(t *testing.T) {
	c, e := New(filepath.Join(t.TempDir(), "guard"), Resources{768, 800, 4096, 1}, map[string]Limit{"windows/db-a": {10, 7, 15}})
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	now := time.Now()
	v := 7.5
	c.Gov.HealthySince = now.Add(-time.Minute)
	m := Metrics{Stats: map[string]Stat{"windows/db-a": {N: 20, TPS: 20, P99: &v, Scheduled: &v}}, DiskFreeMiB: 10000, WindowEnd: 1}
	c.Gov.Update(m, now)
	if c.Gov.Mode != "DEGRADED" || c.Gov.Capture != "DEGRADED" || c.Gov.Compact != "PAUSED" {
		t.Fatal(c.Gov)
	}
	c.lastSource = now.Add(-500 * time.Millisecond)
	if c.Credit("source")["allowed"] != false {
		t.Fatal("warning must enforce slower credits")
	}
	if c.Admit(Request{"x", "compute", Resources{192, 400, 2048, 1}}).Outcome != "REJECTED" {
		t.Fatal("warning admission")
	}
	v = 8.6
	m.WindowEnd++
	c.Gov.Update(m, now)
	if v >= 10 || c.Gov.Mode != "PAUSED" || c.Gov.Reason != "HEADROOM_EXHAUSTED" {
		t.Fatal(c.Gov)
	}
	if c.Credit("source")["allowed"] != false {
		t.Fatal("preemptive source stop")
	}
	v = 5
	m.Stats["windows/db-a"] = Stat{N: 20, TPS: 18, P99: &v, Scheduled: &v}
	m.WindowEnd++
	c.Gov.Update(m, now)
	if c.Gov.Mode != "PAUSED" {
		t.Fatal("rate gate missing")
	}
}
