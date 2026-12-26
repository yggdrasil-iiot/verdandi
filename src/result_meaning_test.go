package main

import (
	"verdandifanout/internal/control"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// snapshotFixture writes a point-in-time copy with two tables and a manifest pinning a column of each.
func snapshotFixture(t *testing.T) (root string, m cutManifest, manifest string, inspection, lot Obj) {
	root = t.TempDir()
	dir := filepath.Join(root, "snapshots", "0000000001-abcdef01")
	must(os.MkdirAll(dir, 0755))
	obj := func(name, body string, rows int64) Obj {
		p := filepath.Join(dir, name)
		must(os.WriteFile(p, []byte(body), 0644))
		sha, size := digest(p)
		return Obj{Path: p, SHA: sha, Bytes: size, Rows: rows}
	}
	inspection, lot = obj("public.inspection.csv", "1,L1,0.5\n", 1), obj("public.lot.csv", "L1,P100\n", 1)
	lotPin := pressurePin()
	lotPin.Table, lotPin.Column = "public.lot", "product"
	m = cutManifest{ID: "0000000001-abcdef01", SourceLSN: "0/1A2B3C4D",
		Objects:      []cutObject{{"public.inspection", inspection}, {"public.lot", lot}},
		SemanticPins: []semanticPin{pressurePin(), lotPin}}
	manifest = filepath.Join(dir, "manifest.json")
	js(manifest, m)
	return
}

func submitWork(t *testing.T, root string, w Work) (Work, string, error) {
	file := filepath.Join(root, "work.json")
	b, _ := json.Marshal(w)
	must(os.WriteFile(file, b, 0600))
	return taskSpec(root, externalSubmission{Request: control.Request{ID: "yield", Role: "compute",
		Resources: control.Resources{MemoryMiB: 192, CPUMilli: 400, SpillMiB: 2048, Slots: 1}}, WorkFile: file})
}

func TestTaskSpecFreezesItsSnapshotAndInputPins(t *testing.T) {
	root, m, manifest, inspection, _ := snapshotFixture(t)
	sha, _ := digest(manifest)
	w := Work{Mode: "ref", SQL: "SELECT * FROM L", Output: filepath.Join(root, "out.csv"), Inputs: []Obj{inspection},
		Snapshot: &SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: sha}}
	frozen, withSnapshot, e := submitWork(t, root, w)
	if e != nil {
		t.Fatal(e)
	}
	if frozen.SourceLSN != m.SourceLSN || len(frozen.SemanticPins) != 1 || frozen.SemanticPins[0] != pressurePin() {
		t.Fatalf("snapshot not frozen into the spec: %+v", frozen)
	}
	plain := w
	plain.Snapshot = nil
	if _, without, e := submitWork(t, root, plain); e != nil || without == withSnapshot {
		t.Fatalf("the snapshot link is not part of the spec fingerprint (%v)", e)
	}
	for name, change := range map[string]func(w *Work){
		"manifest digest": func(w *Work) {
			w.Snapshot = &SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: strings.Repeat("0", 64)}
		},
		"snapshot id": func(w *Work) { w.Snapshot = &SnapshotRef{ID: "other", Manifest: manifest, ManifestSHA: sha} },
		"foreign input": func(w *Work) {
			w.Inputs = []Obj{{inspection.Path, strings.Repeat("1", 64), inspection.Bytes, inspection.Rows}}
		},
		"caller pins":      func(w *Work) { w.SemanticPins = []semanticPin{pressurePin()} },
		"source position":  func(w *Work) { w.SourceLSN = "0/FFFFFFFF" },
		"missing manifest": func(w *Work) { w.Snapshot = &SnapshotRef{ID: m.ID, Manifest: manifest + ".gone", ManifestSHA: sha} },
	} {
		bad := w
		change(&bad)
		if _, _, e := submitWork(t, root, bad); e == nil {
			t.Fatalf("%s: accepted", name)
		}
	}
	plain.SemanticPins = []semanticPin{pressurePin()}
	if _, _, e := submitWork(t, root, plain); e == nil {
		t.Fatal("pins without a snapshot were accepted")
	}
}

func TestResultMeaningNamesSnapshotInputsAndPins(t *testing.T) {
	root, m, manifest, inspection, lot := snapshotFixture(t)
	sha, _ := digest(manifest)
	frozen, spec, e := submitWork(t, root, Work{Mode: "ref", SQL: "SELECT * FROM a JOIN b USING (lot_id)", Output: filepath.Join(root, "out.csv"),
		Inputs: []Obj{lot, inspection}, Snapshot: &SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: sha}})
	if e != nil {
		t.Fatal(e)
	}
	out := Obj{Path: filepath.Join(root, "out.csv"), SHA: strings.Repeat("2", 64), Bytes: 10, Rows: 1}
	got, ok := meaningOf(managedTask{ID: "yield", SpecSHA: spec, Work: frozen}, out)
	if !ok || got.Snapshot.ID != m.ID || got.SourceLSN != m.SourceLSN || got.Output != out || got.Derivation != "sql-unverified" ||
		len(got.Inputs) != 2 || len(got.Pins) != 2 || got.Pins[0].Table != "public.inspection" || got.Pins[1].Table != "public.lot" {
		t.Fatalf("got %+v", got)
	}
	again, _ := meaningOf(managedTask{ID: "yield", SpecSHA: spec, Work: frozen}, out)
	a, _ := json.Marshal(got)
	b, _ := json.Marshal(again)
	if string(a) != string(b) {
		t.Fatal("the same records produced different documents")
	}
	if _, ok := meaningOf(managedTask{ID: "plain", Work: Work{Inputs: []Obj{lot}}}, out); ok {
		t.Fatal("a task without a snapshot got a meaning document")
	}
}

func TestResultMeaningStatusFollowsTheRegistry(t *testing.T) {
	doc := resultMeaning{Pins: []semanticPin{pressurePin()}}
	if invalid, stale, _ := meaningStatus(doc, releaseRoot, newHeadVerifier(nil)); len(invalid) != 0 || len(stale) != 0 {
		t.Fatalf("current release reported %v %v", invalid, stale)
	}
	moved := copyRelease(t)
	must(os.WriteFile(filepath.Join(moved, "heads/record-line.json"), []byte(`{"id":"record-release","sha256":"`+strings.Repeat("a", 64)+`","version":"1.1.0"}`), 0644))
	if invalid, stale, _ := meaningStatus(doc, moved, newHeadVerifier(nil)); len(invalid) != 0 || len(stale) != 1 || stale[0] != "public.inspection.value" {
		t.Fatalf("moved head reported %v %v", invalid, stale)
	}
	tampered := copyRelease(t)
	replace(t, filepath.Join(tampered, payloadPath), `"Pa"`, `"Pb"`)
	if invalid, _, _ := meaningStatus(doc, tampered, newHeadVerifier(nil)); len(invalid) != 1 {
		t.Fatalf("tampered payload reported %v", invalid)
	}
}
