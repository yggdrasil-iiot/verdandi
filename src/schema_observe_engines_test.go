package main

import (
	"database/sql"
	"encoding/json"
	"strings"
	"testing"

	"verdandifanout/internal/control"
)

func TestIntakeConfigTablesMustMatchApproval(t *testing.T) {
	a := approvalOf(table("VERDANDIMES.LOT", "LOT_ID"), table("VERDANDIMES.PROBE", "ID"))
	for base, ok := range map[string]bool{
		"tables=VERDANDIMES.LOT,VERDANDIMES.PROBE\n":                    true,
		"tables = VERDANDIMES.PROBE , VERDANDIMES.LOT":                  true,
		"tables=VERDANDIMES.LOT\n":                                      false, // the probe approved but never captured
		"tables=VERDANDIMES.LOT,VERDANDIMES.PROBE,VERDANDIMES.DEFECT\n": false, // captured without approved columns
		"tables=verdandimes.lot,verdandimes.probe\n":                    false, // names are compared as written
		"columns=*\n": false, // no tables line
	} {
		_, _, e := intakeConfig([]byte(base), a)
		if (e == nil) != ok {
			t.Errorf("%q: error %v, want ok %t", base, e, ok)
		}
	}
}

func approval(engine, source string, tables ...control.TableSchema) control.Approval {
	return control.Approval{Version: 1, Engine: engine, Source: source, Schema: control.SourceSchema{Tables: tables}}
}

func TestApprovalFollows(t *testing.T) {
	lot := table("VERDANDIMES.LOT", "LOT_ID", "STATE")
	lotMore := table("VERDANDIMES.LOT", "LOT_ID", "STATE", "LINE")
	pg, pgMore := table("public.lot", "lot_id"), table("public.lot", "lot_id", "line")
	for _, c := range []struct {
		name       string
		prev, next control.Approval
		ok         bool
	}{
		{"same columns, new version", approval("oracle", "h:1/P", lot), approval("oracle", "h:1/P", lot), true},
		{"oracle columns changed", approval("oracle", "h:1/P", lot), approval("oracle", "h:1/P", lotMore), true},
		{"oracle table added", approval("oracle", "h:1/P", lot), approval("oracle", "h:1/P", lot, table("VERDANDIMES.D", "ID")), true},
		{"mysql columns changed", approval("mysql", "h:1/d", lot), approval("mysql", "h:1/d", lotMore), true},
		{"columns changed, collector without the apply path", approval("mssql", "h:1/d", lot), approval("mssql", "h:1/d", lotMore), false},
		{"postgres columns changed", approval("postgres", "h:1/d", pg), approval("postgres", "h:1/d", pgMore), true},
		{"old approval without engine", approval("", "", pg), approval("postgres", "h:1/d", pgMore), true},
		{"engine changed", approval("", "", pg), approval("oracle", "h:1/P", lot), false},
		{"source changed", approval("oracle", "h:1/P", lot), approval("oracle", "h:2/P", lot), false},
	} {
		if e := approvalFollows(c.prev, c.next); (e == nil) != c.ok {
			t.Errorf("%s: %v", c.name, e)
		}
	}
}

func TestOracleType(t *testing.T) {
	n := func(v int64) sql.NullInt64 { return sql.NullInt64{Int64: v, Valid: true} }
	var null sql.NullInt64
	for _, c := range []struct {
		dt                         string
		charLen, dataLen, p, scale sql.NullInt64
		used                       string
		want                       string
	}{
		{"VARCHAR2", n(16), n(16), null, null, "B", "VARCHAR2(16 BYTE)"},
		{"VARCHAR2", n(16), n(64), null, null, "C", "VARCHAR2(16 CHAR)"},
		{"NVARCHAR2", n(8), n(16), null, null, "C", "NVARCHAR2(8)"},
		{"RAW", null, n(16), null, null, "", "RAW(16)"},
		{"NUMBER", null, n(22), null, null, "", "NUMBER"},
		{"NUMBER", null, n(22), n(10), n(0), "", "NUMBER(10)"},
		{"NUMBER", null, n(22), n(12), n(3), "", "NUMBER(12,3)"},
		{"NUMBER", null, n(22), null, n(0), "", "NUMBER(*,0)"},
		{"TIMESTAMP(6)", null, n(11), null, n(6), "", "TIMESTAMP(6)"},
	} {
		if got := oracleType(c.dt, c.charLen, c.dataLen, c.p, c.scale, sql.NullString{String: c.used, Valid: c.used != ""}); got != c.want {
			t.Errorf("%s: %s, want %s", c.dt, got, c.want)
		}
	}
}

func TestSourceIdentity(t *testing.T) {
	for dsn, want := range map[string]string{
		"oracle://c##cap:secret@127.0.0.1:58240/FREEPDB1":  "oracle 127.0.0.1:58240/FREEPDB1",
		"cap:secret@tcp(127.0.0.1:3306)/verdandimes?tls=x": "mysql 127.0.0.1:3306/verdandimes",
		"postgres://cap:secret@127.0.0.1:5432/mes":         "postgres 127.0.0.1:5432/mes",
	} {
		e, s, err := sourceIdentity(dsn)
		if err != nil || e+" "+s != want || strings.Contains(s, "secret") {
			t.Errorf("%s: %s %s %v, want %s", dsn, e, s, err, want)
		}
	}
}

// A PostgreSQL observation has no unapproved_readable, so its JSON and fingerprint are the same as before the field.
func TestPostgresFingerprintUnchanged(t *testing.T) {
	s := control.SourceSchema{Tables: []control.TableSchema{table("public.lot", "lot_id")}, UnapprovedPublished: 2}
	b, _ := json.Marshal(s)
	if strings.Contains(string(b), "unapproved_readable") {
		t.Fatal(string(b))
	}
	n := 3
	s.UnapprovedReadable = &n
	b, _ = json.Marshal(s)
	if !strings.Contains(string(b), `"unapproved_readable":3`) {
		t.Fatal(string(b))
	}
}

func TestUnapprovedReadableDrift(t *testing.T) {
	two, three := 2, 3
	a := control.SourceSchema{UnapprovedReadable: &two}
	o := control.SourceSchema{UnapprovedReadable: &three}
	d := control.CompareSchema(a, o)
	if len(d) != 1 || d[0].Kind != "unapproved_readable_count" || d[0].Table != "" {
		t.Fatal(d)
	}
	if d := control.CompareSchema(a, a); len(d) != 0 {
		t.Fatal(d)
	}
}
