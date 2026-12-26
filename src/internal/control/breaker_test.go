package control

import (
	"os"
	"strings"
	"testing"
	"time"
)

func testBreaker() *Breaker {
	cfg := DefaultBreaker()
	cfg.T, cfg.Boundary, cfg.Hard = 10, .1, .5
	return NewBreaker(cfg)
}

func feed(b *Breaker, t0 time.Time, from, to time.Duration, v *float64) (time.Time, int) {
	changes := 0
	t := t0.Add(from)
	for ; t.Before(t0.Add(to)); t = t.Add(200 * time.Millisecond) {
		if b.Observe(t, v) {
			changes++
		}
	}
	return t, changes
}

func ms(v float64) *float64 { return &v }

func TestBreakerStaysOpenOnHealthySamples(t *testing.T) {
	b := testBreaker()
	_, n := feed(b, time.Unix(0, 0), 0, 2*time.Minute, ms(5))
	if b.Multiplier != 1 || n != 0 || b.Share != 0 {
		t.Fatalf("multiplier %v changes %d share %v", b.Multiplier, n, b.Share)
	}
}

func TestBreakerWaitsForAFilledWindow(t *testing.T) {
	b := testBreaker()
	feed(b, time.Unix(0, 0), 0, 10*time.Second, ms(50))
	if b.Multiplier != 1 || b.Share != 1 {
		t.Fatalf("acted on a half window: multiplier %v share %v", b.Multiplier, b.Share)
	}
	feed(b, time.Unix(0, 0), 10*time.Second, 20*time.Second, ms(50))
	if b.Multiplier != 0 {
		t.Fatalf("multiplier %v after a full window above T", b.Multiplier)
	}
}

func TestBreakerLevelsAndHysteresis(tt *testing.T) {
	b := testBreaker()
	t0 := time.Unix(0, 0)
	feed(b, t0, 0, 30*time.Second, ms(5))
	// 3 of every 10 samples above T: share 0.3, between Boundary and Hard.
	t := t0.Add(30 * time.Second)
	for i := 0; i < 150; i++ {
		v := ms(5)
		if i%10 < 3 {
			v = ms(50)
		}
		b.Observe(t, v)
		t = t.Add(200 * time.Millisecond)
	}
	if b.Multiplier != .3 {
		tt.Fatalf("multiplier %v at share %v, want 0.3", b.Multiplier, b.Share)
	}
	t, _ = feed(b, t, 0, 25*time.Second, ms(50))
	if b.Multiplier != 0 {
		tt.Fatalf("multiplier %v at share %v, want 0", b.Multiplier, b.Share)
	}
	// Healthy again: the share falls below Boundary within one window, the multiplier steps up only after Hold
	// at each level.
	// Share falls below Hard about 10 s in, so the first step up comes about Hold later; the second needs its
	// own Hold after that.
	start := t
	feed(b, start, 0, 35*time.Second, ms(5))
	if b.Multiplier != 0 {
		tt.Fatalf("stepped up before Hold: multiplier %v", b.Multiplier)
	}
	feed(b, start, 35*time.Second, 45*time.Second, ms(5))
	if b.Multiplier != .3 {
		tt.Fatalf("multiplier %v after Hold below Hard, want 0.3", b.Multiplier)
	}
	feed(b, start, 45*time.Second, 65*time.Second, ms(5))
	if b.Multiplier != .3 {
		tt.Fatalf("second step without its own Hold: multiplier %v", b.Multiplier)
	}
	feed(b, start, 65*time.Second, 80*time.Second, ms(5))
	if b.Multiplier != 1 {
		tt.Fatalf("multiplier %v after two Holds, want 1", b.Multiplier)
	}
}

func TestBreakerCountsMissingSamplesAsExceeding(t *testing.T) {
	b := testBreaker()
	feed(b, time.Unix(0, 0), 0, 25*time.Second, nil)
	if b.Multiplier != 0 || b.Share != 1 {
		t.Fatalf("multiplier %v share %v on missing samples", b.Multiplier, b.Share)
	}
}

func TestBreakerRestartsWindowAfterFeedGap(t *testing.T) {
	b := testBreaker()
	t0 := time.Unix(0, 0)
	feed(b, t0, 0, 25*time.Second, ms(5))
	b.Observe(t0.Add(2*time.Minute), ms(50))
	if b.Multiplier != 1 || b.Share != 1 || len(b.samples) != 1 {
		t.Fatalf("gap not handled: multiplier %v share %v samples %d", b.Multiplier, b.Share, len(b.samples))
	}
}

func series(n int, f func(i int) *float64) Series {
	s := Series{StepMS: 200}
	for i := 0; i < n; i++ {
		s.P99 = append(s.P99, f(i))
	}
	return s
}

func TestCalibrateMeetsTargetOnBaseline(t *testing.T) {
	// Baseline: mostly 5 ms with a slow second every 50 s.
	base := series(5*60*5, func(i int) *float64 {
		if i%250 < 5 {
			return ms(40)
		}
		return ms(5)
	})
	cfg := Calibrate(DefaultBreaker(), []Series{base}, .95, .03)
	if r := Replay(cfg, []Series{base}); r.Intervention > .03 {
		t.Fatalf("baseline intervention %v above target, cfg %+v", r.Intervention, cfg)
	}
	if cfg.Hard <= cfg.Boundary || cfg.Hard > 1 {
		t.Fatalf("hard %v boundary %v", cfg.Hard, cfg.Boundary)
	}
	// A sustained slowdown well past the baseline bursts must reach 0.
	slow := series(5*60*5, func(i int) *float64 {
		if i > 300 && i%5 < 4 {
			return ms(40)
		}
		return ms(5)
	})
	if r := Replay(cfg, []Series{slow}); r.Zero < .5 {
		t.Fatalf("sustained slowdown: %+v cfg %+v", r, cfg)
	}
}

func TestControllerBreakerIsShadowOnly(t *testing.T) {
	c := permitted(t)
	cfg := DefaultBreaker()
	cfg.T, cfg.Boundary, cfg.Hard = 10, .1, .5
	c.Breaker = NewBreaker(cfg)
	t0 := time.Now().Add(-time.Minute)
	for i := 0; i < 150; i++ { // 30 s of 50 ms samples above T
		now := t0.Add(time.Duration(i) * 200 * time.Millisecond)
		c.observeBreaker(metrics(50, 10, float64(i+1)), now)
		c.Gov.Update(metrics(50, 10, float64(i+1)), now)
	}
	if c.Breaker.Multiplier != 0 {
		t.Fatalf("multiplier %v", c.Breaker.Multiplier)
	}
	p := c.SourcePermit("reconciler", "reconcile")
	b := p["breaker"].(map[string]any)
	if p["allowed"] != true || p["rate_rows_per_s"] != 3000.0 || b["mode"] != "SHADOW" || b["multiplier"] != 0.0 || b["applied"] != false {
		t.Fatal("shadow breaker applied, or not reported", p)
	}
	raw, _ := os.ReadFile(c.Log.Name())
	if !strings.Contains(string(raw), `"type":"BREAKER_SHADOW_CHANGED"`) || !strings.Contains(string(raw), `"applied":false`) {
		t.Fatal("no shadow audit", string(raw))
	}
}

func TestBreakerSignalMissingOnInvalidStream(t *testing.T) {
	c := permitted(t)
	m := metrics(5, 10, 1)
	s := m.Stats["windows/db-a"]
	s.N = 3
	m.Stats["windows/db-a"] = s
	if c.breakerSignal(m) != nil {
		t.Fatal("signal from an invalid stream")
	}
	if p := c.breakerSignal(metrics(7, 10, 1)); p == nil || *p != 7 {
		t.Fatal("signal", p)
	}
}
