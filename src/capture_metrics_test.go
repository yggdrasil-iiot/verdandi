package main

import "testing"

func TestLSNValue(t *testing.T) {
	if v, ok := lsnValue("3/46E43A40"); !ok || v != 3<<32|0x46E43A40 {
		t.Fatal(v, ok)
	}
	if _, ok := lsnValue(""); ok {
		t.Fatal("empty position accepted")
	}
}
