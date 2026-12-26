package main

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestCutValueKeepsStoredLiterals(t *testing.T) {
	var row map[string]any
	d := json.NewDecoder(strings.NewReader(`{"id": 9007199254740993, "v": 0.000010, "at": "2026-10-28T01:02:03.123456Z", "ok": true}`))
	d.UseNumber()
	if e := d.Decode(&row); e != nil {
		t.Fatal(e)
	}
	for col, want := range map[string]string{"id": "9007199254740993", "v": "0.000010", "at": "2026-10-28T01:02:03.123456Z", "ok": "true"} {
		if got := cutValue(row[col], "t", col); got != want {
			t.Fatalf("%s: got %q, want %q", col, got, want)
		}
	}
}

func TestCutValueRefusesNull(t *testing.T) {
	defer func() {
		if recover() == nil {
			t.Fatal("NULL was written as an empty field")
		}
	}()
	cutValue(nil, "public.lot", "state")
}

func TestCutIDFollowsPositionAndSpec(t *testing.T) {
	pos := []byte{0, 0, 0, 0, 0x1a, 0x2b, 0x3c, 0x4d}
	a := cutID(pos, "0123456789abcdef")
	if a != "000000001a2b3c4d-01234567" || cutID(pos, "fedcba9876543210") == a {
		t.Fatalf("unexpected snapshot ID %s", a)
	}
}
