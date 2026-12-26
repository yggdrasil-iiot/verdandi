package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	mssql "github.com/microsoft/go-mssqldb"
)

// The MES load's connections for each source engine (mes_load.go): PostgreSQL through pgx, one connection per
// worker; MySQL, SQL Server and Oracle through database/sql, one pool each (MySQL DSN: go-sql-driver form,
// isMySQLDSN; SQL Server: a sqlserver:// URL, isMSSQLDSN; Oracle: an oracle:// URL, isOracleDSN). The statements are
// the same MES mix in each engine's dialect.

type mesStatements struct {
	insLot, insInsp, insDef, updLot, updInsp, delDef, audit, selLot, selInsp string
}

var pgMes = mesStatements{
	insLot:  `INSERT INTO lot VALUES($1,$2,$3,now(),'RUN')`,
	insInsp: `INSERT INTO inspection VALUES($1,$2,$3,now(),$4,$5)`,
	insDef:  `INSERT INTO defect VALUES($1,$2,$3,$4,$5)`,
	updLot:  `UPDATE lot SET state=$1 WHERE lot_id=$2`,
	updInsp: `UPDATE inspection SET value=$1,result=$2,measured_at=now() WHERE insp_id=$3`,
	delDef:  `DELETE FROM defect WHERE defect_id=$1`,
	audit:   `INSERT INTO mes_audit(token,ops) VALUES($1,$2)`,
	selLot:  `SELECT state FROM lot WHERE lot_id=$1`,
	selInsp: `SELECT value FROM inspection WHERE insp_id=$1`,
}

var mysqlMes = mesStatements{
	insLot:  `INSERT INTO lot VALUES(?,?,?,NOW(6),'RUN')`,
	insInsp: `INSERT INTO inspection VALUES(?,?,?,NOW(6),?,?)`,
	insDef:  `INSERT INTO defect VALUES(?,?,?,?,?)`,
	updLot:  `UPDATE lot SET state=? WHERE lot_id=?`,
	updInsp: `UPDATE inspection SET value=?,result=?,measured_at=NOW(6) WHERE insp_id=?`,
	delDef:  `DELETE FROM defect WHERE defect_id=?`,
	audit:   `INSERT INTO mes_audit(token,ops) VALUES(?,?)`,
	selLot:  `SELECT state FROM lot WHERE lot_id=?`,
	selInsp: `SELECT value FROM inspection WHERE insp_id=?`,
}

// mssqlMes: datetime2 columns take UTC (SYSUTCDATETIME), as mes_audit.created's default does
// (experiments/vslice/mes_env_mssql.py). SQL Server reports the rows an UPDATE matched, as PostgreSQL does.
var mssqlMes = mesStatements{
	insLot:  `INSERT INTO lot VALUES(@p1,@p2,@p3,SYSUTCDATETIME(),'RUN')`,
	insInsp: `INSERT INTO inspection VALUES(@p1,@p2,@p3,SYSUTCDATETIME(),@p4,@p5)`,
	insDef:  `INSERT INTO defect VALUES(@p1,@p2,@p3,@p4,@p5)`,
	updLot:  `UPDATE lot SET state=@p1 WHERE lot_id=@p2`,
	updInsp: `UPDATE inspection SET value=@p1,result=@p2,measured_at=SYSUTCDATETIME() WHERE insp_id=@p3`,
	delDef:  `DELETE FROM defect WHERE defect_id=@p1`,
	audit:   `INSERT INTO mes_audit(token,ops) VALUES(@p1,@p2)`,
	selLot:  `SELECT state FROM lot WHERE lot_id=@p1`,
	selInsp: `SELECT value FROM inspection WHERE insp_id=@p1`,
}

// mesConn is one worker's connection.
type mesConn interface {
	statements() mesStatements
	// txn runs f in one transaction and commits it; exec returns the rows a statement matched.
	txn(ctx context.Context, f func(exec func(string, ...any) (int64, error)) error) error
	lookup(ctx context.Context, q string, arg any) error // no row is not an error
	report(ctx context.Context, q string) error          // reads every row
	broken() bool                                        // the worker needs a new connection
	close()
}

type mesDB interface {
	conn(ctx context.Context) (mesConn, error)
	count(ctx context.Context, q string) (int64, error)
	close()
}

// openMesDB: maxConns sizes the MySQL pool (every worker plus the report).
func openMesDB(ctx context.Context, dsn string, maxConns int) (mesDB, error) {
	if isOracleDSN(dsn) {
		return openOracleMes(dsn, maxConns)
	}
	if isMySQLDSN(dsn) {
		return openMySQLMes(dsn, maxConns)
	}
	if isMSSQLDSN(dsn) {
		return openSQLMes("sqlserver", dsn, maxConns, mssqlMes, true)
	}
	return pgMesDB{dsn}, nil
}

type pgMesDB struct{ dsn string }

func (d pgMesDB) conn(ctx context.Context) (mesConn, error) {
	c, e := pgx.Connect(ctx, d.dsn)
	if e != nil {
		return nil, e
	}
	return pgMesConn{c}, nil
}

func (d pgMesDB) count(ctx context.Context, q string) (int64, error) {
	c, e := pgx.Connect(ctx, d.dsn)
	if e != nil {
		return 0, e
	}
	defer c.Close(ctx)
	var n int64
	return n, c.QueryRow(ctx, q).Scan(&n)
}

func (pgMesDB) close() {}

type pgMesConn struct{ c *pgx.Conn }

func (pgMesConn) statements() mesStatements { return pgMes }

func (p pgMesConn) txn(ctx context.Context, f func(exec func(string, ...any) (int64, error)) error) error {
	tx, e := p.c.Begin(ctx)
	if e != nil {
		return e
	}
	defer tx.Rollback(context.Background())
	if e = f(func(q string, args ...any) (int64, error) {
		tag, e := tx.Exec(ctx, q, args...)
		return tag.RowsAffected(), e
	}); e != nil {
		return e
	}
	return tx.Commit(ctx)
}

func (p pgMesConn) lookup(ctx context.Context, q string, arg any) error {
	var v any
	if e := p.c.QueryRow(ctx, q, arg).Scan(&v); e != nil && e != pgx.ErrNoRows {
		return e
	}
	return nil
}

func (p pgMesConn) report(ctx context.Context, q string) error {
	rows, e := p.c.Query(ctx, q)
	if e != nil {
		return e
	}
	for rows.Next() {
	}
	rows.Close()
	return rows.Err()
}

func (p pgMesConn) broken() bool { return p.c.IsClosed() }

func (p pgMesConn) close() { p.c.Close(context.Background()) }

// sqlMesDB: one database/sql pool (MySQL, SQL Server); database/sql replaces a connection a cancelled statement
// left broken.
type sqlMesDB struct {
	db      *sql.DB
	q       mesStatements
	varchar bool // send string arguments as varchar (SQL Server: an nvarchar argument converts a varchar column)
}

// mysqlMesDSN adds clientFoundRows, so an UPDATE reports the rows it matched as PostgreSQL does (mes_audit.ops).
func mysqlMesDSN(dsn string) string {
	if strings.Contains(dsn, "clientFoundRows=") {
		return dsn
	}
	if strings.Contains(dsn, "?") {
		return dsn + "&clientFoundRows=true"
	}
	return dsn + "?clientFoundRows=true"
}

func openMySQLMes(dsn string, maxConns int) (mesDB, error) {
	return openSQLMes("mysql", mysqlMesDSN(dsn), maxConns, mysqlMes, false)
}

func openSQLMes(driver, dsn string, maxConns int, q mesStatements, varchar bool) (mesDB, error) {
	db, e := sql.Open(driver, dsn)
	if e != nil {
		return nil, e
	}
	db.SetMaxOpenConns(maxConns)
	db.SetMaxIdleConns(maxConns)
	return sqlMesDB{db, q, varchar}, db.Ping()
}

func (d sqlMesDB) conn(context.Context) (mesConn, error) {
	return sqlMesConn{d.db, d.q, d.varchar}, nil
}

func (d sqlMesDB) count(ctx context.Context, q string) (int64, error) {
	var n int64
	return n, d.db.QueryRowContext(ctx, q).Scan(&n)
}

func (d sqlMesDB) close() { d.db.Close() }

type sqlMesConn struct {
	db      *sql.DB
	q       mesStatements
	varchar bool
}

// args types string arguments as varchar when the engine needs it.
func (m sqlMesConn) args(a []any) []any {
	if !m.varchar {
		return a
	}
	out := make([]any, len(a))
	for i, v := range a {
		if s, ok := v.(string); ok {
			v = mssql.VarChar(s)
		}
		out[i] = v
	}
	return out
}

func (m sqlMesConn) statements() mesStatements { return m.q }

func (m sqlMesConn) txn(ctx context.Context, f func(exec func(string, ...any) (int64, error)) error) error {
	tx, e := m.db.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	if e = f(func(q string, args ...any) (int64, error) {
		r, e := tx.ExecContext(ctx, q, m.args(args)...)
		if e != nil {
			return 0, e
		}
		return r.RowsAffected()
	}); e != nil {
		return e
	}
	return tx.Commit()
}

func (m sqlMesConn) lookup(ctx context.Context, q string, arg any) error {
	var v any
	if e := m.db.QueryRowContext(ctx, q, m.args([]any{arg})...).Scan(&v); e != nil && !errors.Is(e, sql.ErrNoRows) {
		return e
	}
	return nil
}

func (m sqlMesConn) report(ctx context.Context, q string) error {
	rows, e := m.db.QueryContext(ctx, q)
	if e != nil {
		return e
	}
	for rows.Next() {
	}
	rows.Close()
	return rows.Err()
}

func (sqlMesConn) broken() bool { return false }

func (sqlMesConn) close() {}

// mesSeedMySQL inserts the seed rows in multi-row statements, one transaction per table.
func mesSeedMySQL(dsn string, lotRows, inspRows, defRows [][]any) {
	db, e := sql.Open("mysql", dsn)
	must(e)
	defer db.Close()
	for _, t := range []struct {
		name string
		cols int
		rows [][]any
	}{{"lot", 5, lotRows}, {"inspection", 6, inspRows}, {"defect", 5, defRows}} {
		tx, e := db.Begin()
		must(e)
		row := "(" + strings.TrimSuffix(strings.Repeat("?,", t.cols), ",") + ")"
		for i := 0; i < len(t.rows); i += 1000 {
			batch := t.rows[i:min(i+1000, len(t.rows))]
			args := make([]any, 0, len(batch)*t.cols)
			for _, r := range batch {
				args = append(args, r...)
			}
			_, e = tx.Exec("INSERT INTO "+t.name+" VALUES "+strings.TrimSuffix(strings.Repeat(row+",", len(batch)), ","), args...)
			must(e)
		}
		must(tx.Commit())
	}
}

// mesSeedMSSQL inserts the seed rows in multi-row statements (at most 2,100 parameters each), one transaction per
// table. Strings go as varchar (the MES columns are varchar under a UTF-8 collation).
func mesSeedMSSQL(dsn string, lotRows, inspRows, defRows [][]any) {
	db, e := sql.Open("sqlserver", dsn)
	must(e)
	defer db.Close()
	for _, t := range []struct {
		name string
		cols int
		rows [][]any
	}{{"lot", 5, lotRows}, {"inspection", 6, inspRows}, {"defect", 5, defRows}} {
		tx, e := db.Begin()
		must(e)
		per := 2000 / t.cols
		for i := 0; i < len(t.rows); i += per {
			batch := t.rows[i:min(i+per, len(t.rows))]
			args := make([]any, 0, len(batch)*t.cols)
			vals := make([]string, len(batch))
			for j, r := range batch {
				ph := make([]string, t.cols)
				for k, v := range r {
					ph[k] = fmt.Sprintf("@p%d", len(args)+1)
					if s, ok := v.(string); ok {
						v = mssql.VarChar(s)
					}
					args = append(args, v)
				}
				vals[j] = "(" + strings.Join(ph, ",") + ")"
			}
			_, e = tx.Exec("INSERT INTO "+t.name+" VALUES "+strings.Join(vals, ","), args...)
			must(e)
		}
		must(tx.Commit())
	}
}

// mesVerifySource is the source side of verifyMES: every row of a table, and the audit tokens since a time.
type mesVerifySource interface {
	rows(ctx context.Context, table string) []map[string]any
	tokens(ctx context.Context, since time.Time) []string
	close()
}

type pgVerify struct{ c *pgx.Conn }

func (p pgVerify) rows(ctx context.Context, table string) []map[string]any {
	rs, e := p.c.Query(ctx, fmt.Sprintf(`SELECT to_jsonb(t)::text FROM %s t`, table))
	must(e)
	var out []map[string]any
	for rs.Next() {
		var raw []byte
		must(rs.Scan(&raw))
		out = append(out, decodeRow(raw))
	}
	must(rs.Err())
	return out
}

func (p pgVerify) tokens(ctx context.Context, since time.Time) []string {
	rs, e := p.c.Query(ctx, `SELECT token FROM mes_audit WHERE created >= $1`, since)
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

func (p pgVerify) close() { p.c.Close(context.Background()) }

type mysqlVerify struct{ c *sql.Conn }

func openMySQLVerify(ctx context.Context, dsn string) mysqlVerify {
	db, e := sql.Open("mysql", dsn)
	must(e)
	c, e := db.Conn(ctx)
	must(e)
	_, e = c.ExecContext(ctx, "SET SESSION time_zone = '+00:00'")
	must(e)
	return mysqlVerify{c}
}

func (m mysqlVerify) rows(ctx context.Context, table string) []map[string]any {
	db, tbl, _ := strings.Cut(table, ".")
	cs, e := m.c.QueryContext(ctx, `SELECT COLUMN_NAME, DATA_TYPE IN ('datetime', 'timestamp') FROM information_schema.COLUMNS
		WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? ORDER BY ORDINAL_POSITION`, db, tbl)
	must(e)
	var cols []string
	for cs.Next() {
		var c string
		var t bool
		must(cs.Scan(&c, &t))
		v := quoteMySQL(c)
		if t {
			v = fmt.Sprintf("DATE_FORMAT(%s, '%s')", v, mysqlTimeFormat)
		}
		cols = append(cols, fmt.Sprintf("'%s', %s", c, v))
	}
	must(cs.Err())
	cs.Close()
	rs, e := m.c.QueryContext(ctx, fmt.Sprintf("SELECT JSON_OBJECT(%s) FROM %s", strings.Join(cols, ", "), mysqlTableName(table)))
	must(e)
	var out []map[string]any
	for rs.Next() {
		var raw []byte
		must(rs.Scan(&raw))
		out = append(out, decodeRow(raw))
	}
	must(rs.Err())
	return out
}

func (m mysqlVerify) tokens(ctx context.Context, since time.Time) []string {
	rs, e := m.c.QueryContext(ctx, `SELECT token FROM verdandimes.mes_audit WHERE created >= ?`, since.UTC())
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

func (m mysqlVerify) close() { m.c.Close() }
