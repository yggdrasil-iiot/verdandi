package main

import (
	"bytes"
	"strings"
	"testing"

	mssql "github.com/microsoft/go-mssqldb"
)

func lsn(t *testing.T, s string) []byte {
	t.Helper()
	b, e := parseMSSQLLSN(s)
	if e != nil {
		t.Fatal(e)
	}
	return b
}

func TestMSSQLVisibility(t *testing.T) {
	l0 := lsn(t, "0000002C:00000110:0005")
	v := mssqlVisibility{l0: l0}
	cases := []struct {
		pos  []byte
		key  string
		want vis
	}{
		{lsn(t, "0000002C:00000110:0004"), "mssql:0000002C000001100004", visible},
		{lsn(t, "0000002C:00000110:0005"), "mssql:0000002C000001100005", visible},
		{lsn(t, "0000002C:00000110:0006"), "mssql:0000002C000001100006", undecided}, // S1: no hidden region above L0
		{lsn(t, "0000002D:00000000:0001"), "mssql:0000002D000000000001", undecided},
		{lsn(t, "0000002B:FFFFFFFF:FFFF"), "MSSQL:0000002BFFFFFFFFFFFF", visible},
		{lsn(t, "00000001:00000001:0001"), "mysql:x:1", undecided}, // another engine's change
		{[]byte{1, 2, 3}, "mssql:010203", undecided},
	}
	for _, c := range cases {
		if got := v.of(c.pos, c.key); got != c.want {
			t.Errorf("of(%x, %s) = %v, want %v", c.pos, c.key, got, c.want)
		}
	}
	if got := (mssqlVisibility{}).of(lsn(t, "00000001:00000001:0001"), "mssql:x"); got != undecided {
		t.Errorf("nothing captured yet: %v, want undecided", got)
	}
	if got := visibleTo(v, lsn(t, "0000FFFF:00000000:0001"), "snapshot:00"); got != visible {
		t.Errorf("snapshot history = %v, want visible", got)
	}
}

func TestMSSQLLSN(t *testing.T) {
	b := lsn(t, "2C:110:1")
	if want := []byte{0, 0, 0, 0x2C, 0, 0, 1, 0x10, 0, 1}; !bytes.Equal(b, want) {
		t.Errorf("parse short parts = %x, want %x", b, want)
	}
	if got := mssqlLSNText(b); got != "0000002C:00000110:0001" {
		t.Errorf("text = %s", got)
	}
	if !bytes.Equal(lsn(t, "0x0000002C000001100001"), b) || !bytes.Equal(lsn(t, "0000002c000001100001"), b) {
		t.Error("hex forms differ")
	}
	for _, bad := range []string{"", "1:2", "000000001:0:0", "zz:0:0", "0000002C0000011000"} {
		if _, e := parseMSSQLLSN(bad); e == nil {
			t.Errorf("parse %q: no error", bad)
		}
	}
	if got := mssqlLSNText(nil); got != "" {
		t.Errorf("text of nil = %q", got)
	}
}

func TestMSSQLKeyCast(t *testing.T) {
	cases := []struct {
		typ, coll     string
		cast, collate string
		ok            bool
	}{
		{"tinyint", "", "smallint", "", true}, {"smallint", "", "smallint", "", true}, {"int", "", "integer", "", true},
		{"bigint", "", "bigint", "", true},
		{"varchar", "Latin1_General_100_BIN2_UTF8", "text", "C", true},
		{"varchar", "latin1_general_100_bin2_utf8", "text", "C", true},
		{"varchar", "Latin1_General_100_BIN2", "", "", false}, // a code page, not UTF-8
		{"varchar", "SQL_Latin1_General_CP1_CI_AS", "", "", false},
		{"nvarchar", "Latin1_General_100_BIN2", "", "", false},  // UTF-16 code unit order
		{"char", "Latin1_General_100_BIN2_UTF8", "", "", false}, // padded with spaces
		{"decimal", "", "", "", false}, {"uniqueidentifier", "", "", "", false},
	}
	for _, c := range cases {
		cast, collate, ok := mssqlKeyCast(c.typ, c.coll)
		if cast != c.cast || collate != c.collate || ok != c.ok {
			t.Errorf("mssqlKeyCast(%s, %s) = %s, %s, %v", c.typ, c.coll, cast, collate, ok)
		}
	}
}

func TestMSSQLChunkSelect(t *testing.T) {
	tb := reconTable{name: "dbo.lot", key: "lot_id", keyType: "text", collate: "C", cols: []string{"lot_id", "state"}}
	q, args := mssqlChunkSelect(tb, nil, "", nil, 500)
	if !strings.HasPrefix(q, "SELECT TOP (500) CAST(t.[lot_id] AS nvarchar(450)), (SELECT t.[lot_id] AS [lot_id], t.[state] AS [state] FOR JSON PATH") ||
		!strings.Contains(q, "FROM [dbo].[lot] AS t WITH (READCOMMITTEDLOCK)") || !strings.HasSuffix(q, " ORDER BY t.[lot_id]") || len(args) != 0 {
		t.Errorf("first chunk: %s %v", q, args)
	}
	q, args = mssqlChunkSelect(tb, nil, "L000010", nil, 500)
	if !strings.HasSuffix(q, " WHERE t.[lot_id] > @p1 ORDER BY t.[lot_id]") || len(args) != 1 || args[0] != mssql.VarChar("L000010") {
		t.Errorf("next chunk: %s %v", q, args)
	}
	q, args = mssqlChunkSelect(tb, nil, "", []string{"L1", "L2"}, 500)
	if !strings.HasPrefix(q, "SELECT CAST(") || !strings.HasSuffix(q, " WHERE t.[lot_id] IN (@p1,@p2)") || len(args) != 2 {
		t.Errorf("keys: %s %v", q, args)
	}
	if q, _ = mssqlChunkSelect(tb, nil, "", []string{}, 500); !strings.HasSuffix(q, " WHERE 1 = 0") {
		t.Errorf("no keys: %s", q)
	}
	ti := reconTable{name: "dbo.inspection", key: "insp_id", keyType: "bigint", cols: []string{"insp_id"}}
	if _, args = mssqlChunkSelect(ti, nil, "42", nil, 10); args[0] != int64(42) {
		t.Errorf("integer key argument = %#v", args[0])
	}
	tt := reconTable{name: "dbo.lot", key: "lot_id", keyType: "text", cols: []string{"lot_id", "started_at"}}
	if q, _ = mssqlChunkSelect(tt, map[string]bool{"started_at": true}, "", nil, 10); !strings.Contains(q,
		"t.[lot_id] AS [lot_id], CONVERT(varchar(30), t.[started_at], 126) + 'Z' AS [started_at] FOR JSON") {
		t.Errorf("time column: %s", q)
	}
	if got := mssqlTableName("dbo.we]ird"); got != "[dbo].[we]]ird]" {
		t.Errorf("quote = %s", got)
	}
}

func TestMSSQLDSN(t *testing.T) {
	if !isMSSQLDSN("sqlserver://verdandi_reconcile:pw@127.0.0.1:58130?database=verdandimes") || !isMSSQLDSN("SQLServer://x") {
		t.Error("sqlserver URL not recognised")
	}
	if isMSSQLDSN("verdandi_reconcile:pw@tcp(127.0.0.1:58120)/verdandimes") || isMSSQLDSN("postgres://x@h/db") ||
		isMSSQLDSN("host=127.0.0.1 dbname=verdandimes") {
		t.Error("other DSN taken for SQL Server")
	}
}
