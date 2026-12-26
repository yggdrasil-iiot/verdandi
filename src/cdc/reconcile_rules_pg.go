package main

import (
	"encoding/binary"
	"fmt"
	"strconv"
	"strings"
)

// PostgreSQL visibility rule (docs/RECONCILIATION-DESIGN-20261030.md §3 step 4, §6): which streamed changes a
// source snapshot sees. Positions are commit LSNs, 8 bytes big-endian.

// pgSnapshot is pg_current_snapshot() as text: xmin:xmax:xip,xip,...
type pgSnapshot struct {
	xmin, xmax uint64
	xip        map[uint64]bool
}

func parseSnapshot(s string) (pgSnapshot, error) {
	parts := strings.Split(s, ":")
	if len(parts) != 3 {
		return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
	}
	min, e1 := strconv.ParseUint(parts[0], 10, 64)
	max, e2 := strconv.ParseUint(parts[1], 10, 64)
	if e1 != nil || e2 != nil {
		return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
	}
	out := pgSnapshot{min, max, map[uint64]bool{}}
	if parts[2] != "" {
		for _, x := range strings.Split(parts[2], ",") {
			v, e := strconv.ParseUint(x, 10, 64)
			if e != nil {
				return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
			}
			out.xip[v] = true
		}
	}
	return out, nil
}

// txnXid reads the xid of a streamed transaction from txn_key pg:<commit lsn>:<id>, where Debezium's id is xid:lsn.
func txnXid(k string) (uint32, bool) {
	rest, ok := strings.CutPrefix(k, "pg:")
	if !ok {
		return 0, false
	}
	_, id, ok := strings.Cut(rest, ":")
	if !ok {
		return 0, false
	}
	x, _, _ := strings.Cut(id, ":")
	v, e := strconv.ParseUint(x, 10, 32)
	return uint32(v), e == nil
}

// widenXid returns the 64-bit xid of a 32-bit one that lies within 2^31 of xmax (either side).
func widenXid(x uint32, xmax uint64) uint64 {
	d := int32(uint32(xmax) - x)
	return uint64(int64(xmax) - int64(d))
}

// visibility is the PostgreSQL rule for one chunk read. l0 is read before the chunk transaction, l1 in its first
// statement (§3 step 1).
type visibility struct {
	node   string // primary | standby
	snap   pgSnapshot
	l0, l1 uint64
}

// of implements visibilityRule; a position that is not an 8-byte LSN is undecided.
func (v visibility) of(pos []byte, key string) vis {
	if len(pos) != 8 {
		return undecided
	}
	return v.at(binary.BigEndian.Uint64(pos), key)
}

// at: a streamed change at commit LSN pos (snapshot-written history is handled by visibleTo).
func (v visibility) at(pos uint64, key string) vis {
	if v.node == "standby" {
		// A standby snapshot lists no in-progress xid: commit LSN against the replay bounds.
		switch {
		case pos < v.l0:
			return visible
		case pos > v.l1:
			return hidden
		default:
			return undecided
		}
	}
	x, ok := txnXid(key)
	if !ok {
		return undecided
	}
	if pos < v.l0 {
		// Possibly older than 2^31 before xmax: only an in-progress transaction is hidden.
		for p := range v.snap.xip {
			if uint32(p) == x {
				return hidden
			}
		}
		return visible
	}
	w := widenXid(x, v.snap.xmax)
	if w < v.snap.xmin || (w < v.snap.xmax && !v.snap.xip[w]) {
		return visible
	}
	return hidden
}
