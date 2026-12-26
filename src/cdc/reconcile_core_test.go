package main

import (
	"bytes"
	"math/rand"
	"testing"
)

// The refactor into a common core and a PostgreSQL adapter (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md
// §3) must not change PostgreSQL verdicts: these tests pin the byte-position paths to the former uint64 ones.

func TestBytewiseOrderMatchesLSNOrder(t *testing.T) {
	rng := rand.New(rand.NewSource(1))
	vals := []uint64{0, 1, 0xFF, 0x100, 1<<32 - 1, 1 << 32, 1<<63 - 1, 1 << 63, ^uint64(0)}
	for i := 0; i < 2000; i++ {
		vals = append(vals, rng.Uint64())
	}
	for _, a := range vals {
		for _, b := range vals[:20] {
			want := 0
			if a < b {
				want = -1
			} else if a > b {
				want = 1
			}
			if got := bytes.Compare(posBytes(a), posBytes(b)); got != want {
				t.Fatalf("compare %x %x = %d, want %d", a, b, got, want)
			}
		}
	}
}

func TestVisibilityOfBytesMatchesAt(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:1003,1007")
	for _, node := range []string{"primary", "standby"} {
		v := visibility{node: node, snap: s, l0: 0x500, l1: 0x900}
		for _, pos := range []uint64{0x400, 0x4ff, 0x500, 0x600, 0x900, 0x901} {
			for _, k := range []string{"pg:0/0:999:1", "pg:0/0:1003:1", "pg:0/0:1010:1", "other"} {
				if a, b := v.of(posBytes(pos), k), v.at(pos, k); a != b {
					t.Errorf("%s %x %s: of %v, at %v", node, pos, k, a, b)
				}
			}
		}
		if got := v.of([]byte{1, 2, 3}, "pg:0/0:999:1"); got != undecided {
			t.Errorf("%s: a position that is not 8 bytes is %v", node, got)
		}
	}
}

func TestSnapshotHistoryVisibleForEveryRule(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:")
	for _, v := range []visibility{{node: "primary", snap: s, l0: 0x500, l1: 0x900}, {node: "standby", snap: s, l0: 0x500, l1: 0x900}} {
		// Formerly visibility.of returned visible for snapshot keys before any position check.
		if got := visibleTo(v, posBytes(0x950), "snapshot:0000000000000950"); got != visible {
			t.Errorf("%s: snapshot history %v", v.node, got)
		}
	}
}

func TestPosBehindAndText(t *testing.T) {
	if got := posBehind(posBytes(0x900), posBytes(0x500)); got != 0x400 {
		t.Fatalf("behind %d", got)
	}
	if got := posBehind([]byte{1, 2}, posBytes(0x500)); got != 0 {
		t.Fatalf("other length %d", got)
	}
	if got := (pgSource{}).posText(posBytes(0x3_CBA1BF38)); got != "3/CBA1BF38" || got != lsnText(0x3_CBA1BF38) {
		t.Fatalf("posText %s", got)
	}
}
