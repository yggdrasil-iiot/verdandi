package main

import (
	"errors"
	"fmt"
	"testing"
	"time"
)

// fakeSource serves a table of `rows` keys 1..rows in chunks and fails reads with more than failAbove rows.
type fakeSource struct {
	rows, failAbove int
	reads           []string // "after:n" per call
}

func (f *fakeSource) read(_ reconTable, after string, n int) (chunkRead, error) {
	f.reads = append(f.reads, fmt.Sprintf("%s:%d", after, n))
	if f.failAbove > 0 && n > f.failAbove {
		return chunkRead{}, errors.New("canceling statement due to statement timeout")
	}
	start := 1
	if after != "" {
		fmt.Sscan(after, &start)
		start++
	}
	r := chunkRead{rows: map[string]map[string]any{}}
	for k := start; k <= f.rows && len(r.rows) < n; k++ {
		r.rows[fmt.Sprint(k)] = map[string]any{"id": k}
		r.lastKey = fmt.Sprint(k)
	}
	r.full = len(r.rows) == n
	return r, nil
}

func TestSourceOnlyTableWalksToEnd(t *testing.T) {
	f := &fakeSource{rows: 25}
	var gaps []time.Duration
	cfg := reconcileConfig{chunk: 10, minChunk: 2, gap: 200 * time.Millisecond}
	chunks, ok := sourceOnlyTable(cfg, reconTable{name: "public.cdc_src"}, 1, f.read, func(d time.Duration) { gaps = append(gaps, d) })
	if !ok || chunks != 3 {
		t.Fatalf("chunks %d ok %v", chunks, ok)
	}
	want := []string{":10", "10:10", "20:10"}
	if fmt.Sprint(f.reads) != fmt.Sprint(want) {
		t.Fatalf("reads %v, want %v", f.reads, want)
	}
	// The gap follows each full chunk only, as in reconcile's table: none after the last.
	if len(gaps) != 2 || gaps[0] != cfg.gap {
		t.Fatalf("gaps %v", gaps)
	}
}

func TestSourceOnlyTableExactMultiple(t *testing.T) {
	// A full last chunk is followed by one empty read, as reconcile reads until a short chunk.
	f := &fakeSource{rows: 20}
	chunks, ok := sourceOnlyTable(reconcileConfig{chunk: 10, minChunk: 2}, reconTable{}, 1, f.read, func(time.Duration) {})
	if !ok || chunks != 3 || f.reads[2] != "20:10" {
		t.Fatalf("chunks %d ok %v reads %v", chunks, ok, f.reads)
	}
}

func TestSourceOnlyTableShrinksOnError(t *testing.T) {
	f := &fakeSource{rows: 8, failAbove: 4}
	chunks, ok := sourceOnlyTable(reconcileConfig{chunk: 16, minChunk: 2}, reconTable{}, 1, f.read, func(time.Duration) {})
	// 16 and 8 fail; 4 succeeds and the smaller size is kept for the rest of the table.
	want := []string{":16", ":8", ":4", "4:4", "8:4"}
	if !ok || chunks != 3 || fmt.Sprint(f.reads) != fmt.Sprint(want) {
		t.Fatalf("chunks %d ok %v reads %v", chunks, ok, f.reads)
	}
}

func TestSourceOnlyTableStalls(t *testing.T) {
	f := &fakeSource{rows: 8, failAbove: 1}
	chunks, ok := sourceOnlyTable(reconcileConfig{chunk: 8, minChunk: 2}, reconTable{}, 1, f.read, func(time.Duration) {})
	if ok || chunks != 0 || fmt.Sprint(f.reads) != fmt.Sprint([]string{":8", ":4", ":2"}) {
		t.Fatalf("chunks %d ok %v reads %v", chunks, ok, f.reads)
	}
}

func TestSourceOnlyPassesStopsAtLimit(t *testing.T) {
	f := &fakeSource{rows: 5}
	sourceOnlyPasses(reconcileConfig{chunk: 10, minChunk: 2, passes: 3}, []reconTable{{name: "a"}, {name: "b"}}, f.read, func(time.Duration) {})
	if len(f.reads) != 6 { // one short chunk per table per pass
		t.Fatalf("reads %v", f.reads)
	}
}
