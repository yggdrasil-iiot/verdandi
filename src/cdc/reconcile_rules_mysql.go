package main

import (
	"encoding/binary"
	"strings"
)

// MySQL visibility rule (docs/M1-MYSQL-GTID-SNAPSHOT-20261113.md): positions are GTID sequence numbers of one
// source UUID, 8 bytes big-endian (mysql.go gnoBytes); txn_key is mysql:<uuid>:<gno>. G0 is the highest gno of
// @@GLOBAL.gtid_executed read just before START TRANSACTION WITH CONSISTENT SNAPSHOT. M1 found every change at
// gno <= G0 visible, but also snapshots that saw changes above the gno read right after the snapshot began, so
// MySQL has no hidden region: everything above G0 is undecided.

type mysqlVisibility struct {
	uuid string // the source UUID, lower case
	g0   uint64
}

// of implements visibilityRule; a position that is not 8 bytes or a change of another UUID is undecided.
func (v mysqlVisibility) of(pos []byte, key string) vis {
	if len(pos) != 8 || !strings.HasPrefix(strings.ToLower(key), "mysql:"+v.uuid+":") {
		return undecided
	}
	if binary.BigEndian.Uint64(pos) <= v.g0 {
		return visible
	}
	return undecided
}
