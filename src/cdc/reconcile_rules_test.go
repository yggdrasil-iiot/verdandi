package main

import (
	"fmt"
	"testing"
)

func TestParseSnapshot(t *testing.T) {
	s, e := parseSnapshot("1285908:1285910:1285908")
	if e != nil || s.xmin != 1285908 || s.xmax != 1285910 || !s.xip[1285908] || len(s.xip) != 1 {
		t.Fatalf("got %+v %v", s, e)
	}
	s, e = parseSnapshot("1285908:1285910:")
	if e != nil || len(s.xip) != 0 {
		t.Fatalf("empty in-progress list: %+v %v", s, e)
	}
	if _, e = parseSnapshot("1:2"); e == nil {
		t.Fatal("malformed snapshot accepted")
	}
}

func TestParseTxnKey(t *testing.T) {
	if x, ok := txnXid("pg:3/CBA1BF38:1285905:16301276584"); !ok || x != 1285905 {
		t.Fatalf("stream key: %d %v", x, ok)
	}
	if x, ok := txnXid("pg:3/CBA1BF38:1285905"); !ok || x != 1285905 {
		t.Fatalf("id without lsn: %d %v", x, ok)
	}
	if !snapshotKey("snapshot:00000003cba1bf38") || snapshotKey("pg:3/0:1:2") {
		t.Fatal("snapshot key")
	}
	if _, ok := txnXid("snapshot:00000003cba1bf38"); ok {
		t.Fatal("snapshot key has no xid")
	}
}

func TestWidenXid(t *testing.T) {
	const epoch1 = uint64(1) << 32
	cases := []struct {
		x    uint32
		xmax uint64
		want uint64
	}{
		{100, 200, 100},                       // same epoch, before xmax
		{205, 200, 205},                       // just after xmax (committed after the snapshot)
		{0xFFFFFFF0, epoch1 + 10, 0xFFFFFFF0}, // previous epoch, across the wrap
		{5, epoch1 - 10, epoch1 + 5},          // next epoch, across the wrap
	}
	for _, c := range cases {
		if got := widenXid(c.x, c.xmax); got != c.want {
			t.Errorf("widenXid(%d, %d) = %d, want %d", c.x, c.xmax, got, c.want)
		}
	}
}

func TestVisibilityPrimary(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:1003,1007")
	v := visibility{node: "primary", snap: s, l0: 0x500, l1: 0x900}
	key := func(x uint32) string { return fmt.Sprintf("pg:0/0:%d:1", x) }
	var base uint32 = 1007
	old := base - 1<<31 - 5 // more than 2^31 before xmax, committed long ago
	cases := []struct {
		pos  uint64
		key  string
		want vis
	}{
		{0x600, key(999), visible},  // committed before xmin
		{0x600, key(1005), visible}, // between xmin and xmax, not in progress
		{0x600, key(1003), hidden},  // in progress at the snapshot
		{0x600, key(1010), hidden},  // xmax and later
		{0x400, key(1007), hidden},  // before L0 but still in progress
		{0x400, key(old), visible},  // before L0, older than 2^31: not widened
		{0x600, "snapshot:0000000000000400", visible},
		{0x600, "other", undecided},
	}
	for _, c := range cases {
		if got := visibleTo(v, posBytes(c.pos), c.key); got != c.want {
			t.Errorf("primary %x %s = %v, want %v", c.pos, c.key, got, c.want)
		}
	}
}

func TestVisibilityStandby(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:") // a standby lists no in-progress xid
	v := visibility{node: "standby", snap: s, l0: 0x500, l1: 0x900}
	for _, c := range []struct {
		pos  uint64
		want vis
	}{{0x4ff, visible}, {0x500, undecided}, {0x900, undecided}, {0x901, hidden}} {
		if got := v.at(c.pos, "pg:0/0:1003:1"); got != c.want {
			t.Errorf("standby %x = %v, want %v", c.pos, got, c.want)
		}
	}
}

func TestExpectedState(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:1005")
	v := visibility{node: "primary", snap: s, l0: 0x100, l1: 0x900}
	row := func(q int) map[string]any { return decodeRow([]byte(fmt.Sprintf(`{"id": 1, "qty": %d}`, q))) }
	h := []change{ // ascending (src_pos, src_seq, seq)
		{posBytes(0x050), "snapshot:0000000000000050", row(1), false},
		{posBytes(0x200), "pg:0/0:1001:1", row(2), false},
		{posBytes(0x300), "pg:0/0:1005:1", row(3), false}, // in progress at the snapshot
	}
	st, last, ok := expectedState(v, h)
	if !ok || last || st.absent || !sameRow(st.row, row(2)) {
		t.Fatalf("latest visible change, a hidden one after it: %+v %v %v", st, last, ok)
	}
	h = append(h, change{posBytes(0x400), "pg:0/0:1002:1", nil, true})
	if st, _, ok = expectedState(v, h); !ok || !st.absent {
		t.Fatalf("visible delete: %+v %v", st, ok)
	}
	if _, last, ok = expectedState(v, h[:2]); !ok || !last {
		t.Fatal("the visible change is the last one")
	}
	if st, last, ok = expectedState(v, nil); !ok || !st.absent || !last {
		t.Fatal("no history: no row, nothing after it")
	}
	sv := visibility{node: "standby", snap: s, l0: 0x250, l1: 0x350}
	if _, _, ok = expectedState(sv, h[:3]); ok {
		t.Fatal("latest candidate in the undecided band")
	}
}

func TestNextChunkSize(t *testing.T) {
	if n, ok := nextChunkSize(2000, 50); !ok || n != 1000 {
		t.Fatalf("halved: %d %v", n, ok)
	}
	if n, ok := nextChunkSize(60, 50); !ok || n != 50 {
		t.Fatalf("not below the minimum: %d %v", n, ok)
	}
	if _, ok := nextChunkSize(50, 50); ok {
		t.Fatal("failing at the minimum stalls")
	}
}

func TestClassify(t *testing.T) {
	cols := []string{"id", "qty"}
	src := decodeRow([]byte(`{"id": 1, "qty": 2, "note": "x"}`))
	if k := classify(src, state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}, cols); k != "" {
		t.Fatalf("equal on approved columns: %q", k)
	}
	if k := classify(src, state{row: decodeRow([]byte(`{"id": 1, "qty": 3}`))}, cols); k != "differ" {
		t.Fatalf("differ: %q", k)
	}
	if k := classify(src, state{absent: true}, cols); k != "missing" {
		t.Fatalf("missing: %q", k)
	}
	if k := classify(nil, state{row: decodeRow([]byte(`{"id": 1, "qty": 3}`))}, cols); k != "extra" {
		t.Fatalf("extra: %q", k)
	}
	if k := classify(nil, state{absent: true}, cols); k != "" {
		t.Fatalf("absent on both sides: %q", k)
	}
	// The sink's current row (state_rows, what cut exports) against the expected state.
	want := state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}
	if !sinkStateHolds(state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}, want, cols) ||
		sinkStateHolds(state{row: decodeRow([]byte(`{"id": 1, "qty": 9}`))}, want, cols) ||
		sinkStateHolds(state{absent: true}, want, cols) || !sinkStateHolds(state{absent: true}, state{absent: true}, cols) {
		t.Fatal("sink state check")
	}
}
