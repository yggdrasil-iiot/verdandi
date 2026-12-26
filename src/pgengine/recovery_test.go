package main

import "testing"

func TestSealedCaptureValidation(t *testing.T) {
	old := nproc
	defer func() { nproc = old }()
	nproc = 0 // real capture actor has no controller stream registry
	stream := Stream{ID: 0, DB: 0, Kind: 0, Start: 0, End: 10}
	c := Commit{Task: Task{ID: "s0-p0", Stream: stream, Pos: 0, Limit: 2}, Payload: []byte("1,1,1\n2,2,2\n"), After: 2, Rows: 2}
	c.SHA = hash(c.Payload)
	if !validCommit(c) {
		t.Fatal("worker rejected valid sealed source batch")
	}
	for _, mutate := range []func(*Commit){
		func(v *Commit) { v.SHA = "wrong" }, func(v *Commit) { v.After = 3 }, func(v *Commit) { v.Rows = 1 },
		func(v *Commit) { v.Task.Pos = 1 }, func(v *Commit) { v.Task.Stream.End = 1 },
		func(v *Commit) { v.Payload = []byte("1,1,1\n3,3,3\n"); v.After = 3; v.SHA = hash(v.Payload) },
	} {
		v := c
		mutate(&v)
		if validCommit(v) {
			t.Fatal("accepted invalid capture", v)
		}
	}
	nproc = 4
	streams = []Stream{stream}
	defer func() { streams = nil }()
	if !validCommit(c) {
		t.Fatal("controller rejected known stream")
	}
	c.Task.Stream.DB = 1
	if validCommit(c) {
		t.Fatal("controller accepted a different source identity")
	}
}
