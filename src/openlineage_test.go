package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

// testdata/openlineage holds the official schemas, unmodified, from github.com/OpenLineage/OpenLineage (spec/,
// main at 15026bd0): OpenLineage.json ($id 2-0-2), DatasetVersionDatasetFacet.json (1-0-1), SQLJobFacet.json
// (1-1-0), ColumnLineageDatasetFacet.json (1-2-0). Our own facet schemas are the ones shipped in openlineage/.
var olSchemas = map[string]string{
	"https://openlineage.io/spec/2-0-2/OpenLineage.json":                          "testdata/openlineage/OpenLineage.json",
	"https://openlineage.io/spec/facets/1-0-1/DatasetVersionDatasetFacet.json":    "testdata/openlineage/DatasetVersionDatasetFacet.json",
	"https://openlineage.io/spec/facets/1-1-0/SQLJobFacet.json":                   "testdata/openlineage/SQLJobFacet.json",
	"https://openlineage.io/spec/facets/1-2-0/ColumnLineageDatasetFacet.json":     "testdata/openlineage/ColumnLineageDatasetFacet.json",
	"urn:verdandi:openlineage:facets:1-0-0:VerdandiSemanticPinsDatasetFacet.json":       "openlineage/VerdandiSemanticPinsDatasetFacet.json",
	"urn:verdandi:openlineage:facets:1-1-0:VerdandiResultMeaningDatasetFacet.json":      "openlineage/VerdandiResultMeaningDatasetFacet.json",
	"urn:verdandi:openlineage:facets:1-0-0:VerdandiMetricVerificationDatasetFacet.json": "openlineage/VerdandiMetricVerificationDatasetFacet.json",
}

func olCompiler(t *testing.T) *jsonschema.Compiler {
	c := jsonschema.NewCompiler()
	c.AssertFormat()
	for url, path := range olSchemas {
		f, e := os.Open(path)
		if e != nil {
			t.Fatal(e)
		}
		doc, e := jsonschema.UnmarshalJSON(f)
		f.Close()
		if e != nil {
			t.Fatal(path, e)
		}
		if e = c.AddResource(url, doc); e != nil {
			t.Fatal(e)
		}
	}
	return c
}

func olValidate(t *testing.T, c *jsonschema.Compiler, ref string, v any) error {
	s, e := c.Compile(ref)
	if e != nil {
		t.Fatal(ref, e)
	}
	b, e := json.Marshal(v)
	must(e)
	doc, e := jsonschema.UnmarshalJSON(bytes.NewReader(b))
	must(e)
	return s.Validate(doc)
}

func sampleEvent(t *testing.T) (olEvent, resultMeaning, Obj, Obj) {
	root, m, manifest, inspection, lot := snapshotFixture(t)
	sha, _ := digest(manifest)
	frozen, spec, e := submitWork(t, root, Work{Mode: "ref", SQL: "SELECT * FROM a JOIN b USING (lot_id)", Output: filepath.Join(root, "out.csv"),
		Inputs: []Obj{lot, inspection}, Snapshot: &SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: sha}})
	if e != nil {
		t.Fatal(e)
	}
	meaning, _ := meaningOf(managedTask{ID: "yield", SpecSHA: spec, Work: frozen}, Obj{Path: filepath.Join(root, "out.csv"), SHA: strings.Repeat("2", 64), Bytes: 10, Rows: 1})
	tables, e := snapshotTables(meaning.Snapshot)
	if e != nil {
		t.Fatal(e)
	}
	return runEvent(meaning, frozen.SQL, tables, nil, time.Date(2026, 10, 28, 1, 2, 3, 4000, time.FixedZone("KST", 9*3600))), meaning, inspection, lot
}

func TestRunEventFollowsTheOpenLineageSchemas(t *testing.T) {
	e, _, _, _ := sampleEvent(t)
	c := olCompiler(t)
	if err := olValidate(t, c, olSpecURL+"#/$defs/RunEvent", e); err != nil {
		t.Fatal(err)
	}
	facets := []struct {
		ref string
		v   any
	}{{olSQLFacet, e.Job.Facets["sql"]}, {olVersionFacet, e.Outputs[0].Facets["version"]}, {olMeaningFacet, e.Outputs[0].Facets["verdandi_resultMeaning"]}}
	for _, in := range e.Inputs {
		facets = append(facets, struct {
			ref string
			v   any
		}{olVersionFacet, in.Facets["version"]}, struct {
			ref string
			v   any
		}{olPinsFacet, in.Facets["verdandi_semanticPins"]})
	}
	for _, f := range facets {
		if err := olValidate(t, c, f.ref, f.v); err != nil {
			t.Fatalf("%s: %v", f.ref, err)
		}
	}
}

func TestSchemasRefuseWhatTheyShould(t *testing.T) {
	e, _, _, _ := sampleEvent(t)
	c := olCompiler(t)
	bad := e
	bad.Run.RunID = "not-a-uuid"
	if olValidate(t, c, olSpecURL+"#/$defs/RunEvent", bad) == nil {
		t.Fatal("a run ID that is not a UUID was accepted")
	}
	if olValidate(t, c, olMeaningFacet, map[string]any{"_producer": olProducer, "_schemaURL": olMeaningFacet, "snapshotId": "x",
		"snapshotManifestSha256": strings.Repeat("0", 64), "sourceLsn": "0/1", "specSha256": strings.Repeat("0", 64), "derivation": "verified"}) == nil {
		t.Fatal("an unknown derivation was accepted")
	}
	analysed := map[string]any{"_producer": olProducer, "_schemaURL": olMeaningFacet, "snapshotId": "x",
		"snapshotManifestSha256": strings.Repeat("0", 64), "sourceLsn": "0/1", "specSha256": strings.Repeat("0", 64), "derivation": lineageDerivation}
	if olValidate(t, c, olMeaningFacet, analysed) == nil {
		t.Fatal("an analysed derivation without its plan engine was accepted")
	}
	analysed["derivation"], analysed["planEngine"] = resultDerivation, "duckdb "+duckdbPinned
	if olValidate(t, c, olMeaningFacet, analysed) == nil {
		t.Fatal("a plan engine was named for SQL that was not analysed")
	}
	if olValidate(t, c, olPinsFacet, map[string]any{"_producer": olProducer, "_schemaURL": olPinsFacet, "pins": []map[string]any{{"table": "t"}}}) == nil {
		t.Fatal("an incomplete pin was accepted")
	}
}

func TestRunEventCarriesTheResultsLineage(t *testing.T) {
	e, m, inspection, lot := sampleEvent(t)
	if e.EventType != "COMPLETE" || e.EventTime != "2026-10-27T16:02:03.000004Z" || e.Job.Namespace != "verdandi" || e.Job.Name != "yield" {
		t.Fatalf("event header %+v", e)
	}
	if q := e.Job.Facets["sql"].(map[string]any)["query"]; q != "SELECT * FROM a JOIN b USING (lot_id)" {
		t.Fatalf("sql facet %v", q)
	}
	if len(e.Inputs) != 2 || e.Inputs[0].Name != filepath.ToSlash(inspection.Path) || e.Inputs[1].Name != filepath.ToSlash(lot.Path) || e.Inputs[0].Namespace != "file" {
		t.Fatalf("inputs %+v", e.Inputs)
	}
	for _, in := range e.Inputs {
		pins := in.Facets["verdandi_semanticPins"].(map[string]any)["pins"].([]semanticPin)
		table := "public.lot"
		if in.Name == filepath.ToSlash(inspection.Path) {
			table = "public.inspection"
		}
		if len(pins) != 1 || pins[0].Table != table || in.Facets["version"].(map[string]any)["datasetVersion"] != m.Snapshot.ID {
			t.Fatalf("%s carries %+v", in.Name, in.Facets)
		}
	}
	out := e.Outputs[0]
	if out.Name != filepath.ToSlash(m.Output.Path) || out.Facets["version"].(map[string]any)["datasetVersion"] != m.Output.SHA ||
		out.Facets["verdandi_resultMeaning"].(map[string]any)["derivation"] != "sql-unverified" {
		t.Fatalf("output %+v", out)
	}
	if _, ok := out.Facets["columnLineage"]; ok {
		t.Fatal("column lineage was claimed for SQL that was not analysed")
	}
}

func TestRunIDIsStableAndFollowsTheSpec(t *testing.T) {
	a, b := runUUID("yield", strings.Repeat("1", 64)), runUUID("yield", strings.Repeat("1", 64))
	if a != b || a == runUUID("yield", strings.Repeat("2", 64)) || a == runUUID("pareto", strings.Repeat("1", 64)) {
		t.Fatalf("run IDs %s %s", a, b)
	}
	if len(a) != 36 || a[14] != '8' || !strings.ContainsRune("89ab", rune(a[19])) {
		t.Fatalf("%s is not a version 8 variant 10 UUID", a)
	}
	e1, _, _, _ := sampleEvent(t)
	x, _ := json.Marshal(e1)
	y, _ := json.Marshal(e1)
	if !bytes.Equal(x, y) {
		t.Fatal("the same event serialized differently")
	}
}

func TestSnapshotTablesRefusesAChangedManifest(t *testing.T) {
	_, m, manifest, _, _ := snapshotFixture(t)
	sha, _ := digest(manifest)
	if _, e := snapshotTables(SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: sha}); e != nil {
		t.Fatal(e)
	}
	if _, e := snapshotTables(SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: strings.Repeat("0", 64)}); e == nil {
		t.Fatal("a changed manifest was read")
	}
}

func TestRunEventWithColumnLineageFollowsTheSchemas(t *testing.T) {
	_, m, inspection, lot := sampleEvent(t)
	views := []View{{"lot", []string{"lot_id BIGINT", "qty BIGINT", "temp DOUBLE"}}, {"insp", []string{"lot_id BIGINT", "ok BOOLEAN"}}}
	plan, e := os.ReadFile("testdata/duckdb-plans/join_using.json")
	must(e)
	l, e := planLineage(plan, views)
	if e != nil {
		t.Fatal(e)
	}
	m.Derivation, m.PlanEngine = lineageDerivation, "duckdb "+duckdbPinned
	tables, e := snapshotTables(m.Snapshot)
	must(e)
	ev := runEvent(m, "SELECT lot_id, i.ok FROM lot l JOIN insp i USING (lot_id)", tables, columnLineageFacet(l, views, []Obj{lot, inspection}), time.Unix(0, 0))
	c := olCompiler(t)
	if err := olValidate(t, c, olSpecURL+"#/$defs/RunEvent", ev); err != nil {
		t.Fatal(err)
	}
	out := ev.Outputs[0].Facets
	for ref, f := range map[string]any{olLineageFacet: out["columnLineage"], olMeaningFacet: out["verdandi_resultMeaning"]} {
		if err := olValidate(t, c, ref, f); err != nil {
			t.Fatalf("%s: %v", ref, err)
		}
	}
	ok := out["columnLineage"].(map[string]any)["fields"].(map[string]any)["ok"].(map[string]any)["inputFields"].([]map[string]any)
	if len(ok) != 1 || ok[0]["name"] != filepath.ToSlash(inspection.Path) || ok[0]["field"] != "ok" {
		t.Fatalf("output column ok traced to %v", ok)
	}
}
