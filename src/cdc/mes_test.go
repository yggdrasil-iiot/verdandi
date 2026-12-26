package main

import "testing"

func TestSameRowAcrossConverters(t *testing.T) {
	// to_jsonb on the source against Debezium's JSON on the sink for the same inspection row.
	src := decodeRow([]byte(`{"insp_id": 7, "lot_id": "L0000001", "measured_at": "2026-10-28T10:02:03.123456+09:00",
		"value": 0.00001, "result": "PASS"}`))
	sink := decodeRow([]byte(`{"insp_id": 7, "lot_id": "L0000001", "measured_at": "2026-10-28T01:02:03.123456Z",
		"value": 1.0E-5, "result": "PASS"}`))
	if !sameRow(src, sink) {
		t.Fatal("equal rows reported as different")
	}
	sink["value"] = decodeRow([]byte(`{"v": 1.0E-4}`))["v"]
	if sameRow(src, sink) {
		t.Fatal("different value not detected")
	}
	delete(sink, "value")
	if sameRow(src, sink) {
		t.Fatal("missing column not detected")
	}
}

func TestSameValueKeepsLargeIntegersExact(t *testing.T) {
	a := decodeRow([]byte(`{"v": 9007199254740993}`))["v"]
	b := decodeRow([]byte(`{"v": 9007199254740992}`))["v"]
	if sameValue(a, b) {
		t.Fatal("integers beyond float precision compared as equal")
	}
	if !sameValue(decodeRow([]byte(`{"v":"L1"}`))["v"], decodeRow([]byte(`{"v":"L1"}`))["v"]) {
		t.Fatal("equal strings reported as different")
	}
}

func TestJSONKeyMatchesSourceAndSink(t *testing.T) {
	if jsonKey(decodeRow([]byte(`{"k": 42}`))["k"]) != "42" || jsonKey("L0000001") != "L0000001" {
		t.Fatal("key rendering differs")
	}
}
