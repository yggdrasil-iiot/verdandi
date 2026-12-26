package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

const metricDatasetFile = "payload/records/3.json"

// datasetPin pins one column of the samples table into the metric release's record-mapping bytes.
func datasetPin(t *testing.T, column, field string) semanticPin {
	raw, e := os.ReadFile(filepath.Join(metricReleaseRoot, "releases/metric-release/1.0.0/release.json"))
	if e != nil {
		t.Fatal(e)
	}
	var release struct {
		Files []struct{ Path, SHA256 string }
	}
	must(json.Unmarshal(raw, &release))
	ref := availabilityRef()
	p := semanticPin{Table: "public.samples", Column: column, StreamID: ref.StreamID, ReleaseID: ref.ReleaseID, Version: ref.Version,
		ReleaseSHA: ref.ReleaseSHA, File: metricDatasetFile, FieldID: field, DigestRule: pinDigestRule}
	for _, f := range release.Files {
		if f.Path == metricDatasetFile {
			p.FileSHA = f.SHA256
		}
	}
	return p
}

var samplesView = View{"samples", []string{"asset VARCHAR", "bucket VARCHAR", "pressure DOUBLE", "target INTEGER", "running BOOLEAN"}}

const approvedSQL = "SELECT asset, bucket, 100.0 * COUNT(*) FILTER (WHERE running) / COUNT(*) AS availability_pct FROM samples GROUP BY asset, bucket"

// metricTask is a submitted work spec that claims the availability metric over a snapshot of public.samples whose
// asset, bucket and running columns are pinned into the metric's record-mapping (all of them unless pins says).
func metricTask(t *testing.T, sql string, pins ...semanticPin) (root string, w Work) {
	t.Setenv("VERDANDI_REGISTRY", metricReleaseRoot)
	t.Setenv("VERDANDI_HEAD_TRUST", "")
	root = t.TempDir()
	dir := filepath.Join(root, "snapshots", "0000000002-abcdef02")
	must(os.MkdirAll(dir, 0755))
	csv := filepath.Join(dir, "public.samples.csv")
	must(os.WriteFile(csv, []byte("a1,h00,1.0,3,true\na1,h00,1.2,3,false\n"), 0644))
	sha, size := digest(csv)
	samples := Obj{Path: csv, SHA: sha, Bytes: size, Rows: 2}
	if len(pins) == 0 {
		pins = []semanticPin{datasetPin(t, "asset", "asset"), datasetPin(t, "bucket", "bucket"), datasetPin(t, "running", "running")}
	}
	m := cutManifest{ID: "0000000002-abcdef02", SourceLSN: "0/2", Objects: []cutObject{{"public.samples", samples}},
		Tables:       []cutTable{{Name: "public.samples", Columns: []string{"asset", "bucket", "pressure", "target", "running"}}},
		SemanticPins: pins}
	manifest := filepath.Join(dir, "manifest.json")
	js(manifest, m)
	msha, _ := digest(manifest)
	ref := availabilityRef()
	frozen, _, e := submitWork(t, root, Work{Mode: "ref", SQL: sql, Output: filepath.Join(root, "out.csv"), Inputs: []Obj{samples},
		Views: []View{samplesView}, Snapshot: &SnapshotRef{ID: m.ID, Manifest: manifest, ManifestSHA: msha}, Metric: &ref})
	if e != nil {
		t.Fatal(e)
	}
	return root, frozen
}

// metricAttempt writes what a worker leaves in its attempt directory: the staged output and the execution record.
func metricAttempt(t *testing.T, duckdb string, w Work) (string, Obj) {
	dir := t.TempDir()
	out := filepath.Join(dir, "output.part.csv")
	must(os.WriteFile(out, []byte("a1,h00,50.0\n"), 0644))
	if e := recordExecution(duckdb, w.SQL, dir); e != nil {
		t.Fatal(e)
	}
	o, e := inspectCSV(out)
	must(e)
	return dir, o
}

func pinnedEngine(t *testing.T) string {
	duckdb := os.Getenv("VERDANDI_DUCKDB")
	if duckdb == "" {
		t.Skip("VERDANDI_DUCKDB is not set")
	}
	return duckdb
}

func TestMetricClaimIsCheckedWhenSubmitted(t *testing.T) {
	root, w := metricTask(t, approvedSQL)
	if w.Metric == nil || *w.Metric != availabilityRef() {
		t.Fatalf("the claim is not frozen into the spec: %+v", w.Metric)
	}
	w.SemanticPins = nil // the frozen pins come back from the snapshot
	plain := w
	plain.Metric = nil
	_, withClaim, e := submitWork(t, root, w)
	if e != nil {
		t.Fatal(e)
	}
	if _, without, e := submitWork(t, root, plain); e != nil || without == withClaim {
		t.Fatalf("the metric claim is not part of the spec fingerprint (%v)", e)
	}
	for name, c := range map[string]struct {
		change func(w *Work)
		want   string
	}{
		"no snapshot":  {func(w *Work) { w.Snapshot, w.SemanticPins, w.SourceLSN = nil, nil, "" }, "needs a snapshot and views"},
		"no views":     {func(w *Work) { w.Views = nil }, "needs a snapshot and views"},
		"digest rule":  {func(w *Work) { r := *w.Metric; r.DigestRule = "sha1"; w.Metric = &r }, "digest rule"},
		"metric bytes": {func(w *Work) { r := *w.Metric; r.FileSHA = strings.Repeat("0", 64); w.Metric = &r }, "release lists"},
		"no registry":  {func(w *Work) { t.Setenv("VERDANDI_REGISTRY", "") }, "needs VERDANDI_REGISTRY"},
	} {
		bad := w
		bad.SemanticPins = nil
		c.change(&bad)
		if _, _, e := submitWork(t, root, bad); e == nil || !strings.Contains(e.Error(), c.want) {
			t.Errorf("%s: %v, want %q", name, e, c.want)
		}
		t.Setenv("VERDANDI_REGISTRY", metricReleaseRoot)
	}
	again := w
	again.SemanticPins = nil
	if _, _, e := submitWork(t, root, again); e != nil {
		t.Fatalf("control: %v", e)
	}
}

func TestMetricRunIsCheckedBeforePublication(t *testing.T) {
	duckdb := pinnedEngine(t)
	_, w := metricTask(t, approvedSQL)
	dir, out := metricAttempt(t, duckdb, w)
	p, e := checkMetricRun(w, dir, out, duckdb)
	if e != nil {
		t.Fatal(e)
	}
	m := availability(t)
	v, e := verifyMetric(duckdb, m, w, map[lineageSource]string{{"samples", "asset"}: "asset", {"samples", "bucket"}: "bucket", {"samples", "running"}: "running"})
	must(e)
	engineSHA, _ := fileSHA(duckdb)
	if p.Column != "availability_pct" || p.metricRef != availabilityRef() || p.MetricID != "running-availability" || p.MetricVersion != "1.0.0" ||
		p.SemanticID != "urn:yggdrasil:metric:running-availability" || p.Expression != v.Expression || p.SQLSHA != rawSHA([]byte(approvedSQL)) ||
		p.Engine != duckdbPinned || p.EngineSHA != engineSHA || p.OutputSHA != out.SHA || len(p.Bindings) != 3 ||
		p.Bindings[2] != (metricBound{"samples", "running", "public.samples", "running"}) {
		t.Fatalf("pin %+v", p)
	}
	rewrite := func(change func(r *metricExecution)) string {
		d, _ := metricAttempt(t, duckdb, w)
		var r metricExecution
		readjs(filepath.Join(d, executionFile), &r)
		change(&r)
		js(filepath.Join(d, executionFile), r)
		return d
	}
	for name, c := range map[string]struct {
		dir  func() string
		w    func() Work
		want string
	}{
		"no record": {func() string {
			d, _ := metricAttempt(t, duckdb, w)
			must(os.Remove(filepath.Join(d, executionFile)))
			return d
		}, nil, "no execution record"},
		"other SQL":      {func() string { return rewrite(func(r *metricExecution) { r.SQLSHA = rawSHA([]byte("SELECT 1")) }) }, nil, "other SQL"},
		"engine version": {func() string { return rewrite(func(r *metricExecution) { r.Engine = "v1.5.5" }) }, nil, "ran duckdb v1.5.5"},
		"engine binary":  {func() string { return rewrite(func(r *metricExecution) { r.EngineSHA = strings.Repeat("0", 64) }) }, nil, "another engine binary"},
		"swapped": {nil, func() Work {
			_, s := metricTask(t, "SELECT asset, bucket, 100.0 * COUNT(*) / COUNT(*) FILTER (WHERE running) AS availability_pct FROM samples GROUP BY asset, bucket")
			return s
		}, "metric.expression-differs"},
		"running unpinned": {nil, func() Work {
			_, s := metricTask(t, approvedSQL, datasetPin(t, "asset", "asset"), datasetPin(t, "bucket", "bucket"))
			return s
		}, "metric.unbound-column"},
		"pin that does not hold": {nil, func() Work {
			broken := datasetPin(t, "running", "running")
			broken.ReleaseSHA = strings.Repeat("1", 64)
			_, s := metricTask(t, approvedSQL, datasetPin(t, "asset", "asset"), datasetPin(t, "bucket", "bucket"), broken)
			return s
		}, "metric.unbound-column"},
		"pin into another record-mapping": {nil, func() Work {
			// a registry holding both releases: the pin holds, but names pressure-records' running, not the metric's
			both := copyMetricRelease(t)
			must(filepath.Walk(releaseRoot, func(p string, info os.FileInfo, e error) error {
				if e != nil || info.IsDir() {
					return e
				}
				rel, _ := filepath.Rel(releaseRoot, p)
				b, e := os.ReadFile(p)
				must(e)
				must(os.MkdirAll(filepath.Join(both, filepath.Dir(rel)), 0755))
				return os.WriteFile(filepath.Join(both, rel), b, 0644)
			}))
			other := pressurePin()
			other.Table, other.Column, other.FieldID = "public.samples", "running", "running"
			if _, e := verifySemanticPin(other, both); e != nil {
				t.Fatal(e)
			}
			_, s := metricTask(t, approvedSQL, datasetPin(t, "asset", "asset"), datasetPin(t, "bucket", "bucket"), other)
			t.Setenv("VERDANDI_REGISTRY", both)
			return s
		}, "metric.unbound-column"},
	} {
		run := w
		if c.w != nil {
			run = c.w()
		}
		d := dir
		if c.dir != nil {
			d = c.dir()
		} else {
			d, out = metricAttempt(t, duckdb, run)
		}
		if _, e := checkMetricRun(run, d, out, duckdb); e == nil || !strings.Contains(e.Error(), c.want) {
			t.Errorf("%s: %v, want %q", name, e, c.want)
		}
		t.Setenv("VERDANDI_REGISTRY", metricReleaseRoot)
	}
}

func TestOnlyACheckedOutputIsPublished(t *testing.T) {
	out := Obj{SHA: strings.Repeat("2", 64)}
	ref := availabilityRef()
	claim := &managedTask{Work: Work{Metric: &ref}}
	if publishable(claim, out) == nil {
		t.Fatal("a claim without a pin was publishable")
	}
	claim.Metric = &metricPin{OutputSHA: strings.Repeat("3", 64)}
	if publishable(claim, out) == nil {
		t.Fatal("a pin of another output was publishable")
	}
	claim.Metric.OutputSHA = out.SHA
	if e := publishable(claim, out); e != nil {
		t.Fatal(e)
	}
	if e := publishable(&managedTask{}, out); e != nil {
		t.Fatal(e)
	}
}

// publishedMetric is a checked metric task as result-meanings reads it back from the task record.
func publishedMetric(t *testing.T, duckdb string) (managedTask, resultMeaning) {
	_, w := metricTask(t, approvedSQL)
	dir, out := metricAttempt(t, duckdb, w)
	p, e := checkMetricRun(w, dir, out, duckdb)
	if e != nil {
		t.Fatal(e)
	}
	task := managedTask{ID: "availability", SpecSHA: strings.Repeat("4", 64), Work: w, Metric: &p}
	out.Path = filepath.Join(t.TempDir(), "out.csv")
	m, ok := meaningOf(task, out)
	if !ok || len(m.Metrics) != 1 || !reflect.DeepEqual(m.Metrics[0], p) {
		t.Fatalf("meaning %+v", m)
	}
	other := out
	other.SHA = strings.Repeat("5", 64)
	if m, _ := meaningOf(task, other); len(m.Metrics) != 0 {
		t.Fatal("a pin of another output was carried")
	}
	return task, m
}

func TestMetricPinTravelsWithTheResult(t *testing.T) {
	duckdb := pinnedEngine(t)
	task, m := publishedMetric(t, duckdb)
	c, e := dataContract(m, []outputColumn{{"asset", "VARCHAR"}, {"bucket", "VARCHAR"}, {"availability_pct", "DOUBLE"}}, nil, nil, nil,
		map[string]pinUnit{"availability_pct": availability(t).Unit})
	if e != nil {
		t.Fatal(e)
	}
	if e := odcsValidate(t, c); e != nil {
		t.Fatal(e)
	}
	props := contractProps(c)
	pin, ok := customProperty(props["availability_pct"], "metricPin")
	unit, _ := customProperty(props["availability_pct"], "unit")
	defs, _ := props["availability_pct"]["authoritativeDefinitions"].([]map[string]any)
	if !ok || !reflect.DeepEqual(pin["value"], m.Metrics[0]) || unit["value"] != "%" || unit["vendor"] != "ucum" || len(defs) != 1 ||
		defs[0]["url"] != "releases/metric-release/1.0.0/payload/metrics/0.json" {
		t.Fatalf("availability_pct %+v", props["availability_pct"])
	}
	if _, ok := customProperty(props["asset"], "metricPin"); ok {
		t.Fatal("a grain column carries the metric pin")
	}
	tables, e := snapshotTables(m.Snapshot)
	must(e)
	ev := runEvent(m, task.Work.SQL, tables, nil, time.Unix(0, 0))
	c2 := olCompiler(t)
	facet := ev.Outputs[0].Facets["verdandi_metricVerification"]
	if err := olValidate(t, c2, olMetricFacet, facet); err != nil {
		t.Fatal(err)
	}
	if err := olValidate(t, c2, olSpecURL+"#/$defs/RunEvent", ev); err != nil {
		t.Fatal(err)
	}
	bad := map[string]any{"_producer": olProducer, "_schemaURL": olMetricFacet, "metrics": []map[string]any{{"column": "availability_pct"}}}
	if olValidate(t, c2, olMetricFacet, bad) == nil {
		t.Fatal("a metric pin without its evidence was accepted")
	}
	plain := m
	plain.Metrics = nil
	if _, ok := runEvent(plain, task.Work.SQL, tables, nil, time.Unix(0, 0)).Outputs[0].Facets["verdandi_metricVerification"]; ok {
		t.Fatal("a result without metric pins got the facet")
	}
}

// writtenProperties reads the custom properties of one column back from the data contract written next to an output.
func writtenProperties(t *testing.T, output, column string) map[string]any {
	var c struct {
		Schema []struct {
			Properties []struct {
				Name             string
				CustomProperties []struct {
					Property string
					Value    any
				}
			}
		}
	}
	raw, e := os.ReadFile(output + ".odcs.json")
	if e != nil {
		t.Fatal(e)
	}
	must(json.Unmarshal(raw, &c))
	props := map[string]any{}
	for _, p := range c.Schema[0].Properties {
		if p.Name == column {
			for _, cp := range p.CustomProperties {
				props[cp.Property] = cp.Value
			}
		}
	}
	return props
}

func TestResultMeaningsJudgeTheMetricClaim(t *testing.T) {
	duckdb := pinnedEngine(t)
	task, m := publishedMetric(t, duckdb)
	must(os.WriteFile(m.Output.Path, []byte("a1,h00,50.0\n"), 0644))
	detail, failed, ok := publicationMeaning(task, m.Output, metricReleaseRoot, newHeadVerifier(nil))
	states, _ := detail["metrics"].([]metricState)
	if !ok || failed != 0 || len(states) != 1 || !states[0].Valid || detail["metric_unchecked"] != nil {
		t.Fatalf("checked metric %d %+v", failed, detail)
	}
	props := writtenProperties(t, m.Output.Path, "availability_pct")
	if props["metricPin"] == nil || props["unit"] != "%" {
		t.Fatalf("contract with a registry %+v", props)
	}
	if _, failed, _ := publicationMeaning(task, m.Output, "", nil); failed != 0 {
		t.Fatalf("checked metric without a registry failed %d", failed)
	}
	if props := writtenProperties(t, m.Output.Path, "availability_pct"); props["metricPin"] == nil || props["unit"] != nil {
		t.Fatalf("contract without a registry %+v", props)
	}
	tampered := copyMetricRelease(t)
	replace(t, filepath.Join(tampered, "releases/metric-release/1.0.0/payload/metrics/0.json"), `"availability_pct"`, `"availability_pcx"`)
	if _, failed, _ := publicationMeaning(task, m.Output, tampered, newHeadVerifier(nil)); failed == 0 {
		t.Fatal("a metric that no longer holds passed")
	}
	if props := writtenProperties(t, m.Output.Path, "availability_pct"); props["unit"] != nil {
		t.Fatalf("contract took the unit of a metric that does not hold %+v", props)
	}
	unchecked := task
	unchecked.Metric = nil
	if detail, failed, ok := publicationMeaning(unchecked, m.Output, "", nil); !ok || failed != 1 || detail["metric_unchecked"] == nil {
		t.Fatalf("claim without a pin %d %+v", failed, detail)
	}
	plain := unchecked
	plain.Work.Metric = nil
	if detail, failed, _ := publicationMeaning(plain, m.Output, "", nil); failed != 0 || detail["metric_unchecked"] != nil {
		t.Fatalf("work without a claim %d %+v", failed, detail)
	}
}

func TestMetricStatusKeepsItsAxesApart(t *testing.T) {
	duckdb := pinnedEngine(t)
	task, m := publishedMetric(t, duckdb)
	p, w := m.Metrics[0], task.Work
	s := metricStatus(p, w, metricReleaseRoot, newHeadVerifier(nil), duckdb)
	if !s.Valid || s.Currency != pinCurrent || s.Expression != "match" || s.Inputs != pinCurrent || s.failed() {
		t.Fatalf("intact release %+v", s)
	}
	moved := copyMetricRelease(t)
	must(os.WriteFile(filepath.Join(moved, "heads/metric-line.json"), []byte(`{"id":"metric-release","sha256":"`+strings.Repeat("a", 64)+`","version":"1.1.0"}`), 0644))
	if s := metricStatus(p, w, moved, newHeadVerifier(nil), duckdb); !s.Valid || s.Currency != pinNotCurrent || s.Inputs != pinNotCurrent || s.Expression != "match" || s.failed() {
		t.Fatalf("moved head %+v", s)
	}
	tampered := copyMetricRelease(t)
	replace(t, filepath.Join(tampered, "releases/metric-release/1.0.0/payload/metrics/0.json"), `"availability_pct"`, `"availability_pcx"`)
	if s := metricStatus(p, w, tampered, newHeadVerifier(nil), duckdb); s.Valid || s.Invalid == "" || !s.failed() {
		t.Fatalf("tampered metric %+v", s)
	}
	changed := p
	changed.Expression = strings.Repeat("6", 64)
	if s := metricStatus(changed, w, metricReleaseRoot, newHeadVerifier(nil), duckdb); s.Expression != "differs" || !s.failed() {
		t.Fatalf("other expression %+v", s)
	}
	unbound := p
	unbound.Bindings = []metricBound{p.Bindings[0], p.Bindings[1], {"samples", "running", "public.samples", "bucket"}}
	if s := metricStatus(unbound, w, metricReleaseRoot, newHeadVerifier(nil), duckdb); s.Inputs != "invalid" || !s.failed() {
		t.Fatalf("binding without its pin %+v", s)
	}
	elsewhere := p
	elsewhere.Bindings = []metricBound{p.Bindings[0], p.Bindings[1], {"samples", "running", "public.other", "running"}}
	if s := metricStatus(elsewhere, w, metricReleaseRoot, newHeadVerifier(nil), duckdb); s.Inputs != "invalid" || s.Expression != "match" || !s.failed() {
		t.Fatalf("binding through another table's pin %+v", s)
	}
}
