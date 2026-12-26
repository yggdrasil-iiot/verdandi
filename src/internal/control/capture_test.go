package control

import (
	"path/filepath"
	"testing"
	"time"
)

func streaming(t *testing.T) *Controller {
	c, e := New(filepath.Join(t.TempDir(), "audit.jsonl"), Resources{768, 800, 4096, 3}, map[string]Limit{"windows/db-a": {Hard: 25, Warn: 17, Scheduled: 40}})
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(c.Close)
	c.Streaming, c.CapturePolicy, c.StartInterval = true, DefaultCapturePolicy, 0
	return c
}

func metrics(p99, cpu float64, window float64) Metrics {
	return Metrics{Stats: map[string]Stat{"windows/db-a": {N: 20, TPS: 20, P99: &p99, Scheduled: &p99}}, DiskFreeMiB: 100000,
		WindowEnd: window, HostCPU: cpu, HostMemory: 50}
}

func healthyCapture() CaptureMetrics {
	return CaptureMetrics{SourceOK: true, SinkOK: true, WALStatus: "reserved", Coverage: "INITIAL_SNAPSHOT",
		RetainedWALBytes: 10 << 20, WALCapBytes: 256 << 20, At: time.Now()}
}

func admit(c *Controller, id string) Decision {
	return c.Admit(Request{ID: id, Role: "compute", Resources: Resources{192, 400, 2048, 1}})
}

func TestSourceLatencyKeepsCaptureAndConsumers(t *testing.T) {
	c := streaming(t)
	c.UpdateCapture(healthyCapture())
	now := time.Now()
	c.Gov.Update(metrics(5, 10, 1), now.Add(-time.Minute))
	c.Gov.Update(metrics(30, 10, 2), now) // p99 above the hard limit: source unhealthy
	if src, _, _, r := c.Gov.Current(now); src != "PAUSED" || r != "SOURCE_UNHEALTHY" {
		t.Fatal("source not graded unhealthy", src, r)
	}
	mode, capture, _, reason := c.current(now)
	if capture != "NORMAL" || mode != "NORMAL" {
		t.Fatal("streaming capture or consumers paused by source latency", mode, capture, reason)
	}
	if d := admit(c, "a"); d.Outcome != "ADMITTED" {
		t.Fatal(d)
	}
	if c.Credit("source")["allowed"] != false {
		t.Fatal("heavy source read granted while the source is unhealthy")
	}
}

func TestConsumersYieldToHostAndCapture(t *testing.T) {
	cases := []struct {
		name   string
		cpu    float64
		change func(*CaptureMetrics)
		reason string
	}{
		{"host", 95, func(*CaptureMetrics) {}, "HOST_PRESSURE"},
		{"retained", 10, func(m *CaptureMetrics) { m.RetainedWALBytes = 128 << 20 }, "RETAINED_WAL_WARNING"},
		{"gap", 10, func(m *CaptureMetrics) { m.Coverage = "GAP" }, "CAPTURE_GAP"},
		{"lost", 10, func(m *CaptureMetrics) { m.WALStatus = "lost" }, "CAPTURE_GAP"},
		{"behind", 10, func(m *CaptureMetrics) { m.SinkLagBytes = 64 << 20 }, "CAPTURE_BEHIND"},
		{"stale", 10, func(m *CaptureMetrics) { m.At = time.Now().Add(-time.Minute) }, "CAPTURE_METRICS_STALE"},
	}
	for _, k := range cases {
		c := streaming(t)
		m := healthyCapture()
		k.change(&m)
		c.UpdateCapture(m)
		now := time.Now()
		c.Gov.Update(metrics(5, 10, 1), now.Add(-time.Minute))
		c.Gov.Update(metrics(5, k.cpu, 2), now)
		mode, capture, _, reason := c.current(now)
		if capture != "NORMAL" || mode != "PAUSED" || reason != k.reason {
			t.Fatal(k.name, mode, capture, reason)
		}
		if d := admit(c, k.name); d.Outcome != "REJECTED" || d.Reason != k.reason {
			t.Fatal(k.name, d)
		}
	}
}

func TestSourceDownLeavesRetainedCopiesUsable(t *testing.T) {
	c := streaming(t)
	m := healthyCapture()
	m.SourceOK, m.Error = false, "connection refused"
	c.UpdateCapture(m)
	now := time.Now()
	c.Gov.Update(metrics(5, 10, 1), now.Add(-time.Minute))
	c.Gov.Update(Metrics{DiskFreeMiB: 100000, WindowEnd: 2, HostCPU: 10, HostMemory: 50}, now) // no source probes at all
	if d := admit(c, "offline"); d.Outcome != "ADMITTED" {
		t.Fatal(d)
	}
}

func TestWithoutStreamingPolicyUnchanged(t *testing.T) {
	c := streaming(t)
	c.Streaming = false
	now := time.Now()
	c.Gov.Update(metrics(5, 10, 1), now.Add(-time.Minute))
	c.Gov.Update(metrics(30, 10, 2), now)
	if mode, capture, _, _ := c.current(now); mode != "PAUSED" || capture != "PAUSED" {
		t.Fatal("legacy policy changed", mode, capture)
	}
}

func TestUnexpectedSlots(t *testing.T) {
	verdandi := Slot{Name: "vs", Type: "logical", Plugin: "pgoutput", Database: "verdandimes"}
	known, e := ParseKnownSlots("standby1:physical, cdc_other:logical:pgoutput:erp")
	if e != nil {
		t.Fatal(e)
	}
	expected := append([]Slot{verdandi}, known...)
	all := []Slot{
		{Name: "vs", Type: "logical", Plugin: "pgoutput", Database: "verdandimes", Active: true, User: "verdandi_capture"},
		{Name: "standby1", Type: "physical", Active: true, User: "repl"},
		{Name: "cdc_other", Type: "logical", Plugin: "pgoutput", Database: "erp"},
		{Name: "probe", Type: "logical", Plugin: "test_decoding", Database: "verdandimes"},
	}
	if got := UnexpectedSlots(all, expected); len(got) != 1 || got[0].Name != "probe" {
		t.Fatal("foreign slot", got)
	}
	if got := UnexpectedSlots(all, []Slot{verdandi}); len(got) != 3 || got[0].Name != "standby1" {
		t.Fatal("undeclared source slot", got)
	}
	for _, s := range []Slot{
		{Name: "vs", Type: "logical", Plugin: "test_decoding", Database: "verdandimes"},       // Verdandi's name, another output plugin
		{Name: "vs", Type: "logical", Plugin: "pgoutput", Database: "postgres"},            // Verdandi's name, another database
		{Name: "standby1", Type: "logical", Plugin: "test_decoding", Database: "verdandimes"}, // a declared name, recreated
		{Name: "cdc_other", Type: "logical", Plugin: "wal2json", Database: "erp"},          // a declared name, another output plugin
	} {
		if got := UnexpectedSlots([]Slot{s}, expected); len(got) != 1 {
			t.Fatal("slot reusing an expected name", s, got)
		}
	}
	for _, bad := range []string{"standby1", "x:logical", "x:logical:pgoutput", "x:physical:pgoutput"} {
		if _, e := ParseKnownSlots(bad); e == nil {
			t.Fatal("accepted", bad)
		}
	}
}

func TestUnexpectedSlotsAuditedNotPaused(t *testing.T) {
	c := streaming(t)
	probe := Slot{Name: "probe", Type: "logical", Plugin: "test_decoding", Database: "verdandimes"}
	steps := []struct {
		checked bool
		slots   []Slot
		want    uint64 // UNEXPECTED_SLOTS_CHANGED events so far
	}{
		{true, nil, 0},
		{true, []Slot{probe}, 1},
		{true, []Slot{probe}, 1},
		{false, nil, 1}, // the slots could not be read: the last known set stays
		{true, nil, 2},
	}
	c.UpdateCapture(healthyCapture()) // the verdict's own first change is audited apart
	start := c.seq
	for i, k := range steps {
		m := healthyCapture()
		m.SlotsChecked, m.UnexpectedSlots = k.checked, k.slots
		c.UpdateCapture(m)
		if c.seq-start != k.want {
			t.Fatal(i, "audited", c.seq-start, "want", k.want)
		}
		if i == 3 && len(c.Capture.UnexpectedSlots) != 1 {
			t.Fatal("last known set dropped", c.Capture.UnexpectedSlots)
		}
		if v := c.captureVerdict(time.Now()); v != "" {
			t.Fatal(i, "verdict changed by a slot", v)
		}
	}
}
