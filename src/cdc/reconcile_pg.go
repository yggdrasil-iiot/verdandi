package main

import (
	"context"
	"encoding/binary"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// PostgreSQL source adapter of the reconciler (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3): table
// discovery, the chunk read in one REPEATABLE READ READ ONLY transaction with L0 before it and the snapshot and
// L1 in its first statement (docs/RECONCILIATION-DESIGN-20261030.md §3 step 1), and LSN positions.

type pgSource struct {
	c    *pgx.Conn
	node string // primary | standby
	dsn  string
}

func lsnOf(s string) uint64 { // X/Y text
	hi, lo, _ := strings.Cut(s, "/")
	a, e1 := strconv.ParseUint(hi, 16, 32)
	b, e2 := strconv.ParseUint(lo, 16, 32)
	must(e1)
	must(e2)
	return a<<32 | b
}

func posBytes(v uint64) []byte { b := make([]byte, 8); binary.BigEndian.PutUint64(b, v); return b }

func lsnText(v uint64) string { return fmt.Sprintf("%X/%X", v>>32, uint32(v)) }

// posText renders an 8-byte LSN position as X/Y.
func (pgSource) posText(p []byte) string {
	if len(p) != 8 {
		return fmt.Sprintf("%x", p)
	}
	return lsnText(binary.BigEndian.Uint64(p))
}

// connectSource: its own account of one session (docs/SOURCE-DBA-CHECKLIST-PG.md §4). A session of a stopped
// reconciler can still count against the limit for a moment, so a refused connection is tried again.
func connectSource(ctx context.Context, dsn, node string) *pgSource {
	var src *pgx.Conn
	var e error
	for i := 0; ; i++ {
		if src, e = pgx.Connect(ctx, dsn); e == nil || i == 10 {
			break
		}
		event("reconcile_source_retry", map[string]any{"error": e.Error()})
		time.Sleep(2 * time.Second)
	}
	must(e)
	return &pgSource{src, node, dsn}
}

func (p *pgSource) close(ctx context.Context) { p.c.Close(ctx) }

// reset replaces the session after a read was cut at the lease end (reconcile_pace.go). pgx has already closed a
// connection whose query context ended (the server's backend ends with it); Close is bounded in case it did not.
func (p *pgSource) reset(ctx context.Context) error {
	cctx, cancel := context.WithTimeout(ctx, time.Second)
	p.c.Close(cctx)
	cancel()
	c, e := pgx.Connect(ctx, p.dsn)
	if e != nil {
		return e
	}
	p.c = c
	return nil
}

// tables: the approved tables and columns (sink_approval.columns, schema.table.column) with their single-column
// primary key; tables the reconciler cannot order like the source are reported and left out.
func (p *pgSource) tables(ctx context.Context, sink *pgx.Conn, columns string) []reconTable {
	by := map[string][]string{}
	for _, c := range strings.Split(columns, ",") {
		if i := strings.LastIndex(c, "."); i > 0 {
			by[c[:i]] = append(by[c[:i]], c[i+1:])
		}
	}
	var out []reconTable
	for name, cols := range by {
		rows, e := p.c.Query(ctx, `SELECT a.attname, format_type(a.atttypid, NULL),
			CASE WHEN a.attcollation = 0 THEN '' WHEN co.collname = 'default'
			  THEN (SELECT datcollate FROM pg_database WHERE datname = current_database()) ELSE co.collname END
			FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
			LEFT JOIN pg_collation co ON co.oid = a.attcollation
			WHERE i.indrelid = $1::regclass AND i.indisprimary`, name)
		must(e)
		var keys [][3]string
		for rows.Next() {
			var k [3]string
			must(rows.Scan(&k[0], &k[1], &k[2]))
			keys = append(keys, k)
		}
		must(rows.Err())
		if len(keys) != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_columns": len(keys)})
			continue
		}
		switch keys[0][1] { // key text must equal the sink's pk->>key rendering
		case "bigint", "integer", "smallint", "text", "character varying":
		default:
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_type": keys[0][1]})
			continue
		}
		if !slices.Contains(cols, keys[0][0]) { // the chunk query orders and reports by the key
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_not_approved": keys[0][0]})
			continue
		}
		t := reconTable{name: name, key: keys[0][0], keyType: keys[0][1], collate: keys[0][2], cols: cols}
		if t.collate == "POSIX" {
			t.collate = "C"
		}
		if t.collate != "" && sink != nil { // nil sink: source-only mode, which never compares on the sink
			var n int
			must(sink.QueryRow(ctx, `SELECT count(*) FROM pg_collation WHERE collname=$1`, t.collate).Scan(&n))
			if n == 0 {
				event("reconcile_unsupported_key", map[string]any{"table": name, "collation": t.collate})
				continue
			}
		}
		out = append(out, t)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out
}

func l0Expr(node string) string {
	if node == "standby" {
		return "pg_last_wal_replay_lsn()::text"
	}
	return "pg_current_wal_insert_lsn()::text"
}

// read reads keys after `after` ("" = from the start) or, with keys, exactly those keys.
func (p *pgSource) read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	src, node := p.c, p.node
	var r chunkRead
	var l0 string
	if e := src.QueryRow(ctx, "SELECT "+l0Expr(node)).Scan(&l0); e != nil {
		return r, e
	}
	v := visibility{node: node, l0: lsnOf(l0)}
	tx, e := src.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if e != nil {
		return r, e
	}
	defer tx.Rollback(ctx)
	ms, e := statementMS(ctx, timeoutMS) // after the position statement and BEGIN; the snapshot SELECT is short
	if e != nil {
		return r, e
	}
	if _, e = tx.Exec(ctx, fmt.Sprintf("SET LOCAL statement_timeout = %d", ms)); e != nil { // takes no snapshot
		return r, e
	}
	l1Expr := "pg_current_wal_insert_lsn()::text"
	if node == "standby" {
		l1Expr = "coalesce(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn())::text" // NULL when not streaming
	}
	var l1 string
	if e = tx.QueryRow(ctx, "SELECT pg_current_snapshot()::text, "+l1Expr).Scan(&r.snap, &l1); e != nil {
		return r, e
	}
	v.l1 = lsnOf(l1)
	v.snap, e = parseSnapshot(r.snap)
	must(e)
	r.rule, r.l0, r.l1 = v, posBytes(v.l0), posBytes(v.l1)
	cols := strings.Join(t.cols, ", ")
	// Keys travel as text and are cast on the server (pgx does not encode a Go string as bigint).
	q := fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s WHERE %s > $1::text::%s ORDER BY %s LIMIT %d) x`,
		t.key, cols, t.name, t.key, t.keyType, t.key, n)
	args := []any{after}
	if keys != nil {
		q = fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s WHERE %s = ANY($1::text[]::%s[])) x`,
			t.key, cols, t.name, t.key, t.keyType)
		args = []any{keys}
	} else if after == "" {
		q = fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s ORDER BY %s LIMIT %d) x`,
			t.key, cols, t.name, t.key, n)
		args = nil
	}
	rows, e := tx.Query(ctx, q, args...)
	if e != nil {
		return r, e
	}
	r.rows = map[string]map[string]any{}
	count := 0
	for rows.Next() {
		var k string
		var raw []byte
		if e = rows.Scan(&k, &raw); e != nil {
			return r, e
		}
		r.rows[k] = decodeRow(raw)
		r.lastKey = k
		count++
	}
	if e = rows.Err(); e != nil {
		return r, e
	}
	r.full = keys == nil && count == n
	return r, tx.Commit(ctx)
}
