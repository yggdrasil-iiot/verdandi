package main

import (
	"bufio"
	"context"
	"encoding/hex"
	"encoding/json"
	"os"
	"strconv"
	"time"
)

// replay is the C2s sham collector (plan v2.1 §8): it never connects to the source and
// re-issues a recorded C2 trace of sink calls through the same Sink.Apply path, keeping
// the recorded spacing between calls. Only steady-state calls are traced; the initial
// snapshot (Resync) is not part of the trace and is not replayed.
func replay(tracePath, sinkDSN, slot string) {
	ctx := context.Background()
	f, err := os.Open(tracePath)
	must(err)
	defer f.Close()
	sink, err := openSink(ctx, sinkDSN, slot)
	must(err)
	defer sink.Close(ctx)
	if n := os.Getenv("VERDANDI_REPLAY_SEED_ROWS"); n != "" {
		// C2 applies onto a sink holding the initial snapshot, so the sham starts from the same
		// table size. The rows are generated in the sink with the source's preload formula
		// (experiments/protect/protect_env.py INIT) at position 0, below every traced position.
		t0 := monoNow()
		_, err := sink.conn.Exec(ctx, `INSERT INTO sink_rows SELECT g, (g::bigint * 7919) % 1000000007,
  'p' || lpad(g::text, 190, '0'), 1, false, decode('00', 'hex'), 0 FROM generate_series(1, $1::bigint) g`, n)
		must(err)
		event("replay_seeded", map[string]any{"rows": n, "seconds": float64(monoNow()-t0) / 1e9})
	}
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 64<<20)
	var first, last, start int64
	var late, n int64
	// Alignment (plan v3.2 §3.3): with VERDANDI_REPLAY_ORIGIN_NS (the C2 block's 'warmup' marker) and
	// VERDANDI_REPLAY_START_FILE (created at this block's 'warmup' marker), the trace is replayed on the
	// load's clock instead of from its first call, which ran a few seconds ahead of the load.
	origin, _ := strconv.ParseInt(os.Getenv("VERDANDI_REPLAY_ORIGIN_NS"), 10, 64)
	if sf := os.Getenv("VERDANDI_REPLAY_START_FILE"); sf != "" && origin > 0 {
		for {
			if _, err := os.Stat(sf); err == nil {
				break
			}
			time.Sleep(5 * time.Millisecond)
		}
		first, start = origin, monoNow()
	}
	event("replay_started", map[string]any{"trace": tracePath, "origin_ns": origin, "mono_ns": monoNow()})
	for sc.Scan() {
		var r traceRec
		must(json.Unmarshal(sc.Bytes(), &r))
		if start == 0 {
			first, start = r.MonoNS, monoNow()
		}
		last = r.MonoNS
		due := start + (r.MonoNS - first)
		if d := due - monoNow(); d > 0 {
			time.Sleep(time.Duration(d))
		} else if -d > int64(time.Millisecond) {
			late++ // the sink fell behind the recorded schedule; counted, never skipped
		}
		pos, err := hex.DecodeString(r.Pos)
		must(err)
		_, err = sink.Apply(ctx, r.TxnKey, pos, r.Resume, r.Changes)
		must(err)
		n++
	}
	must(sc.Err())
	event("replay_done", map[string]any{"calls": n, "late_over_1ms": late, "mono_ns": monoNow(),
		"trace_seconds": float64(last-first) / 1e9, "elapsed_seconds": float64(monoNow()-start) / 1e9})
}
