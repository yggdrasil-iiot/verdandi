package main

import "testing"

func TestIsOracleDSN(t *testing.T) {
	for dsn, want := range map[string]bool{
		"oracle://verdandi_monitor:x@127.0.0.1:58240/FREEPDB1": true,
		"ORACLE://u:p@h:1/s":        true,
		"postgres://u:p@h/db":       false,
		"u:p@tcp(127.0.0.1:58120)/": false,
	} {
		if got := isOracleDSN(dsn); got != want {
			t.Errorf("isOracleDSN(%q) = %v", dsn, got)
		}
	}
}

func TestSCNValue(t *testing.T) {
	for s, want := range map[string]int64{"4512012": 4512012, " 7 ": 7, "0": 0} {
		if v, ok := scnValue(s); !ok || v != want {
			t.Errorf("scnValue(%q) = %d, %v", s, v, ok)
		}
	}
	for _, s := range []string{"", "0/16B3740", "3E11FA47-71CA-11E1-9E33-C80AA9429562:1-5", "-1", "12a"} {
		if _, ok := scnValue(s); ok {
			t.Errorf("scnValue(%q) accepted", s)
		}
	}
}

func TestOracleRedoStatus(t *testing.T) {
	cases := []struct {
		ok      bool
		restart string
		oldest  int64
		want    string
	}{
		{false, "100", 50, "missing"},
		{true, "", 50, "missing"},
		{true, "100", 50, "reserved"},
		{true, "100", 100, "reserved"},
		{true, "100", 101, "lost"},
	}
	for _, c := range cases {
		if got := oracleRedoStatus(c.ok, c.restart, c.oldest); got != c.want {
			t.Errorf("oracleRedoStatus(%v, %q, %d) = %s, want %s", c.ok, c.restart, c.oldest, got, c.want)
		}
	}
}

func TestSourcePositionSCN(t *testing.T) {
	fam, v, ok := sourcePosition("4512012")
	if !ok || fam != "oracle-scn" || v != 4512012 {
		t.Fatalf("sourcePosition(SCN) = %q %d %v", fam, v, ok)
	}
	pg, _, _ := sourcePosition("0/16B3740")
	if pg == fam {
		t.Fatal("an SCN and a PostgreSQL LSN share a family")
	}
}
