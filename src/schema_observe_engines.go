package main

import (
	"context"
	"database/sql"
	"fmt"
	"slices"
	"strings"

	"verdandifanout/internal/control"
)

// Schema observation on sources without a publication (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4),
// for schema-approve: the approved tables' fields as the given account sees them, from the dictionary views that
// account can read. The account is the collector's capture account, so the approval describes the capturing
// identity's view. The statements only read the dictionary; nothing is written to the source.
//
// Oracle (go-ora DSN oracle://user:password@host:port/service, the service of the PDB): ALL_TAB_COLUMNS (columns,
// position, type, NOT NULL), ALL_CONSTRAINTS and ALL_CONS_COLUMNS (primary key), ALL_OBJECTS (OBJECT_ID as the
// table's identity: a table recreated under the same name gets a new one), ALL_LOG_GROUPS (supplemental logging,
// recorded as replica_identity: LogMiner needs it as pgoutput needs the replica identity). Head is the current SCN
// (V$DATABASE, which the capture account reads already).
//
// MySQL (go-sql-driver DSN user:password@tcp(host:port)/db): information_schema.COLUMNS and STATISTICS (PRIMARY).
// MySQL has no object identity readable without PROCESS, so OID stays 0 (a recreated table is not told apart);
// replica_identity is the server's binlog_row_image, which every table shares. Head is gtid_executed.
//
// With reach (schema-approve), UnapprovedReadable counts the other non-system base tables the account can see. On MySQL
// a replication account receives the whole binlog regardless of table grants, so the count describes snapshot reach,
// not stream reach.
//
// The periodic check (schema_check.go) runs the same statements as the monitoring account, without reach: that account
// sees the approved tables through a per-table REFERENCES grant (docs/SOURCE-DBA-CHECKLIST-ORACLE.md,
// SOURCE-DBA-CHECKLIST-MYSQL.md), which allows no SELECT, and other tables not at all, so UnapprovedReadable stays nil
// and is not compared (control.CompareSchema). The capture account's reach is measured at each approval only. An
// approved table the account cannot see is missing from the observation (table_missing, fenced): dropped, or its
// REFERENCES grant not given.

const oracleTableColumns = `SELECT column_name, column_id, data_type, nullable, char_length, char_used, data_length,
       data_precision, data_scale
  FROM all_tab_columns WHERE owner = :1 AND table_name = :2 ORDER BY column_id`

const oraclePK = `SELECT cc.column_name FROM all_constraints c
  JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name
 WHERE c.owner = :1 AND c.table_name = :2 AND c.constraint_type = 'P' ORDER BY cc.position`

// oracleType is the column type as Oracle's DDL writes it: NUMBER(p,s), VARCHAR2(n CHAR|BYTE), RAW(n), else the type
// name, which carries its own precision for TIMESTAMP and INTERVAL.
func oracleType(dataType string, charLen, dataLen, prec, scale sql.NullInt64, charUsed sql.NullString) string {
	switch dataType {
	case "VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR":
		unit := "BYTE"
		if charUsed.String == "C" {
			unit = "CHAR"
		}
		if dataType[0] == 'N' {
			return fmt.Sprintf("%s(%d)", dataType, charLen.Int64)
		}
		return fmt.Sprintf("%s(%d %s)", dataType, charLen.Int64, unit)
	case "RAW":
		return fmt.Sprintf("RAW(%d)", dataLen.Int64)
	case "NUMBER":
		switch {
		case !prec.Valid && !scale.Valid:
			return "NUMBER"
		case !prec.Valid:
			return fmt.Sprintf("NUMBER(*,%d)", scale.Int64)
		case scale.Valid && scale.Int64 != 0:
			return fmt.Sprintf("NUMBER(%d,%d)", prec.Int64, scale.Int64)
		}
		return fmt.Sprintf("NUMBER(%d)", prec.Int64)
	}
	return dataType
}

func splitTable(name string) (string, string, error) {
	s, t, ok := strings.Cut(name, ".")
	if !ok || s == "" || t == "" || !plainIdent.MatchString(s) || !plainIdent.MatchString(t) {
		return "", "", fmt.Errorf("table %q is not schema.table of plain identifiers", name)
	}
	return s, t, nil
}

func observeSchemaOracle(ctx context.Context, db *sql.DB, names []string, reach bool) (control.SourceSchema, string, error) {
	var s control.SourceSchema
	var head string
	if e := db.QueryRowContext(ctx, `SELECT TO_CHAR(current_scn) FROM v$database`).Scan(&head); e != nil {
		return s, "", e
	}
	for _, name := range names {
		owner, table, e := splitTable(name)
		if e != nil {
			return s, "", e
		}
		var oid int64
		e = db.QueryRowContext(ctx, `SELECT object_id FROM all_objects WHERE owner = :1 AND object_name = :2 AND object_type = 'TABLE'`,
			owner, table).Scan(&oid)
		if e == sql.ErrNoRows {
			continue // not visible to the account: schema-approve reports the count found
		} else if e != nil {
			return s, "", e
		}
		t := control.TableSchema{Name: name, OID: oid, Columns: []control.Column{}, PK: []string{}}
		rows, e := db.QueryContext(ctx, oracleTableColumns, owner, table)
		if e != nil {
			return s, "", e
		}
		for rows.Next() {
			var c control.Column
			var dataType, nullable string
			var charLen, dataLen, prec, scale sql.NullInt64
			var charUsed sql.NullString
			if e = rows.Scan(&c.Name, &c.Pos, &dataType, &nullable, &charLen, &charUsed, &dataLen, &prec, &scale); e != nil {
				rows.Close()
				return s, "", e
			}
			c.Type, c.NotNull = oracleType(dataType, charLen, dataLen, prec, scale, charUsed), nullable == "N"
			t.Columns = append(t.Columns, c)
		}
		rows.Close()
		if e = rows.Err(); e != nil {
			return s, "", e
		}
		if t.PK, e = stringColumn(ctx, db, oraclePK, owner, table); e != nil {
			return s, "", e
		}
		groups, e := stringColumn(ctx, db, `SELECT log_group_type FROM all_log_groups WHERE owner = :1 AND table_name = :2`, owner, table)
		if e != nil {
			return s, "", e
		}
		slices.Sort(groups)
		t.ReplIdent = strings.ToLower(strings.Join(groups, ","))
		s.Tables = append(s.Tables, t)
	}
	slices.SortFunc(s.Tables, func(a, b control.TableSchema) int { return strings.Compare(a.Name, b.Name) })
	if !reach {
		return s, head, nil
	}
	n, e := countOthers(ctx, db, `SELECT t.owner || '.' || t.table_name FROM all_tables t
  JOIN all_users u ON u.username = t.owner WHERE u.oracle_maintained = 'N' AND t.temporary = 'N' AND t.nested = 'NO'`, names)
	if e != nil {
		return s, "", e
	}
	s.UnapprovedReadable = &n
	return s, head, nil
}

func observeSchemaMySQL(ctx context.Context, db *sql.DB, names []string, reach bool) (control.SourceSchema, string, error) {
	var s control.SourceSchema
	var head, rowImage string
	if e := db.QueryRowContext(ctx, `SELECT @@global.gtid_executed, @@global.binlog_row_image`).Scan(&head, &rowImage); e != nil {
		return s, "", e
	}
	for _, name := range names {
		schema, table, e := splitTable(name)
		if e != nil {
			return s, "", e
		}
		t := control.TableSchema{Name: name, ReplIdent: "binlog_row_image=" + strings.ToLower(rowImage), Columns: []control.Column{}, PK: []string{}}
		rows, e := db.QueryContext(ctx, `SELECT column_name, ordinal_position, column_type, is_nullable FROM information_schema.columns
  WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position`, schema, table)
		if e != nil {
			return s, "", e
		}
		for rows.Next() {
			var c control.Column
			var nullable string
			if e = rows.Scan(&c.Name, &c.Pos, &c.Type, &nullable); e != nil {
				rows.Close()
				return s, "", e
			}
			c.NotNull = nullable == "NO"
			t.Columns = append(t.Columns, c)
		}
		rows.Close()
		if e = rows.Err(); e != nil {
			return s, "", e
		}
		if len(t.Columns) == 0 {
			continue // not visible to the account
		}
		if t.PK, e = stringColumn(ctx, db, `SELECT column_name FROM information_schema.statistics
  WHERE table_schema = ? AND table_name = ? AND index_name = 'PRIMARY' ORDER BY seq_in_index`, schema, table); e != nil {
			return s, "", e
		}
		s.Tables = append(s.Tables, t)
	}
	slices.SortFunc(s.Tables, func(a, b control.TableSchema) int { return strings.Compare(a.Name, b.Name) })
	if !reach {
		return s, head, nil
	}
	n, e := countOthers(ctx, db, `SELECT concat(table_schema, '.', table_name) FROM information_schema.tables
  WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')`, names)
	if e != nil {
		return s, "", e
	}
	s.UnapprovedReadable = &n
	return s, head, nil
}

func stringColumn(ctx context.Context, db *sql.DB, q string, args ...any) ([]string, error) {
	rows, e := db.QueryContext(ctx, q, args...)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := []string{}
	for rows.Next() {
		var v string
		if e = rows.Scan(&v); e != nil {
			return nil, e
		}
		out = append(out, v)
	}
	return out, rows.Err()
}

// countOthers counts the names q returns that are not approved; the names themselves are not kept.
func countOthers(ctx context.Context, db *sql.DB, q string, approved []string) (int, error) {
	all, e := stringColumn(ctx, db, q)
	if e != nil {
		return 0, e
	}
	n := 0
	for _, t := range all {
		if !slices.Contains(approved, t) {
			n++
		}
	}
	return n, nil
}

// sourceIdentity is the engine and host:port/database of a source DSN, without credentials. The address is cut
// from the DSN text after the last @ (an Oracle common user's name, c##..., is not valid URL user info).
func sourceIdentity(dsn string) (engine, source string, e error) {
	rest := dsn[strings.LastIndex(dsn, "@")+1:]
	rest, _, _ = strings.Cut(rest, "?")
	switch {
	case isOracleDSN(dsn):
		if !strings.Contains(dsn, "@") || !strings.Contains(rest, "/") {
			return "", "", fmt.Errorf("oracle DSN: want oracle://user:password@host:port/service")
		}
		return "oracle", rest, nil
	case isMSSQLDSN(dsn):
		src, e := mssqlSource(dsn)
		return "sqlserver", src, e
	case isMySQLDSN(dsn):
		addr, db, ok := strings.Cut(strings.TrimPrefix(rest, "tcp("), ")/")
		if !ok {
			return "", "", fmt.Errorf("mysql DSN: want user:password@tcp(host:port)/db")
		}
		return "mysql", addr + "/" + db, nil
	}
	c, e := pgxParse(dsn)
	if e != nil {
		return "", "", e
	}
	return "postgres", c, nil
}

// approvalColumnsChanged names the tables whose approved columns differ between two approvals (a table added or
// removed counts as changed).
func approvalColumnsChanged(prev, next control.Approval) []string {
	p, n := prev.ColumnNames(), next.ColumnNames()
	var changed []string
	for t, cols := range n {
		if !slices.Equal(p[t], cols) {
			changed = append(changed, t)
		}
	}
	for t := range p {
		if _, ok := n[t]; !ok {
			changed = append(changed, t)
		}
	}
	slices.Sort(changed)
	return changed
}

// collectorAppliesColumnChange: the collectors that read the tables whose approved columns changed again at start
// (a blocking snapshot); the others refuse to start on such an approval, so schema-approve refuses to record it.
var collectorAppliesColumnChange = map[string]bool{"postgres": true, "oracle": true, "mysql": true}
