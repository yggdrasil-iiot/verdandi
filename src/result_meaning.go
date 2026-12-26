package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
)

// Shape C: a published result says which point-in-time copy it was computed from and which approved meanings
// that copy's columns had. A work spec may name its snapshot; the task service then checks the snapshot's
// manifest bytes and that every input is one of its objects, and freezes the snapshot reference and the pins of
// the input tables into the spec, so spec_sha covers them. Callers cannot supply pins of their own.
//
// The meaning of a result is derived from durable records only (task_runs.spec_json and task_publications), so
// the publication protocol is unchanged and the document can always be written again with the same bytes:
//
//	result-meanings <run-root> [<bifrost-mappings-dir> [--head-trust <file>]]
//
// Given a registry, the stream heads are judged for freshness (head_freshness.go) against
// <run-root>/trusted-heads.json and each snapshot's head observations; signed heads that pass raise that file.
//
// writes <published file>.meaning.json, its OpenLineage RunEvent (openlineage.go) and its ODCS data contract
// (data_contract.go) for every published task that names a snapshot and, given a Bifrost
// registry, reports whether each pin still holds and is still current. Published files are never rewritten; a
// result whose meaning is no longer current is reported. The pins describe the input columns; when the pinned
// DuckDB's bound plan of the SQL could be analysed (column_lineage.go) the derivation says so and the RunEvent
// carries the output's column lineage, otherwise the document says the SQL is unverified.

// SnapshotRef is the back-link from a task to the point-in-time copy its inputs come from.
type SnapshotRef struct {
	ID          string
	Manifest    string
	ManifestSHA string
}

const resultDerivation = "sql-unverified"

// resultMeaning is the document written next to a published result.
type resultMeaning struct {
	TaskID     string        `json:"task_id"`
	SpecSHA    string        `json:"spec_sha"`
	Output     Obj           `json:"output"`
	Snapshot   SnapshotRef   `json:"snapshot"`
	SourceLSN  string        `json:"source_lsn"`
	Inputs     []Obj         `json:"inputs"`
	Pins       []semanticPin `json:"input_pins"`
	Derivation string        `json:"derivation"`
	PlanEngine string        `json:"plan_engine,omitempty"`
	// Metrics are the output columns that compute an approved metric, checked before publication (metric_pin.go).
	Metrics []metricPin `json:"metric_pins,omitempty"`
}

// bindSnapshot checks a work spec's snapshot reference and returns the work with the snapshot's source position
// and the pins of its input tables frozen in.
func bindSnapshot(w Work) (Work, error) {
	if len(w.SemanticPins) > 0 {
		return w, errors.New("semantic pins come from the snapshot manifest, not from the work spec")
	}
	if w.Snapshot == nil {
		return w, nil
	}
	ref := *w.Snapshot
	path, e := filepath.Abs(ref.Manifest)
	if e != nil {
		return w, e
	}
	raw, e := os.ReadFile(path)
	if e != nil {
		return w, fmt.Errorf("snapshot manifest: %w", e)
	}
	if rawSHA(raw) != ref.ManifestSHA {
		return w, fmt.Errorf("snapshot manifest digest %s, spec %s", rawSHA(raw), ref.ManifestSHA)
	}
	var m cutManifest
	if e = json.Unmarshal(raw, &m); e != nil {
		return w, fmt.Errorf("snapshot manifest: %w", e)
	}
	if m.ID != ref.ID {
		return w, fmt.Errorf("snapshot manifest is %s, spec names %s", m.ID, ref.ID)
	}
	tables := map[string]bool{}
	for _, in := range w.Inputs {
		found := false
		for _, o := range m.Objects {
			if o.Obj == in {
				found, tables[o.Table] = true, true
			}
		}
		if !found {
			return w, fmt.Errorf("input %s is not an object of snapshot %s", in.Path, m.ID)
		}
	}
	if w.SourceLSN != "" && w.SourceLSN != m.SourceLSN {
		return w, fmt.Errorf("spec source position %s, snapshot %s", w.SourceLSN, m.SourceLSN)
	}
	w.SourceLSN = m.SourceLSN
	ref.Manifest = path
	w.Snapshot = &ref
	for _, p := range m.SemanticPins {
		if tables[p.Table] {
			w.SemanticPins = append(w.SemanticPins, p)
		}
	}
	return w, nil
}

// meaningOf builds the document for one published task; ok is false when the task names no snapshot.
func meaningOf(t managedTask, output Obj) (resultMeaning, bool) {
	if t.Work.Snapshot == nil {
		return resultMeaning{}, false
	}
	pins := append([]semanticPin{}, t.Work.SemanticPins...)
	sort.Slice(pins, func(i, j int) bool {
		return pins[i].Table+"\x00"+pins[i].Column < pins[j].Table+"\x00"+pins[j].Column
	})
	m := resultMeaning{TaskID: t.ID, SpecSHA: t.SpecSHA, Output: output, Snapshot: *t.Work.Snapshot, SourceLSN: t.Work.SourceLSN,
		Inputs: t.Work.Inputs, Pins: pins, Derivation: resultDerivation}
	if t.Metric != nil && t.Metric.OutputSHA == output.SHA {
		m.Metrics = []metricPin{*t.Metric}
	}
	return m, true
}

// meaningStatus checks every pin of a result against a Bifrost registry: invalid lists pins that do not hold,
// stale lists pins whose release is no longer the stream's head, unknown lists pins whose head cannot be
// believed, with the reason.
func meaningStatus(m resultMeaning, root string, heads *headVerifier) (invalid, stale, unknown []string) {
	for _, p := range m.Pins {
		name := p.Table + "." + p.Column
		r, e := verifySemanticPinWith(p, root, heads)
		switch {
		case e != nil:
			invalid = append(invalid, name+": "+e.Error())
		case r.Current == pinUnknown:
			unknown = append(unknown, name+": "+r.Head.Reason)
		case r.Current == pinNotCurrent:
			stale = append(stale, name)
		}
	}
	return invalid, stale, unknown
}

// writeDataContract writes <published file>.odcs.json (data_contract.go); units are copied only given a registry.
func writeDataContract(m resultMeaning, w Work, views []View, l *queryLineage, registry string) error {
	cols, e := outputColumns(duckdbPath(), w)
	if e != nil {
		return e
	}
	manifest, e := snapshotManifest(m.Snapshot)
	if e != nil {
		return e
	}
	fields, units := map[string]pinField{}, map[string]pinUnit{}
	if registry != "" {
		fields = verifiedFields(m, registry)
		for _, p := range m.Metrics {
			if a, e := loadApprovedMetric(registry, p.metricRef, newHeadVerifier(nil)); e == nil {
				units[p.Column] = a.Unit
			}
		}
	}
	c, e := dataContract(m, cols, l, columnPins(m, views, manifest), fields, units)
	if e != nil {
		return e
	}
	js(m.Output.Path+".odcs.json", c)
	return nil
}

func resultMeanings(runRoot, registry, trustPath string) {
	loadSQLite()
	db := newDB(filepath.Join(runRoot, "tasks.sqlite"), false)
	defer db.close()
	specs := map[string]string{}
	for _, row := range db.textRows("SELECT id,spec_json FROM task_runs", 2) {
		specs[row[0]] = row[1]
	}
	statePath := filepath.Join(runRoot, trustedHeadsFile)
	heads := headVerifierFor(trustPath)
	if registry != "" {
		state, e := readTrustedHeads(statePath)
		must(e)
		heads.addState(state)
	}
	failed := 0
	for _, row := range db.textRows("SELECT task_id,path,sha,bytes,rows FROM task_publications ORDER BY task_id", 5) {
		var t managedTask
		must(json.Unmarshal([]byte(specs[row[0]]), &t))
		size, e := strconv.ParseInt(row[3], 10, 64)
		must(e)
		rows, e := strconv.ParseInt(row[4], 10, 64)
		must(e)
		if detail, n, ok := publicationMeaning(t, Obj{Path: row[1], SHA: row[2], Bytes: size, Rows: rows}, registry, heads); ok {
			failed += n
			event("result_meaning", detail)
		}
	}
	if registry != "" {
		must(advanceTrustedHeads(statePath, heads.seen))
	}
	if failed > 0 {
		os.Exit(cutRefused)
	}
}

// publicationMeaning writes the meaning, data contract and OpenLineage event of one published output and reports
// them; failed counts what refuses the output. ok is false for an output with no meaning to write.
func publicationMeaning(t managedTask, output Obj, registry string, heads *headVerifier) (detail map[string]any, failed int, ok bool) {
	m, ok := meaningOf(t, output)
	if !ok {
		return nil, 0, false
	}
	detail = map[string]any{"task": m.TaskID, "output": m.Output.Path, "snapshot": m.Snapshot.ID, "pins": len(m.Pins)}
	var columns map[string]any
	var lineage *queryLineage
	views, _ := taskViews(t.Work)
	if l, e := taskLineage(duckdbPath(), t.Work); e != nil {
		detail["column_lineage"] = e.Error()
	} else {
		lineage = &l
		columns = columnLineageFacet(l, views, t.Work.Inputs)
		m.Derivation, m.PlanEngine = lineageDerivation, "duckdb "+duckdbPinned
		detail["column_lineage"] = len(l.Columns)
	}
	js(m.Output.Path+".meaning.json", m)
	if e := writeDataContract(m, t.Work, views, lineage, registry); e != nil {
		detail["data_contract"] = e.Error()
	} else {
		detail["data_contract"] = m.Output.Path + ".odcs.json"
	}
	tables, e := snapshotTables(m.Snapshot)
	info, statErr := os.Stat(m.Output.Path)
	if e == nil {
		e = statErr
	}
	if e != nil {
		detail["openlineage_error"] = e.Error()
		failed++
	} else {
		js(m.Output.Path+".openlineage.json", runEvent(m, t.Work.SQL, tables, columns, info.ModTime()))
	}
	if registry != "" {
		floors := heads
		if manifest, e := snapshotManifest(m.Snapshot); e == nil {
			floors = heads.withObservations(manifest.HeadObservations)
		}
		invalid, stale, unknown := meaningStatus(m, registry, floors)
		detail["current"] = len(invalid) == 0 && len(stale) == 0 && len(unknown) == 0
		detail["not_current"] = stale
		if len(unknown) > 0 {
			detail["head_unknown"] = unknown
		}
		if len(invalid) > 0 {
			detail["invalid"] = invalid
			failed++
		}
		var states []metricState
		for _, p := range m.Metrics {
			s := metricStatus(p, t.Work, registry, floors, duckdbPath())
			if s.failed() {
				failed++
			}
			states = append(states, s)
		}
		if len(states) > 0 {
			detail["metrics"] = states
		}
	}
	if t.Work.Metric != nil && len(m.Metrics) == 0 {
		detail["metric_unchecked"] = "the work claims a metric and the published output has no metric pin"
		failed++
	}
	return detail, failed, true
}
