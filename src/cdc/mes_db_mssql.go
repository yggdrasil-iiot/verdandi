package main

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
	"time"
)

// mssqlVerify is the SQL Server side of verifyMES (engine mssqlmes, experiments/vslice/mes_env_mssql.py, tables dbo.*):
// every row as FOR JSON, the time columns as the reconciler reads them (mssqlTimeTypes, RFC 3339 in UTC), so the rows
// compare with the SQL Server collector's (src/intake-pg SqlServerMain).
type mssqlVerify struct {
	db *sql.DB
	c  *sql.Conn
}

func openMSSQLVerify(ctx context.Context, dsn string) mssqlVerify {
	db, e := sql.Open("sqlserver", dsn)
	must(e)
	c, e := db.Conn(ctx)
	must(e)
	return mssqlVerify{db, c}
}

func (m mssqlVerify) rows(ctx context.Context, table string) []map[string]any {
	cs, e := m.c.QueryContext(ctx, `SELECT c.name, TYPE_NAME(c.system_type_id) FROM sys.columns c
		WHERE c.object_id = OBJECT_ID(@p1) ORDER BY c.column_id`, mssqlTableName(table))
	must(e)
	var cols []string
	for cs.Next() {
		var c, typ string
		must(cs.Scan(&c, &typ))
		v := "t." + quoteMSSQL(c)
		for _, x := range mssqlTimeTypes {
			if strings.EqualFold(typ, x) {
				v = "CONVERT(varchar(30), " + v + ", 126) + 'Z'"
			}
		}
		cols = append(cols, v+" AS "+quoteMSSQL(c))
	}
	must(cs.Err())
	cs.Close()
	if len(cols) == 0 {
		panic("no columns for " + table)
	}
	rs, e := m.c.QueryContext(ctx, fmt.Sprintf("SELECT (SELECT %s FOR JSON PATH, WITHOUT_ARRAY_WRAPPER, INCLUDE_NULL_VALUES) FROM %s AS t",
		strings.Join(cols, ", "), mssqlTableName(table)))
	must(e)
	var out []map[string]any
	for rs.Next() {
		var raw string
		must(rs.Scan(&raw))
		out = append(out, decodeRow([]byte(raw)))
	}
	must(rs.Err())
	return out
}

func (m mssqlVerify) tokens(ctx context.Context, since time.Time) []string {
	// created is datetime2 in UTC (SYSUTCDATETIME); the parameter goes as a UTC wall time.
	rs, e := m.c.QueryContext(ctx, `SELECT token FROM dbo.mes_audit WHERE created >= @p1`, since.UTC().Format("2006-01-02T15:04:05.999999"))
	must(e)
	var out []string
	for rs.Next() {
		var t string
		must(rs.Scan(&t))
		out = append(out, t)
	}
	must(rs.Err())
	return out
}

func (m mssqlVerify) close() {
	m.c.Close()
	m.db.Close()
}
