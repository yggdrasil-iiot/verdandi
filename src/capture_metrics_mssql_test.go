package main

import "testing"

func TestIsMSSQLDSN(t *testing.T) {
	for dsn, want := range map[string]bool{
		"sqlserver://verdandi_monitor:x@127.0.0.1:58130?database=verdandimes": true,
		"SQLServer://u:p@h:1":   true,
		"oracle://u:p@h:1/s":    false,
		"postgres://u:p@h/db":   false,
		"u:p@tcp(127.0.0.1:1)/": false,
	} {
		if got := isMSSQLDSN(dsn); got != want {
			t.Errorf("isMSSQLDSN(%q) = %v", dsn, got)
		}
	}
}

func TestMSSQLLSN(t *testing.T) {
	a, ok1 := mssqlLSN("0000002a:00000be8:004c")
	b, ok2 := mssqlLSN("0x0000002A00000BE8004C")
	if !ok1 || !ok2 || string(a) != string(b) {
		t.Fatalf("the two spellings differ: %x %v, %x %v", a, ok1, b, ok2)
	}
	c, _ := mssqlLSN("0000002a:00000be8:004d")
	d, _ := mssqlLSN("0000002b:00000000:0000")
	if !(string(a) < string(c) && string(c) < string(d)) {
		t.Fatal("LSNs do not compare in order")
	}
	for _, s := range []string{"", "4512012", "0/16B3740", "2a:be8:4c", "0x00", "0000002a:00000be8:004", "zzzzzzzz:00000be8:004c"} {
		if _, ok := mssqlLSN(s); ok {
			t.Errorf("mssqlLSN(%q) accepted", s)
		}
	}
}

func TestMSSQLChangeStatus(t *testing.T) {
	cases := []struct {
		ok        bool
		restart   string
		low       string
		instances int
		want      string
	}{
		{false, "0000002a:00000be8:004c", "0x0000002A00000BE8004C", 4, "missing"},
		{true, "", "0x0000002A00000BE8004C", 4, "missing"},
		{true, "0000002a:00000be8:004c", "", 4, "missing"},
		{true, "0000002a:00000be8:004c", "0x0000002A00000BE8004C", 0, "missing"},
		{true, "0000002a:00000be8:004c", "0x0000002A00000BE8004C", 4, "reserved"},
		{true, "0000002a:00000be8:004c", "0x0000002A00000BE80001", 4, "reserved"},
		{true, "0000002a:00000be8:004c", "0x0000002A00000BE8004D", 4, "lost"},
	}
	for _, c := range cases {
		if got := mssqlChangeStatus(c.ok, c.restart, c.low, c.instances); got != c.want {
			t.Errorf("mssqlChangeStatus(%v, %q, %q, %d) = %q, want %q", c.ok, c.restart, c.low, c.instances, got, c.want)
		}
	}
}

func TestMSSQLLowWaterOf(t *testing.T) {
	rows := map[string]string{
		"dbo_lot":    "0x0000002A00000BE80001",
		"dbo_defect": "0x0000002A00000BE8004C",
		"dbo_other":  "0x0000003000000000FFFF", // an instance the collector does not read
	}
	if got := parseCaptureInstances(" dbo_lot, ,dbo_defect "); len(got) != 2 || got[0] != "dbo_lot" || got[1] != "dbo_defect" {
		t.Fatalf("parseCaptureInstances = %q", got)
	}
	if high, n, ok := mssqlLowWaterOf(rows, []string{"dbo_lot", "dbo_defect"}); !ok || n != 2 || high != rows["dbo_defect"] {
		t.Errorf("expected instances: %q %d %v", high, n, ok)
	}
	if high, n, ok := mssqlLowWaterOf(rows, nil); !ok || n != 3 || high != rows["dbo_other"] {
		t.Errorf("no list: %q %d %v", high, n, ok)
	}
	if _, _, ok := mssqlLowWaterOf(rows, []string{"dbo_lot", "dbo_inspection"}); ok {
		t.Error("an absent expected instance was accepted")
	}
	if _, _, ok := mssqlLowWaterOf(map[string]string{"dbo_lot": ""}, []string{"dbo_lot"}); ok {
		t.Error("an unreadable mark was accepted")
	}
	// The unrelated instance's mark past the restart LSN no longer reports "lost".
	high, n, _ := mssqlLowWaterOf(rows, []string{"dbo_lot", "dbo_defect"})
	if got := mssqlChangeStatus(true, "0000002a:00000be8:004c", high, n); got != "reserved" {
		t.Errorf("scoped status = %q", got)
	}
}

func TestPositionCmp(t *testing.T) {
	for _, c := range []struct {
		a, b string
		want int
		ok   bool
	}{
		{"00000100:00013388:0006", "00000100:00013388:0006", 0, true},
		{"00000100:00013388:0007", "00000100:00013388:0006", 1, true},
		{"000000ff:ffffffff:ffff", "00000100:00000000:0000", -1, true},
		{"0x0000010000013388000A", "00000100:00013388:0006", 1, true}, // the CONVERT(varchar, lsn, 1) form
		{"ffffffff:00000000:0000", "00000001:00000000:0000", 1, true}, // past an int64
		{"00000100:00013388:0006", "0/16B3740", 0, false},             // different families
		{"0/16B3740", "0/16B3741", -1, true},
		{"4512012", "4512011", 1, true},
		{"3e5f1c1e-0000-0000-0000-000000000001:1-7", "3e5f1c1e-0000-0000-0000-000000000001:1-9", -1, true},
		{"4512012", "0/16B3740", 0, false},
	} {
		got, ok := positionCmp(c.a, c.b)
		if ok != c.ok || ok && got != c.want {
			t.Errorf("positionCmp(%q, %q) = %d %v, want %d %v", c.a, c.b, got, ok, c.want, c.ok)
		}
	}
	if validPosition("00000100:00013388") || !validPosition("00000100:00013388:0006") {
		t.Error("validPosition")
	}
}
