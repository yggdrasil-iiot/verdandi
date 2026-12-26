package main

import (
	"errors"
	"testing"
)

// chunkAt: a chunk read after from, ending at key last with wait target l1; full unless last is "".
func chunkAt(last string, l1 byte) chunkRead {
	return chunkRead{lastKey: last, full: last != "", l1: []byte{0, l1}}
}

func TestReadBatchStopsAtFullAndLastChunk(t *testing.T) {
	plan := map[string]chunkRead{"": chunkAt("10", 5), "10": chunkAt("20", 9), "20": chunkAt("30", 7), "30": chunkAt("", 8)}
	var froms []string
	gaps := 0
	read := func(from string) (chunkRead, int64, error) { froms = append(froms, from); return plan[from], 1, nil }
	b, w, e := readBatch(3, "", func() { gaps++ }, read)
	if e != nil || len(b) != 3 || w[1] != 9 || gaps != 2 || b[2].after != "20" {
		t.Fatal(e, len(b), w, gaps, froms)
	}
	b, w, e = readBatch(4, "20", func() {}, read) // the table's last chunk is not full: the batch ends there
	if e != nil || len(b) != 2 || w[1] != 8 || b[1].after != "30" {
		t.Fatal(e, len(b), w)
	}
	if b, _, _ = readBatch(0, "", func() {}, read); len(b) != 1 { // a batch of at least one
		t.Fatal(len(b))
	}
}

// A read error after the first chunk ends the batch with what was read (the failed chunk comes first next time);
// an error on the first read is returned.
func TestReadBatchErrorAfterFirstChunk(t *testing.T) {
	fail := errors.New("canceling statement due to statement timeout")
	read := func(from string) (chunkRead, int64, error) {
		if from == "10" {
			return chunkRead{}, 0, fail
		}
		return chunkAt("10", 3), 1, nil
	}
	b, w, e := readBatch(4, "", func() {}, read)
	if e != nil || len(b) != 1 || b[0].r.lastKey != "10" || w[1] != 3 {
		t.Fatal(e, len(b), w)
	}
	if b, _, e = readBatch(4, "10", func() {}, read); e != fail || b != nil {
		t.Fatal(e, b)
	}
}
