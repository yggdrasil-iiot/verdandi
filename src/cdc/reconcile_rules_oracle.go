package main

import (
	"encoding/binary"
	"strings"
)

// Oracle visibility rule (docs/O1-ORACLE-SCN-VISIBILITY-20261113.md): a chunk is one statement read AS OF SCN s, s
// being V$DATABASE.CURRENT_SCN read just before it. Positions begin with the commit SCN, 8 bytes big-endian (the
// collector may append more bytes to order within one SCN); txn_key is oracle:<commit SCN>:<transaction id>. O1 found
// the statement saw exactly the commits whose LogMiner commit SCN is <= s, so Oracle has no undecided region: at or
// below s is visible, above s is hidden.

type oracleVisibility struct {
	s uint64
}

// scnBytes is the 8-byte position of a commit SCN.
func scnBytes(s uint64) []byte {
	b := make([]byte, 8)
	binary.BigEndian.PutUint64(b, s)
	return b
}

// of implements visibilityRule; a position shorter than 8 bytes or a change of another engine is undecided.
func (v oracleVisibility) of(pos []byte, key string) vis {
	if len(pos) < 8 || !strings.HasPrefix(strings.ToLower(key), "oracle:") {
		return undecided
	}
	if binary.BigEndian.Uint64(pos[:8]) <= v.s {
		return visible
	}
	return hidden
}
