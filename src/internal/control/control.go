package control

import (
	"encoding/json"
	"fmt"
	"os"
	"sync"
	"time"
)

type Resources struct {
	MemoryMiB int `json:"memory_mib"`
	CPUMilli  int `json:"cpu_milli"`
	SpillMiB  int `json:"spill_mib"`
	Slots     int `json:"slots"`
}

func (a Resources) Add(b Resources) Resources {
	return Resources{a.MemoryMiB + b.MemoryMiB, a.CPUMilli + b.CPUMilli, a.SpillMiB + b.SpillMiB, a.Slots + b.Slots}
}
func (a Resources) Sub(b Resources) Resources {
	return Resources{a.MemoryMiB - b.MemoryMiB, a.CPUMilli - b.CPUMilli, a.SpillMiB - b.SpillMiB, a.Slots - b.Slots}
}
func (a Resources) Valid() bool {
	return a.MemoryMiB > 0 && a.CPUMilli > 0 && a.SpillMiB >= 0 && a.Slots >= 0
}
func (a Resources) Fits(b Resources) bool {
	return a.MemoryMiB <= b.MemoryMiB && a.CPUMilli <= b.CPUMilli && a.SpillMiB <= b.SpillMiB && a.Slots <= b.Slots
}
func bottleneck(r, a Resources) string {
	if r.MemoryMiB > a.MemoryMiB {
		return "memory_mib"
	}
	if r.CPUMilli > a.CPUMilli {
		return "cpu_milli"
	}
	if r.SpillMiB > a.SpillMiB {
		return "spill_mib"
	}
	if r.Slots > a.Slots {
		return "slots"
	}
	return ""
}

type Stat struct {
	N         int               `json:"n"`
	TPS       float64           `json:"tps"`
	P99       *float64          `json:"p99"`
	Scheduled *float64          `json:"scheduled_p99"`
	Errors    []json.RawMessage `json:"errors"`
}
type Limit struct{ Hard, Warn, Scheduled float64 }
type Metrics struct {
	Stats       map[string]Stat `json:"stats"`
	Checkpoint  bool            `json:"checkpoint"`
	HostCPU     float64         `json:"host_cpu"`
	HostMemory  float64         `json:"host_memory"`
	DiskFreeMiB int64           `json:"disk_free_mib"`
	DataAgeMS   float64         `json:"data_age_ms"`
	WindowEnd   float64         `json:"window_end"`
}
type Request struct {
	ID        string    `json:"id"`
	Role      string    `json:"role"`
	Resources Resources `json:"resources"`
}
type Decision struct {
	Role                  string    `json:"role,omitempty"`
	ID                    string    `json:"id"`
	Outcome               string    `json:"outcome"`
	Reason                string    `json:"reason"`
	Bottleneck            string    `json:"bottleneck"`
	Requested             Resources `json:"requested"`
	Available             Resources `json:"available"`
	AdditionalSameProfile int       `json:"additional_same_profile"`
	Mode                  string    `json:"mode"`
	Detail                string    `json:"detail,omitempty"`
}
type Governor struct {
	Mode, Capture, Compact, Reason string
	At                             time.Time
	HealthySince                   time.Time
	Limits                         map[string]Limit
	LastWindow                     float64
	// Host-only view of the same metrics (no source probes), for work that never touches the source.
	Host, HostReason string
	HostSince        time.Time
}

func (g *Governor) Update(m Metrics, now time.Time) {
	g.updateHost(m, now)
	bad := len(m.Stats) != len(g.Limits) || m.DataAgeMS > 2000 || m.DataAgeMS < 0 || m.WindowEnd <= g.LastWindow
	warn := false
	preempt := false
	reason := "METRICS_STALE"
	for key, l := range g.Limits {
		v, ok := m.Stats[key]
		expected := 20.
		if len(key) > 5 && key[:5] == "linux" {
			expected = 180
		}
		if !ok || v.N < int(expected*.5) || v.P99 == nil || v.Scheduled == nil || len(v.Errors) > 0 || v.TPS < expected*.95 {
			bad = true
			reason = "SOURCE_METRICS_INVALID"
			continue
		}
		if *v.P99 > l.Hard || *v.Scheduled > l.Scheduled {
			bad = true
			reason = "SOURCE_UNHEALTHY"
		} else if *v.P99 >= .85*l.Hard || *v.Scheduled >= .8*l.Scheduled {
			preempt = true
		} else if *v.P99 > l.Warn || *v.Scheduled > .65*l.Scheduled {
			warn = true
		}
	}
	if m.HostCPU > 90 || m.HostMemory > 90 || m.DiskFreeMiB < 4096 {
		bad = true
		reason = "HOST_PRESSURE"
	}
	if m.HostCPU >= 85 || m.HostMemory >= 88 {
		preempt = true
	} else if m.HostCPU >= 70 || m.HostMemory >= 85 {
		warn = true
	}
	g.At = now
	if m.WindowEnd > g.LastWindow {
		g.LastWindow = m.WindowEnd
	}
	if bad {
		g.HealthySince = now
		g.Mode = "PAUSED"
		g.Capture = "PAUSED"
		g.Compact = "PAUSED"
		g.Reason = reason
		return
	}
	// Preserve hard SLOs; withdraw permits while measurable latency headroom remains.
	// Warning also slows capture and pauses compaction, rather than compute alone.
	if preempt {
		g.HealthySince = now
		g.Mode, g.Capture, g.Compact, g.Reason = "PAUSED", "PAUSED", "PAUSED", "HEADROOM_EXHAUSTED"
		return
	}
	if warn {
		g.HealthySince = now
		g.Mode, g.Capture, g.Compact, g.Reason = "DEGRADED", "DEGRADED", "PAUSED", "LATENCY_WARNING"
		return
	}
	elapsed := now.Sub(g.HealthySince)
	if elapsed < 2*time.Second {
		g.Mode = "PAUSED"
		g.Capture = "PAUSED"
		g.Reason = "RECOVERING"
	} else if elapsed < 10*time.Second {
		g.Mode = "DEGRADED"
		g.Capture = "DEGRADED"
		g.Reason = "RECOVERING"
	} else {
		g.Capture = "NORMAL"
		g.Mode = "NORMAL"
		g.Reason = "HEALTHY"
		if warn {
			g.Mode = "DEGRADED"
			g.Reason = "LATENCY_WARNING"
		}
	}
	g.Compact = g.Capture
	if m.Checkpoint {
		g.Compact = "PAUSED"
	}
	if g.Capture == "PAUSED" {
		g.Compact = "PAUSED"
	}
}

// updateHost grades host pressure and metric freshness alone, with the same thresholds and recovery delay.
func (g *Governor) updateHost(m Metrics, now time.Time) {
	switch {
	case m.DataAgeMS > 2000 || m.DataAgeMS < 0 || m.WindowEnd <= g.LastWindow:
		g.Host, g.HostReason, g.HostSince = "PAUSED", "METRICS_STALE", now
	case m.HostCPU > 90 || m.HostMemory > 90 || m.DiskFreeMiB < 4096:
		g.Host, g.HostReason, g.HostSince = "PAUSED", "HOST_PRESSURE", now
	case m.HostCPU >= 85 || m.HostMemory >= 88:
		g.Host, g.HostReason, g.HostSince = "PAUSED", "HEADROOM_EXHAUSTED", now
	case m.HostCPU >= 70 || m.HostMemory >= 85:
		g.Host, g.HostReason, g.HostSince = "DEGRADED", "HOST_WARNING", now
	case now.Sub(g.HostSince) < 2*time.Second:
		g.Host, g.HostReason = "PAUSED", "RECOVERING"
	default:
		g.Host, g.HostReason = "NORMAL", "HEALTHY"
	}
}
func (g *Governor) Current(now time.Time) (string, string, string, string) {
	if g.At.IsZero() || now.Sub(g.At) > 2*time.Second {
		return "PAUSED", "PAUSED", "PAUSED", "METRICS_STALE"
	}
	return g.Mode, g.Capture, g.Compact, g.Reason
}

type Controller struct {
	Reconciling bool
	// Streaming switches to the log-based capture policy (capture.go).
	Streaming     bool
	Capture       CaptureMetrics
	CapturePolicy CapturePolicy
	// Schema is the last schema list and drift check (schema.go); zero until the first check.
	Schema       SchemaCheck
	LastDecision *Decision

	lastSource     time.Time
	SourceInterval time.Duration

	// SourceBudget is the approved source read rate in rows per second that a source-read permit grants
	// (source_permit.go); 0 refuses every permit. SourceLeaseTTL: how long a lease lasts unrenewed (0: 10 s).
	// StarveAfter: how long a reconciler may wait for another holder's lease before STARVED is audited (0: 1 h).
	SourceBudget   float64
	SourceLeaseTTL time.Duration
	StarveAfter    time.Duration
	permitHolder   string
	permitKind     string // the holder's kind ("reconcile" or "snapshot")
	permitUntil    time.Time
	permitSince    time.Time // the current tenure's grant
	permitRenewals int
	snapWaiting    time.Time         // a snapshot last refused only because a reconciler held the lease
	permitDenied   map[string]string // per holder, the last refusal audited, so a waiting holder does not flood the journal
	permitStats    map[string]*permitStats
	// reconcileWaitingSince: a reconciler's first refusal for another holder's lease since its last grant.
	reconcileWaitingSince time.Time
	starveAudited         bool
	quarantineUntil       time.Time // every ask refused CONTROLLER_STARTING before this (StartLeaseQuarantine)
	// previousLeaseTTL: the lease TTL the journal's last SOURCE_PERMIT_GRANTED or SOURCE_PERMIT_QUARANTINE row
	// states (NewRecover); 0: none. The start quarantine lasts at least this long.
	previousLeaseTTL time.Duration

	// Breaker is the source-read breaker in shadow mode (breaker.go): computed and audited, never applied; nil: off.
	Breaker    *Breaker
	BreakerKey string

	mu                 sync.Mutex
	Capacity           Resources
	Used               Resources
	Active             map[string]Request
	Gov                Governor
	Log                *os.File
	Failed             bool
	Admitted, Rejected int
	LastReject         *Decision
	StartInterval      time.Duration
	lastStart          time.Time
	seq                uint64
}

func New(path string, cap Resources, limits map[string]Limit) (*Controller, error) {
	// A nonempty journal is not silently replayed as free capacity: startup requires reconciliation.
	if st, e := os.Stat(path); e == nil && st.Size() > 0 {
		return nil, fmt.Errorf("reconciliation required for nonempty admission journal")
	}
	f, e := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0600)
	if e != nil {
		return nil, e
	}
	c := &Controller{Capacity: cap, Active: map[string]Request{}, Log: f, StartInterval: 750 * time.Millisecond, SourceInterval: 250 * time.Millisecond, Gov: Governor{Limits: limits, HealthySince: time.Now()}}
	if !c.audit("CONTROLLER_STARTED", map[string]any{"capacity": cap}) {
		f.Close()
		return nil, fmt.Errorf("audit persistence failed")
	}
	return c, nil
}
func (c *Controller) audit(kind string, data any) bool {
	c.seq++
	b, e := json.Marshal(map[string]any{"sequence": c.seq, "utc": time.Now().UnixNano(), "type": kind, "data": data})
	if e == nil {
		_, e = c.Log.Write(append(b, '\n'))
	}
	if e == nil {
		e = c.Log.Sync()
	}
	if e != nil {
		c.Failed = true
		return false
	}
	return true
}
func (c *Controller) Update(m Metrics) {
	c.mu.Lock()
	defer c.mu.Unlock()
	a, b, d, _ := c.current(time.Now())
	c.observeBreaker(m, time.Now())
	c.Gov.Update(m, time.Now())
	x, y, z, r := c.current(time.Now())
	if a != x || b != y || d != z {
		c.audit("GOVERNOR_STATE_CHANGED", map[string]any{"mode": x, "capture": y, "compact": z, "reason": r, "metrics": m})
	}
}
func (c *Controller) Modes() (string, string, string, string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.Reconciling {
		return "PAUSED", "PAUSED", "PAUSED", "RECONCILING"
	}
	if c.Failed {
		return "PAUSED", "PAUSED", "PAUSED", "AUDIT_UNAVAILABLE"
	}
	return c.current(time.Now())
}
func additional(r, a Resources) int {
	if !r.Valid() {
		return 0
	}
	n := a.MemoryMiB / r.MemoryMiB
	for _, v := range [][2]int{{a.CPUMilli, r.CPUMilli}, {a.SpillMiB, r.SpillMiB}, {a.Slots, r.Slots}} {
		if v[1] > 0 && v[0]/v[1] < n {
			n = v[0] / v[1]
		}
	}
	if n < 0 {
		return 0
	}
	return n
}
func (c *Controller) Admit(r Request) Decision {
	c.mu.Lock()
	defer c.mu.Unlock()
	m, cap, comp, reason := c.current(time.Now())
	mode := m
	if r.Role == "background" {
		mode = cap
	}
	if r.Role == "compact" {
		mode = comp
	}
	a := c.Capacity.Sub(c.Used)
	d := Decision{ID: r.ID, Role: r.Role, Outcome: "REJECTED", Requested: r.Resources, Available: a, Mode: mode, AdditionalSameProfile: additional(r.Resources, a)}
	if c.Reconciling {
		d.Reason = "RECONCILING"
	} else if old, ok := c.Active[r.ID]; ok {
		if old == r {
			d.Outcome = "ADMITTED"
			d.Reason = "IDEMPOTENT"
			return d
		}
		d.Reason = "ID_CONFLICT"
	} else if r.ID == "" || !r.Resources.Valid() || (r.Role != "compute" && r.Role != "background" && r.Role != "compact") {
		d.Reason = "INVALID_REQUEST"
	} else if c.Reconciling {
		d.Reason = "RECONCILING"
	} else if c.Failed {
		d.Reason = "AUDIT_UNAVAILABLE"
	} else if !r.Resources.Fits(c.Capacity) {
		d.Reason = "TASK_TOO_LARGE"
		d.Bottleneck = bottleneck(r.Resources, c.Capacity)
	} else if mode != "NORMAL" {
		d.Reason = reason
		d.AdditionalSameProfile = 0
	} else if !r.Resources.Fits(a) {
		d.Reason = "RESOURCE_EXHAUSTED"
		d.Bottleneck = bottleneck(r.Resources, a)
	} else if time.Since(c.lastStart) < c.StartInterval {
		d.Reason = "START_RATE_LIMIT"
		d.Bottleneck = "startup_rate"
		d.AdditionalSameProfile = 0
	} else {
		d.Outcome = "ADMITTED"
		d.Reason = "WITHIN_BUDGET"
	}
	if !c.audit("ADMISSION_"+d.Outcome, d) {
		d.Outcome = "REJECTED"
		d.Reason = "AUDIT_UNAVAILABLE"
		return d
	}
	c.LastDecision = &d
	if d.Outcome == "ADMITTED" {
		c.Active[r.ID] = r
		c.Used = c.Used.Add(r.Resources)
		c.lastStart = time.Now()
		c.Admitted++
	} else {
		c.Rejected++
		c.LastReject = &d
	}
	return d
}
func (c *Controller) Release(id string) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	r, ok := c.Active[id]
	if !ok {
		return true
	}
	if !c.audit("RESERVATION_RELEASED", map[string]any{"id": id}) {
		return false
	}
	delete(c.Active, id)
	c.Used = c.Used.Sub(r.Resources)
	return true
}
func (c *Controller) Status() map[string]any {
	c.mu.Lock()
	defer c.mu.Unlock()
	m, cap, comp, reason := c.current(time.Now())
	color := "GREEN"
	requestColor := "GREEN"
	if c.LastDecision != nil && c.LastDecision.Outcome == "REJECTED" {
		requestColor = "RED"
	}
	if m == "DEGRADED" {
		color = "YELLOW"
	}
	if m == "PAUSED" || c.Failed {
		color = "RED"
	}
	active := make(map[string]Request, len(c.Active))
	for k, v := range c.Active {
		active[k] = v
	}
	if c.Reconciling {
		m, cap, comp, reason, color = "PAUSED", "PAUSED", "PAUSED", "RECONCILING", "RED"
	}
	if c.Failed {
		m = "PAUSED"
		cap = "PAUSED"
		comp = "PAUSED"
		reason = "AUDIT_UNAVAILABLE"
	}
	return map[string]any{"operating_color": color, "request_color": requestColor, "mode": m, "capture": cap, "compact": comp, "reason": reason, "capacity": c.Capacity, "reserved": c.Used, "available": c.Capacity.Sub(c.Used), "admitted": c.Admitted, "rejected": c.Rejected, "last_rejection": c.LastReject, "last_decision": c.LastDecision, "active": active, "qualified_capacity": nil, "capacity_status": "UNQUALIFIED", "estimated_additional_join": func() int {
		if m != "NORMAL" || c.Failed {
			return 0
		}
		return additional(Resources{192, 400, 2048, 1}, c.Capacity.Sub(c.Used))
	}(), "metric_age_ms": time.Since(c.Gov.At).Milliseconds(), "audit_failed": c.Failed, "reconciling": c.Reconciling, "capture_state": c.captureStatus(), "schema_state": c.schemaStatus(), "breaker": c.breakerStatus(), "source_permit": c.sourcePermitStatus(time.Now())}
}
func (c *Controller) Close() { c.mu.Lock(); defer c.mu.Unlock(); c.Log.Close() }

// Credits are shared across all prototype collectors and compute launches.
// Source group covers both DB endpoints; a token bounds connection/query starts, not query duration.
func (c *Controller) Credit(kind string) map[string]any {
	c.mu.Lock()
	defer c.mu.Unlock()
	mode, capture, _, reason := c.current(time.Now())
	allowed := false
	if c.Streaming && kind == "source" {
		// Heavy source reads (initial sync, resync snapshot) need a healthy source, not just a streaming collector.
		src, _, _, srcReason := c.Gov.Current(time.Now())
		capture, reason = src, srcReason
	}
	if !c.Failed && !c.Reconciling {
		if kind == "startup" && capture == "NORMAL" && time.Since(c.lastStart) >= c.StartInterval {
			allowed = true
		} else if kind == "source" && capture != "PAUSED" && time.Since(c.lastSource) >= func() time.Duration {
			if capture == "DEGRADED" {
				return 4 * c.SourceInterval
			}
			return c.SourceInterval
		}() {
			allowed = true
		}
	}
	if allowed {
		if !c.audit("CREDIT_GRANTED", map[string]any{"kind": kind, "mode": mode, "capture": capture}) {
			allowed = false
		} else if kind == "source" {
			c.lastSource = time.Now()
		} else {
			c.lastStart = time.Now()
		}
	}
	return map[string]any{"allowed": allowed, "mode": capture, "reason": reason, "source_queries_per_second_max": func() int {
		if capture == "DEGRADED" {
			return 1
		}
		if capture == "PAUSED" {
			return 0
		}
		return 4
	}(), "startup_interval_ms": 750}
}
