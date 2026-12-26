package main

import (
	"context"
	"database/sql"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	mssql "github.com/microsoft/go-mssqldb"
)

// SQL Server source adapter of the reconciler (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3,
// docs/S1-MSSQL-LSN-VISIBILITY-20261113.md). One session under the reconciler's own account, at READ COMMITTED. A
// chunk read is: L0 = sys.fn_cdc_get_max_lsn(), the chunk SELECT as one autocommit statement WITH (READCOMMITTEDLOCK)
// (a locking read whatever the database's READ_COMMITTED_SNAPSHOT setting is; S1 saw the lower bound fail under
// row versioning), L1 = the commit LSN of the last transaction in cdc.lsn_time_mapping (tran_id <> 0x00, maxTxLSN).
// The rule uses L0 only (mssqlVisibility); the sink wait target is L1, the furthest transaction the capture job had
// recorded after the read. L1 leaves out the entries without a transaction the capture job adds on an idle database
// (observed every 5 min): sys.fn_cdc_get_max_lsn() counts them, but no captured change is there, and the collector's
// stream (Debezium's upper bound, src/intake-pg SqlServerMain) never reaches them, so as a wait target they would
// keep an idle source from ever proving quiet. A change the statement saw above L1 and not yet in the sink shows as
// a finding the recheck clears (reconcile_transient). The statement's time limit is the client's (the driver
// cancels the request) and LOCK_TIMEOUT bounds its lock waits.
//
// First version: approved tables (schema.table) with a single-column primary key that is an integer or a varchar
// under a *_BIN2_UTF8 collation (mssqlKeyCast), in the database the DSN names. The optional log_end_lsn mode
// through a DBA-provided function (S1 §5) is not built yet.

type mssqlSource struct {
	db       *sql.DB
	c        *sql.Conn
	node     string                     // primary
	lockWait int                        // LOCK_TIMEOUT set on the session, ms
	times    map[string]map[string]bool // table -> its approved datetime2, datetime and smalldatetime columns
}

// mssqlTimeTypes are the column types read as RFC 3339 text in UTC (mssqlChunkSelect): they hold UTC wall times on
// the MES source (experiments/vslice/mes_env_mssql.py), and the SQL Server collector writes Debezium's timestamps in
// that form (src/intake-pg SqlServerMain, MySqlMain.time), so sameValue compares instants. FOR JSON alone writes
// datetime2 without a zone, which time.Parse refuses.
var mssqlTimeTypes = []string{"datetime2", "datetime", "smalldatetime"}

// isMSSQLDSN: a go-mssqldb URL DSN (sqlserver://user:password@host:port?database=db...).
func isMSSQLDSN(dsn string) bool { return strings.HasPrefix(strings.ToLower(dsn), "sqlserver://") }

// quoteMSSQL quotes one identifier with brackets.
func quoteMSSQL(name string) string { return "[" + strings.ReplaceAll(name, "]", "]]") + "]" }

// mssqlTableName: schema.table quoted.
func mssqlTableName(name string) string {
	s, t, _ := strings.Cut(name, ".")
	return quoteMSSQL(s) + "." + quoteMSSQL(t)
}

func connectMSSQLSource(ctx context.Context, dsn, node string) *mssqlSource {
	db, e := sql.Open("sqlserver", dsn)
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
	_, e = c.ExecContext(ctx, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
	must(e)
	return &mssqlSource{db: db, c: c, node: node, lockWait: -1, times: map[string]map[string]bool{}}
}

func (m *mssqlSource) close(context.Context) {
	m.c.Close()
	m.db.Close()
}

// reset replaces the session after a read was cut at the lease end (reconcile_pace.go): the physical connection is
// discarded (discardConn; Close alone would return it to the pool, and a cancelled one may still be usable), and a
// new one gets the session settings again.
func (m *mssqlSource) reset(ctx context.Context) error {
	discardConn(m.c)
	c, e := m.db.Conn(ctx)
	if e != nil {
		return e
	}
	if _, e = c.ExecContext(ctx, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"); e != nil {
		discardConn(c)
		return e
	}
	m.c = c
	m.lockWait = -1 // LOCK_TIMEOUT is set again at the next read
	return nil
}

func (*mssqlSource) posText(p []byte) string { return mssqlLSNText(p) }

func (m *mssqlSource) tables(ctx context.Context, sink *pgx.Conn, columns string) []reconTable {
	by := map[string][]string{}
	for _, c := range strings.Split(columns, ",") {
		if i := strings.LastIndex(c, "."); i > 0 {
			by[c[:i]] = append(by[c[:i]], c[i+1:])
		}
	}
	var out []reconTable
	for name, cols := range by {
		if strings.Count(name, ".") != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "name": "expected schema.table"})
			continue
		}
		rows, e := m.c.QueryContext(ctx, `SELECT c.name, TYPE_NAME(c.system_type_id), ISNULL(c.collation_name, '')
			FROM sys.indexes i
			JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
			JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
			WHERE i.object_id = OBJECT_ID(@p1) AND i.is_primary_key = 1`, mssqlTableName(name))
		must(e)
		type key struct{ col, typ, collation string }
		var keys []key
		for rows.Next() {
			var k key
			must(rows.Scan(&k.col, &k.typ, &k.collation))
			keys = append(keys, k)
		}
		must(rows.Err())
		rows.Close()
		if len(keys) != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_columns": len(keys)})
			continue
		}
		cast, collate, ok := mssqlKeyCast(strings.ToLower(keys[0].typ), keys[0].collation)
		if !ok {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_type": keys[0].typ, "collation": keys[0].collation})
			continue
		}
		if !slices.Contains(cols, keys[0].col) {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_not_approved": keys[0].col})
			continue
		}
		trows, e := m.c.QueryContext(ctx, `SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID(@p1)
			AND TYPE_NAME(c.system_type_id) IN ('`+strings.Join(mssqlTimeTypes, "','")+`')`, mssqlTableName(name))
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

// maxLSN reads sys.fn_cdc_get_max_lsn(): nil when nothing is captured yet (or CDC is off).
func (m *mssqlSource) maxLSN(ctx context.Context) ([]byte, error) {
	var b []byte
	if e := m.c.QueryRowContext(ctx, "SELECT sys.fn_cdc_get_max_lsn()").Scan(&b); e != nil {
		return nil, e
	}
	if len(b) != 10 {
		return nil, nil
	}
	return b, nil
}

// maxTxLSN reads the commit LSN of the last transaction the capture job recorded: nil before any.
func (m *mssqlSource) maxTxLSN(ctx context.Context) ([]byte, error) {
	var b []byte
	if e := m.c.QueryRowContext(ctx, "SELECT MAX(start_lsn) FROM cdc.lsn_time_mapping WHERE tran_id <> 0x00").Scan(&b); e != nil {
		return nil, e
	}
	if len(b) != 10 {
		return nil, nil
	}
	return b, nil
}

// mssqlChunkSelect builds the chunk statement: key text and the approved columns as one JSON object per row; the
// columns in times as ISO 8601 (style 126) with Z appended (mssqlTimeTypes).
func mssqlChunkSelect(t reconTable, times map[string]bool, after string, keys []string, n int) (string, []any) {
	cols := make([]string, len(t.cols))
	for i, c := range t.cols {
		v := "t." + quoteMSSQL(c)
		if times[c] {
			v = "CONVERT(varchar(30), " + v + ", 126) + 'Z'"
		}
		cols[i] = v + " AS " + quoteMSSQL(c)
	}
	k := "t." + quoteMSSQL(t.key)
	body := "CAST(" + k + " AS nvarchar(450)), (SELECT " + strings.Join(cols, ", ") +
		" FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES) FROM " + mssqlTableName(t.name) + " AS t WITH (READCOMMITTEDLOCK)"
	top := fmt.Sprintf("SELECT TOP (%d) ", n)
	switch {
	case len(keys) > 0:
		ph := make([]string, len(keys))
		args := make([]any, len(keys))
		for i, x := range keys {
			ph[i] = fmt.Sprintf("@p%d", i+1)
			args[i] = mssqlKeyArg(t, x)
		}
		return "SELECT " + body + " WHERE " + k + " IN (" + strings.Join(ph, ",") + ")", args
	case keys != nil:
		return "SELECT " + body + " WHERE 1 = 0", nil
	case after == "":
		return top + body + " ORDER BY " + k, nil
	default:
		return top + body + " WHERE " + k + " > @p1 ORDER BY " + k, []any{mssqlKeyArg(t, after)}
	}
}

// mssqlKeyArg types a key parameter as the key column is, so the comparison seeks the primary key: a string key
// goes as varchar (an nvarchar parameter would convert the column), an integer key as a number.
func mssqlKeyArg(t reconTable, key string) any {
	if t.keyType == "text" {
		return mssql.VarChar(key)
	}
	if v, e := strconv.ParseInt(key, 10, 64); e == nil {
		return v
	}
	return key
}

// read reads keys after `after` ("" = from the start) or, with keys, exactly those keys.
func (m *mssqlSource) read(ctx context.Context, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	var r chunkRead
	if timeoutMS != m.lockWait {
		if _, e := m.c.ExecContext(ctx, fmt.Sprintf("SET LOCK_TIMEOUT %d", timeoutMS)); e != nil {
			return r, e
		}
		m.lockWait = timeoutMS
	}
	pctx, pcancel := context.WithTimeout(ctx, time.Duration(timeoutMS)*time.Millisecond) // the position statement too
	l0, e := m.maxLSN(pctx)
	pcancel()
	if e != nil {
		return r, e
	}
	q, args := mssqlChunkSelect(t, m.times[t.name], after, keys, n)
	if _, e := statementMS(ctx, timeoutMS); e != nil { // the driver cancels at ctx's end (the cut point)
		return r, e
	}
	sctx, cancel := context.WithTimeout(ctx, time.Duration(timeoutMS)*time.Millisecond)
	defer cancel()
	rows, e := m.c.QueryContext(sctx, q, args...)
	if e != nil {
		return r, e
	}
	r.rows = map[string]map[string]any{}
	count := 0
	for rows.Next() {
		var key string
		var raw sql.NullString
		if e = rows.Scan(&key, &raw); e != nil {
			rows.Close()
			return r, e
		}
		r.rows[key] = decodeRow([]byte(raw.String))
		r.lastKey = key
		count++
	}
	if e = rows.Err(); e != nil {
		rows.Close()
		return r, e
	}
	rows.Close()
	if e = sctx.Err(); e != nil {
		return r, e
	}
	pctx, pcancel = context.WithTimeout(ctx, time.Duration(timeoutMS)*time.Millisecond)
	l1, e := m.maxTxLSN(pctx)
	pcancel()
	if e != nil {
		return r, e
	}
	r.rule = mssqlVisibility{l0: l0}
	r.snap = fmt.Sprintf("mssql:l0=%s,l1=%s", mssqlLSNText(l0), mssqlLSNText(l1))
	if l0 == nil {
		l0 = []byte{}
	}
	if l1 == nil {
		l1 = []byte{}
	}
	r.l0, r.l1 = l0, l1
	r.full = keys == nil && count == n
	return r, nil
}
