package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

// testdata/odcs holds the ODCS JSON schema, unmodified, from github.com/bitol-io/open-data-contract-standard
// (schema/odcs-json-schema-v3.2.0.json at tag v3.2.0, f0bdad95). The schema has no $id; it is added under its URL.
const odcsSchemaURL = "https://raw.githubusercontent.com/bitol-io/open-data-contract-standard/v3.2.0/schema/odcs-json-schema-v3.2.0.json"

func odcsValidate(t *testing.T, v any) error {
	c := jsonschema.NewCompiler()
	f, e := os.Open("testdata/odcs/odcs-json-schema-v3.2.0.json")
	must(e)
	doc, e := jsonschema.UnmarshalJSON(f)
	f.Close()
	must(e)
	must(c.AddResource(odcsSchemaURL, doc))
	s, e := c.Compile(odcsSchemaURL)
	if e != nil {
		t.Fatal(e)
	}
	b, e := json.Marshal(v)
	must(e)
	inst, e := jsonschema.UnmarshalJSON(strings.NewReader(string(b)))
	must(e)
	return s.Validate(inst)
}

// contractFixture is a result over the lot and insp views of the golden cases, with lot.qty and insp.ok pinned:
// qty to the record-mapping field with unit Pa, ok to the field whose unit is not applicable.
func contractFixture(t *testing.T) (resultMeaning, []View, cutManifest) {
	root := t.TempDir()
	lot := Obj{Path: filepath.Join(root, "public.lot.csv"), SHA: strings.Repeat("3", 64), Bytes: 1, Rows: 1}
	insp := Obj{Path: filepath.Join(root, "public.inspection.csv"), SHA: strings.Repeat("4", 64), Bytes: 1, Rows: 1}
	qty, ok := pressurePin(), pressurePin()
	qty.Table, qty.Column = "public.lot", "qty"
	ok.Table, ok.Column, ok.FieldID = "public.inspection", "ok", "asset"
	m := resultMeaning{TaskID: "yield", SpecSHA: strings.Repeat("1", 64), Inputs: []Obj{lot, insp}, Pins: []semanticPin{ok, qty},
		Output: Obj{Path: filepath.Join(root, "out.csv"), SHA: strings.Repeat("2", 64), Bytes: 10, Rows: 1}}
	manifest := cutManifest{Objects: []cutObject{{"public.lot", lot}, {"public.inspection", insp}},
		Tables: []cutTable{{Name: "public.lot", Columns: []string{"lot_id", "qty", "temp"}}, {Name: "public.inspection", Columns: []string{"lot_id", "ok"}}}}
	views := []View{{"lot", []string{"lot_id BIGINT", "qty BIGINT", "temp DOUBLE"}}, {"insp", []string{"lot_id BIGINT", "ok BOOLEAN"}}}
	return m, views, manifest
}

func goldenLineage(t *testing.T, name string, views []View) *queryLineage {
	plan, e := os.ReadFile("testdata/duckdb-plans/" + name + ".json")
	must(e)
	l, e := planLineage(plan, views)
	if e != nil {
		t.Fatal(e)
	}
	return &l
}

func contractProps(c map[string]any) map[string]map[string]any {
	props := map[string]map[string]any{}
	for _, p := range c["schema"].([]map[string]any)[0]["properties"].([]map[string]any) {
		props[p["name"].(string)] = p
	}
	return props
}

func customProperty(p map[string]any, name string) (map[string]any, bool) {
	cs, _ := p["customProperties"].([]map[string]any)
	for _, c := range cs {
		if c["property"] == name {
			return c, true
		}
	}
	return nil, false
}

func TestDataContractKeepsPinsOfIdentityColumns(t *testing.T) {
	m, views, manifest := contractFixture(t)
	pins := columnPins(m, views, manifest)
	if len(pins) != 2 || pins[lineageSource{"lot", "qty"}].Column != "qty" || pins[lineageSource{"insp", "ok"}].FieldID != "asset" {
		t.Fatalf("view columns pinned %+v", pins)
	}
	cols := []outputColumn{{"lot", "BIGINT"}, {"ok", "BOOLEAN"}, {"n", "BIGINT"}}
	l := goldenLineage(t, "left_join_on", views)
	l.Columns = append(l.Columns, lineageColumn{Name: "n", Direct: map[lineageSource]string{{"lot", "qty"}: "IDENTITY"}})
	c, e := dataContract(m, cols, l, pins, verifiedFields(m, releaseRoot), nil)
	if e != nil {
		t.Fatal(e)
	}
	if err := odcsValidate(t, c); err != nil {
		t.Fatal(err)
	}
	if c["id"] != runUUID(m.TaskID, m.SpecSHA) || c["version"] != m.Output.SHA || c["apiVersion"] != "v3.2.0" {
		t.Fatalf("contract header %v %v %v", c["id"], c["version"], c["apiVersion"])
	}
	props := contractProps(c)
	if _, ok := props["lot"]["customProperties"]; ok {
		t.Fatal("an unpinned column carries a pin")
	}
	if unit, ok := customProperty(props["n"], "unit"); !ok || unit["value"] != "Pa" || unit["vendor"] != "ucum" {
		t.Fatalf("pinned column n has unit %v", props["n"]["customProperties"])
	}
	if pin, _ := customProperty(props["n"], "semanticPin"); pin["value"].(semanticPin).Column != "qty" {
		t.Fatalf("column n keeps pin %v", pin)
	}
	if def := props["n"]["authoritativeDefinitions"].([]map[string]any)[0]; def["url"] != "releases/record-release/1.0.0/payload/records/0.json#pressure" ||
		!strings.Contains(def["description"].(string), pressurePin().ReleaseSHA) {
		t.Fatalf("column n defined by %v", def)
	}
	if st, ok := customProperty(props["ok"], "unitStatus"); !ok || st["value"] != "not-applicable" {
		t.Fatalf("column ok has unit status %v", props["ok"]["customProperties"])
	}
	if _, ok := customProperty(props["ok"], "unit"); ok {
		t.Fatal("a unit code was given for a field whose unit is not applicable")
	}
}

func TestDataContractDropsPinsItCannotCarry(t *testing.T) {
	m, views, manifest := contractFixture(t)
	pins := columnPins(m, views, manifest)
	cast, e := dataContract(m, []outputColumn{{"t", "INTEGER"}, {"q1", "BIGINT"}, {"k", "INTEGER"}}, goldenLineage(t, "cast_arith_const", views), pins, verifiedFields(m, releaseRoot), nil)
	if e != nil {
		t.Fatal(e)
	}
	if _, ok := contractProps(cast)["q1"]["customProperties"]; ok {
		t.Fatal("a column computed from a pinned input kept the pin")
	}
	both := m
	for _, table := range []string{"public.lot", "public.inspection"} {
		p := pressurePin()
		p.Table, p.Column = table, "lot_id"
		both.Pins = append(append([]semanticPin{}, both.Pins...), p)
	}
	union, e := dataContract(both, []outputColumn{{"id", "BIGINT"}}, goldenLineage(t, "union", views), columnPins(both, views, manifest), verifiedFields(both, releaseRoot), nil)
	if e != nil {
		t.Fatal(e)
	}
	if _, ok := contractProps(union)["id"]["customProperties"]; ok {
		t.Fatal("a column read from two pinned inputs kept one of their pins")
	}
	star := []outputColumn{{"lot_id", "BIGINT"}, {"qty", "BIGINT"}, {"temp", "DOUBLE"}}
	unverified, e := dataContract(m, star, goldenLineage(t, "star", views), pins, map[string]pinField{}, nil)
	if e != nil {
		t.Fatal(e)
	}
	qty := contractProps(unverified)["qty"]
	if _, ok := customProperty(qty, "semanticPin"); !ok {
		t.Fatal("the pin of an identity column was dropped without a registry")
	}
	if _, ok := customProperty(qty, "unit"); ok {
		t.Fatal("a unit was copied from a pin that was not verified")
	}
	if f := verifiedFields(m, copyTampered(t)); len(f) != 0 {
		t.Fatalf("pins of a tampered release were verified: %v", f)
	}
	unanalysed, e := dataContract(m, star, nil, pins, verifiedFields(m, releaseRoot), nil)
	if e != nil {
		t.Fatal(e)
	}
	if _, ok := contractProps(unanalysed)["qty"]["customProperties"]; ok {
		t.Fatal("a pin was carried without column lineage")
	}
	if err := odcsValidate(t, unanalysed); err != nil {
		t.Fatal(err)
	}
	moved := manifest
	moved.Tables = []cutTable{{Name: "public.lot", Columns: []string{"lot_id", "temp", "qty"}}, manifest.Tables[1]}
	if p := columnPins(m, views, moved); len(p) != 1 {
		t.Fatalf("a view column at another position than the cut wrote it was pinned: %v", p)
	}
	if _, e := dataContract(m, star[:2], goldenLineage(t, "star", views), pins, nil, nil); e == nil {
		t.Fatal("a bound plan and DESCRIBE with different columns were accepted")
	}
	renamed := append([]outputColumn{}, star...)
	renamed[1].Name = "n"
	if _, e := dataContract(m, renamed, goldenLineage(t, "star", views), pins, nil, nil); e == nil {
		t.Fatal("a bound plan and DESCRIBE naming a column differently were accepted")
	}
}

func copyTampered(t *testing.T) string {
	root := copyRelease(t)
	replace(t, filepath.Join(root, payloadPath), `"Pa"`, `"Pb"`)
	return root
}

func TestODCSSchemaRefusesWhatItShould(t *testing.T) {
	m, views, manifest := contractFixture(t)
	for name, change := range map[string]func(c map[string]any){
		"unknown api version": func(c map[string]any) { c["apiVersion"] = "v9.9.9" },
		"missing id":          func(c map[string]any) { delete(c, "id") },
		"unknown logical type": func(c map[string]any) {
			c["schema"].([]map[string]any)[0]["properties"].([]map[string]any)[0]["logicalType"] = "decimal"
		},
		"custom property without value": func(c map[string]any) {
			delete(c["servers"].([]map[string]any)[0]["customProperties"].([]map[string]any)[0], "value")
		},
		"local server without path": func(c map[string]any) { delete(c["servers"].([]map[string]any)[0], "path") },
	} {
		fresh, e := dataContract(m, []outputColumn{{"lot_id", "BIGINT"}, {"qty", "BIGINT"}, {"temp", "DOUBLE"}}, goldenLineage(t, "star", views),
			columnPins(m, views, manifest), verifiedFields(m, releaseRoot), nil)
		must(e)
		if err := odcsValidate(t, fresh); err != nil {
			t.Fatal(err)
		}
		change(fresh)
		if odcsValidate(t, fresh) == nil {
			t.Fatalf("%s: accepted", name)
		}
	}
}

func TestODCSLogicalTypes(t *testing.T) {
	for physical, logical := range map[string]string{"BIGINT": "integer", "HUGEINT": "integer", "DOUBLE": "number", "DECIMAL(9,2)": "number",
		"VARCHAR": "string", "BOOLEAN": "boolean", "DATE": "date", "TIMESTAMP WITH TIME ZONE": "timestamp", "TIME": "time",
		"BIGINT[]": "array", "STRUCT(x BIGINT)[]": "array", "INTEGER[3]": "array", "STRUCT(x BIGINT)": "object", "MAP(VARCHAR, BIGINT)": "map",
		"BLOB": "", "UUID": "", "INTERVAL": ""} {
		if got := odcsLogicalType(physical); got != logical {
			t.Errorf("%s: %q, want %q", physical, got, logical)
		}
	}
}

func TestOutputColumnsAreThePinnedEngines(t *testing.T) {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB names the pinned engine")
	}
	_, views, _ := contractFixture(t)
	w := Work{Views: views, Inputs: []Obj{{}, {}}, SQL: "SELECT CAST(temp AS DECIMAL(9,2)) AS d, l.lot_id, i.ok, [qty] AS q -- trailing comment\nFROM lot l JOIN insp i USING (lot_id)"}
	cols, e := outputColumns(duckdb, w)
	if e != nil {
		t.Fatal(e)
	}
	want := []outputColumn{{"d", "DECIMAL(9,2)"}, {"lot_id", "BIGINT"}, {"ok", "BOOLEAN"}, {"q", "BIGINT[]"}}
	if len(cols) != len(want) {
		t.Fatalf("columns %v", cols)
	}
	for i := range want {
		if cols[i] != want[i] {
			t.Fatalf("columns %v, want %v", cols, want)
		}
	}
	w.SQL = "SELECT lot_id FROM lot -- a line comment ends the SQL"
	if cols, e := outputColumns(duckdb, w); e != nil || len(cols) != 1 {
		t.Fatalf("SQL ending in a line comment: %v %v", cols, e)
	}
	w.SQL = "SELECT lot_id, qty AS lot_id FROM lot"
	if _, e := outputColumns(duckdb, w); e == nil {
		t.Fatal("an output column named twice was accepted")
	}
	// The shell probe writes a relative file: DuckDB's .shell mangles the backslashes of a Windows path.
	written, shelled := filepath.Join(t.TempDir(), "written.csv"), "verdandi-safe-probe.txt"
	defer os.Remove(shelled)
	w.SQL = "SELECT 1\n);\n.shell echo x>" + shelled + "\nCOPY (SELECT 1) TO " + q(written) + ";\nSELECT 1 FROM (SELECT 1"
	outputColumns(duckdb, w)
	for _, f := range []string{written, shelled} {
		if _, e := os.Stat(f); e == nil {
			t.Fatalf("SQL that leaves DESCRIBE wrote %s", f)
		}
	}
	w.SQL = "SELECT nope FROM lot"
	if _, e := outputColumns(duckdb, w); e == nil {
		t.Fatal("SQL the engine cannot bind was accepted")
	}
}
