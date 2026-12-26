package main

import (
	"context"
	"errors"
	"testing"
	"time"
)

// countingSource records reads and returns an error when fail is set.
type countingSource struct {
	sourceAdapter
	reads int
	fail  bool
}

func (c *countingSource) read(context.Context, reconTable, string, []string, int, int) (chunkRead, error) {
	c.reads++
	if c.fail {
		return chunkRead{}, errors.New("canceling statement due to statement timeout")
	}
	return chunkRead{}, nil
}

// fakeClock advances only through sleep.
type fakeClock struct {
	t     time.Time
	slept []time.Duration
}

func (f *fakeClock) now() time.Time { return f.t }
func (f *fakeClock) sleep(d time.Duration) {
	f.slept = append(f.slept, d)
	f.t = f.t.Add(d)
}

func pacedFake(rate float64) (*pacedSource, *countingSource, *fakeClock) {
	src := &countingSource{}
	clk := &fakeClock{t: time.Unix(1000, 0)}
	p := paced(src, rate)
	p.now, p.sleep = clk.now, clk.sleep
	return p, src, clk
}

func TestPacedOffDoesNotWait(t *testing.T) {
	p, src, clk := pacedFake(0)
	for i := 0; i < 3; i++ {
		p.read(context.Background(), reconTable{}, "", nil, 5000, 2000)
	}
	if src.reads != 3 || len(clk.slept) != 0 {
		t.Fatalf("rate 0 waited: reads %d slept %v", src.reads, clk.slept)
	}
}

func TestPacedChunkReads(t *testing.T) {
	p, src, clk := pacedFake(1000) // 1,000 rows/s
	ctx := context.Background()
	p.read(ctx, reconTable{}, "", nil, 500, 2000) // first read: no wait, charges 0.5 s
	p.read(ctx, reconTable{}, "1", nil, 500, 2000)
	p.read(ctx, reconTable{}, "2", nil, 2000, 2000) // a 2,000-row chunk: the next read waits 2 s
	p.read(ctx, reconTable{}, "3", nil, 500, 2000)
	want := []time.Duration{500 * time.Millisecond, 500 * time.Millisecond, 2 * time.Second}
	if src.reads != 4 || len(clk.slept) != 3 {
		t.Fatalf("reads %d slept %v", src.reads, clk.slept)
	}
	for i, d := range want {
		if clk.slept[i] != d {
			t.Fatalf("slept %v, want %v", clk.slept, want)
		}
	}
}

func TestPacedChargesRechecksAndFailures(t *testing.T) {
	p, src, clk := pacedFake(100)
	ctx := context.Background()
	p.read(ctx, reconTable{}, "", []string{"1", "2", "3", "4", "5"}, 0, 2000) // recheck of 5 keys: 50 ms
	src.fail = true
	if _, e := p.read(ctx, reconTable{}, "", nil, 200, 2000); e == nil { // failed chunk still costs 2 s
		t.Fatal("error not passed on")
	}
	src.fail = false
	p.read(ctx, reconTable{}, "", nil, 100, 2000)
	if len(clk.slept) != 2 || clk.slept[0] != 50*time.Millisecond || clk.slept[1] != 2*time.Second {
		t.Fatalf("slept %v", clk.slept)
	}
}

func TestPacedIdleTimeIsNotBanked(t *testing.T) {
	p, _, clk := pacedFake(1000)
	ctx := context.Background()
	p.read(ctx, reconTable{}, "", nil, 1000, 2000)
	clk.t = clk.t.Add(time.Minute) // the core waited for the sink meanwhile
	p.read(ctx, reconTable{}, "", nil, 1000, 2000)
	p.read(ctx, reconTable{}, "", nil, 1000, 2000)
	if len(clk.slept) != 1 || clk.slept[0] != time.Second {
		t.Fatalf("idle time must not allow a burst: slept %v", clk.slept)
	}
}

func TestPacedReportsWait(t *testing.T) {
	p, _, _ := pacedFake(1000)
	ctx := context.Background()
	if r, _ := p.read(ctx, reconTable{}, "", nil, 1000, 2000); r.paced != 0 {
		t.Fatalf("first read waited %v", r.paced)
	}
	r, _ := p.read(ctx, reconTable{}, "1", nil, 1000, 2000)
	if r.paced != time.Second {
		t.Fatalf("paced %v, want 1s", r.paced)
	}
	p.sourceAdapter.(*countingSource).fail = true
	if r, _ = p.read(ctx, reconTable{}, "2", nil, 1000, 2000); r.paced != time.Second {
		t.Fatalf("failed read paced %v, want 1s", r.paced)
	}
}

// TestPacedPermitAfterBudgetWait: the lease is asked for every read (recheck reads included), after the budget wait
// and right before the read, so a long budget wait cannot leave the read on a lapsed lease.
func TestPacedPermitAfterBudgetWait(t *testing.T) {
	p, src, clk := pacedFake(100) // 100 rows/s: a 2,000-row chunk costs 20 s, over the 10 s lease
	var asked []time.Time
	p.permit = func() { asked = append(asked, clk.t) }
	ctx := context.Background()
	p.read(ctx, reconTable{}, "", nil, 2000, 2000)
	p.read(ctx, reconTable{}, "", []string{"1", "2"}, 0, 2000) // a recheck of two keys
	if src.reads != 2 || len(asked) != 2 {
		t.Fatalf("reads %d, permits %d: want one permit per read", src.reads, len(asked))
	}
	if want := time.Unix(1020, 0); !asked[1].Equal(want) {
		t.Fatalf("second permit at %v, want %v (after the 20 s budget wait)", asked[1], want)
	}
}
