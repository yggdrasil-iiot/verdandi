package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// Chunk reconciliation of the retained sink against the source (docs/RECONCILIATION-DESIGN-20261030.md).
// The source is only read, in REPEATABLE READ READ ONLY transactions of one chunk each.

// reconcileSchema: quiet_pos, sink_reconcile_progress and sink_resync_request are also created by the collector
// (Main.SCHEMA in src/intake-pg); change both together.
const reconcileSchema = `
ALTER TABLE sink_cursor ADD COLUMN IF NOT EXISTS quiet_pos bytea;
CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL,
  tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sink_resync_request(seq bigserial PRIMARY KEY, slot text NOT NULL, tables text NOT NULL,
  requested_utc timestamptz NOT NULL DEFAULT now(), done_utc timestamptz);
CREATE TABLE IF NOT EXISTS sink_reconcile(seq bigserial PRIMARY KEY, slot text NOT NULL, pass int NOT NULL, tbl text NOT NULL,
  pk jsonb NOT NULL, kind text NOT NULL, source_row jsonb, sink_row jsonb, snapshot text NOT NULL, l1 bytea NOT NULL,
  utc timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sink_reconcile_tables(slot text NOT NULL, tbl text NOT NULL, state text NOT NULL,
  keys int NOT NULL DEFAULT 0, pass int NOT NULL, utc timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (slot, tbl));`

// reconcileResync records an operator re-collection request; the collector reads the tables again with a blocking
// snapshot (it restarts itself through collector-supervise).
//
//	reconcile-resync <sink-dsn> <slot> <schema.table>[,...]
func reconcileResync(sinkDSN, slot, tables string) {
	ctx := context.Background()
	c, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer c.Close(ctx)
	var seq int64
	must(c.QueryRow(ctx, `INSERT INTO sink_resync_request(slot,tables) VALUES($1,$2) RETURNING seq`, slot, tables).Scan(&seq))
	event("resync_request", map[string]any{"seq": seq, "slot": slot, "tables": tables})
}

type reconcileConfig struct {
	chunk, minChunk int
	gap, wait       time.Duration
	timeoutMS       int
	passes          int     // 0: run until stopped
	rate            float64 // VERDANDI_RECONCILE_RATE: source rows per second over every read; 0: the permit's budget
	// batch: chunks read back to back before one wait for the sink (VERDANDI_RECONCILE_BATCH; unset: the adapter's
	// readBatch, else 1). An adapter whose wait target always advances (Oracle's current SCN) waits for the
	// collector after every chunk; reading several first pays that wait once for all of them.
	batch int
}

// batchReader: an adapter that prefers several chunk reads per wait for the sink.
type batchReader interface{ readBatch() int }

// waitLimiter: an adapter whose wait for the sink needs a longer default than VERDANDI_RECONCILE_WAIT_S's 60 s
// (Oracle: on an idle source the wait ends only with the database's next mined commit; ledger I-39).
type waitLimiter interface{ waitLimit() time.Duration }

// idleSessionReset: after a wait for the sink at least this long the source session is replaced before the next
// read (pacedSource.broken): a session idle that long may have been dropped by a profile IDLE_TIME or a firewall.
const idleSessionReset = 5 * time.Minute

// waitingEvery: how often a wait for the sink that is still going reports reconcile_waiting.
const waitingEvery = 60 * time.Second

// envSet: k holds a positive integer (reconcileSettings uses it then).
func envSet(k string) bool {
	v, e := strconv.Atoi(os.Getenv(k))
	return e == nil && v > 0
}

func reconcileSettings() reconcileConfig {
	n := func(k string, d int) int {
		if v, e := strconv.Atoi(os.Getenv(k)); e == nil && v > 0 {
			return v
		}
		return d
	}
	return reconcileConfig{chunk: n("VERDANDI_RECONCILE_CHUNK", 2000), minChunk: 50,
		gap:       time.Duration(n("VERDANDI_RECONCILE_GAP_MS", 1000)) * time.Millisecond,
		wait:      time.Duration(n("VERDANDI_RECONCILE_WAIT_S", 60)) * time.Second,
		timeoutMS: n("VERDANDI_RECONCILE_TIMEOUT_MS", 2000), passes: n("VERDANDI_RECONCILE_PASSES", 0),
		rate: float64(n("VERDANDI_RECONCILE_RATE", 0)), batch: n("VERDANDI_RECONCILE_BATCH", 0)}
}

type reconTable struct {
	name, key, keyType, collate string // collate "" for a non-collatable key
	cols                        []string
}

// sinkKey is the sink's key expression ordered like the source's key (for comparisons only); sinkKeyText is the
// key as text, equal to the source's key::text for the supported key types.
func (t reconTable) sinkKey() string {
	e := fmt.Sprintf("((pk->>'%s')::%s", t.key, t.keyType)
	if t.collate != "" {
		e += " COLLATE " + pgx.Identifier{t.collate}.Sanitize()
	}
	return e + ")"
}

func (t reconTable) sinkKeyText() string { return fmt.Sprintf("(pk->>'%s')", t.key) }

// chunkRead: one chunk read of a source adapter. snap is the engine's read bound as text (PostgreSQL:
// pg_current_snapshot()) and l0, l1 its positions in the collector's position space; l1 is the wait target W.
// rule decides which sink changes the read sees.
type chunkRead struct {
	snap    string
	l0, l1  []byte
	rule    visibilityRule
	rows    map[string]map[string]any // key text -> approved columns
	lastKey string                    // "" when the chunk is empty
	full    bool                      // n rows read: more may follow
	paced   time.Duration             // time the read-rate budget waited before this read (reconcile_pace.go)
}

// sourceAdapter is the engine side of the reconciler (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3);
// pgSource (reconcile_pg.go) is the PostgreSQL one, mysqlSource (reconcile_mysql.go) the MySQL one, mssqlSource
// (reconcile_mssql.go) the SQL Server one. A nil sink to tables means source-only mode.
type sourceAdapter interface {
	tables(ctx context.Context, sink *pgx.Conn, columns string) []reconTable
	read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error)
	posText(p []byte) string
	close(ctx context.Context)
}

type sinkSide struct {
	c       *pgx.Conn
	slot    string
	posText func([]byte) string // the source adapter's rendering of positions in events
	yield   func()              // called once when a wait for the sink begins (the gate releases the lease); nil: none
}

// waited: how a wait ended. behind is w minus the cursor when the wait began (bytes for 8-byte positions, 0 when
// already reached or for other position lengths);
// via is "cursor" or "quiet" (quiet_pos reached w first), "" on a timeout.
type waited struct {
	ms, behind int64
	via        string
}

// waitApplied: until the cursor or quiet_pos reaches w (the collector proves an idle source, Handler.reconcileQuiet).
// Positions compare bytewise, as the sink's bytea orders them.
func (s sinkSide) waitApplied(ctx context.Context, w []byte, limit time.Duration) (bool, waited) {
	_, e := s.c.Exec(ctx, `UPDATE sink_reconcile_progress SET wait_pos=$2, utc=now() WHERE slot=$1`, s.slot, w)
	must(e)
	defer s.c.Exec(ctx, `UPDATE sink_reconcile_progress SET wait_pos=NULL WHERE slot=$1`, s.slot)
	start := time.Now()
	end := start.Add(limit)
	next := start.Add(waitingEvery)
	var wt waited
	for first := true; time.Now().Before(end); first = false {
		var cur, quiet []byte
		must(s.c.QueryRow(ctx, `SELECT src_pos, quiet_pos FROM sink_cursor WHERE slot=$1`, s.slot).Scan(&cur, &quiet))
		if first && bytes.Compare(cur, w) < 0 {
			wt.behind = posBehind(w, cur)
		}
		if bytes.Compare(cur, w) >= 0 {
			wt.via = "cursor"
		} else if quiet != nil && bytes.Compare(quiet, w) >= 0 {
			wt.via = "quiet"
		}
		if wt.via != "" {
			wt.ms = time.Since(start).Milliseconds()
			return true, wt
		}
		if first && s.yield != nil {
			s.yield() // not reading while it waits for the sink: the lease goes back to the controller
		}
		if now := time.Now(); !now.Before(next) {
			next = now.Add(waitingEvery)
			event("reconcile_waiting", map[string]any{"l1": s.posText(w), "behind": wt.behind,
				"waited_ms": now.Sub(start).Milliseconds(), "limit_s": int64(limit / time.Second)})
		}
		select {
		case <-ctx.Done():
			wt.ms = time.Since(start).Milliseconds()
			return false, wt
		case <-time.After(200 * time.Millisecond):
		}
	}
	wt.ms = time.Since(start).Milliseconds()
	return false, wt
}

// posBehind: w minus cur for 8-byte positions, else 0.
func posBehind(w, cur []byte) int64 {
	if len(w) != 8 || len(cur) != 8 {
		return 0
	}
	return int64(binary.BigEndian.Uint64(w) - binary.BigEndian.Uint64(cur))
}

// snapshotEntry: the latest coverage record written by a snapshot (§6: history from a snapshot taken after the
// chunk's source snapshot must not be used).
func (s sinkSide) snapshotEntry(ctx context.Context) int64 {
	var seq int64
	must(s.c.QueryRow(ctx, `SELECT coalesce(max(seq), 0) FROM sink_coverage WHERE slot=$1
		AND state IN ('INITIAL_SNAPSHOT','GAP_RESYNCED','APPROVAL_RESYNCED')`, s.slot).Scan(&seq))
	return seq
}

// skipReason: the sink is not the state of one source position now (open GAP, approval catch-up).
func (s sinkSide) skipReason(ctx context.Context) string {
	var state string
	var catching bool
	must(s.c.QueryRow(ctx, `SELECT coalesce((SELECT state FROM sink_coverage WHERE slot=$1 ORDER BY seq DESC LIMIT 1), ''),
		coalesce((SELECT a.consistent_pos > c.src_pos FROM sink_approval a JOIN sink_cursor c USING (slot) WHERE a.slot=$1), false)`,
		s.slot).Scan(&state, &catching))
	switch {
	case state == "GAP":
		return "open_gap"
	case catching:
		return "approval_catching_up"
	}
	return ""
}

// sinkKeys: the sink's keys of t ordered like the source within (after, upTo]; upTo "" = no upper bound.
func (s sinkSide) sinkKeys(ctx context.Context, t reconTable, after, upTo string) []string {
	q := fmt.Sprintf(`SELECT %s FROM state_rows WHERE tbl=$1`, t.sinkKeyText())
	args := []any{t.name}
	if after != "" {
		args = append(args, after)
		q += fmt.Sprintf(` AND %s > $%d::text::%s`, t.sinkKey(), len(args), t.keyType)
	}
	if upTo != "" {
		args = append(args, upTo)
		q += fmt.Sprintf(` AND %s <= $%d::text::%s`, t.sinkKey(), len(args), t.keyType)
	}
	rows, e := s.c.Query(ctx, q, args...)
	must(e)
	var out []string
	for rows.Next() {
		var k string
		must(rows.Scan(&k))
		out = append(out, k)
	}
	must(rows.Err())
	return out
}

// pks: the sink's pk values of keys ({"<key>": value}); jsonb equality lets the (tbl, pk) indexes serve the lookup.
func (t reconTable) pks(keys []string) []string {
	out := make([]string, len(keys))
	for i, k := range keys {
		b, _ := json.Marshal(map[string]any{t.key: keyValue(k, t.keyType)})
		out[i] = string(b)
	}
	return out
}

// history of the given keys, ascending per key as the collector applied it.
// sinkReader is a connection or a transaction of the sink.
type sinkReader interface {
	Query(ctx context.Context, sql string, args ...any) (pgx.Rows, error)
}

func (s sinkSide) history(ctx context.Context, q sinkReader, t reconTable, keys []string) map[string][]change {
	rows, e := q.Query(ctx, fmt.Sprintf(`SELECT %s, row::text, deleted, src_pos, txn_key FROM raw_changes
		WHERE tbl=$1 AND pk = ANY($2::text[]::jsonb[]) ORDER BY 1, src_pos, src_seq, seq`, t.sinkKeyText()), t.name, t.pks(keys))
	must(e)
	out := map[string][]change{}
	for rows.Next() {
		var k string
		var row []byte
		var del bool
		var pos []byte
		var key string
		must(rows.Scan(&k, &row, &del, &pos, &key))
		var r map[string]any
		if row != nil {
			r = decodeRow(row)
		}
		out[k] = append(out[k], change{bytes.Clone(pos), key, r, del})
	}
	must(rows.Err())
	return out
}

// current: the sink's current rows of keys (state_rows, what cut exports); a missing or deleted row is absent.
func (s sinkSide) current(ctx context.Context, q sinkReader, t reconTable, keys []string) map[string]state {
	rows, e := q.Query(ctx, fmt.Sprintf(`SELECT %s, row::text, deleted FROM state_rows
		WHERE tbl=$1 AND pk = ANY($2::text[]::jsonb[])`, t.sinkKeyText()), t.name, t.pks(keys))
	must(e)
	out := map[string]state{}
	for rows.Next() {
		var k string
		var row []byte
		var del bool
		must(rows.Scan(&k, &row, &del))
		if !del && row != nil {
			out[k] = state{row: decodeRow(row)}
		}
	}
	must(rows.Err())
	for _, k := range keys {
		if _, ok := out[k]; !ok {
			out[k] = state{absent: true}
		}
	}
	return out
}

type finding struct {
	key, kind string
	source    map[string]any
	sink      state
}

// judge compares one chunk read with the sink; keys whose latest candidate is undecided are returned apart.
func (s sinkSide) judge(ctx context.Context, t reconTable, r chunkRead, keys []string) ([]finding, []string) {
	// History and current rows from one sink snapshot: the collector applies both in one transaction.
	tx, e := s.c.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	must(e)
	h, cur := s.history(ctx, tx, t, keys), s.current(ctx, tx, t, keys)
	must(tx.Rollback(ctx))
	var found []finding
	var undecidedKeys []string
	for _, k := range keys {
		want, last, ok := expectedState(r.rule, h[k])
		if !ok {
			undecidedKeys = append(undecidedKeys, k)
			continue
		}
		if kind := classify(r.rows[k], want, t.cols); kind != "" {
			found = append(found, finding{k, kind, r.rows[k], want})
		} else if last && !sinkStateHolds(cur[k], want, t.cols) {
			// The history agrees with the source, but the current row does not hold its last entry.
			found = append(found, finding{k, "sink_state", r.rows[k], cur[k]})
		}
	}
	return found, undecidedKeys
}

func union(a map[string]map[string]any, b []string) []string {
	seen := map[string]bool{}
	var out []string
	for k := range a {
		seen[k] = true
		out = append(out, k)
	}
	for _, k := range b {
		if !seen[k] {
			out = append(out, k)
		}
	}
	sort.Strings(out)
	return out
}

func (s sinkSide) record(ctx context.Context, pass int, t reconTable, r chunkRead, found []finding) {
	tx, e := s.c.Begin(ctx)
	must(e)
	defer tx.Rollback(ctx)
	for _, f := range found {
		pk, _ := json.Marshal(map[string]any{t.key: keyValue(f.key, t.keyType)})
		src, _ := json.Marshal(f.source)
		var snk []byte
		if !f.sink.absent {
			snk, _ = json.Marshal(project(f.sink.row, t.cols))
		}
		_, e = tx.Exec(ctx, `INSERT INTO sink_reconcile(slot,pass,tbl,pk,kind,source_row,sink_row,snapshot,l1)
			VALUES($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb,$8,$9)`, s.slot, pass, t.name, pk, f.kind, nullJSON(src), nullJSON(snk), r.snap, r.l1)
		must(e)
	}
	_, e = tx.Exec(ctx, `INSERT INTO sink_reconcile_tables(slot,tbl,state,keys,pass) VALUES($1,$2,'DIVERGED',$3,$4)
		ON CONFLICT (slot,tbl) DO UPDATE SET state='DIVERGED', keys=EXCLUDED.keys, pass=EXCLUDED.pass, utc=now()`,
		s.slot, t.name, len(found), pass)
	must(e)
	must(tx.Commit(ctx))
	event("reconcile_diverged", map[string]any{"table": t.name, "keys": len(found), "sample": sampleOf(found), "pass": pass,
		"snapshot": r.snap, "l1": s.posText(r.l1)})
}

func keyValue(k, typ string) any {
	if strings.Contains(typ, "int") {
		v, e := strconv.ParseInt(k, 10, 64)
		must(e)
		return v
	}
	return k
}

func nullJSON(b []byte) any {
	if b == nil || string(b) == "null" {
		return nil
	}
	return string(b)
}

// release: a DIVERGED table whose pass after the divergence ended with no finding is EQUAL again.
func (s sinkSide) release(ctx context.Context, t reconTable, pass int) {
	tag, e := s.c.Exec(ctx, `UPDATE sink_reconcile_tables SET state='EQUAL', utc=now()
		WHERE slot=$1 AND tbl=$2 AND state='DIVERGED' AND pass < $3`, s.slot, t.name, pass)
	must(e)
	if tag.RowsAffected() == 1 {
		event("reconcile_released", map[string]any{"table": t.name, "pass": pass})
	}
}

// reconcile <source-dsn> <sink-dsn> <slot> <primary|standby>: one ordinary connection to the collection node
// under its own account (verdandi_reconcile), chunks in key order over every approved table, one pass after another.
func reconcile(sourceDSN, sinkDSN, slot, node string) {
	cfg := reconcileSettings()
	ctx := context.Background()
	src := paced(openSource(ctx, sourceDSN, node), cfg.rate)
	defer src.close(ctx)
	if b, ok := src.sourceAdapter.(batchReader); ok && cfg.batch == 0 {
		cfg.batch = b.readBatch()
	}
	if l, ok := src.sourceAdapter.(waitLimiter); ok && !envSet("VERDANDI_RECONCILE_WAIT_S") {
		cfg.wait = l.waitLimit()
	}
	if cfg.batch < 1 {
		cfg.batch = 1
	}
	gate, e := newSourceGate(cfg, src, "reconciler-"+slot)
	must(e)
	defer gate.release()
	src.permit = gate.wait // before every source read, recheck included (reconcile_pace.go)
	c, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer c.Close(ctx)
	for { // the collector creates sink_cursor at its first start; the schema below alters it
		var ready bool
		must(c.QueryRow(ctx, `SELECT to_regclass('sink_cursor') IS NOT NULL`).Scan(&ready))
		if ready {
			break
		}
		time.Sleep(5 * time.Second)
	}
	_, e = c.Exec(ctx, reconcileSchema)
	must(e)
	s := sinkSide{c, slot, src.posText, gate.release}
	pass := 0
	for {
		var version int
		var columns string
		if c.QueryRow(ctx, `SELECT version, columns FROM sink_approval WHERE slot=$1`, slot).Scan(&version, &columns) != nil || version == 0 {
			event("reconcile_no_approval", map[string]any{"slot": slot})
			time.Sleep(5 * time.Second)
			continue
		}
		if src.broken && !src.resetSource(reconTable{name: "-"}) { // idle through a wait: the metadata query needs a live session
			time.Sleep(5 * time.Second)
			continue
		}
		tables := src.tables(ctx, c, columns)
		if len(tables) == 0 {
			event("reconcile_no_tables", map[string]any{"slot": slot, "version": version})
			time.Sleep(30 * time.Second)
			continue
		}
		// Passes only grow, also across approval versions: release compares a DIVERGED table's pass with later ones.
		start, after := "", ""
		var pv, pp int
		var ptbl string
		var plast *string
		if c.QueryRow(ctx, `SELECT version, pass, tbl, last_key FROM sink_reconcile_progress WHERE slot=$1`, slot).
			Scan(&pv, &pp, &ptbl, &plast) == nil {
			if pv == version && pp >= pass {
				pass, start = pp, ptbl
				if plast != nil {
					after = *plast
				}
				event("reconcile_resumed", map[string]any{"pass": pass, "table": ptbl, "after": after})
			} else if pp >= pass {
				pass = pp + 1
			}
		}
		if pass == 0 {
			pass = 1
		}
		changed := false
		for !changed {
			for _, t := range tables {
				if start != "" && t.name < start {
					continue
				}
				if t.name != start {
					after = ""
				}
				start = ""
				var ok bool
				if after, ok = s.table(ctx, cfg, src, t, version, pass, after); !ok {
					changed = true // the approval version changed: start a new pass with its columns
					break
				}
				after = ""
			}
			if changed {
				break
			}
			event("reconcile_pass", map[string]any{"pass": pass, "tables": len(tables), "version": version})
			if cfg.passes > 0 && pass >= cfg.passes {
				return
			}
			pass++
		}
	}
}

// table reconciles t from after to its end; false when the approval version changed meanwhile.
// readChunk: one chunk of a batch, with the key it was read after.
type readChunk struct {
	r      chunkRead
	after  string // the chunk's start key
	readMS int64
}

// readBatch reads up to max chunks back to back from after, calling gap between reads, and returns them with the
// furthest of their wait targets. It ends at a chunk that is not full. A read error after the first chunk ends the
// batch without an error (what was read is judged; the failed chunk is read first in the next batch); an error on
// the first read is returned.
func readBatch(max int, after string, gap func(), read func(from string) (chunkRead, int64, error)) ([]readChunk, []byte, error) {
	if max < 1 {
		max = 1
	}
	var batch []readChunk
	from := after
	for len(batch) < max {
		if len(batch) > 0 {
			gap()
		}
		r, ms, e := read(from)
		if e != nil {
			if len(batch) > 0 {
				break
			}
			return nil, nil, e
		}
		batch = append(batch, readChunk{r, from, ms})
		if !r.full {
			break
		}
		from = r.lastKey
	}
	w := batch[0].r.l1
	for _, b := range batch[1:] {
		if bytes.Compare(b.r.l1, w) > 0 {
			w = b.r.l1
		}
	}
	return batch, w, nil
}

func (s sinkSide) table(ctx context.Context, cfg reconcileConfig, src sourceAdapter, t reconTable, version, pass int, after string) (string, bool) {
	// unsettled: keys left without a verdict in this pass (undecided band, failed recheck); the table is released
	// only by a pass that judged every key and found nothing. A resumed pass did not see its earlier chunks.
	n, findings, unsettled := cfg.chunk, 0, 0
	if after != "" {
		unsettled++
	}
chunks:
	for {
		save := func(last string) {
			_, e := s.c.Exec(ctx, `INSERT INTO sink_reconcile_progress(slot,version,pass,tbl,last_key) VALUES($1,$2,$3,$4,$5)
				ON CONFLICT (slot) DO UPDATE SET version=$2, pass=$3, tbl=$4, last_key=$5, utc=now()`, s.slot, version, pass, t.name, last)
			must(e)
		}
		var v int
		must(s.c.QueryRow(ctx, `SELECT version FROM sink_approval WHERE slot=$1`, s.slot).Scan(&v))
		if v != version {
			event("reconcile_version_changed", map[string]any{"from": version, "to": v})
			return "", false
		}
		if why := s.skipReason(ctx); why != "" {
			event("reconcile_wait_sink", map[string]any{"table": t.name, "reason": why})
			time.Sleep(5 * time.Second)
			continue
		}
		save(after)
		entry := s.snapshotEntry(ctx)
		// Up to cfg.batch chunks back to back (each read takes the lease right before it), then one wait for the sink
		// to reach the furthest of their wait targets: a sink applied through that position is applied through each
		// chunk's own, and each chunk is judged with its own rule. A wait timeout or a snapshot entry reads the batch again.
		batch, w, e := readBatch(cfg.batch, after, func() { time.Sleep(cfg.gap) }, func(from string) (chunkRead, int64, error) {
			t0 := time.Now()
			r, e := src.read(ctx, t, from, nil, n, cfg.timeoutMS)
			return r, (time.Since(t0) - r.paced).Milliseconds(), e
		})
		if e != nil {
			var ok bool
			if n, ok = nextChunkSize(n, cfg.minChunk); ok {
				event("reconcile_chunk_retry", map[string]any{"table": t.name, "rows": n, "error": e.Error()})
				continue chunks
			}
			event("reconcile_stalled", map[string]any{"table": t.name, "error": e.Error()})
			return "", true
		}
		ok, wt := s.waitApplied(ctx, w, cfg.wait)
		markIdle(src, wt)
		if !ok {
			event("reconcile_wait_timeout", map[string]any{"table": t.name, "l1": s.posText(w), "behind": wt.behind})
			continue
		}
		switch why := s.afterWait(ctx, version); why {
		case "":
		case "version_changed":
			return "", false
		default:
			event("reconcile_chunk_dropped", map[string]any{"table": t.name, "reason": why})
			continue
		}
		if s.snapshotEntry(ctx) != entry {
			event("reconcile_chunk_dropped", map[string]any{"table": t.name, "reason": "snapshot_entry"})
			continue
		}
		for i, b := range batch {
			r, from, readMS := b.r, b.after, b.readMS
			if i > 0 {
				wt.ms = 0 // the batch's one wait is reported on its first chunk
			}
			upTo := r.lastKey
			if !r.full {
				upTo = ""
			}
			keys := union(r.rows, s.sinkKeys(ctx, t, from, upTo))
			t1 := time.Now()
			found, und := s.judge(ctx, t, r, keys)
			event("reconcile_chunk", map[string]any{"table": t.name, "pass": pass, "rows": len(r.rows), "read_ms": readMS,
				"paced_ms": r.paced.Milliseconds(), "wait_ms": wt.ms, "via": wt.via, "behind": wt.behind, "judge_ms": time.Since(t1).Milliseconds(),
				"batch": len(batch)})
			if len(und) > 0 {
				unsettled += len(und)
				event("reconcile_undecided", map[string]any{"table": t.name, "keys": len(und)})
			}
			if len(found) > 0 {
				ks := make([]string, len(found))
				for i, f := range found {
					ks[i] = f.key
				}
				rr, e := src.read(ctx, t, "", ks, 0, cfg.timeoutMS)
				ok, stale := false, ""
				if e == nil {
					var wt2 waited
					ok, wt2 = s.waitApplied(ctx, rr.l1, cfg.wait)
					markIdle(src, wt2)
					if ok {
						if stale = s.afterWait(ctx, version); stale == "version_changed" {
							return "", false
						}
					}
				}
				if stale != "" {
					// The sink is not the state of one source position now: the rest of the batch is read again
					// after this chunk once the reason is gone (the loop's skip check waits for it).
					unsettled += len(found)
					event("reconcile_recheck_skipped", map[string]any{"table": t.name, "keys": len(found), "reason": stale})
					if !r.full {
						return "", true
					}
					after = r.lastKey
					continue chunks
				}
				if ok && s.snapshotEntry(ctx) == entry {
					again, und2 := s.judge(ctx, t, rr, ks)
					unsettled += len(und2)
					if len(again) > 0 {
						s.record(ctx, pass, t, rr, again)
						findings += len(again)
					} else if len(und2) == 0 {
						event("reconcile_transient", map[string]any{"table": t.name, "keys": len(found), "sample": sampleOf(found),
							"snapshot": r.snap, "l0": s.posText(r.l0), "l1": s.posText(r.l1)})
					}
				} else {
					unsettled += len(found)
					event("reconcile_recheck_skipped", map[string]any{"table": t.name, "keys": len(found)})
				}
			}
			if !r.full {
				if findings == 0 && unsettled == 0 {
					s.release(ctx, t, pass)
				}
				return "", true
			}
		}
		after = batch[len(batch)-1].r.lastKey
		time.Sleep(cfg.gap)
	}
}

// markIdle: a source session idle through a wait of idleSessionReset or more (successful or not) is replaced before
// the next source statement (pacedSource.broken), since a profile IDLE_TIME or a firewall may have dropped it.
func markIdle(src sourceAdapter, wt waited) {
	if p, ok := src.(*pacedSource); ok && time.Duration(wt.ms)*time.Millisecond >= idleSessionReset {
		p.broken = true
	}
}

// afterWait: the approval version and the skip reasons were checked before the batch was read; a long wait
// (Oracle, waitLimit) leaves more time for them to change, so they are checked again after a successful wait and
// before any verdict. "" when the batch may be judged, "version_changed" (reported here) or a skip reason.
func (s sinkSide) afterWait(ctx context.Context, version int) string {
	var v int
	must(s.c.QueryRow(ctx, `SELECT version FROM sink_approval WHERE slot=$1`, s.slot).Scan(&v))
	if v != version {
		event("reconcile_version_changed", map[string]any{"from": version, "to": v})
		return "version_changed"
	}
	return s.skipReason(ctx)
}

// sampleOf: up to five findings as kind:key.
func sampleOf(found []finding) []string {
	out := []string{}
	for i, f := range found {
		if i == 5 {
			break
		}
		out = append(out, f.kind+":"+f.key)
	}
	return out
}
