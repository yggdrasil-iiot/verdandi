package control

import (
	"math"
	"sort"
	"time"
)

// Breaker (docs/GOVERNOR-REPLAY-NOTE-PG-20261112.md §8, docs/DIRECTION-CORE-CLAIMS-20261112.md step 5) is a
// multiplier on the approved source-read budget, driven by the source's write latency over a long window instead
// of the Governor's one-second gate.
//
// Every observation is one scheduled-latency p99 sample (the Governor's per-stream scheduled_p99). A sample above
// T, or a missing one, exceeds. Share is the exceeding fraction of the samples of the last Window. Share above
// Boundary drops the multiplier to Reduced, above Hard to 0; a drop is immediate. The multiplier steps up one level
// only after Share has stayed at or below the next level's threshold for Hold. Until Share covers MinFill of the
// Window the multiplier stays where it is (1 at start: the budget alone is the protection).
//
// T, Boundary and Hard are calibrated per host from a baseline without heavy source reads (Calibrate). In this
// version the controller runs the breaker in shadow mode only: it records and audits the multiplier and reports
// it with every source-read permit, and does not apply it.
type BreakerConfig struct {
	T        float64       `json:"t_ms"`
	Boundary float64       `json:"boundary"`
	Hard     float64       `json:"hard"`
	Reduced  float64       `json:"reduced"`
	Window   time.Duration `json:"window_ns"`
	Hold     time.Duration `json:"hold_ns"`
	MinFill  float64       `json:"min_fill"`
}

// DefaultBreaker holds the fixed parts of the design; T, Boundary and Hard come from calibration.
func DefaultBreaker() BreakerConfig {
	return BreakerConfig{Reduced: .3, Window: 20 * time.Second, Hold: 30 * time.Second, MinFill: .9}
}

type breakerSample struct {
	at     time.Time
	exceed bool
}

type Breaker struct {
	Cfg        BreakerConfig
	Multiplier float64
	Share      float64
	Since      time.Time // when Multiplier last changed
	samples    []breakerSample
	exceeding  int
	calm       time.Time // since when Share stayed at or below the next level's threshold; zero: not calm
}

func NewBreaker(cfg BreakerConfig) *Breaker { return &Breaker{Cfg: cfg, Multiplier: 1} }

func (b *Breaker) level(share float64) float64 {
	switch {
	case share > b.Cfg.Hard:
		return 0
	case share > b.Cfg.Boundary:
		return b.Cfg.Reduced
	}
	return 1
}

// Observe adds one sample taken at now (p99 nil: missing) and reports whether the multiplier changed.
func (b *Breaker) Observe(now time.Time, p99 *float64) bool {
	if n := len(b.samples); n > 0 && now.Sub(b.samples[n-1].at) > b.Cfg.Window {
		b.samples, b.exceeding = b.samples[:0], 0 // a feed gap longer than the window starts the window over
	}
	x := p99 == nil || *p99 > b.Cfg.T
	b.samples = append(b.samples, breakerSample{now, x})
	if x {
		b.exceeding++
	}
	i := 0
	for i < len(b.samples) && now.Sub(b.samples[i].at) >= b.Cfg.Window {
		if b.samples[i].exceed {
			b.exceeding--
		}
		i++
	}
	b.samples = b.samples[i:]
	b.Share = float64(b.exceeding) / float64(len(b.samples))
	if float64(now.Sub(b.samples[0].at)) < b.Cfg.MinFill*float64(b.Cfg.Window) {
		return false
	}
	target := b.level(b.Share)
	switch {
	case target < b.Multiplier:
		b.Multiplier, b.Since, b.calm = target, now, time.Time{}
		return true
	case target > b.Multiplier:
		if b.calm.IsZero() {
			b.calm = now
		}
		if now.Sub(b.calm) >= b.Cfg.Hold {
			if b.Multiplier == 0 {
				b.Multiplier = b.Cfg.Reduced
			} else {
				b.Multiplier = 1
			}
			b.Since, b.calm = now, time.Time{}
			return true
		}
	default:
		b.calm = time.Time{}
	}
	return false
}

// Series is one block of p99 samples StepMS apart (nil: missing), for offline replay.
type Series struct {
	Name   string     `json:"name"`
	Group  string     `json:"group"`
	StepMS int        `json:"step_ms"`
	P99    []*float64 `json:"p99"`
}

// ReplayResult is the time the replayed breaker spent at each multiplier, over the steps where it could act.
type ReplayResult struct {
	Steps        int     `json:"steps"`
	Intervention float64 `json:"intervention"` // share of steps with multiplier < 1
	Reduced      float64 `json:"reduced"`
	Zero         float64 `json:"zero"`
	Changes      int     `json:"changes"`
}

// Replay runs a fresh breaker over every series and pools the result.
func Replay(cfg BreakerConfig, ss []Series) ReplayResult {
	var r ReplayResult
	var red, zero, low int
	for _, s := range ss {
		b := NewBreaker(cfg)
		t0 := time.Unix(0, 0)
		step := time.Duration(s.StepMS) * time.Millisecond
		for i, p := range s.P99 {
			now := t0.Add(time.Duration(i) * step)
			if b.Observe(now, p) {
				r.Changes++
			}
			if float64(now.Sub(t0)) < cfg.MinFill*float64(cfg.Window) {
				continue
			}
			r.Steps++
			switch {
			case b.Multiplier == 0:
				zero++
				low++
			case b.Multiplier < 1:
				red++
				low++
			}
		}
	}
	if r.Steps > 0 {
		n := float64(r.Steps)
		r.Intervention, r.Reduced, r.Zero = float64(low)/n, float64(red)/n, float64(zero)/n
	}
	return r
}

func quantile(a []float64, p float64) float64 {
	if len(a) == 0 {
		return math.NaN()
	}
	s := append([]float64(nil), a...)
	sort.Float64s(s)
	return s[int(float64(len(s)-1)*p)]
}

// WindowShares is the window share of every step of every series under threshold t, the distribution the
// boundary is chosen from.
func WindowShares(cfg BreakerConfig, ss []Series) []float64 {
	var out []float64
	for _, s := range ss {
		b := NewBreaker(cfg)
		t0 := time.Unix(0, 0)
		step := time.Duration(s.StepMS) * time.Millisecond
		for i, p := range s.P99 {
			now := t0.Add(time.Duration(i) * step)
			b.Observe(now, p)
			if float64(now.Sub(t0)) >= cfg.MinFill*float64(cfg.Window) {
				out = append(out, b.Share)
			}
		}
	}
	return out
}

// Calibrate sets T to the tq quantile of the baseline's present samples and Boundary to the lowest baseline
// window-share quantile (from the 0.90 quantile up) at which the replayed baseline intervention is at most target.
// Hard is halfway from Boundary to 1 (an assumption: half of the remaining headroom).
func Calibrate(cfg BreakerConfig, baseline []Series, tq, target float64) BreakerConfig {
	var v []float64
	for _, s := range baseline {
		for _, p := range s.P99 {
			if p != nil {
				v = append(v, *p)
			}
		}
	}
	cfg.T = quantile(v, tq)
	shares := WindowShares(cfg, baseline)
	for q := .90; q <= 1.0001; q += .005 {
		cfg.Boundary = quantile(shares, math.Min(q, 1))
		cfg.Hard = cfg.Boundary + (1-cfg.Boundary)/2
		if Replay(cfg, baseline).Intervention <= target {
			break
		}
	}
	return cfg
}

// Shadow mode of the breaker in the controller. Breaker nil: off. BreakerKey names the stream whose scheduled p99
// is the signal; empty: the largest over every stream. A stream that is invalid by the Governor's rule, or metrics
// that are stale, give a missing sample.

// breakerSignal is the breaker's sample from one metrics update (nil: missing).
func (c *Controller) breakerSignal(m Metrics) *float64 {
	if m.DataAgeMS > 2000 || m.DataAgeMS < 0 || m.WindowEnd <= c.Gov.LastWindow {
		return nil
	}
	var out *float64
	for key := range c.Gov.Limits {
		if c.BreakerKey != "" && key != c.BreakerKey {
			continue
		}
		v, ok := m.Stats[key]
		expected := 20.
		if len(key) > 5 && key[:5] == "linux" {
			expected = 180
		}
		if !ok || v.N < int(expected*.5) || v.Scheduled == nil || len(v.Errors) > 0 || v.TPS < expected*.95 {
			return nil
		}
		if out == nil || *v.Scheduled > *out {
			s := *v.Scheduled
			out = &s
		}
	}
	return out
}

// observeBreaker feeds the shadow breaker; called with c.mu held, before the Governor takes the update.
func (c *Controller) observeBreaker(m Metrics, now time.Time) {
	if c.Breaker == nil {
		return
	}
	p := c.breakerSignal(m)
	before := c.Breaker.Multiplier
	if c.Breaker.Observe(now, p) {
		c.audit("BREAKER_SHADOW_CHANGED", map[string]any{"multiplier": c.Breaker.Multiplier, "from": before,
			"share": c.Breaker.Share, "signal_ms": p, "config": c.Breaker.Cfg, "applied": false})
	}
}

// breakerStatus is the shadow breaker's view for the status and every source-read permit answer.
func (c *Controller) breakerStatus() map[string]any {
	if c.Breaker == nil {
		return map[string]any{"mode": "OFF"}
	}
	return map[string]any{"mode": "SHADOW", "multiplier": c.Breaker.Multiplier, "share": c.Breaker.Share,
		"applied": false, "since": c.Breaker.Since.UnixNano()}
}
