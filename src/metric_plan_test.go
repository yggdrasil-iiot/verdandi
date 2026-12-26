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

// testdata/bifrost-metric-release holds bytes Bifrost itself published: Tyr's metric-definition bundle (contract
// 2.24.0), validated, approved with two Ed25519 keys and published. Only the head, release.json, the metric and the
// record-mapping it reads are kept; .gitattributes keeps them byte-exact.
//
// testdata/metric-plans: cases.json gives each query, the views and binding it reads, and the reasons expected of it
// (none for a match), written by hand; <name>.json is the bound plan the pinned engine returned for it, expected.json
// the plan of the query the approved definition describes. TestMetricPlansAreThePinnedEngines re-derives them when
// VERDANDI_DUCKDB names the pinned duckdb.exe (VERDANDI_UPDATE_GOLDEN=1 rewrites them).
const metricReleaseRoot = "testdata/bifrost-metric-release"

func availabilityRef() metricRef {
	return metricRef{StreamID: "metric-line", ReleaseID: "metric-release", Version: "1.0.0",
		ReleaseSHA: "72b0262c5d3c4b4de4209e2719aa269b4048ece75a32e91474ecfecadb03030f",
		File:       "payload/metrics/0.json", FileSHA: "93bbc026d8d7f1ee4b35cf5dabe3f77354312fcd428989f04ad104092a01f7a6",
		DigestRule: pinDigestRule}
}

func availability(t *testing.T) approvedMetric {
	m, e := loadApprovedMetric(metricReleaseRoot, availabilityRef(), newHeadVerifier(nil))
	if e != nil {
		t.Fatal(e)
	}
	return m
}

type metricCase struct {
	Name    string   `json:"name"`
	View    string   `json:"view"`
	SQL     string   `json:"sql"`
	Reasons []string `json:"reasons"`
}

type metricCases struct {
	Views    []View
	Bindings map[string]map[string]string
	Cases    []metricCase
}

func loadMetricCases(t *testing.T) metricCases {
	var doc metricCases
	raw, e := os.ReadFile("testdata/metric-plans/cases.json")
	if e != nil {
		t.Fatal(e)
	}
	if e = json.Unmarshal(raw, &doc); e != nil {
		t.Fatal(e)
	}
	return doc
}

func (d metricCases) of(c metricCase) ([]View, map[lineageSource]string) {
	var views []View
	for _, v := range d.Views {
		if v.Name == c.View {
			views = append(views, v)
		}
	}
	bind := map[lineageSource]string{}
	for col, f := range d.Bindings[c.View] {
		v, c, _ := strings.Cut(col, ".")
		bind[lineageSource{v, c}] = f
	}
	return views, bind
}

func metricGolden(t *testing.T, name string) []byte {
	raw, e := os.ReadFile(filepath.Join("testdata/metric-plans", name+".json"))
	if e != nil {
		t.Fatal(e)
	}
	return raw
}

// codes keeps the code of each reason, the text before its colon.
func codes(reasons []string) []string {
	out := []string{}
	for _, r := range reasons {
		c, _, _ := strings.Cut(r, ":")
		out = append(out, c)
	}
	sort.Strings(out)
	return out
}

func TestApprovedMetricFromBifrostRelease(t *testing.T) {
	m := availability(t)
	if m.ID != "running-availability" || m.Version != "1.0.0" || m.SemanticID != "urn:yggdrasil:metric:running-availability" ||
		m.Name != "availability_pct" || m.SQL != "100.0 * COUNT(*) FILTER (WHERE running) / COUNT(*)" ||
		!reflect.DeepEqual(m.Inputs, []string{"asset", "bucket", "running"}) || !reflect.DeepEqual(m.Grain, []string{"asset", "bucket"}) ||
		m.ValueType != "Double" || m.Unit != (pinUnit{"known", "%"}) || m.Dataset != "payload/records/3.json" || m.Current != pinCurrent {
		t.Fatalf("got %+v", m)
	}
	if len(m.Fields) != 3 || m.Fields["running"].ValueType != "Boolean" || m.Fields["bucket"].ValueType != "String" {
		t.Fatalf("fields %+v", m.Fields)
	}
}

func TestExpectedMetricQuery(t *testing.T) {
	sql, view := expectedMetric(availability(t))
	want := `SELECT "asset", "bucket", (100.0 * COUNT(*) FILTER (WHERE running) / COUNT(*)) AS "availability_pct" FROM metric_input GROUP BY "asset", "bucket"`
	if sql != want {
		t.Fatalf("expected query\n %s\nwant\n %s", sql, want)
	}
	if !reflect.DeepEqual(view, View{metricView, []string{"asset VARCHAR", "bucket VARCHAR", "running BOOLEAN"}}) {
		t.Fatalf("view %+v", view)
	}
}

func TestMetricPlansOfGoldenCases(t *testing.T) {
	m, doc := availability(t), loadMetricCases(t)
	expected := metricGolden(t, "expected")
	for _, c := range doc.Cases {
		views, bind := doc.of(c)
		v, e := verifyMetricPlans(m, expected, metricGolden(t, c.Name), views, bind)
		if e != nil {
			t.Fatalf("%s: %v", c.Name, e)
		}
		want := append([]string{}, c.Reasons...)
		sort.Strings(want)
		if got := codes(v.Reasons); !reflect.DeepEqual(got, want) || v.Match != (len(want) == 0) {
			t.Errorf("%s: match %v, reasons %v, want %v", c.Name, v.Match, v.Reasons, want)
		}
		if v.Expression != rawSHA([]byte(mustShape(t, m, expected).column(m.Name))) || v.PlanEngine != duckdbPinned {
			t.Errorf("%s: expression %s engine %s", c.Name, v.Expression, v.PlanEngine)
		}
	}
}

func mustShape(t *testing.T, m approvedMetric, plan []byte) metricShape {
	_, view := expectedMetric(m)
	self := map[lineageSource]string{}
	for _, in := range m.Inputs {
		self[lineageSource{metricView, in}] = in
	}
	s, e := metricPlan(plan, []View{view}, self)
	if e != nil {
		t.Fatal(e)
	}
	return s
}

func (s metricShape) column(name string) string {
	for _, c := range s.Columns {
		if c.Name == name {
			return c.Expr
		}
	}
	return ""
}

// The canonical form keeps the aggregate's FILTER in the aggregate, the constant's type, and fields, not view
// columns, at the leaves; the expected query's own plan has one grouping key per grain key and no filter.
func TestCanonicalFormOfTheApprovedMetric(t *testing.T) {
	m := availability(t)
	s := mustShape(t, m, metricGolden(t, "expected"))
	expr := s.column(m.Name)
	for _, want := range []string{`"filter":{"field":"running","type":{"id":"BOOLEAN","type_info":null}}`, `"name":"count_star"`, `"name":"/"`,
		`"value":1000`, `"scale":1`} {
		if !strings.Contains(expr, want) {
			t.Errorf("canonical metric lacks %s:\n%s", want, expr)
		}
	}
	// a DECIMAL's type_info has an alias of its own, the type's; expressions keep none
	for _, absent := range []string{`"alias":"availability_pct"`, `"alias":"running"`, `"query_location"`, `"index"`, `"column"`} {
		if strings.Contains(expr, absent) {
			t.Errorf("canonical metric keeps %s", absent)
		}
	}
	if len(s.Groups) != 2 || len(s.Where) != 0 || len(s.Having) != 0 {
		t.Fatalf("shape %+v", s)
	}
}

func TestMetricPlansAreThePinnedEngines(t *testing.T) {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB is not set; golden plans were not re-derived")
	}
	m, doc := availability(t), loadMetricCases(t)
	sql, view := expectedMetric(m)
	plans := map[string]Work{"expected": {SQL: sql, Views: []View{view}, Inputs: make([]Obj, 1)}}
	for _, c := range doc.Cases {
		views, _ := doc.of(c)
		plans[c.Name] = Work{SQL: c.SQL, Views: views, Inputs: make([]Obj, len(views))}
	}
	for name, w := range plans {
		plan, e := boundPlan(duckdb, w)
		if e != nil {
			t.Fatalf("%s: %v", name, e)
		}
		file := filepath.Join("testdata/metric-plans", name+".json")
		if os.Getenv("VERDANDI_UPDATE_GOLDEN") == "1" {
			must(os.WriteFile(file, append(plan, '\n'), 0644))
			continue
		}
		if !bytes.Equal(append(plan, '\n'), metricGolden(t, name)) {
			t.Errorf("%s: the engine's plan differs from the golden plan", name)
		}
	}
}

// verifyMetric end to end with the pinned engine: the approved query matches, a swapped one does not.
func TestVerifyMetricWithThePinnedEngine(t *testing.T) {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB is not set")
	}
	m, doc := availability(t), loadMetricCases(t)
	for _, c := range doc.Cases {
		if c.Name != "approved" && c.Name != "swapped" {
			continue
		}
		views, bind := doc.of(c)
		v, e := verifyMetric(duckdb, m, Work{SQL: c.SQL, Views: views, Inputs: make([]Obj, len(views))}, bind)
		if e != nil {
			t.Fatal(e)
		}
		if v.Match != (c.Name == "approved") {
			t.Errorf("%s: %+v", c.Name, v)
		}
	}
}

// expression.sql that closes its parenthesis changes the expected query; its bound plan is refused, not compared.
func TestVerifyMetricRefusesExpressionsThatLeaveTheirParentheses(t *testing.T) {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB is not set")
	}
	doc := loadMetricCases(t)
	var approved metricCase
	for _, c := range doc.Cases {
		if c.Name == "approved" {
			approved = c
		}
	}
	views, bind := doc.of(approved)
	work := Work{SQL: approved.SQL, Views: views, Inputs: make([]Obj, len(views))}
	for name, sql := range map[string]string{
		"where":  `100.0 * COUNT(*) FILTER (WHERE running) / COUNT(*)) AS "availability_pct" FROM metric_input WHERE running GROUP BY "asset", "bucket" --`,
		"column": `COUNT(*)) AS extra, (100.0 * COUNT(*) FILTER (WHERE running) / COUNT(*)`,
	} {
		m := availability(t)
		m.SQL = sql
		if _, e := verifyMetric(duckdb, m, work, bind); e == nil || !strings.Contains(e.Error(), "is not one expression") {
			t.Errorf("%s: %v", name, e)
		}
	}
	if v, e := verifyMetric(duckdb, availability(t), work, bind); e != nil || !v.Match {
		t.Fatalf("control: %+v %v", v, e)
	}
}

// reseal rewrites one payload file of a copied metric release and the digests that name it, as a publisher would,
// and returns the reference to the resealed metric.
func reseal(t *testing.T, root, file string, change func(doc map[string]any)) metricRef {
	dir := filepath.Join(root, "releases/metric-release/1.0.0")
	path := filepath.Join(dir, filepath.FromSlash(file))
	var doc map[string]any
	raw, e := os.ReadFile(path)
	must(e)
	must(json.Unmarshal(raw, &doc))
	change(doc)
	b, e := json.Marshal(doc)
	must(e)
	must(os.WriteFile(path, b, 0644))
	rel, e := os.ReadFile(filepath.Join(dir, "release.json"))
	must(e)
	old := rawSHA(raw)
	rel = bytes.Replace(rel, []byte(old), []byte(rawSHA(b)), 1)
	must(os.WriteFile(filepath.Join(dir, "release.json"), rel, 0644))
	ref := availabilityRef()
	ref.ReleaseSHA = rawSHA(rel)
	if file == ref.File {
		ref.FileSHA = rawSHA(b)
	}
	return ref
}

func copyMetricRelease(t *testing.T) string {
	dst := t.TempDir()
	must(filepath.Walk(metricReleaseRoot, func(p string, info os.FileInfo, e error) error {
		if e != nil || info.IsDir() {
			return e
		}
		rel, _ := filepath.Rel(metricReleaseRoot, p)
		b, e := os.ReadFile(p)
		if e != nil {
			return e
		}
		must(os.MkdirAll(filepath.Join(dst, filepath.Dir(rel)), 0755))
		return os.WriteFile(filepath.Join(dst, rel), b, 0644)
	}))
	return dst
}

func TestApprovedMetricRefusesChangedLinksAndUnreadDefinitions(t *testing.T) {
	const metric, dataset = "payload/metrics/0.json", "payload/records/3.json"
	ossie := func(d map[string]any) map[string]any { return d["ossie"].(map[string]any) }
	metricObj := func(d map[string]any) map[string]any { return ossie(d)["metric"].(map[string]any) }
	resealed := func(change func(d map[string]any)) func(root string) metricRef {
		return func(root string) metricRef { return reseal(t, root, metric, change) }
	}
	for name, c := range map[string]struct {
		change func(root string) metricRef
		want   string // "" for the control: resealed unchanged, it loads
	}{
		"control": {resealed(func(map[string]any) {}), ""},
		"metric byte": {func(root string) metricRef {
			flip(t, filepath.Join(root, "releases/metric-release/1.0.0", metric))
			return availabilityRef()
		}, metric + ": digest"},
		"dataset byte": {func(root string) metricRef {
			flip(t, filepath.Join(root, "releases/metric-release/1.0.0", dataset))
			return availabilityRef()
		}, dataset + ": digest"},
		"release digest":   {func(string) metricRef { r := availabilityRef(); r.ReleaseSHA = strings.Repeat("0", 64); return r }, "release.json digest"},
		"digest rule":      {func(string) metricRef { r := availabilityRef(); r.DigestRule = "jcs-sha256"; return r }, "digest rule"},
		"not a metric":     {resealed(func(d map[string]any) { d["kind"] = "semantic-definition" }), "want metric-definition 2.24.0"},
		"other contract":   {resealed(func(d map[string]any) { d["schemaVersion"] = "2.23.0" }), "want metric-definition 2.24.0"},
		"other Ossie spec": {resealed(func(d map[string]any) { ossie(d)["specVersion"] = "0.1.1" }), "Ossie spec"},
		"dialects": {resealed(func(d map[string]any) {
			metricObj(d)["expression"].(map[string]any)["dialects"] = []any{map[string]any{"dialect": "SNOWFLAKE", "expression": "x"}}
		}), "only expression.sql"},
		"custom extensions": {resealed(func(d map[string]any) { metricObj(d)["custom_extensions"] = []any{} }), "only expression.sql"},
		"no expression":     {resealed(func(d map[string]any) { metricObj(d)["expression"] = map[string]any{"sql": " "} }), "no expression.sql"},
		"other dataset": {resealed(func(d map[string]any) {
			d["dataset"].(map[string]any)["recordMappingRef"].(map[string]any)["version"] = "2.0.0"
		}), "record-mapping availability-samples 2.0.0 is not in release"},
		"input not a field":  {resealed(func(d map[string]any) { d["inputs"] = append(d["inputs"].([]any), "downtime") }), `input "downtime" is not a field`},
		"grain not an input": {resealed(func(d map[string]any) { d["inputs"] = []any{"asset", "running"} }), `grain key "bucket" is not an input`},
		"result type":        {resealed(func(d map[string]any) { d["result"].(map[string]any)["valueType"] = "Timestamp" }), "result value type"},
	} {
		root := copyMetricRelease(t)
		_, e := loadApprovedMetric(root, c.change(root), newHeadVerifier(nil))
		if c.want == "" && e != nil || c.want != "" && (e == nil || !strings.Contains(e.Error(), c.want)) {
			t.Errorf("%s: want %q, got %v", name, c.want, e)
		}
	}
}

// The binding is checked on its own: a field read from two columns, or a column bound to what is not an input, or
// not a column of the views, is refused even where the plans would still compare equal.
func TestMetricBindingRefusesAmbiguousBindings(t *testing.T) {
	m, doc := availability(t), loadMetricCases(t)
	views, _ := doc.of(metricCase{View: "samples"})
	for name, c := range map[string]struct {
		bind map[lineageSource]string
		want string
	}{
		"field twice":     {map[lineageSource]string{{"samples", "asset"}: "asset", {"samples", "bucket"}: "asset", {"samples", "running"}: "running"}, "field asset is bound to"},
		"not an input":    {map[lineageSource]string{{"samples", "pressure"}: "pressure"}, `bound to "pressure", not an input`},
		"not a column":    {map[lineageSource]string{{"samples", "speed"}: "running"}, "not a column of the query's views"},
		"declared type":   {map[lineageSource]string{{"samples", "target"}: "running"}, "metric.input-type"},
		"one each (none)": {map[lineageSource]string{{"samples", "asset"}: "asset", {"samples", "bucket"}: "bucket", {"samples", "running"}: "running"}, ""},
	} {
		got := strings.Join(metricBinding(m, views, c.bind), "; ")
		if c.want == "" && got != "" || c.want != "" && !strings.Contains(got, c.want) {
			t.Errorf("%s: want %q, got %q", name, c.want, got)
		}
	}
}

// A metric the head no longer names still loads, reported as not current.
func TestApprovedMetricOfAMovedHead(t *testing.T) {
	root := copyMetricRelease(t)
	must(os.WriteFile(filepath.Join(root, "heads/metric-line.json"),
		[]byte(`{"id":"metric-release","sha256":"`+strings.Repeat("1", 64)+`","version":"1.0.1"}`), 0644))
	m, e := loadApprovedMetric(root, availabilityRef(), newHeadVerifier(nil))
	if e != nil || m.Current != pinNotCurrent {
		t.Fatalf("%v %+v", e, m.Current)
	}
}

func TestMetricPlanRefusesTamperedPlans(t *testing.T) {
	m, doc := availability(t), loadMetricCases(t)
	expected := string(metricGolden(t, "expected"))
	views, bind := doc.of(metricCase{View: "samples"})
	for name, change := range map[string][2]string{
		"foreign table":     {`"table":"samples"`, `"table":"other"`},
		"window":            {`"expression_class":"BOUND_AGGREGATE"`, `"expression_class":"BOUND_WINDOW"`},
		"pushed-down scan":  {`"filters":[]`, `"filters":[{}]`},
		"reference too far": {`"index":2},"order_bys"`, `"index":9},"order_bys"`},
	} {
		plan := string(metricGolden(t, "approved"))
		if !strings.Contains(plan, change[0]) {
			t.Fatalf("%s: %q not in the golden plan", name, change[0])
		}
		v, e := verifyMetricPlans(m, []byte(expected), []byte(strings.Replace(plan, change[0], change[1], 1)), views, bind)
		if e != nil || v.Match || !strings.HasPrefix(strings.Join(v.Reasons, ";"), "metric.outside-profile") {
			t.Errorf("%s: %v %+v", name, e, v)
		}
	}
	if _, e := verifyMetricPlans(m, []byte(strings.Replace(expected, `"table":"metric_input"`, `"table":"other"`, 1)),
		metricGolden(t, "approved"), views, bind); e == nil {
		t.Error("an expected plan outside the profile was judged")
	}
}
