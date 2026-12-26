package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// testdata/bifrost-release holds bytes Bifrost itself published: its synthetic record-mappings bundle, validated,
// approved with two Ed25519 keys and published by `gates mapping publish`. Only the head, release.json and the one
// record-mapping payload are kept; .gitattributes keeps them byte-exact. The digests below are those bytes'.
const releaseRoot = "testdata/bifrost-release"

func pressurePin() semanticPin {
	return semanticPin{Table: "public.inspection", Column: "value", StreamID: "record-line", ReleaseID: "record-release", Version: "1.0.0",
		ReleaseSHA: "d80899cc6914034cefe1fd9d99ba0a4f4ef4ab8376436ce008e6951c7968482a",
		File:       "payload/records/0.json", FileSHA: "3c0755d021d8b299041f23dd4e8f9e114b556248c812f7cb56f21362bfd34753",
		FieldID: "pressure", DigestRule: pinDigestRule}
}

// copyRelease copies the published release into a temporary registry the test may alter.
func copyRelease(t *testing.T) string {
	dst := t.TempDir()
	e := filepath.Walk(releaseRoot, func(p string, info os.FileInfo, e error) error {
		if e != nil || info.IsDir() {
			return e
		}
		rel, _ := filepath.Rel(releaseRoot, p)
		b, e := os.ReadFile(p)
		if e != nil {
			return e
		}
		must(os.MkdirAll(filepath.Join(dst, filepath.Dir(rel)), 0755))
		return os.WriteFile(filepath.Join(dst, rel), b, 0644)
	})
	if e != nil {
		t.Fatal(e)
	}
	return dst
}

func TestPinReachesTheApprovedField(t *testing.T) {
	r, e := verifySemanticPin(pressurePin(), releaseRoot)
	if e != nil {
		t.Fatal(e)
	}
	if r.Field.ValueType != "Double" || r.Field.Unit != (pinUnit{"known", "Pa"}) || r.Field.InputStage != "raw" || r.Current != pinCurrent || r.Head.Signed {
		t.Fatalf("got %+v", r)
	}
}

func TestPinRefusesAnyChangedLink(t *testing.T) {
	for name, change := range map[string]func(root string, p *semanticPin){
		"release.json byte": func(root string, _ *semanticPin) {
			flip(t, filepath.Join(root, "releases/record-release/1.0.0/release.json"))
		},
		"payload byte": func(root string, _ *semanticPin) {
			flip(t, filepath.Join(root, payloadPath))
		},
		// The payload still parses and still names the field; only its unit changed.
		"payload unit": func(root string, _ *semanticPin) { replace(t, filepath.Join(root, payloadPath), `"Pa"`, `"Pb"`) },
		"payload and pin": func(root string, p *semanticPin) {
			p.FileSHA = replace(t, filepath.Join(root, payloadPath), `"Pa"`, `"Pb"`)
		},
		"release moved":       func(root string, p *semanticPin) { moveRelease(t, root, "1.0.1"); p.Version = "1.0.1" },
		"pinned release hash": func(_ string, p *semanticPin) { p.ReleaseSHA = strings.Repeat("0", 64) },
		"pinned file hash":    func(_ string, p *semanticPin) { p.FileSHA = strings.Repeat("0", 64) },
		"file not released":   func(_ string, p *semanticPin) { p.File = "payload/records/1.json" },
		"field absent":        func(_ string, p *semanticPin) { p.FieldID = "humidity" },
		"other stream":        func(_ string, p *semanticPin) { p.StreamID = "other-line" },
		"other digest rule":   func(_ string, p *semanticPin) { p.DigestRule = "jcs-sha256" },
	} {
		t.Run(name, func(t *testing.T) {
			root, p := copyRelease(t), pressurePin()
			change(root, &p)
			if _, e := verifySemanticPin(p, root); e == nil {
				t.Fatal("the pin still verified")
			}
		})
	}
}

func TestMovedHeadIsReportedNotRefused(t *testing.T) {
	root := copyRelease(t)
	head := `{"id":"record-release","sha256":"` + strings.Repeat("a", 64) + `","version":"1.1.0"}`
	must(os.WriteFile(filepath.Join(root, "heads/record-line.json"), []byte(head), 0644))
	r, e := verifySemanticPin(pressurePin(), root)
	if e != nil || r.Current != pinNotCurrent || r.Field.FieldID != "pressure" {
		t.Fatalf("got %+v, %v", r, e)
	}
}

func TestPinsNameColumnsOfTheCut(t *testing.T) {
	spec := cutSpec{Tables: []cutTable{{Name: "public.inspection", Key: "insp_id", Columns: []string{"insp_id", "value"}}}}
	spec.SemanticPins = []semanticPin{pressurePin()}
	if e := checkPinColumns(spec); e != nil {
		t.Fatal(e)
	}
	for name, change := range map[string]func(p *semanticPin){
		"unknown column": func(p *semanticPin) { p.Column = "result" },
		"unknown table":  func(p *semanticPin) { p.Table = "public.lot" },
		"digest rule":    func(p *semanticPin) { p.DigestRule = "" },
	} {
		p := pressurePin()
		change(&p)
		spec.SemanticPins = []semanticPin{p}
		if checkPinColumns(spec) == nil {
			t.Fatalf("%s: accepted", name)
		}
	}
	spec.SemanticPins = []semanticPin{pressurePin(), pressurePin()}
	if checkPinColumns(spec) == nil {
		t.Fatal("a column pinned twice was accepted")
	}
}

func TestCutRefusesAPinOutsideItsColumnsBeforeReading(t *testing.T) {
	spec := cutSpec{Tables: []cutTable{{Name: "public.inspection", Key: "insp_id", Columns: []string{"insp_id"}}}, SemanticPins: []semanticPin{pressurePin()}}
	b, e := json.Marshal(spec)
	must(e)
	path := filepath.Join(t.TempDir(), "spec.json")
	must(os.WriteFile(path, b, 0644))
	defer func() {
		if r := recover(); r == nil || !strings.Contains(r.(string), "not a column of the cut spec") {
			t.Fatalf("cut did not refuse the pin: %v", r)
		}
	}()
	cut(t.TempDir(), "postgres://unused", "slot", path, "", nil) // refused before the catalog or the sink is opened
}

func TestManifestKeepsPinsAsWritten(t *testing.T) {
	spec := cutSpec{Tables: []cutTable{{Name: "public.inspection", Key: "insp_id", Columns: []string{"insp_id", "value"}}}, SemanticPins: []semanticPin{pressurePin()}}
	m := newCutManifest("x", "slot", []byte{1}, "0/1", strings.Repeat("0", 64), spec, "OK", 1, 1)
	b, e := json.Marshal(m)
	must(e)
	var back cutManifest
	must(json.Unmarshal(b, &back))
	if len(back.SemanticPins) != 1 || back.SemanticPins[0] != pressurePin() {
		t.Fatalf("pins changed on the way through the manifest: %s", b)
	}
	var none map[string]any
	b, e = json.Marshal(cutManifest{ID: "x"})
	must(e)
	must(json.Unmarshal(b, &none))
	if _, ok := none["semantic_pins"]; ok {
		t.Fatal("a manifest without pins gained a semantic_pins key")
	}
}

const payloadPath = "releases/record-release/1.0.0/payload/records/0.json"

// replace rewrites one occurrence in a file and returns the new bytes' digest.
func replace(t *testing.T, path, old, new string) string {
	b, e := os.ReadFile(path)
	if e != nil || strings.Count(string(b), old) != 1 {
		t.Fatalf("%s: %v", path, e)
	}
	b = []byte(strings.Replace(string(b), old, new, 1))
	must(os.WriteFile(path, b, 0644))
	return rawSHA(b)
}

// moveRelease serves the published release under another version directory; its release.json still says 1.0.0.
func moveRelease(t *testing.T, root, version string) {
	must(os.Rename(filepath.Join(root, "releases/record-release/1.0.0"), filepath.Join(root, "releases/record-release", version)))
}

func flip(t *testing.T, path string) {
	b, e := os.ReadFile(path)
	if e != nil {
		t.Fatal(e)
	}
	b[len(b)/2] ^= 0x01
	must(os.WriteFile(path, b, 0644))
}
