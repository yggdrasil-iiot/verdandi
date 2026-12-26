package main

import (
	"context"
	"database/sql"
	"encoding/binary"
	"fmt"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// MySQL source adapter of the reconciler (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3,
// docs/M1-MYSQL-GTID-SNAPSHOT-20261113.md). One session under the reconciler's own account. A chunk read is:
// G0 = @@GLOBAL.gtid_executed, then START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY, G1, the chunk SELECT
// (bounded by max_execution_time), G2, COMMIT. The rule uses G0 only (mysqlVisibility); the sink wait target is
// G2, read after the chunk SELECT, because M1 saw snapshots holding changes above G1. A change the snapshot saw
// above G2 and not yet in the sink shows as a finding the recheck clears (reconcile_transient).
//
// First version: approved tables with a single-column primary key that is an integer (unsigned bigint is left out,
// its values do not fit the sink's bigint) or a string under a binary NO PAD collation (utf8mb4_0900_bin: code
// point order, the order of the sink's C collation on UTF-8, and no trailing-space folding), and a source whose
// gtid_executed is one UUID numbered from 1.

type mysqlSource struct {
	db      *sql.DB
	c       *sql.Conn
	node    string                     // source | replica
	timeout int                        // max_execution_time set on the session, ms
	times   map[string]map[string]bool // table -> its approved DATETIME and TIMESTAMP columns
}

// mysqlTimeFormat renders DATETIME and TIMESTAMP as RFC 3339 in UTC (the session's time_zone is +00:00), the form
// the MySQL collector writes Debezium's timestamps in (src/intake-pg MySqlMain), so sameValue compares instants.
const mysqlTimeFormat = "%Y-%m-%dT%H:%i:%s.%fZ"

// mysqlKeyCast maps a MySQL key column to the PostgreSQL type (and collation) the sink casts its key text to.
func mysqlKeyCast(dataType string, unsigned bool, collation, pad string) (cast, collate string, ok bool) {
	switch dataType {
	case "tinyint":
		return "smallint", "", true
	case "smallint":
		if unsigned {
			return "integer", "", true
		}
		return "smallint", "", true
	case "mediumint":
		return "integer", "", true
	case "int":
		if unsigned {
			return "bigint", "", true
		}
		return "integer", "", true
	case "bigint":
		if unsigned {
			return "", "", false
		}
		return "bigint", "", true
	case "varchar", "char":
		if collation == "utf8mb4_0900_bin" && pad == "NO PAD" {
			return "text", "C", true
		}
	}
	return "", "", false
}

// quoteMySQL quotes one identifier with backticks.
func quoteMySQL(name string) string { return "`" + strings.ReplaceAll(name, "`", "``") + "`" }

// mysqlTableName: db.table quoted.
func mysqlTableName(name string) string {
	db, tbl, _ := strings.Cut(name, ".")
	return quoteMySQL(db) + "." + quoteMySQL(tbl)
}

// isMySQLDSN: a go-sql-driver DSN (user:password@tcp(host:port)/db...), as opposed to a PostgreSQL one.
func isMySQLDSN(dsn string) bool { return strings.Contains(dsn, "@tcp(") }

func connectMySQLSource(ctx context.Context, dsn, node string) *mysqlSource {
	db, e := sql.Open("mysql", dsn)
	must(e)
	db.SetMaxOpenConns(1)
	var c *sql.Conn
	for i := 0; ; i++ {
		if c, e = db.Conn(ctx); e == nil {
			if e = c.PingContext(ctx); e == nil || i == 10 {
				break
			}
			c.Close()
		} else if i == 10 {
			break
		}
		event("reconcile_source_retry", map[string]any{"error": e.Error()})
		time.Sleep(2 * time.Second)
	}
	must(e)
	_, e = c.ExecContext(ctx, "SET SESSION time_zone = '+00:00'")
	must(e)
	return &mysqlSource{db: db, c: c, node: node, times: map[string]map[string]bool{}}
}

func (m *mysqlSource) close(context.Context) {
	m.c.Close()
	m.db.Close()
}

// reset replaces the session after a read was cut at the lease end (reconcile_pace.go): the physical connection is
// discarded (discardConn; Close alone would return it to the pool, and a cancelled one may still be usable), and a
// new one gets the session settings again. The server may go on running a cut SELECT until its
// MAX_EXECUTION_TIME hint, which statementMS sets to end at the read's cut point.
func (m *mysqlSource) reset(ctx context.Context) error {
	discardConn(m.c)
	c, e := m.db.Conn(ctx)
	if e != nil {
		return e
	}
	if _, e = c.ExecContext(ctx, "SET SESSION time_zone = '+00:00'"); e != nil {
		discardConn(c)
		return e
	}
	m.c = c
	m.timeout = 0 // max_execution_time is set again at the next read
	return nil
}

// posText renders an 8-byte position as the GTID number.
func (*mysqlSource) posText(p []byte) string {
	if len(p) != 8 {
		return fmt.Sprintf("%x", p)
	}
	return fmt.Sprintf("gno %d", binary.BigEndian.Uint64(p))
}

func (m *mysqlSource) tables(ctx context.Context, sink *pgx.Conn, columns string) []reconTable {
	by := map[string][]string{}
	for _, c := range strings.Split(columns, ",") {
		if i := strings.LastIndex(c, "."); i > 0 {
			by[c[:i]] = append(by[c[:i]], c[i+1:])
		}
	}
	var out []reconTable
	for name, cols := range by {
		db, tbl, ok := strings.Cut(name, ".")
		if !ok {
			event("reconcile_unsupported_key", map[string]any{"table": name, "name": "expected db.table"})
			continue
		}
		rows, e := m.c.QueryContext(ctx, `SELECT k.COLUMN_NAME, c.DATA_TYPE, c.COLUMN_TYPE LIKE '%unsigned%',
			  COALESCE(c.COLLATION_NAME, ''), COALESCE(co.PAD_ATTRIBUTE, '')
			FROM information_schema.KEY_COLUMN_USAGE k JOIN information_schema.COLUMNS c
			  ON c.TABLE_SCHEMA = k.TABLE_SCHEMA AND c.TABLE_NAME = k.TABLE_NAME AND c.COLUMN_NAME = k.COLUMN_NAME
			LEFT JOIN information_schema.COLLATIONS co ON co.COLLATION_NAME = c.COLLATION_NAME
			WHERE k.TABLE_SCHEMA = ? AND k.TABLE_NAME = ? AND k.CONSTRAINT_NAME = 'PRIMARY'`, db, tbl)
		must(e)
		type key struct {
			col, typ, collation, pad string
			unsigned                 bool
		}
		var keys []key
		for rows.Next() {
			var k key
			must(rows.Scan(&k.col, &k.typ, &k.unsigned, &k.collation, &k.pad))
			keys = append(keys, k)
		}
		must(rows.Err())
		rows.Close()
		if len(keys) != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_columns": len(keys)})
			continue
		}
		cast, collate, ok := mysqlKeyCast(strings.ToLower(keys[0].typ), keys[0].unsigned, keys[0].collation, keys[0].pad)
		if !ok {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_type": keys[0].typ, "unsigned": keys[0].unsigned,
				"collation": keys[0].collation})
			continue
		}
		if !slices.Contains(cols, keys[0].col) {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_not_approved": keys[0].col})
			continue
		}
		trows, e := m.c.QueryContext(ctx, `SELECT COLUMN_NAME FROM information_schema.COLUMNS
			WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? AND DATA_TYPE IN ('datetime', 'timestamp')`, db, tbl)
		must(e)
		m.times[name] = map[string]bool{}
		for trows.Next() {
			var c string
			must(trows.Scan(&c))
			m.times[name][c] = true
		}
		must(trows.Err())
		trows.Close()
		out = append(out, reconTable{name: name, key: keys[0].col, keyType: cast, collate: collate, cols: cols})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out
}

func (m *mysqlSource) executed(ctx context.Context, q *sql.Conn) (string, int64, error) {
	var set string
	if e := q.QueryRowContext(ctx, "SELECT @@GLOBAL.gtid_executed").Scan(&set); e != nil {
		return "", 0, e
	}
	return parseExecuted(set)
}

// read reads keys after `after` ("" = from the start) or, with keys, exactly those keys.
func (m *mysqlSource) read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	var r chunkRead
	if timeoutMS != m.timeout {
		if _, e := m.c.ExecContext(ctx, fmt.Sprintf("SET SESSION max_execution_time = %d", timeoutMS)); e != nil {
			return r, e
		}
		m.timeout = timeoutMS
	}
	id, g0, e := m.executed(ctx, m.c)
	if e != nil {
		return r, e
	}
	// database/sql has no CONSISTENT SNAPSHOT option, so the session's transaction is driven by statements; the
	// session is this adapter's alone (SetMaxOpenConns 1, one Conn).
	if _, e = m.c.ExecContext(ctx, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"); e != nil {
		return r, e
	}
	done := false
	defer func() {
		if !done {
			m.c.ExecContext(context.WithoutCancel(ctx), "ROLLBACK")
		}
	}()
	_, g1, e := m.executed(ctx, m.c)
	if e != nil {
		return r, e
	}
	cols := make([]string, len(t.cols))
	for i, c := range t.cols {
		v := quoteMySQL(c)
		if m.times[t.name][c] {
			v = fmt.Sprintf("DATE_FORMAT(%s, '%s')", v, mysqlTimeFormat)
		}
		cols[i] = fmt.Sprintf("'%s', %s", strings.ReplaceAll(c, "'", "''"), v)
	}
	k, name := quoteMySQL(t.key), mysqlTableName(t.name)
	sel := fmt.Sprintf("SELECT CAST(%s AS CHAR), JSON_OBJECT(%s) FROM %s", k, strings.Join(cols, ", "), name)
	var q string
	var args []any
	switch {
	case len(keys) > 0:
		q = fmt.Sprintf("%s WHERE %s IN (%s)", sel, k, strings.TrimSuffix(strings.Repeat("?,", len(keys)), ","))
		for _, x := range keys {
			args = append(args, x)
		}
	case keys != nil:
		q = sel + " WHERE FALSE"
	case after == "":
		q = fmt.Sprintf("%s ORDER BY %s LIMIT %d", sel, k, n)
	default:
		q = fmt.Sprintf("%s WHERE %s > ? ORDER BY %s LIMIT %d", sel, k, k, n)
		args = []any{after}
	}
	ms, e := statementMS(ctx, timeoutMS) // right before the data statement; the session's max_execution_time is the full one
	if e != nil {
		return r, e
	}
	q = fmt.Sprintf("SELECT /*+ MAX_EXECUTION_TIME(%d) */ %s", ms, strings.TrimPrefix(q, "SELECT "))
	rows, e := m.c.QueryContext(ctx, q, args...)
	if e != nil {
		return r, e
	}
	r.rows = map[string]map[string]any{}
	count := 0
	for rows.Next() {
		var key string
		var raw []byte
		if e = rows.Scan(&key, &raw); e != nil {
			rows.Close()
			return r, e
		}
		r.rows[key] = decodeRow(raw)
		r.lastKey = key
		count++
	}
	if e = rows.Err(); e != nil {
		return r, e
	}
	rows.Close()
	_, g2, e := m.executed(ctx, m.c)
	if e != nil {
		return r, e
	}
	r.rule = mysqlVisibility{uuid: id, g0: uint64(g0)}
	r.snap = fmt.Sprintf("mysql:%s:g0=%d,g1=%d,g2=%d", id, g0, g1, g2)
	r.l0, r.l1 = gnoBytes(g0), gnoBytes(g2)
	r.full = keys == nil && count == n
	_, e = m.c.ExecContext(ctx, "COMMIT")
	done = e == nil
	return r, e
}

// openSource picks the source adapter by the DSN's form: a go-sql-driver DSN is MySQL (node source | replica), an
// oracle:// URL Oracle (node primary), a sqlserver:// URL SQL Server (node primary), anything else PostgreSQL (node
// primary | standby).
func openSource(ctx context.Context, dsn, node string) sourceAdapter {
	if isOracleDSN(dsn) {
		return connectOracleSource(ctx, dsn, node)
	}
	if isMySQLDSN(dsn) {
		return connectMySQLSource(ctx, dsn, node)
	}
	if isMSSQLDSN(dsn) {
		if node != "primary" {
			panic("reconcile: SQL Server sources are read on the primary only, got node " + node)
		}
		return connectMSSQLSource(ctx, dsn, node)
	}
	return connectSource(ctx, dsn, node)
}
