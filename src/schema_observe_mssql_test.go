package main

import (
	"strings"
	"testing"
)

func TestMSSQLType(t *testing.T) {
	for _, c := range []struct {
		typ                string
		maxLen, prec, scal int
		want               string
	}{
		{"int", 4, 10, 0, "int"},
		{"varchar", 50, 0, 0, "varchar(50)"},
		{"varchar", -1, 0, 0, "varchar(max)"},
		{"nvarchar", 100, 0, 0, "nvarchar(50)"},
		{"nchar", -1, 0, 0, "nchar(max)"},
		{"decimal", 9, 12, 3, "decimal(12,3)"},
		{"datetime2", 8, 27, 7, "datetime2(7)"},
		{"dbo.code", 10, 0, 0, "dbo.code"},
	} {
		if got := mssqlType(c.typ, c.maxLen, c.prec, c.scal); got != c.want {
			t.Fatalf("%v: %q", c, got)
		}
	}
}

func TestMSSQLSourceIdentity(t *testing.T) {
	engine, source, e := sourceIdentity("sqlserver://verdandi_capture:p%40ss@127.0.0.1:58130?database=verdandimes&encrypt=disable")
	if e != nil || engine != "sqlserver" || source != "127.0.0.1:58130/verdandimes" {
		t.Fatalf("%q %q %v", engine, source, e)
	}
	for _, bad := range []string{"sqlserver://u:p@h:1433", "sqlserver://u:p@:1433?database=d"} {
		if _, _, e := sourceIdentity(bad); e == nil {
			t.Fatalf("%q accepted", bad)
		} else if strings.Contains(e.Error(), "u:p") {
			t.Fatalf("%q: error shows the credentials: %v", bad, e)
		}
	}
}
