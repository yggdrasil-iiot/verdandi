package main

import (
	"verdandifanout/internal/control"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestManagedSpecFreezesLogicalWork(t *testing.T) {
	root := t.TempDir()
	input := filepath.Join(root, "input.csv")
	os.WriteFile(input, []byte("1,2,pad\n"), 0600)
	sha, size := digest(input)
	file := filepath.Join(root, "work.json")
	work := Work{Mode: "ref", Name: "A", SQL: "SELECT * FROM L", Root: "ignored", Output: filepath.Join(root, "out.csv"), Attempt: 999, Inputs: []Obj{{input, sha, size, 1}}}
	write := func() {
		b, _ := json.Marshal(work)
		if e := os.WriteFile(file, b, 0600); e != nil {
			t.Fatal(e)
		}
	}
	write()
	request := externalSubmission{Request: control.Request{ID: "logical-id", Role: "compute", Resources: control.Resources{MemoryMiB: 192, CPUMilli: 400, SpillMiB: 2048, Slots: 1}}, WorkFile: file}
	frozen, signature, e := taskSpec(root, request)
	if e != nil {
		t.Fatal(e)
	}
	if !frozen.Managed || frozen.Root != "" || frozen.Attempt != 0 || frozen.URL != "" {
		t.Fatal("runtime state was accepted from caller")
	}
	work.SQL = "SELECT 999 AS id FROM L"
	write()
	_, changed, e := taskSpec(root, request)
	if e != nil || signature == changed || frozen.SQL == work.SQL {
		t.Fatal("spec mutation not fenced")
	}
	work.Output = filepath.Join(root, "..", "outside.csv")
	write()
	if _, _, e := taskSpec(root, request); e == nil {
		t.Fatal("outside output accepted")
	}
	work.Output = filepath.Join(root, "out.csv")
	work.Mode = "copy"
	write()
	if _, _, e := taskSpec(root, request); e == nil {
		t.Fatal("network-copy recovery accepted")
	}
}
func TestImmutableInputDetectsSameSizeMutation(t *testing.T) {
	file := filepath.Join(t.TempDir(), "raw.csv")
	os.WriteFile(file, []byte("1,2,pad\n"), 0600)
	sha, size := digest(file)
	objects := []Obj{{file, sha, size, 1}}
	if e := inputIntegrity(objects); e != nil {
		t.Fatal(e)
	}
	os.WriteFile(file, []byte("1,9,pad\n"), 0600)
	if e := inputIntegrity(objects); e == nil {
		t.Fatal("same-size mutation escaped SHA verification")
	}
	os.Remove(file)
	if e := inputIntegrity(objects); e == nil {
		t.Fatal("missing original accepted")
	}
}
func TestInspectCSVCountsQuotedNewlines(t *testing.T) {
	file := filepath.Join(t.TempDir(), "result.csv")
	os.WriteFile(file, []byte("1,2,\"two\nlines\"\n2,3,pad\n"), 0600)
	result, e := inspectCSV(file)
	if e != nil {
		t.Fatal(e)
	}
	sha, size := digest(file)
	if result.Rows != 2 || result.SHA != sha || result.Bytes != size {
		t.Fatal(result)
	}
}

func TestImmutableLeaseRejectsWritesUntilReleased(t *testing.T) {
	file := filepath.Join(t.TempDir(), "pinned.csv")
	os.WriteFile(file, []byte("1,2,pad\n"), 0600)
	sha, size := digest(file)
	handles, e := pinInputs([]Obj{{file, sha, size, 1}})
	if e != nil {
		t.Fatal(e)
	}
	writer, e := os.OpenFile(file, os.O_WRONLY, 0600)
	if e == nil {
		writer.Close()
		closePins(handles)
		t.Fatal("write allowed during immutable-object lease")
	}
	if e = os.Remove(file); e == nil {
		closePins(handles)
		t.Fatal("delete allowed during immutable-object lease")
	}
	if e = inputIntegrity([]Obj{{file, sha, size, 1}}); e != nil {
		closePins(handles)
		t.Fatal(e)
	}
	closePins(handles)
	writer, e = os.OpenFile(file, os.O_WRONLY, 0600)
	if e != nil {
		t.Fatal("lease not released: ", e)
	}
	writer.Close()
}

func TestAttemptSpillCleanupPreservesStaging(t *testing.T) {
	root := t.TempDir()
	spill := filepath.Join(root, "spill")
	os.MkdirAll(filepath.Join(spill, "nested"), 0700)
	os.WriteFile(filepath.Join(spill, "nested", "orphan.tmp"), []byte("interrupted engine spill"), 0600)
	stage := filepath.Join(root, "output.part.csv")
	os.WriteFile(stage, []byte("1,2,pad\n"), 0600)
	if e := cleanAttemptSpill(root); e != nil {
		t.Fatal(e)
	}
	if _, e := os.Stat(spill); !os.IsNotExist(e) {
		t.Fatal("orphan spill remains")
	}
	if _, e := os.Stat(stage); e != nil {
		t.Fatal("staged output deleted")
	}
	if e := cleanAttemptSpill(root); e != nil {
		t.Fatal("empty cleanup should be safe: ", e)
	}
}

func TestManagedSpecViews(t *testing.T) {
	root := t.TempDir()
	input := filepath.Join(root, "lot.csv")
	os.WriteFile(input, []byte("L1,P100\n"), 0600)
	sha, size := digest(input)
	o := Obj{input, sha, size, 1}
	file := filepath.Join(root, "work.json")
	request := externalSubmission{Request: control.Request{ID: "views", Role: "compute", Resources: control.Resources{MemoryMiB: 192, CPUMilli: 400, SpillMiB: 2048, Slots: 1}}, WorkFile: file}
	check := func(w Work) error {
		b, _ := json.Marshal(w)
		os.WriteFile(file, b, 0600)
		_, _, e := taskSpec(root, request)
		return e
	}
	view := View{Name: "lot", Columns: []string{"lot_id VARCHAR", "product VARCHAR"}}
	w := Work{Mode: "ref", SQL: "SELECT * FROM lot", Output: filepath.Join(root, "out.csv"), Inputs: []Obj{o, o, o}, Views: []View{view, view, view}}
	if e := check(w); e != nil {
		t.Fatal("three inputs with views refused: ", e)
	}
	w.Views = nil
	if check(w) == nil {
		t.Fatal("three inputs without views accepted")
	}
	w.Views = []View{view, view}
	if check(w) == nil {
		t.Fatal("view count differing from inputs accepted")
	}
	w.Inputs, w.Views = []Obj{o}, []View{{Name: "lot", Columns: []string{"lot_id VARCHAR); DROP"}}}
	if check(w) == nil {
		t.Fatal("unsafe column declaration accepted")
	}
}

func TestFreshnessRefusesDataNotRetained(t *testing.T) {
	c, e := control.New(filepath.Join(t.TempDir(), "audit.jsonl"), control.Resources{MemoryMiB: 768, CPUMilli: 800, SpillMiB: 4096, Slots: 3}, nil)
	if e != nil {
		t.Fatal(e)
	}
	defer c.Close()
	c.Streaming = true
	c.UpdateCapture(control.CaptureMetrics{SinkOK: true, SinkPosition: "3/200"})
	s := &taskService{c: c}
	r := control.Request{ID: "f", Role: "compute", Resources: control.Resources{MemoryMiB: 192, CPUMilli: 400, SpillMiB: 2048, Slots: 1}}
	for _, k := range []struct {
		min, reason string
		refused     bool
	}{{"3/100", "", false}, {"3/180", "SNAPSHOT_OLDER_THAN_REQUIRED", true}, {"3/201", "NOT_YET_RETAINED", true}} {
		d, refused, e := s.freshness(r, Work{SourceLSN: "3/100", MinSourceLSN: k.min})
		if e != nil || refused != k.refused || refused && (d.Outcome != "REJECTED" || d.Reason != k.reason) {
			t.Fatal(k.min, d, refused, e)
		}
	}
	if _, _, e := s.freshness(r, Work{MinSourceLSN: "3/100"}); e == nil {
		t.Fatal("freshness without the inputs' position accepted")
	}

	// A MySQL source: GTID positions of one server (uuid:1-N), compared by N.
	const u = "49b3f06b-deb4-11f1-b8b3-0242c0a81005"
	c.UpdateCapture(control.CaptureMetrics{SinkOK: true, SinkPosition: u + ":1-200"})
	for _, k := range []struct {
		min, reason string
		refused     bool
	}{{u + ":1-100", "", false}, {u + ":1-180", "SNAPSHOT_OLDER_THAN_REQUIRED", true}, {u + ":1-201", "NOT_YET_RETAINED", true}} {
		d, refused, e := s.freshness(r, Work{SourceLSN: u + ":1-100", MinSourceLSN: k.min})
		if e != nil || refused != k.refused || refused && (d.Outcome != "REJECTED" || d.Reason != k.reason) {
			t.Fatal(k.min, d, refused, e)
		}
	}
	if _, _, e := s.freshness(r, Work{SourceLSN: "3/100", MinSourceLSN: u + ":1-100"}); e == nil {
		t.Fatal("positions of different sources compared")
	}
	// A retained position of another source does not serve the request.
	c.UpdateCapture(control.CaptureMetrics{SinkOK: true, SinkPosition: "3/900"})
	if d, refused, _ := s.freshness(r, Work{SourceLSN: u + ":1-100", MinSourceLSN: u + ":1-150"}); !refused || d.Reason != "NOT_YET_RETAINED" {
		t.Fatal(d, refused)
	}
}
