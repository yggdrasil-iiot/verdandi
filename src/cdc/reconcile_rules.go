package main

import (
	"strings"
)

// Engine-neutral rules of the chunk reconciliation (docs/RECONCILIATION-DESIGN-20261030.md §3, §6;
// docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3): the state the sink must hold for a key at a source
// read, given an engine's visibility rule. Pure functions; reconcile.go does the I/O. The PostgreSQL rule is in
// reconcile_rules_pg.go.

type vis int

const (
	visible vis = iota
	hidden
	undecided
)

func (v vis) String() string { return [...]string{"visible", "hidden", "undecided"}[v] }

// visibilityRule tells whether a sink change (its position src_pos and txn_key) is seen by one source read.
// Each engine adapter builds one per chunk read from what the engine gives (PostgreSQL: snapshot, L0, L1).
type visibilityRule interface {
	of(pos []byte, txnKey string) vis
}

// snapshotKey: history written by an initial or blocking snapshot (txn_key snapshot:<position>).
func snapshotKey(k string) bool { return strings.HasPrefix(k, "snapshot:") }

// visibleTo applies the rule to one change. Snapshot-written history is visible for every engine: only history
// present before the chunk began is used (reconcile.go checks the snapshot entries).
func visibleTo(r visibilityRule, pos []byte, key string) vis {
	if snapshotKey(key) {
		return visible
	}
	return r.of(pos, key)
}

// change is one raw_changes entry of a key.
type change struct {
	pos     []byte
	txnKey  string
	row     map[string]any
	deleted bool
}

// state is what the sink must hold for a key at the source read.
type state struct {
	row    map[string]any
	absent bool
}

// expectedState: the last change (history ascending) the read sees, and whether it is the key's last change
// (then state_rows must hold it too); ok false when the latest candidate is undecided.
func expectedState(r visibilityRule, history []change) (st state, last, ok bool) {
	for i := len(history) - 1; i >= 0; i-- {
		switch visibleTo(r, history[i].pos, history[i].txnKey) {
		case hidden:
			continue
		case undecided:
			return state{}, false, false
		}
		if history[i].deleted {
			return state{absent: true}, i == len(history)-1, true
		}
		return state{row: history[i].row}, i == len(history)-1, true
	}
	return state{absent: true}, len(history) == 0, true
}

// sinkStateHolds: the sink's current row (absent: none or deleted) equals the expected state on the approved columns.
func sinkStateHolds(have, want state, cols []string) bool {
	if have.absent || want.absent {
		return have.absent == want.absent
	}
	return sameRow(project(have.row, cols), project(want.row, cols))
}

// nextChunkSize after a timed-out chunk: halved down to min; false when it failed at min already (reconcile_stalled).
func nextChunkSize(n, min int) (int, bool) {
	if n <= min {
		return n, false
	}
	if n/2 < min {
		return min, true
	}
	return n / 2, true
}

func project(r map[string]any, cols []string) map[string]any {
	out := make(map[string]any, len(cols))
	for _, c := range cols {
		if v, ok := r[c]; ok {
			out[c] = v
		}
	}
	return out
}

// classify compares a source row (nil: no row) with the expected sink state on the approved columns.
func classify(source map[string]any, want state, cols []string) string {
	switch {
	case source == nil && want.absent:
		return ""
	case source == nil:
		return "extra"
	case want.absent:
		return "missing"
	case !sameRow(project(source, cols), project(want.row, cols)):
		return "differ"
	}
	return ""
}
