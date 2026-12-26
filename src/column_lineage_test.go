package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// testdata/duckdb-plans: cases.json gives each query and the lineage expected of it, written by hand; <name>.json
// is the bound plan the pinned engine returned for it. TestGoldenPlansAreThePinnedEngines re-derives the plans
// when VERDANDI_DUCKDB names the pinned duckdb.exe (VERDANDI_UPDATE_GOLDEN=1 rewrites them).

type lineageCase struct {
	Name    string                       `json:"name"`
	SQL     string                       `json:"sql"`
	Columns map[string]map[string]string `json:"columns"`
	// ColumnIndirect is each column's conditional inputs (an aggregate's FILTER, a CASE's WHEN), when it has any.
	ColumnIndirect map[string]map[string][]string `json:"columnIndirect"`
	Indirect       map[string][]string            `json:"indirect"`
	Error          string                         `json:"error"`
}

func lineageCases(t *testing.T) ([]View, []lineageCase) {
	var doc struct {
		Views []View
		Cases []lineageCase
	}
	raw, e := os.ReadFile("testdata/duckdb-plans/cases.json")
	if e != nil {
		t.Fatal(e)
	}
	if e = json.Unmarshal(raw, &doc); e != nil {
		t.Fatal(e)
	}
	return doc.Views, doc.Cases
}

func goldenPlan(t *testing.T, name string) []byte {
	raw, e := os.ReadFile(filepath.Join("testdata/duckdb-plans", name+".json"))
	if e != nil {
		t.Fatal(e)
	}
	return raw
}

func flatLineage(l queryLineage) (map[string]map[string]string, map[string][]string, map[string]map[string][]string) {
	cols := map[string]map[string]string{}
	colInd := map[string]map[string][]string{}
	for _, c := range l.Columns {
		cols[c.Name] = map[string]string{}
		for s, t := range c.Direct {
			cols[c.Name][s.View+"."+s.Column] = t
		}
		for s, subs := range c.Indirect {
			if colInd[c.Name] == nil {
				colInd[c.Name] = map[string][]string{}
			}
			k := s.View + "." + s.Column
			for t := range subs {
				colInd[c.Name][k] = append(colInd[c.Name][k], t)
			}
			sort.Strings(colInd[c.Name][k])
		}
	}
	ind := map[string][]string{}
	for s, subs := range l.Indirect {
		for t := range subs {
			ind[s.View+"."+s.Column] = append(ind[s.View+"."+s.Column], t)
		}
		sort.Strings(ind[s.View+"."+s.Column])
	}
	return cols, ind, colInd
}

func TestPlanLineageOfGoldenPlans(t *testing.T) {
	views, cases := lineageCases(t)
	for _, c := range cases {
		l, e := planLineage(goldenPlan(t, c.Name), views)
		if c.Error != "" {
			if e == nil || !strings.Contains(e.Error(), c.Error) {
				t.Errorf("%s: want an error containing %q, got %v", c.Name, c.Error, e)
			}
			continue
		}
		if e != nil {
			t.Errorf("%s: %v", c.Name, e)
			continue
		}
		cols, ind, colInd := flatLineage(l)
		if c.ColumnIndirect == nil {
			c.ColumnIndirect = map[string]map[string][]string{}
		}
		if !reflect.DeepEqual(cols, c.Columns) || !reflect.DeepEqual(ind, c.Indirect) || !reflect.DeepEqual(colInd, c.ColumnIndirect) {
			t.Errorf("%s:\n columns  %v\n want     %v\n indirect %v\n want     %v\n column indirect %v\n want     %v",
				c.Name, cols, c.Columns, ind, c.Indirect, colInd, c.ColumnIndirect)
		}
	}
}

func TestGoldenPlansAreThePinnedEngines(t *testing.T) {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB is not set; golden plans were not re-derived")
	}
	views, cases := lineageCases(t)
	for _, c := range cases {
		plan, e := boundPlan(duckdb, Work{SQL: c.SQL, Views: views, Inputs: make([]Obj, len(views))})
		if e != nil {
			t.Fatalf("%s: %v", c.Name, e)
		}
		file := filepath.Join("testdata/duckdb-plans", c.Name+".json")
		if os.Getenv("VERDANDI_UPDATE_GOLDEN") == "1" {
			must(os.WriteFile(file, append(plan, '\n'), 0644))
			continue
		}
		if !bytes.Equal(append(plan, '\n'), goldenPlan(t, c.Name)) {
			t.Errorf("%s: the engine's plan differs from the golden plan", c.Name)
		}
	}
}

func TestPinnedEngineIsTheRecordedDependency(t *testing.T) {
	var deps map[string]struct{ Version string }
	raw, e := os.ReadFile("../config/native-dependencies.json")
	if e != nil {
		t.Fatal(e)
	}
	must(json.Unmarshal(raw, &deps))
	if deps["duckdb.exe"].Version != duckdbPinned {
		t.Fatalf("native-dependencies records duckdb %q, plans are read for %q", deps["duckdb.exe"].Version, duckdbPinned)
	}
}

func TestBoundPlanRefusesAnotherEngine(t *testing.T) {
	dir := t.TempDir()
	fake := filepath.Join(dir, "duckdb.cmd")
	must(os.WriteFile(fake, []byte("@echo v1.4.0 (Andium) 0000000000\r\n"), 0755))
	if _, e := boundPlan(fake, Work{SQL: "SELECT 1 AS a"}); e == nil || !strings.Contains(e.Error(), duckdbPinned) {
		t.Fatalf("another engine was used: %v", e)
	}
}

func TestPlanLineageRefusesTamperedPlans(t *testing.T) {
	views, _ := lineageCases(t)
	for name, change := range map[string][3]string{
		"unknown operator":   {"identity_rename", `"type":"LOGICAL_PROJECTION"`, `"type":"LOGICAL_PIVOT"`},
		"foreign table":      {"identity_rename", `"table":"lot"`, `"table":"other"`},
		"reference too far":  {"identity_rename", `"index":1}]`, `"index":7}]`},
		"two plans":          {"identity_rename", `"plans":[`, `"plans":[{},`},
		"pushed-down filter": {"identity_rename", `"filters":[]`, `"filters":[{}]`},
		"filters not a list": {"identity_rename", `"filters":[]`, `"filters":{"x":1}`},
		// a semi join returns its left side only, so a reference past it is out of range
		"semi join right side": {"semi_join", `"alias":"qty","query_location":18446744073709551615,"return_type":{"id":"BIGINT","type_info":null},"index":1`,
			`"alias":"qty","query_location":18446744073709551615,"return_type":{"id":"BIGINT","type_info":null},"index":2`},
	} {
		plan, change := string(goldenPlan(t, change[0])), change[1:]
		if strings.Count(plan, change[0]) == 0 {
			t.Fatalf("%s: %q not in the golden plan", name, change[0])
		}
		if _, e := planLineage([]byte(strings.Replace(plan, change[0], change[1], 1)), views); e == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}

func TestColumnLineageFacetFollowsTheSchema(t *testing.T) {
	views, _ := lineageCases(t)
	l, e := planLineage(goldenPlan(t, "cte_filter_sort_limit"), views)
	if e != nil {
		t.Fatal(e)
	}
	inputs := []Obj{{Path: "C:/cut/public.lot.csv"}, {Path: "C:/cut/public.inspection.csv"}}
	facet := olFacet(olLineageFacet, columnLineageFacet(l, views, inputs))
	if err := olValidate(t, olCompiler(t), olLineageFacet, facet); err != nil {
		t.Fatal(err)
	}
	got, _ := json.Marshal(facet)
	want := `"dataset":[{"field":"qty","name":"C:/cut/public.lot.csv","namespace":"file","transformations":[{"subtype":"SORT","type":"INDIRECT"}]},` +
		`{"field":"temp","name":"C:/cut/public.lot.csv","namespace":"file","transformations":[{"subtype":"FILTER","type":"INDIRECT"}]}],` +
		`"fields":{"x":{"inputFields":[{"field":"lot_id","name":"C:/cut/public.lot.csv","namespace":"file","transformations":[{"subtype":"IDENTITY","type":"DIRECT"}]}]}}`
	if !strings.Contains(string(got), want) {
		t.Fatalf("facet %s", got)
	}
}
