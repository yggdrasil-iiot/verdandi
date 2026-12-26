package main

import (
	"bytes"
	"encoding/hex"
	"fmt"
	"strconv"
	"strings"
)

// SQL Server visibility rule (docs/S1-MSSQL-LSN-VISIBILITY-20261113.md): positions are commit LSNs (__$start_lsn),
// 10 bytes, compared as bytes; txn_key is mssql:<commit LSN hex>. L0 is sys.fn_cdc_get_max_lsn() read just before
// the chunk statement. S1 found every change at or below it visible to a locking READ COMMITTED statement, and
// visible changes far above the value read right after (capture lag), so the default rule has no hidden region:
// everything above L0 is undecided. A NULL L0 (nothing captured yet) leaves every change undecided.

type mssqlVisibility struct {
	l0 []byte // 10 bytes, or nil
}

// of implements visibilityRule; a position that is not 10 bytes or a change of another engine is undecided.
func (v mssqlVisibility) of(pos []byte, key string) vis {
	if len(pos) != 10 || len(v.l0) != 10 || !strings.HasPrefix(strings.ToLower(key), "mssql:") {
		return undecided
	}
	if bytes.Compare(pos, v.l0) <= 0 {
		return visible
	}
	return undecided
}

// mssqlLSNText renders a 10-byte LSN as SQL Server prints it: VLF:offset:slot, 8:8:4 hex digits.
func mssqlLSNText(p []byte) string {
	if len(p) != 10 {
		return fmt.Sprintf("%x", p)
	}
	h := strings.ToUpper(hex.EncodeToString(p))
	return h[:8] + ":" + h[8:16] + ":" + h[16:]
}

// parseMSSQLLSN reads an LSN in either the 0000002C:00000110:0001 form (sys.dm_db_log_stats) or plain hex.
func parseMSSQLLSN(s string) ([]byte, error) {
	s = strings.TrimPrefix(strings.TrimPrefix(strings.TrimSpace(s), "0x"), "0X")
	if parts := strings.Split(s, ":"); len(parts) == 3 {
		var b []byte
		for i, w := range []int{8, 8, 4} {
			if len(parts[i]) > w {
				return nil, fmt.Errorf("lsn %q: part %d too long", s, i+1)
			}
			if _, e := strconv.ParseUint(parts[i], 16, 64); e != nil {
				return nil, fmt.Errorf("lsn %q: %w", s, e)
			}
			b = append(b, mustHex(strings.Repeat("0", w-len(parts[i]))+parts[i])...)
		}
		return b, nil
	}
	b, e := hex.DecodeString(s)
	if e != nil || len(b) != 10 {
		return nil, fmt.Errorf("lsn %q: want 10 bytes", s)
	}
	return b, nil
}

func mustHex(s string) []byte {
	b, e := hex.DecodeString(s)
	must(e)
	return b
}

// mssqlKeyCast maps a SQL Server key column to the PostgreSQL type (and collation) the sink casts its key text
// to. Strings: varchar under a *_BIN2_UTF8 collation only, which stores UTF-8 and compares it byte by byte, the
// order of the sink's C collation. SQL Server still pads the shorter value with spaces when comparing, so 'a' sorts
// after 'a'+U+0001 there and before it in the sink; keys holding characters below U+0020 are out of scope (the MES
// keys are ASCII letters and digits).
func mssqlKeyCast(typ, collation string) (cast, collate string, ok bool) {
	switch typ {
	case "tinyint", "smallint":
		return "smallint", "", true
	case "int":
		return "integer", "", true
	case "bigint":
		return "bigint", "", true
	case "varchar":
		if strings.HasSuffix(strings.ToUpper(collation), "_BIN2_UTF8") {
			return "text", "C", true
		}
	}
	return "", "", false
}
