package main

import "testing"

func TestSourcePosition(t *testing.T) {
	const u = "49b3f06b-deb4-11f1-b8b3-0242c0a81005"
	for _, c := range []struct {
		in     string
		family string
		v      int64
		ok     bool
	}{
		{"3/46E43A40", "", 3<<32 | 0x46E43A40, true},
		{u + ":1-372435", u, 372435, true},
		{u + ":1", u, 1, true},
		{"", "", 0, false},
		{u + ":5-9", "", 0, false},               // not read from the start: not a collector position
		{u + ":1-3," + u + ":5-9", "", 0, false}, // more than one interval
		{u + ":1-9,aa-bb:1-2", "", 0, false},     // more than one server
		{"not-a-position", "", 0, false},
	} {
		f, v, ok := sourcePosition(c.in)
		if f != c.family || v != c.v || ok != c.ok {
			t.Errorf("%q: got %q %d %v", c.in, f, v, ok)
		}
	}
}

func TestGTIDHead(t *testing.T) {
	const u = "49b3f06b-deb4-11f1-b8b3-0242c0a81005"
	set := u + ":1-372435:372437-372440,\naaaaaaaa-0000-0000-0000-000000000000:1-7"
	if v, ok := gtidHead(set, u); !ok || v != 372440 {
		t.Fatal(v, ok)
	}
	if _, ok := gtidHead(set, "bbbbbbbb-0000-0000-0000-000000000000"); ok {
		t.Fatal("head of an absent server")
	}
	if v, ok := gtidHead(u+":1-10", u); !ok || v != 10 {
		t.Fatal(v, ok)
	}
}

func TestMySQLRestartSet(t *testing.T) {
	const u = "49b3f06b-deb4-11f1-b8b3-0242c0a81005"
	if s := mysqlRestartSet(u + ":1-100"); s != u+":1-99" {
		t.Fatal(s)
	}
	if s := mysqlRestartSet(u + ":1"); s != "" {
		t.Fatal(s)
	}
}

func TestIsMySQLDSN(t *testing.T) {
	if !isMySQLDSN("verdandi_monitor:pw@tcp(127.0.0.1:58120)/verdandimes") {
		t.Fatal("go-sql-driver DSN")
	}
	if isMySQLDSN("postgres://verdandi_monitor:pw@127.0.0.1:58110/verdandimes") {
		t.Fatal("PostgreSQL URL")
	}
}
