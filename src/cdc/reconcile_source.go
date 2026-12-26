package main

import (
	"context"
	"database/sql"
	"database/sql/driver"
	"time"
)

// Source-only reconciliation, for measuring what the reconciler costs the source (protection condition C2DR,
// docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md). Every chunk issues exactly the source statements of a
// reconcile chunk (the adapter's read; for PostgreSQL pgSource.read: the L0 read, then one REPEATABLE READ READ ONLY transaction with SET LOCAL
// statement_timeout, the snapshot and L1, and the chunk SELECT) and the same chunk-size retry and gap. It reads
// no sink: no wait for the cursor, no judgement, no recheck. The approved columns come from the command line,
// since the protection sink holds no sink_approval.

// sourceOnlyReader reads one chunk of t after `after` with at most n rows.
type sourceOnlyReader func(t reconTable, after string, n int) (chunkRead, error)

// sourceOnlyTable walks t from the start to its end as reconcile's table does on the source side. It returns the
// number of chunks read and false when the chunk size cannot shrink further (reconcile_stalled).
func sourceOnlyTable(cfg reconcileConfig, t reconTable, pass int, read sourceOnlyReader, sleep func(time.Duration)) (int, bool) {
	n, after, chunks := cfg.chunk, "", 0
	for {
		t0 := time.Now()
		r, e := read(t, after, n)
		readMS := (time.Since(t0) - r.paced).Milliseconds()
		if e != nil {
			var ok bool
			if n, ok = nextChunkSize(n, cfg.minChunk); ok {
				event("reconcile_chunk_retry", map[string]any{"table": t.name, "rows": n, "error": e.Error()})
				continue
			}
			event("reconcile_stalled", map[string]any{"table": t.name, "error": e.Error()})
			return chunks, false
		}
		chunks++
		event("reconcile_chunk", map[string]any{"table": t.name, "pass": pass, "rows": len(r.rows), "read_ms": readMS,
			"paced_ms": r.paced.Milliseconds(), "mode": "source_only"})
		if !r.full {
			return chunks, true
		}
		after = r.lastKey
		sleep(cfg.gap)
	}
}

// sourceOnlyPasses runs passes over tables until cfg.passes (0: until stopped).
func sourceOnlyPasses(cfg reconcileConfig, tables []reconTable, read sourceOnlyReader, sleep func(time.Duration)) {
	for pass := 1; ; pass++ {
		chunks, stalled := 0, 0
		for _, t := range tables {
			c, ok := sourceOnlyTable(cfg, t, pass, read, sleep)
			chunks += c
			if !ok {
				stalled++
			}
		}
		event("reconcile_pass", map[string]any{"pass": pass, "tables": len(tables), "chunks": chunks, "stalled": stalled,
			"mode": "source_only"})
		if cfg.passes > 0 && pass >= cfg.passes {
			return
		}
	}
}

// reconcileSource <source-dsn> <schema.table.column>[,...] <primary|standby>
func reconcileSource(sourceDSN, columns, node string) {
	cfg := reconcileSettings()
	ctx := context.Background()
	src := paced(openSource(ctx, sourceDSN, node), cfg.rate)
	defer src.close(ctx)
	gate, e := newSourceGate(cfg, src, "reconciler-source-only")
	must(e)
	defer gate.release()
	src.permit = gate.wait // before every source read (reconcile_pace.go)
	tables := src.tables(ctx, nil, columns)
	if len(tables) == 0 {
		panic("reconcile-source: no supported table in " + columns)
	}
	event("reconcile_source_started", map[string]any{"tables": len(tables), "node": node, "chunk": cfg.chunk,
		"gap_ms": cfg.gap.Milliseconds(), "timeout_ms": cfg.timeoutMS, "rate": cfg.rate})
	sourceOnlyPasses(cfg, tables, func(t reconTable, after string, n int) (chunkRead, error) {
		return src.read(ctx, t, after, nil, n, cfg.timeoutMS)
	}, time.Sleep)
}

// discardConn closes c's physical connection instead of returning it to the pool (database/sql discards a
// connection whose Raw callback reports driver.ErrBadConn).
func discardConn(c *sql.Conn) {
	c.Raw(func(any) error { return driver.ErrBadConn })
	c.Close()
}
