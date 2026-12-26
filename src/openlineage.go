package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"time"
)

// A published result's lineage in OpenLineage (spec 2-0-2): one COMPLETE RunEvent per published task, written
// next to the result as <published file>.openlineage.json by result-meanings. The job is the task with its SQL
// (SQLJobFacet); inputs are the point-in-time copy's files and output is the published file (Naming: namespace
// "file", name = path), each with DatasetVersionDatasetFacet. What the standard has no field for travels in two
// prefixed custom facets whose schemas are in src/openlineage: verdandi_semanticPins on inputs and
// verdandi_resultMeaning on the output, and verdandi_metricVerification on an output with metric pins (metric_pin.go). When the SQL's bound plan was analysed (column_lineage.go) the output also
// carries ColumnLineageDatasetFacet, and an output column whose input is IDENTITY keeps that input's pin;
// otherwise the output facet says the SQL is unverified.

const (
	olSpecURL      = "https://openlineage.io/spec/2-0-2/OpenLineage.json"
	olVersionFacet = "https://openlineage.io/spec/facets/1-0-1/DatasetVersionDatasetFacet.json#/$defs/DatasetVersionDatasetFacet"
	olSQLFacet     = "https://openlineage.io/spec/facets/1-1-0/SQLJobFacet.json#/$defs/SQLJobFacet"
	olLineageFacet = "https://openlineage.io/spec/facets/1-2-0/ColumnLineageDatasetFacet.json#/$defs/ColumnLineageDatasetFacet"
	olPinsFacet    = "urn:verdandi:openlineage:facets:1-0-0:VerdandiSemanticPinsDatasetFacet.json#/$defs/VerdandiSemanticPinsDatasetFacet"
	olMeaningFacet = "urn:verdandi:openlineage:facets:1-1-0:VerdandiResultMeaningDatasetFacet.json#/$defs/VerdandiResultMeaningDatasetFacet"
	olMetricFacet  = "urn:verdandi:openlineage:facets:1-0-0:VerdandiMetricVerificationDatasetFacet.json#/$defs/VerdandiMetricVerificationDatasetFacet"
	olProducer     = "urn:verdandi:result-meanings"
	olJobNamespace = "verdandi"
	olFileSpace    = "file"
)

type olDataset struct {
	Namespace string         `json:"namespace"`
	Name      string         `json:"name"`
	Facets    map[string]any `json:"facets,omitempty"`
}

type olEvent struct {
	EventType string `json:"eventType"`
	EventTime string `json:"eventTime"`
	Run       struct {
		RunID string `json:"runId"`
	} `json:"run"`
	Job struct {
		Namespace string         `json:"namespace"`
		Name      string         `json:"name"`
		Facets    map[string]any `json:"facets"`
	} `json:"job"`
	Inputs    []olDataset `json:"inputs"`
	Outputs   []olDataset `json:"outputs"`
	Producer  string      `json:"producer"`
	SchemaURL string      `json:"schemaURL"`
}

// runUUID is a stable RFC 9562 version 8 UUID for one task and spec, so the event is written with the same bytes
// every time result-meanings runs.
func runUUID(taskID, specSHA string) string {
	b := sha256.Sum256([]byte("verdandi-run\x00" + taskID + "\x00" + specSHA))
	b[6] = b[6]&0x0f | 0x80
	b[8] = b[8]&0x3f | 0x80
	h := hex.EncodeToString(b[:16])
	return h[0:8] + "-" + h[8:12] + "-" + h[12:16] + "-" + h[16:20] + "-" + h[20:32]
}

func olFacet(schemaURL string, fields map[string]any) map[string]any {
	f := map[string]any{"_producer": olProducer, "_schemaURL": schemaURL}
	for k, v := range fields {
		f[k] = v
	}
	return f
}

func olFile(path string) string { return filepath.ToSlash(path) }

// runEvent builds the COMPLETE event of a published result. tables names the snapshot table of each input path
// (from the snapshot manifest), so each input carries only its own table's pins; columns is the output's
// ColumnLineageDatasetFacet body, nil when the SQL was not analysed.
func runEvent(m resultMeaning, sql string, tables map[string]string, columns map[string]any, at time.Time) olEvent {
	var e olEvent
	e.EventType, e.EventTime = "COMPLETE", at.UTC().Format(time.RFC3339Nano)
	e.Run.RunID = runUUID(m.TaskID, m.SpecSHA)
	e.Job.Namespace, e.Job.Name = olJobNamespace, m.TaskID
	e.Job.Facets = map[string]any{"sql": olFacet(olSQLFacet, map[string]any{"query": sql, "dialect": "duckdb"})}
	e.Producer, e.SchemaURL = olProducer, olSpecURL+"#/$defs/RunEvent"
	inputs := append([]Obj{}, m.Inputs...)
	sort.Slice(inputs, func(i, j int) bool { return inputs[i].Path < inputs[j].Path })
	for _, in := range inputs {
		facets := map[string]any{"version": olFacet(olVersionFacet, map[string]any{"datasetVersion": m.Snapshot.ID})}
		pins := []semanticPin{}
		for _, p := range m.Pins {
			if p.Table == tables[in.Path] {
				pins = append(pins, p)
			}
		}
		if len(pins) > 0 {
			facets["verdandi_semanticPins"] = olFacet(olPinsFacet, map[string]any{"pins": pins})
		}
		e.Inputs = append(e.Inputs, olDataset{olFileSpace, olFile(in.Path), facets})
	}
	meaning := map[string]any{"snapshotId": m.Snapshot.ID, "snapshotManifestSha256": m.Snapshot.ManifestSHA,
		"sourceLsn": m.SourceLSN, "specSha256": m.SpecSHA, "derivation": m.Derivation}
	if m.PlanEngine != "" {
		meaning["planEngine"] = m.PlanEngine
	}
	out := olDataset{olFileSpace, olFile(m.Output.Path), map[string]any{
		"version":             olFacet(olVersionFacet, map[string]any{"datasetVersion": m.Output.SHA}),
		"verdandi_resultMeaning": olFacet(olMeaningFacet, meaning),
	}}
	if columns != nil {
		out.Facets["columnLineage"] = olFacet(olLineageFacet, columns)
	}
	if len(m.Metrics) > 0 {
		out.Facets["verdandi_metricVerification"] = olFacet(olMetricFacet, map[string]any{"metrics": m.Metrics})
	}
	e.Outputs = []olDataset{out}
	return e
}

// snapshotManifest reads the snapshot manifest named by a result and checks its digest.
func snapshotManifest(ref SnapshotRef) (cutManifest, error) {
	var m cutManifest
	raw, e := os.ReadFile(ref.Manifest)
	if e != nil {
		return m, e
	}
	if rawSHA(raw) != ref.ManifestSHA {
		return m, fmt.Errorf("snapshot manifest %s changed since the task was submitted", ref.Manifest)
	}
	return m, json.Unmarshal(raw, &m)
}

// snapshotTables maps the object paths of a result's snapshot manifest to their tables.
func snapshotTables(ref SnapshotRef) (map[string]string, error) {
	m, e := snapshotManifest(ref)
	if e != nil {
		return nil, e
	}
	tables := map[string]string{}
	for _, o := range m.Objects {
		tables[o.Path] = o.Table
	}
	return tables, nil
}
