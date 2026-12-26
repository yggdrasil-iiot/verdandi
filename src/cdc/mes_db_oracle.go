package main

import (
	"context"
	"database/sql"
	"fmt"
	"strings"
	"time"
)

// The MES load's Oracle connections (mes_db.go): database/sql over go-ora, one pool, as MySQL. The DSN is
// oracle://user:password@host:port/service (isOracleDSN) of the schema owner, so the tables resolve unqualified.
// Timestamps are UTC wall times (SYS_EXTRACT_UTC(SYSTIMESTAMP)) in TIMESTAMP(6) columns.

var oracleMes = mesStatements{
	insLot:  `INSERT INTO lot VALUES(:1,:2,:3,SYS_EXTRACT_UTC(SYSTIMESTAMP),'RUN')`,
	insInsp: `INSERT INTO inspection VALUES(:1,:2,:3,SYS_EXTRACT_UTC(SYSTIMESTAMP),:4,:5)`,
	insDef:  `INSERT INTO defect VALUES(:1,:2,:3,:4,:5)`,
	updLot:  `UPDATE lot SET state=:1 WHERE lot_id=:2`,
	updInsp: `UPDATE inspection SET value=:1,result=:2,measured_at=SYS_EXTRACT_UTC(SYSTIMESTAMP) WHERE insp_id=:3`,
	delDef:  `DELETE FROM defect WHERE defect_id=:1`,
	audit:   `INSERT INTO mes_audit(token,ops) VALUES(:1,:2)`,
	selLot:  `SELECT state FROM lot WHERE lot_id=:1`,
	selInsp: `SELECT value FROM inspection WHERE insp_id=:1`,
}

// isOracleDSN: a go-ora URL.
func isOracleDSN(dsn string) bool { return strings.HasPrefix(strings.ToLower(dsn), "oracle://") }

// openOracleMes: the database/sql pool shared with MySQL and SQL Server, with Oracle's statements.
func openOracleMes(dsn string, maxConns int) (mesDB, error) {
	return openSQLMes("oracle", dsn, maxConns, oracleMes, false)
}

// mesSeedOracle inserts the seed rows in multi-row VALUES statements (Oracle 23 and later), one transaction per table.
func mesSeedOracle(dsn string, lotRows, inspRows, defRows [][]any) {
	db, e := sql.Open("oracle", dsn)
	must(e)
	defer db.Close()
	for _, t := range []struct {
		name string
		cols int
		rows [][]any
	}{{"lot", 5, lotRows}, {"inspection", 6, inspRows}, {"defect", 5, defRows}} {
		tx, e := db.Begin()
		must(e)
		for i := 0; i < len(t.rows); i += 500 {
			batch := t.rows[i:min(i+500, len(t.rows))]
			args := make([]any, 0, len(batch)*t.cols)
			var vals []string
			for _, r := range batch {
				ph := make([]string, t.cols)
				for j := range ph {
					args = append(args, r[j])
					ph[j] = fmt.Sprintf(":%d", len(args))
				}
				vals = append(vals, "("+strings.Join(ph, ",")+")")
			}
			_, e = tx.Exec("INSERT INTO "+t.name+" VALUES "+strings.Join(vals, ","), args...)
			must(e)
		}
		must(tx.Commit())
	}
}

// oracleVerify is the Oracle side of verifyMES: rows as JSON_OBJECT with the reconciler's time rendering
// (oracleTimeExpr), in a session of UTC and binary order like the reconciler's (connectOracleSource).
type oracleVerify struct {
	db *sql.DB
	c  *sql.Conn
}

func openOracleVerify(ctx context.Context, dsn string) oracleVerify {
	db, e := sql.Open("oracle", dsn)
	must(e)
	c, e := db.Conn(ctx)
	must(e)
	_, e = c.ExecContext(ctx, "ALTER SESSION SET NLS_SORT = BINARY NLS_COMP = BINARY TIME_ZONE = '+00:00'")
	must(e)
	return oracleVerify{db, c}
}

func (o oracleVerify) rows(ctx context.Context, table string) []map[string]any {
	owner, tbl, _ := strings.Cut(table, ".")
	cs, e := o.c.QueryContext(ctx, `SELECT column_name, data_type FROM all_tab_columns WHERE owner = :1 AND table_name = :2
		ORDER BY column_id`, owner, tbl)
	must(e)
	var cols []string
	for cs.Next() {
		var c, t string
		must(cs.Scan(&c, &t))
		v := quoteOracle(c)
		if x := oracleTimeExpr(c, t); x != "" {
			v = x
		}
		cols = append(cols, fmt.Sprintf("'%s' VALUE %s", c, v))
	}
	must(cs.Err())
	cs.Close()
	if len(cols) == 0 {
		panic("no columns visible for " + table)
	}
	rs, e := o.c.QueryContext(ctx, fmt.Sprintf("SELECT JSON_OBJECT(%s RETURNING CLOB) FROM %s", strings.Join(cols, ", "),
		oracleTableName(table)))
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

func (o oracleVerify) tokens(ctx context.Context, since time.Time) []string {
	rs, e := o.c.QueryContext(ctx, `SELECT token FROM verdandimes.mes_audit
		WHERE created >= TO_TIMESTAMP(:1, 'YYYY-MM-DD HH24:MI:SS.FF6')`, since.UTC().Format("2006-01-02 15:04:05.000000"))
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

func (o oracleVerify) close() {
	o.c.Close()
	o.db.Close()
}
