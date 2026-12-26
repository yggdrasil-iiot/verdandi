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

// Oracle source adapter of the reconciler (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3,
// docs/O1-ORACLE-SCN-VISIBILITY-20261113.md). One session under the reconciler's own account, local to the PDB. A
// chunk read is two statements: s = V$DATABASE.CURRENT_SCN, then the chunk SELECT ... AS OF SCN s (Flashback Query:
// no lock, no transaction), bounded by the statement's context deadline. The rule is exact (oracleVisibility): commit
// SCN <= s visible, above hidden; the sink wait target is s itself.
//
// Privileges: CREATE SESSION, SELECT on V_$DATABASE, SELECT and FLASHBACK on each approved table
// (experiments/vslice/mes_env_oracle.py). AS OF SCN s needs undo back to s, which a chunk statement read right after s
// has: ORA-01555 (snapshot too old) and ORA-01466 (table definition changed) only end the chunk, which is retried
// smaller like a timeout.
//
// First version: approved tables with a single-column primary key that is NUMBER(p,0) with p <= 18 (fits the sink's
// bigint) or VARCHAR2 (ordered under NLS_SORT=BINARY: byte order of AL32UTF8, which is code point order, the order of
// the sink's C collation). Names are SCHEMA.TABLE and COLUMN as Oracle stores them (unquoted identifiers upper-case);
// the command line's names are upper-cased. DATE and TIMESTAMP columns are read as RFC 3339 text in UTC (DATE and
// TIMESTAMP hold UTC wall times; zoned types are converted with SYS_EXTRACT_UTC).

type oracleSource struct {
	db    *sql.DB
	c     *sql.Conn
	node  string
	times map[string]map[string]string // table -> approved time column -> its read expression
}

// oracleTimeFormat renders a TIMESTAMP(6) as RFC 3339 in UTC with six fraction digits, the form of mysqlTimeFormat.
const oracleTimeFormat = `YYYY-MM-DD"T"HH24:MI:SS.FF6"Z"`

// oracleKeyCast maps an Oracle key column to the PostgreSQL type (and collation) the sink casts its key text to.
func oracleKeyCast(dataType string, precision, scale int, hasPrecision bool) (cast, collate string, ok bool) {
	switch dataType {
	case "NUMBER":
		if hasPrecision && scale == 0 && precision >= 1 && precision <= 18 {
			return "bigint", "", true
		}
	case "VARCHAR2":
		return "text", "C", true
	}
	return "", "", false
}

// quoteOracle quotes one identifier with double quotes (the stored, case-sensitive name).
func quoteOracle(name string) string { return `"` + strings.ReplaceAll(name, `"`, `""`) + `"` }

// oracleTableName: SCHEMA.TABLE quoted.
func oracleTableName(name string) string {
	owner, tbl, _ := strings.Cut(name, ".")
	return quoteOracle(owner) + "." + quoteOracle(tbl)
}

// oracleTimeExpr reads a DATE or TIMESTAMP column as UTC RFC 3339 text; "" for other types.
func oracleTimeExpr(col, dataType string) string {
	q := quoteOracle(col)
	switch {
	case dataType == "DATE":
		return fmt.Sprintf("TO_CHAR(CAST(%s AS TIMESTAMP(6)), '%s')", q, oracleTimeFormat)
	case strings.HasPrefix(dataType, "TIMESTAMP") && strings.Contains(dataType, "TIME ZONE"):
		return fmt.Sprintf("TO_CHAR(CAST(SYS_EXTRACT_UTC(%s) AS TIMESTAMP(6)), '%s')", q, oracleTimeFormat)
	case strings.HasPrefix(dataType, "TIMESTAMP"):
		return fmt.Sprintf("TO_CHAR(CAST(%s AS TIMESTAMP(6)), '%s')", q, oracleTimeFormat)
	}
	return ""
}

func connectOracleSource(ctx context.Context, dsn, node string) *oracleSource {
	db, e := sql.Open("oracle", dsn)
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
	_, e = c.ExecContext(ctx, "ALTER SESSION SET NLS_SORT = BINARY NLS_COMP = BINARY TIME_ZONE = '+00:00'")
	must(e)
	return &oracleSource{db: db, c: c, node: node, times: map[string]map[string]string{}}
}

func (o *oracleSource) close(context.Context) {
	o.c.Close()
	o.db.Close()
}

// reset replaces the session after a read was cut at the lease end (reconcile_pace.go): the physical connection is
// discarded (discardConn; Close alone would return it to the pool, and a cancelled one may still be usable), and a
// new one gets the session settings again.
func (o *oracleSource) reset(ctx context.Context) error {
	discardConn(o.c)
	c, e := o.db.Conn(ctx)
	if e != nil {
		return e
	}
	if _, e = c.ExecContext(ctx, "ALTER SESSION SET NLS_SORT = BINARY NLS_COMP = BINARY TIME_ZONE = '+00:00'"); e != nil {
		discardConn(c)
		return e
	}
	o.c = c
	return nil
}

// posText renders a position as its commit SCN.
func (*oracleSource) posText(p []byte) string {
	if len(p) < 8 {
		return fmt.Sprintf("%x", p)
	}
	return fmt.Sprintf("scn %d", binary.BigEndian.Uint64(p[:8]))
}

func (o *oracleSource) tables(ctx context.Context, sink *pgx.Conn, columns string) []reconTable {
	by := map[string][]string{}
	for _, c := range strings.Split(columns, ",") {
		c = strings.ToUpper(strings.TrimSpace(c))
		if i := strings.LastIndex(c, "."); i > 0 {
			by[c[:i]] = append(by[c[:i]], c[i+1:])
		}
	}
	var out []reconTable
	for name, cols := range by {
		owner, tbl, ok := strings.Cut(name, ".")
		if !ok {
			event("reconcile_unsupported_key", map[string]any{"table": name, "name": "expected SCHEMA.TABLE"})
			continue
		}
		rows, e := o.c.QueryContext(ctx, `SELECT cc.COLUMN_NAME, tc.DATA_TYPE, NVL(tc.DATA_PRECISION, -1), NVL(tc.DATA_SCALE, 0)
			FROM ALL_CONSTRAINTS k JOIN ALL_CONS_COLUMNS cc ON cc.OWNER = k.OWNER AND cc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
			JOIN ALL_TAB_COLUMNS tc ON tc.OWNER = cc.OWNER AND tc.TABLE_NAME = cc.TABLE_NAME AND tc.COLUMN_NAME = cc.COLUMN_NAME
			WHERE k.OWNER = :1 AND k.TABLE_NAME = :2 AND k.CONSTRAINT_TYPE = 'P'`, owner, tbl)
		must(e)
		type key struct {
			col, typ    string
			prec, scale int
		}
		var keys []key
		for rows.Next() {
			var k key
			must(rows.Scan(&k.col, &k.typ, &k.prec, &k.scale))
			keys = append(keys, k)
		}
		must(rows.Err())
		rows.Close()
		if len(keys) != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_columns": len(keys)})
			continue
		}
		cast, collate, ok := oracleKeyCast(keys[0].typ, keys[0].prec, keys[0].scale, keys[0].prec >= 0)
		if !ok {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_type": keys[0].typ, "precision": keys[0].prec,
				"scale": keys[0].scale})
			continue
		}
		if !slices.Contains(cols, keys[0].col) {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_not_approved": keys[0].col})
			continue
		}
		trows, e := o.c.QueryContext(ctx, `SELECT COLUMN_NAME, DATA_TYPE FROM ALL_TAB_COLUMNS
			WHERE OWNER = :1 AND TABLE_NAME = :2 AND (DATA_TYPE = 'DATE' OR DATA_TYPE LIKE 'TIMESTAMP%')`, owner, tbl)
		must(e)
		o.times[name] = map[string]string{}
		for trows.Next() {
			var c, typ string
			must(trows.Scan(&c, &typ))
			if slices.Contains(cols, c) {
				o.times[name][c] = oracleTimeExpr(c, typ)
			}
		}
		must(trows.Err())
		trows.Close()
		out = append(out, reconTable{name: name, key: keys[0].col, keyType: cast, collate: collate, cols: cols})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out
}

func (o *oracleSource) scn(ctx context.Context) (uint64, error) {
	var s uint64
	return s, o.c.QueryRowContext(ctx, "SELECT CURRENT_SCN FROM V$DATABASE").Scan(&s)
}

// oracleInLists splits keys into IN lists of at most 1,000 elements (ORA-01795), binding from :start; wrap turns a
// bind placeholder into the compared expression.
func oracleInLists(col string, keys []string, start int, wrap func(string) string) (string, []any) {
	var parts []string
	var args []any
	for i := 0; i < len(keys); i += 1000 {
		batch := keys[i:min(i+1000, len(keys))]
		ph := make([]string, len(batch))
		for j, k := range batch {
			args = append(args, k)
			ph[j] = wrap(fmt.Sprintf(":%d", start+len(args)-1))
		}
		parts = append(parts, fmt.Sprintf("%s IN (%s)", col, strings.Join(ph, ",")))
	}
	return "(" + strings.Join(parts, " OR ") + ")", args
}

// oracleSelect builds the chunk statement (s bound as :1) and its arguments.
func oracleSelect(t reconTable, times map[string]string, after string, keys []string, n int) (string, []any) {
	cols := make([]string, len(t.cols))
	for i, c := range t.cols {
		v := quoteOracle(c)
		if x := times[c]; x != "" {
			v = x
		}
		cols[i] = fmt.Sprintf("'%s' VALUE %s", strings.ReplaceAll(c, "'", "''"), v)
	}
	k, name := quoteOracle(t.key), oracleTableName(t.name)
	// Keys travel as text; a numeric key compares as a number.
	wrap := func(ph string) string { return ph }
	if t.keyType == "bigint" {
		wrap = func(ph string) string { return "TO_NUMBER(" + ph + ")" }
	}
	sel := fmt.Sprintf("SELECT TO_CHAR(%s), JSON_OBJECT(%s RETURNING CLOB) FROM %s AS OF SCN :1", k, strings.Join(cols, ", "), name)
	switch {
	case len(keys) > 0:
		in, args := oracleInLists(k, keys, 2, wrap)
		return fmt.Sprintf("%s WHERE %s", sel, in), args
	case keys != nil:
		return sel + " WHERE 1 = 0", nil
	case after == "":
		return fmt.Sprintf("%s ORDER BY %s FETCH FIRST %d ROWS ONLY", sel, k, n), nil
	default:
		return fmt.Sprintf("%s WHERE %s > %s ORDER BY %s FETCH FIRST %d ROWS ONLY", sel, k, wrap(":2"), k, n), []any{after}
	}
}

// readBatch: Oracle's wait target is the current SCN, which advances on an idle source too, so every chunk waits
// for the collector's next mined commit (quiet_pos); sixteen chunk reads share one such wait (reconcile.go, batch).
// Four (docs/ORACLE-READ-BATCH-20261114.md) left an idle source's first pass waiting about once a 20 000 rows for
// the database's next commit (ledger I-39).
func (o *oracleSource) readBatch() int { return 16 }

// waitLimit: on an idle source the wait ends only with the database's next mined commit, which came up to 293 s
// apart in the pilot kit's rehearsal 7; with the default 60 s a timed-out batch was read again with a higher wait
// target and waited anew (ledger I-39). VERDANDI_RECONCILE_WAIT_S still overrides it.
func (o *oracleSource) waitLimit() time.Duration { return 900 * time.Second }

// read reads keys after `after` ("" = from the start) or, with keys, exactly those keys.
func (o *oracleSource) read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	var r chunkRead
	sctx, scancel := context.WithTimeout(ctx, time.Duration(timeoutMS)*time.Millisecond) // the position statement too
	s, e := o.scn(sctx)
	scancel()
	if e != nil {
		return r, e
	}
	q, args := oracleSelect(t, o.times[t.name], after, keys, n)
	args = append([]any{int64(s)}, args...)
	if _, e := statementMS(ctx, timeoutMS); e != nil { // the driver cancels at ctx's end (the cut point)
		return r, e
	}
	qctx, cancel := context.WithTimeout(ctx, time.Duration(timeoutMS)*time.Millisecond)
	defer cancel()
	rows, e := o.c.QueryContext(qctx, q, args...)
	if e != nil {
		return r, e
	}
	r.rows = map[string]map[string]any{}
	count := 0
	for rows.Next() {
		var key, raw string
		if e = rows.Scan(&key, &raw); e != nil {
			rows.Close()
			return r, e
		}
		r.rows[key] = decodeRow([]byte(raw))
		r.lastKey = key
		count++
	}
	if e = rows.Err(); e != nil {
		rows.Close()
		return r, e
	}
	rows.Close()
	if e = qctx.Err(); e != nil {
		return r, e
	}
	r.rule = oracleVisibility{s: s}
	r.snap = fmt.Sprintf("oracle:scn=%d", s)
	r.l0, r.l1 = scnBytes(s), scnBytes(s)
	r.full = keys == nil && count == n
	return r, nil
}
