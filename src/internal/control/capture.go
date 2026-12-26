package control

import (
	"fmt"
	"slices"
	"strings"
	"time"
)

// Log-based capture policy (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.5).
//
// With Streaming set, the collector streams from its replication slot whatever the source latency: pausing a
// log-based collector only grows the WAL the source retains. Consumers read retained copies and never the
// source, so their mode follows the host and the capture state alone; under host pressure, a capture that
// falls behind, a GAP or retained WAL at the warning level they are the ones paused. Heavy source reads (the
// initial sync and resync snapshots) still need Credit("source"), granted only while the source is healthy.

// CaptureMetrics is one sample of the collector's state, read by the controller from the source's
// replication slot and from the retained sink.
type CaptureMetrics struct {
	SourceOK         bool   `json:"source_ok"`
	SlotLagBytes     int64  `json:"slot_lag_bytes"`     // source WAL head - slot confirmed_flush_lsn
	SinkLagBytes     int64  `json:"sink_lag_bytes"`     // source WAL head - position committed in the sink
	RetainedWALBytes int64  `json:"retained_wal_bytes"` // source WAL head - slot restart_lsn
	WALCapBytes      int64  `json:"wal_cap_bytes"`      // max_slot_wal_keep_size
	WALStatus        string `json:"wal_status"`
	Conflicting      bool   `json:"conflicting"`
	SinkOK           bool   `json:"sink_ok"`
	SinkPosition     string `json:"sink_position"` // last position persisted in the sink
	Coverage         string `json:"coverage"`      // latest sink coverage record
	SinkCommitAgeMS  int64  `json:"sink_commit_age_ms"`
	SlotsChecked     bool   `json:"slots_checked"`
	UnexpectedSlots  []Slot `json:"unexpected_slots"` // see UnexpectedSlots
	Error            string `json:"error,omitempty"`
	At               time.Time

	// MySQL source (src/capture_metrics_mysql.go): source GTID head - transaction committed in the sink.
	SinkLagTxns int64 `json:"sink_lag_txns,omitempty"`
	// Oracle source (src/capture_metrics_oracle.go): current SCN - the collector's restart SCN in the sink.
	SinkLagSCN int64 `json:"sink_lag_scn,omitempty"`
}

// Slot is one replication slot on the source, with the user of the session holding it ("" when inactive).
type Slot struct {
	Name     string `json:"name"`
	Type     string `json:"type"`
	Plugin   string `json:"plugin"`
	Database string `json:"database"`
	Active   bool   `json:"active"`
	User     string `json:"user"`
}

// UnexpectedSlots picks the source's slots the Governor reports (vertical-slice result §7.4): every slot that
// matches no expected slot in name, type, output plugin and database. The expected slots are Verdandi's own (a
// logical pgoutput slot in the source database) and those the source's DBA has declared, such as a standby's
// physical slot. The collector account's REPLICATION attribute lets it create and drop any slot with any output
// plugin, so a slot that only reuses an expected name is reported too; table grants do not bound what such a
// slot reads.
func UnexpectedSlots(all, expected []Slot) []Slot {
	var out []Slot
	for _, s := range all {
		if !slices.ContainsFunc(expected, func(e Slot) bool {
			return e.Name == s.Name && e.Type == s.Type && e.Plugin == s.Plugin && e.Database == s.Database
		}) {
			out = append(out, s)
		}
	}
	return out
}

// ParseKnownSlots reads the declared slots, comma-separated: name:physical, or name:logical:plugin:database.
func ParseKnownSlots(v string) ([]Slot, error) {
	var out []Slot
	for _, d := range strings.Split(v, ",") {
		if d = strings.TrimSpace(d); d == "" {
			continue
		}
		f := strings.Split(d, ":")
		switch {
		case len(f) == 2 && f[1] == "physical":
			out = append(out, Slot{Name: f[0], Type: "physical"})
		case len(f) == 4 && f[1] == "logical" && f[2] != "" && f[3] != "":
			out = append(out, Slot{Name: f[0], Type: "logical", Plugin: f[2], Database: f[3]})
		default:
			return nil, fmt.Errorf("known slot %q: want name:physical or name:logical:plugin:database", d)
		}
	}
	return out, nil
}

func slotKeys(slots []Slot) string {
	k := make([]string, len(slots))
	for i, s := range slots {
		k[i] = s.Name + "/" + s.Type + "/" + s.Plugin + "/" + s.Database
	}
	slices.Sort(k)
	return strings.Join(k, ",")
}

// CapturePolicy holds the thresholds; RetainedWarn is a share of WALCapBytes (owner decision: 50%).
type CapturePolicy struct {
	RetainedWarn float64
	SinkLagBytes int64
	Stale        time.Duration
}

var DefaultCapturePolicy = CapturePolicy{RetainedWarn: .5, SinkLagBytes: 64 << 20, Stale: 5 * time.Second}

// UpdateCapture records a sample; a change of the capture verdict and of the unexpected slots is audited. An
// unexpected slot is reported only: it does not change the verdict, since pausing consumers does not remove it.
func (c *Controller) UpdateCapture(m CaptureMetrics) {
	c.mu.Lock()
	defer c.mu.Unlock()
	before := c.captureVerdict(time.Now())
	if !m.SlotsChecked {
		m.UnexpectedSlots = c.Capture.UnexpectedSlots // keep the last known set while the slots cannot be read
	} else if prev := c.Capture.UnexpectedSlots; slotKeys(m.UnexpectedSlots) != slotKeys(prev) {
		c.audit("UNEXPECTED_SLOTS_CHANGED", map[string]any{"slots": m.UnexpectedSlots, "previous": prev})
	}
	c.Capture = m
	after := c.captureVerdict(time.Now())
	if before != after {
		c.audit("CAPTURE_STATE_CHANGED", map[string]any{"verdict": after, "previous": before, "metrics": m})
	}
}

// captureVerdict names why consumers must yield to capture, or "" when they need not.
func (c *Controller) captureVerdict(now time.Time) string {
	m, p := c.Capture, c.CapturePolicy
	switch {
	case !c.Streaming:
		return ""
	case m.At.IsZero() || now.Sub(m.At) > p.Stale || !m.SinkOK:
		return "CAPTURE_METRICS_STALE"
	case !m.SourceOK:
		// The source is down: nothing streams and nothing more is retained on it, so retained copies stay usable.
		return ""
	case m.WALCapBytes > 0 && float64(m.RetainedWALBytes) >= p.RetainedWarn*float64(m.WALCapBytes):
		return "RETAINED_WAL_WARNING"
	case m.WALStatus == "lost" || m.WALStatus == "missing" || m.Conflicting || m.Coverage == "GAP":
		return "CAPTURE_GAP"
	case m.SinkLagBytes >= p.SinkLagBytes:
		return "CAPTURE_BEHIND"
	}
	return ""
}

// current is the controller's view of the Governor: unchanged without Streaming; with it, capture keeps
// streaming and the compute mode follows the host and the capture verdict instead of the source probes.
func (c *Controller) current(now time.Time) (string, string, string, string) {
	mode, capture, compact, reason := c.Gov.Current(now)
	if !c.Streaming {
		return mode, capture, compact, reason
	}
	capture = "NORMAL"
	if c.Gov.At.IsZero() || now.Sub(c.Gov.At) > 2*time.Second {
		mode, reason = "PAUSED", "METRICS_STALE"
	} else {
		mode, reason = c.Gov.Host, c.Gov.HostReason
	}
	if v := c.captureVerdict(now); v != "" {
		mode, reason = "PAUSED", v
	}
	compact = mode
	return mode, capture, compact, reason
}

func (c *Controller) captureStatus() map[string]any {
	if !c.Streaming {
		return nil
	}
	m := c.Capture
	v := c.captureVerdict(time.Now())
	color := "GREEN"
	if v != "" {
		color = "RED"
	}
	src, _, _, srcReason := c.Gov.Current(time.Now())
	return map[string]any{"verdict": v, "color": color, "metrics": m, "age_ms": time.Since(m.At).Milliseconds(),
		"source_mode": src, "source_reason": srcReason,
		"retained_warn_bytes": int64(c.CapturePolicy.RetainedWarn * float64(m.WALCapBytes)),
		"unexpected_slots":    m.UnexpectedSlots,
		"summary":             fmt.Sprintf("slot lag %d B, sink lag %d B, retained %d/%d B, %s", m.SlotLagBytes, m.SinkLagBytes, m.RetainedWALBytes, m.WALCapBytes, m.WALStatus)}
}

// RetainedPosition is the last source position persisted in the sink, from the capture metrics ("" if unknown).
// It stays known while the source is down, as long as the sink answers.
func (c *Controller) RetainedPosition() string {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.Streaming || !c.Capture.SinkOK {
		return ""
	}
	return c.Capture.SinkPosition
}

// Refuse journals and counts a rejection decided outside Admit, such as a freshness check.
func (c *Controller) Refuse(d Decision) Decision {
	c.mu.Lock()
	defer c.mu.Unlock()
	d.Outcome = "REJECTED"
	if !c.audit("ADMISSION_REJECTED", d) {
		d.Reason = "AUDIT_UNAVAILABLE"
	}
	c.LastDecision = &d
	c.LastReject = &d
	c.Rejected++
	return d
}
