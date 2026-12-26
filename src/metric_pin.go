package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
)

// A metric pin says that one output column of a published result is an approved metric (metric_plan.go), and why:
// the attempt that produced the file ran this SQL on this engine, and the pinned engine's bound plan of that SQL
// computes the approved definition over inputs bound to its record-mapping fields.
//
// A work spec claims a metric by reference (Work.Metric, part of spec_sha). The task service needs a Bifrost
// registry for it, named by VERDANDI_REGISTRY (and VERDANDI_HEAD_TRUST for signed heads): the claim must name an approved
// metric when it is submitted, and before an attempt's output is published the check runs again against the run:
//
//   - the worker records the SQL digest, the engine's version and the engine binary's digest (execution.json);
//   - they must be the spec's SQL and the pinned engine, and the binary the task service plans with;
//   - the inputs are bound from the snapshot's pins: a pin into the metric's record-mapping bytes, that holds;
//   - the bound plans must match (verifyMetric).
//
// A claim that fails is not published: the task fails with the reasons. The pin is stored with the task record, so
// result-meanings derives it from durable records like the rest of the meaning, and reports four separate states:
// whether the metric release still holds, whether it is the stream's head, whether the plan still matches, and
// whether the input pins it was bound through still hold and are current.

const executionFile = "execution.json"

// metricExecution is what the worker records of the run it made.
type metricExecution struct {
	SQLSHA    string `json:"sql_sha256"`
	Engine    string `json:"engine"`
	EngineSHA string `json:"engine_sha256"`
}

// metricBound is one view column bound to a metric input, through the semantic pin of the snapshot column it reads.
type metricBound struct {
	View    string `json:"view"`
	Column  string `json:"column"`
	Table   string `json:"table"`
	FieldID string `json:"field_id"`
}

// metricPin is the approved metric an output column computes, with the evidence of the published attempt.
type metricPin struct {
	Column string `json:"column"`
	metricRef
	MetricID      string        `json:"metric_id"`
	MetricVersion string        `json:"metric_version"`
	SemanticID    string        `json:"semantic_id"`
	Expression    string        `json:"expression_sha256"`
	SQLSHA        string        `json:"sql_sha256"`
	Engine        string        `json:"engine"`
	EngineSHA     string        `json:"engine_sha256"`
	OutputSHA     string        `json:"output_sha256"`
	Bindings      []metricBound `json:"bindings"`
}

// metricRegistry is the Bifrost registry the task service checks metric claims against.
func metricRegistry() (string, *headVerifier, error) {
	root := os.Getenv("VERDANDI_REGISTRY")
	if root == "" {
		return "", nil, errors.New("a metric claim needs VERDANDI_REGISTRY, a Bifrost registry's mappings directory")
	}
	trust := os.Getenv("VERDANDI_HEAD_TRUST")
	if trust == "" {
		return root, newHeadVerifier(nil), nil
	}
	t, e := loadHeadTrust(trust)
	if e != nil {
		return "", nil, e
	}
	return root, newHeadVerifier(t), nil
}

// checkMetricClaim refuses a claim that cannot be checked: it needs a snapshot (its pins bind the inputs), views
// (the plan names their columns) and a reference to a metric the registry holds.
func checkMetricClaim(w Work) error {
	if w.Metric == nil {
		return nil
	}
	if w.Snapshot == nil || len(w.Views) == 0 {
		return errors.New("a metric claim needs a snapshot and views")
	}
	root, heads, e := metricRegistry()
	if e != nil {
		return e
	}
	if _, e = loadApprovedMetric(root, *w.Metric, heads); e != nil {
		return fmt.Errorf("metric claim: %w", e)
	}
	return nil
}

// fileSHA is a file's raw-byte digest, or an error when it cannot be read.
func fileSHA(path string) (string, error) {
	b, e := os.ReadFile(path)
	if e != nil {
		return "", e
	}
	return rawSHA(b), nil
}

// recordExecution is written by the worker before it runs the engine.
func recordExecution(engine, sql, dir string) error {
	version, e := exec.Command(engine, "-version").Output()
	if e != nil {
		return fmt.Errorf("duckdb: %w", e)
	}
	sha, e := fileSHA(engine)
	if e != nil {
		return e
	}
	js(filepath.Join(dir, executionFile), metricExecution{SQLSHA: rawSHA([]byte(sql)), Engine: strings.TrimSpace(string(version)), EngineSHA: sha})
	return nil
}

// metricBindings binds view columns to metric inputs: the column reads a snapshot column whose pin is into the
// metric's record-mapping bytes, names one of its inputs and holds against the registry.
func metricBindings(m approvedMetric, w Work, manifest cutManifest, root string) (map[lineageSource]string, []metricBound) {
	views, e := taskViews(w)
	if e != nil {
		return nil, nil
	}
	bind := map[lineageSource]string{}
	bound := []metricBound{}
	for src, p := range columnPins(resultMeaning{Inputs: w.Inputs, Pins: w.SemanticPins}, views, manifest) {
		if _, input := m.Fields[p.FieldID]; !input || p.FileSHA != m.DatasetSHA {
			continue
		}
		if _, e := verifySemanticPin(p, root); e != nil {
			continue
		}
		bind[src] = p.FieldID
		bound = append(bound, metricBound{View: src.View, Column: src.Column, Table: p.Table, FieldID: p.FieldID})
	}
	sort.Slice(bound, func(i, j int) bool { return bound[i].View+"."+bound[i].Column < bound[j].View+"."+bound[j].Column })
	return bind, bound
}

// checkMetricRun checks a work's metric claim against the attempt in dir that produced output, with the engine
// duckdb. It returns the pin to publish, or why the output may not be published.
func checkMetricRun(w Work, dir string, output Obj, duckdb string) (metricPin, error) {
	var run metricExecution
	raw, e := os.ReadFile(filepath.Join(dir, executionFile))
	if e == nil {
		e = json.Unmarshal(raw, &run)
	}
	if e != nil {
		return metricPin{}, fmt.Errorf("metric.execution: no execution record: %v", e)
	}
	engineSHA, e := fileSHA(duckdb)
	if e != nil {
		return metricPin{}, fmt.Errorf("metric.execution: %v", e)
	}
	switch {
	case run.SQLSHA != rawSHA([]byte(w.SQL)):
		return metricPin{}, errors.New("metric.execution: the attempt ran other SQL than the spec")
	case run.Engine != duckdbPinned:
		return metricPin{}, fmt.Errorf("metric.execution: the attempt ran duckdb %s, plans are read for %s", run.Engine, duckdbPinned)
	case run.EngineSHA != engineSHA:
		return metricPin{}, errors.New("metric.execution: the attempt ran another engine binary than the one its plan is read with")
	}
	root, heads, e := metricRegistry()
	if e != nil {
		return metricPin{}, e
	}
	manifest, e := snapshotManifest(*w.Snapshot)
	if e != nil {
		return metricPin{}, e
	}
	m, e := loadApprovedMetric(root, *w.Metric, heads.withObservations(manifest.HeadObservations))
	if e != nil {
		return metricPin{}, fmt.Errorf("metric.invalid: %v", e)
	}
	bind, bound := metricBindings(m, w, manifest, root)
	v, e := verifyMetric(duckdb, m, w, bind)
	if e != nil {
		return metricPin{}, e
	}
	if !v.Match {
		return metricPin{}, errors.New(strings.Join(v.Reasons, "; "))
	}
	return metricPin{Column: m.Name, metricRef: *w.Metric, MetricID: m.ID, MetricVersion: m.Version, SemanticID: m.SemanticID,
		Expression: v.Expression, SQLSHA: run.SQLSHA, Engine: run.Engine, EngineSHA: run.EngineSHA, OutputSHA: output.SHA, Bindings: bound}, nil
}

// publishable refuses to publish output of a metric claim without a pin of that output.
func publishable(t *managedTask, output Obj) error {
	if t.Work.Metric != nil && (t.Metric == nil || t.Metric.OutputSHA != output.SHA) {
		return errors.New("metric claim not checked against this output")
	}
	return nil
}

// metricState is a metric pin's status against a registry, one axis each.
type metricState struct {
	Column     string   `json:"column"`
	Valid      bool     `json:"valid"`
	Invalid    string   `json:"invalid,omitempty"`
	Currency   string   `json:"currency,omitempty"`
	HeadReason string   `json:"head_reason,omitempty"`
	Expression string   `json:"expression,omitempty"`
	Inputs     string   `json:"inputs,omitempty"`
	Detail     []string `json:"detail,omitempty"`
}

// failed says whether the state refuses the result: the metric no longer holds, its plan no longer matches, or an
// input pin no longer holds. A moved or unknown head is reported, not refused.
func (s metricState) failed() bool {
	return !s.Valid || s.Expression == "differs" || s.Inputs == "invalid"
}

// metricStatus re-checks a published metric pin against a registry.
func metricStatus(p metricPin, w Work, root string, heads *headVerifier, duckdb string) metricState {
	s := metricState{Column: p.Column}
	m, e := loadApprovedMetric(root, p.metricRef, heads)
	if e != nil {
		s.Invalid = e.Error()
		return s
	}
	s.Valid, s.Currency, s.HeadReason = true, m.Current, m.Head.Reason
	worst := pinCurrent
	rank := map[string]int{pinCurrent: 0, pinNotCurrent: 1, pinUnknown: 2, "invalid": 3}
	pins := map[lineageSource]semanticPin{}
	if manifest, e := snapshotManifest(*w.Snapshot); e == nil {
		views, _ := taskViews(w)
		pins = columnPins(resultMeaning{Inputs: w.Inputs, Pins: w.SemanticPins}, views, manifest)
	}
	bind := map[lineageSource]string{}
	for _, b := range p.Bindings {
		src := lineageSource{b.View, b.Column}
		bind[src] = b.FieldID
		state := "invalid"
		if q, ok := pins[src]; ok && q.Table == b.Table && q.FieldID == b.FieldID {
			if r, e := verifySemanticPinWith(q, root, heads); e == nil {
				state = r.Current
			} else {
				s.Detail = append(s.Detail, b.View+"."+b.Column+": "+e.Error())
			}
		} else {
			s.Detail = append(s.Detail, b.View+"."+b.Column+": no pin of the snapshot binds it")
		}
		if rank[state] > rank[worst] {
			worst = state
		}
	}
	s.Inputs = worst
	v, e := verifyMetric(duckdb, m, w, bind)
	switch {
	case e != nil:
		s.Expression, s.Detail = "unknown", append(s.Detail, e.Error())
	case v.Match && v.Expression == p.Expression:
		s.Expression = "match"
	default:
		s.Expression, s.Detail = "differs", append(s.Detail, v.Reasons...)
	}
	return s
}
