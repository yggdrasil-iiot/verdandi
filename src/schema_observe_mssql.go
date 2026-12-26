package main

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"slices"
	"strings"

	"verdandifanout/internal/control"
)

// observeSchemaMSSQL is observeSchemaOracle for SQL Server (ledger I-38): the approved tables' columns, primary key
// and CDC capture instances as the connected account sees them, the current maximum CDC LSN as the head, and with
// reach the number of other user tables the account may SELECT from. A table the account cannot see is left out,
// and schema-approve then reports how many were found.
func observeSchemaMSSQL(ctx context.Context, db *sql.DB, names []string, reach bool) (control.SourceSchema, string, error) {
	var s control.SourceSchema
	var head sql.NullString
	if e := db.QueryRowContext(ctx, `SELECT CONVERT(varchar(22), sys.fn_cdc_get_max_lsn(), 1)`).Scan(&head); e != nil {
		return s, "", e
	}
	for _, name := range names {
		schema, table, e := splitTable(name)
		if e != nil {
			return s, "", e
		}
		var oid int64
		e = db.QueryRowContext(ctx, `SELECT t.object_id FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
  WHERE s.name = @p1 AND t.name = @p2`, schema, table).Scan(&oid)
		if e == sql.ErrNoRows {
			continue
		} else if e != nil {
			return s, "", e
		}
		t := control.TableSchema{Name: name, OID: oid, Columns: []control.Column{}, PK: []string{}}
		// An alias type is written with its schema (dbo.code), a system type by name.
		rows, e := db.QueryContext(ctx, `SELECT c.name, c.column_id,
    CASE WHEN ty.is_user_defined = 1 THEN SCHEMA_NAME(ty.schema_id) + '.' + ty.name ELSE ty.name END,
    c.max_length, c.precision, c.scale, c.is_nullable
  FROM sys.columns c JOIN sys.types ty ON ty.user_type_id = c.user_type_id WHERE c.object_id = @p1 ORDER BY c.column_id`, oid)
		if e != nil {
			return s, "", e
		}
		for rows.Next() {
			var c control.Column
			var typ string
			var maxLen, prec, scale int
			var nullable bool
			if e = rows.Scan(&c.Name, &c.Pos, &typ, &maxLen, &prec, &scale, &nullable); e != nil {
				rows.Close()
				return s, "", e
			}
			c.Type, c.NotNull = mssqlType(typ, maxLen, prec, scale), !nullable
			t.Columns = append(t.Columns, c)
		}
		rows.Close()
		if e = rows.Err(); e != nil {
			return s, "", e
		}
		if t.PK, e = stringColumn(ctx, db, `SELECT c.name FROM sys.indexes i
  JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
  JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
  WHERE i.object_id = @p1 AND i.is_primary_key = 1 ORDER BY ic.key_ordinal`, oid); e != nil {
			return s, "", e
		}
		// Each capture instance with its captured columns: a column added to the table is not captured until
		// the DBA makes a new instance, which this shows. nvarchar(max): STRING_AGG of sysname is nvarchar(4000), and
		// a longer list would fail or be cut by the concatenation.
		instances, e := stringColumn(ctx, db, `SELECT CAST(ct.capture_instance AS nvarchar(max)) + '(' + STRING_AGG(CAST(cc.column_name AS nvarchar(max)), ',')
    WITHIN GROUP (ORDER BY cc.column_ordinal) + ')'
  FROM cdc.change_tables ct JOIN cdc.captured_columns cc ON cc.object_id = ct.object_id
  WHERE ct.source_object_id = @p1 GROUP BY ct.capture_instance`, oid)
		if e != nil {
			return s, "", e
		}
		slices.Sort(instances)
		t.ReplIdent = "cdc=" + strings.Join(instances, ";")
		s.Tables = append(s.Tables, t)
	}
	slices.SortFunc(s.Tables, func(a, b control.TableSchema) int { return strings.Compare(a.Name, b.Name) })
	if !reach {
		return s, head.String, nil
	}
	n, e := countOthers(ctx, db, `SELECT s.name + '.' + t.name FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
  WHERE t.is_ms_shipped = 0 AND s.name <> 'cdc'
    AND HAS_PERMS_BY_NAME(QUOTENAME(s.name) + '.' + QUOTENAME(t.name), 'OBJECT', 'SELECT') = 1`, names)
	if e != nil {
		return s, "", e
	}
	s.UnapprovedReadable = &n
	return s, head.String, nil
}

// mssqlType writes a SQL Server column type the way it is declared: lengths for the character and binary types (n
// types in characters, max for -1), precision and scale for decimal and numeric, the fractional-second scale for the
// time types; other types by name.
func mssqlType(typ string, maxLen, prec, scale int) string {
	switch typ {
	case "char", "varchar", "binary", "varbinary":
		if maxLen == -1 {
			return typ + "(max)"
		}
		return fmt.Sprintf("%s(%d)", typ, maxLen)
	case "nchar", "nvarchar":
		if maxLen == -1 {
			return typ + "(max)"
		}
		return fmt.Sprintf("%s(%d)", typ, maxLen/2)
	case "decimal", "numeric":
		return fmt.Sprintf("%s(%d,%d)", typ, prec, scale)
	case "datetime2", "time", "datetimeoffset":
		return fmt.Sprintf("%s(%d)", typ, scale)
	}
	return typ
}

// mssqlSource is host:port/database of a sqlserver:// DSN (the database from its database parameter); host, port and
// database are required (the collector builds its JDBC URL from all three).
func mssqlSource(dsn string) (string, error) {
	u, e := url.Parse(dsn)
	if e != nil {
		return "", fmt.Errorf("sqlserver DSN: %v", e.(*url.Error).Err)
	}
	db := u.Query().Get("database")
	if u.Hostname() == "" || u.Port() == "" || db == "" {
		return "", fmt.Errorf("sqlserver DSN: want sqlserver://user:password@host:port?database=db")
	}
	return u.Host + "/" + db, nil
}
