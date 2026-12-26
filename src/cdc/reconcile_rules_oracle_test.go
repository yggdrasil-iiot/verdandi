package main

import (
	"strconv"
	"strings"
	"testing"
)

func TestOracleVisibility(t *testing.T) {
	v := oracleVisibility{s: 3150000}
	long := append(scnBytes(3150001), 0, 0, 0, 1)
	cases := []struct {
		pos  []byte
		key  string
		want vis
	}{
		{scnBytes(3149999), "oracle:3149999:0a001b00c3040000", visible},
		{scnBytes(3150000), "oracle:3150000:0a001b00c3040000", visible}, // O1: a commit at SCN s is seen
		{scnBytes(3150001), "oracle:3150001:0a001b00c3040000", hidden},  // O1: no undecided region above s
		{long, "oracle:3150001:0a001b00c3040000", hidden},
		{append(scnBytes(10), 9, 9), "ORACLE:10:x", visible},
		{scnBytes(10), "mysql:49b3f06b-deb4-11f1-b8b3-0242c0a81005:10", undecided}, // another engine
		{[]byte{1, 2, 3}, "oracle:1:x", undecided},
	}
	for _, c := range cases {
		if got := v.of(c.pos, c.key); got != c.want {
			t.Errorf("of(%x, %s) = %v, want %v", c.pos, c.key, got, c.want)
		}
	}
	if got := visibleTo(v, scnBytes(9999999), "snapshot:00"); got != visible {
		t.Errorf("snapshot history = %v, want visible", got)
	}
}

func TestOracleKeyCast(t *testing.T) {
	cases := []struct {
		typ           string
		prec, scale   int
		hasPrec       bool
		cast, collate string
		ok            bool
	}{
		{"NUMBER", 19, 0, true, "", "", false}, // may exceed bigint
		{"NUMBER", 18, 0, true, "bigint", "", true},
		{"NUMBER", 9, 0, true, "bigint", "", true},
		{"NUMBER", 10, 2, true, "", "", false},
		{"NUMBER", 0, 0, false, "", "", false}, // NUMBER without precision
		{"VARCHAR2", 0, 0, false, "text", "C", true},
		{"NVARCHAR2", 0, 0, false, "", "", false}, // AL16UTF16 binary order is not code point order
		{"CHAR", 0, 0, false, "", "", false},      // blank-padded comparison
		{"DATE", 0, 0, false, "", "", false},
	}
	for _, c := range cases {
		cast, collate, ok := oracleKeyCast(c.typ, c.prec, c.scale, c.hasPrec)
		if cast != c.cast || collate != c.collate || ok != c.ok {
			t.Errorf("oracleKeyCast(%s,%d,%d,%v) = %q %q %v, want %q %q %v", c.typ, c.prec, c.scale, c.hasPrec, cast, collate, ok, c.cast, c.collate, c.ok)
		}
	}
}

func TestOracleSelect(t *testing.T) {
	num := reconTable{name: "VERDANDIMES.INSPECTION", key: "INSP_ID", keyType: "bigint", cols: []string{"INSP_ID", "MEASURED_AT"}}
	times := map[string]string{"MEASURED_AT": oracleTimeExpr("MEASURED_AT", "TIMESTAMP(6)")}
	q, args := oracleSelect(num, times, "41", nil, 1000)
	want := `SELECT TO_CHAR("INSP_ID"), JSON_OBJECT('INSP_ID' VALUE "INSP_ID", 'MEASURED_AT' VALUE TO_CHAR(CAST("MEASURED_AT" AS TIMESTAMP(6)), 'YYYY-MM-DD"T"HH24:MI:SS.FF6"Z"') RETURNING CLOB) FROM "VERDANDIMES"."INSPECTION" AS OF SCN :1 WHERE "INSP_ID" > TO_NUMBER(:2) ORDER BY "INSP_ID" FETCH FIRST 1000 ROWS ONLY`
	if q != want || len(args) != 1 || args[0] != "41" {
		t.Errorf("after:\n%s\n%v", q, args)
	}
	keys := make([]string, 1001)
	for i := range keys {
		keys[i] = strconv.Itoa(i + 1)
	}
	q, args = oracleSelect(num, nil, "", keys, 1000)
	if len(args) != 1001 || !strings.Contains(q, `"INSP_ID" IN (TO_NUMBER(:2),`) || !strings.Contains(q, `) OR "INSP_ID" IN (TO_NUMBER(:1002)))`) {
		t.Errorf("keys: %s ... %d args", q[len(q)-80:], len(args))
	}
	str := reconTable{name: "VERDANDIMES.LOT", key: "LOT_ID", keyType: "text", collate: "C", cols: []string{"LOT_ID"}}
	if q, _ = oracleSelect(str, nil, "", []string{}, 10); !strings.Contains(q, "WHERE 1 = 0") {
		t.Errorf("no keys: %s", q)
	}
	if q, _ = oracleSelect(str, nil, "L0000007", nil, 10); !strings.Contains(q, `"LOT_ID" > :2 ORDER BY "LOT_ID" FETCH FIRST 10 ROWS ONLY`) {
		t.Errorf("text key: %s", q)
	}
}
