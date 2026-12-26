package main

import "testing"

func TestMySQLVisibility(t *testing.T) {
	const id = "49b3f06b-deb4-11f1-b8b3-0242c0a81005"
	v := mysqlVisibility{uuid: id, g0: 100}
	cases := []struct {
		pos  []byte
		key  string
		want vis
	}{
		{gnoBytes(99), "mysql:" + id + ":99", visible},
		{gnoBytes(100), "mysql:" + id + ":100", visible},
		{gnoBytes(101), "mysql:" + id + ":101", undecided}, // M1: no hidden region above G0
		{gnoBytes(5000), "mysql:" + id + ":5000", undecided},
		{gnoBytes(50), "mysql:11111111-2222-3333-4444-555555555555:50", undecided}, // another source UUID
		{gnoBytes(50), "MYSQL:" + "49B3F06B-DEB4-11F1-B8B3-0242C0A81005" + ":50", visible},
		{[]byte{1, 2, 3}, "mysql:" + id + ":1", undecided},
	}
	for _, c := range cases {
		if got := v.of(c.pos, c.key); got != c.want {
			t.Errorf("of(%x, %s) = %v, want %v", c.pos, c.key, got, c.want)
		}
	}
	if got := visibleTo(v, gnoBytes(900), "snapshot:00"); got != visible {
		t.Errorf("snapshot history = %v, want visible", got)
	}
}

func TestMySQLKeyCast(t *testing.T) {
	cases := []struct {
		typ           string
		unsigned      bool
		coll, pad     string
		cast, collate string
		ok            bool
	}{
		{"tinyint", false, "", "", "smallint", "", true}, {"tinyint", true, "", "", "smallint", "", true},
		{"smallint", false, "", "", "smallint", "", true}, {"smallint", true, "", "", "integer", "", true},
		{"mediumint", true, "", "", "integer", "", true}, {"int", false, "", "", "integer", "", true},
		{"int", true, "", "", "bigint", "", true}, {"bigint", false, "", "", "bigint", "", true},
		{"bigint", true, "", "", "", "", false},
		{"varchar", false, "utf8mb4_0900_bin", "NO PAD", "text", "C", true},
		{"char", false, "utf8mb4_0900_bin", "NO PAD", "text", "C", true},
		{"varchar", false, "utf8mb4_bin", "PAD SPACE", "", "", false}, // trailing spaces fold
		{"varchar", false, "utf8mb4_0900_ai_ci", "NO PAD", "", "", false},
		{"decimal", false, "", "", "", "", false},
	}
	for _, c := range cases {
		cast, coll, ok := mysqlKeyCast(c.typ, c.unsigned, c.coll, c.pad)
		if cast != c.cast || coll != c.collate || ok != c.ok {
			t.Errorf("mysqlKeyCast(%s, %v, %s) = %s, %s, %v", c.typ, c.unsigned, c.coll, cast, coll, ok)
		}
	}
}

func TestSourceDSNForm(t *testing.T) {
	if !isMySQLDSN("verdandi_reconcile:pw@tcp(127.0.0.1:58120)/verdandimes") {
		t.Error("go-sql-driver DSN not taken for MySQL")
	}
	if isMySQLDSN("host=127.0.0.1 port=5432 user=verdandi_reconcile dbname=verdandimes") ||
		isMySQLDSN("postgres://verdandi_reconcile@127.0.0.1:5432/verdandimes") {
		t.Error("PostgreSQL DSN taken for MySQL")
	}
	if got := (&mysqlSource{}).posText(gnoBytes(42)); got != "gno 42" {
		t.Errorf("posText = %s", got)
	}
	if got := mysqlTableName("verdandimes.lot`x"); got != "`verdandimes`.`lot``x`" {
		t.Errorf("mysqlTableName = %s", got)
	}
}
