package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"path/filepath"
	"regexp"
	"strings"
)

// A published result's data contract in ODCS v3.2.0 (Bitol Open Data Contract Standard): one document per published
// task, written by result-meanings as <published file>.odcs.json next to the result and its OpenLineage event. The
// contract describes the file as it is published: a headerless CSV (the worker's COPY) whose columns, in order, are
// the SQL's output columns with the types the pinned DuckDB binds (DESCRIBE over empty tables declared like the
// views). Its id is the RunEvent's runId and its version the published file's digest, so both documents name the
// same result.
//
// ODCS has no unit field and no digest-pinned reference. An output column whose column lineage is exactly one input
// column, IDENTITY, carries that input column's semantic pin: the pin itself in customProperties (vendor verdandi) and
// the Bifrost release it names in authoritativeDefinitions. The record-mapping's unit is copied only from a pin that
// held against a Bifrost registry, as a UCUM code (vendor ucum) or, without a code, as the mapping's unit status. A
// column computed from its inputs carries no pin: the pin describes the input column, not what the SQL made of it.
// The exception is a column checked to compute an approved metric (metric_pin.go): it carries its metric pin, the
// metric file as authoritative definition, and, given a registry it holds against, the metric's result unit.
// The schema the contract is checked against is vendored, unmodified, in testdata/odcs.

const (
	odcsAPIVersion = "v3.2.0"
	odcsVendor     = "verdandi"
)

type outputColumn struct {
	Name string `json:"name"`
	Type string `json:"type"`
}

// outputColumns asks the pinned DuckDB for the names and types of a task's output columns, in file order.
func outputColumns(duckdb string, w Work) ([]outputColumn, error) {
	out, e := pinnedQuery(duckdb, w, "SELECT to_json(list({'name': column_name, 'type': column_type})) FROM (DESCRIBE "+w.SQL+"\n);")
	if e != nil {
		return nil, e
	}
	var cols []outputColumn
	if e = json.Unmarshal(out, &cols); e != nil {
		return nil, fmt.Errorf("output columns: %w", e)
	}
	if len(cols) == 0 {
		return nil, errors.New("the query has no output columns")
	}
	seen := map[string]bool{}
	for _, c := range cols {
		if c.Name == "" || c.Type == "" || seen[c.Name] {
			return nil, fmt.Errorf("output column %q is unnamed, untyped or appears twice", c.Name)
		}
		seen[c.Name] = true
	}
	return cols, nil
}

var duckdbArray = regexp.MustCompile(`\[\d*\]$`)

// odcsLogicalType maps a DuckDB type to an ODCS logical type; types without one keep only their physical type.
func odcsLogicalType(t string) string {
	switch {
	case duckdbArray.MatchString(t):
		return "array"
	case strings.HasPrefix(t, "STRUCT("):
		return "object"
	case strings.HasPrefix(t, "MAP("):
		return "map"
	case strings.HasPrefix(t, "DECIMAL("):
		return "number"
	}
	switch t {
	case "BOOLEAN":
		return "boolean"
	case "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT":
		return "integer"
	case "FLOAT", "DOUBLE":
		return "number"
	case "VARCHAR":
		return "string"
	case "DATE":
		return "date"
	case "TIME", "TIME WITH TIME ZONE":
		return "time"
	case "TIMESTAMP", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP_S", "TIMESTAMP_MS", "TIMESTAMP_NS":
		return "timestamp"
	}
	return ""
}

// columnPins finds the pin of every view column that reads a pinned snapshot column: the view's input is an object
// of the snapshot, and the view declares the column at the position the cut wrote it in.
func columnPins(m resultMeaning, views []View, manifest cutManifest) map[lineageSource]semanticPin {
	tables := map[string]string{}
	for _, o := range manifest.Objects {
		tables[o.Path] = o.Table
	}
	columns := map[string][]string{}
	for _, t := range manifest.Tables {
		columns[t.Name] = t.Columns
	}
	pins := map[string]semanticPin{}
	for _, p := range m.Pins {
		pins[p.Table+"\x00"+p.Column] = p
	}
	out := map[lineageSource]semanticPin{}
	for i, v := range views {
		if i >= len(m.Inputs) {
			break
		}
		table := tables[m.Inputs[i].Path]
		for k, c := range v.Columns {
			name := strings.Fields(c)[0]
			if k >= len(columns[table]) || columns[table][k] != name {
				continue
			}
			if p, ok := pins[table+"\x00"+name]; ok {
				out[lineageSource{v.Name, name}] = p
			}
		}
	}
	return out
}

// verifiedFields re-reads every pin of a result from a Bifrost registry and returns, by table and column, the
// record-mapping fields of the pins that hold.
func verifiedFields(m resultMeaning, root string) map[string]pinField {
	fields := map[string]pinField{}
	for _, p := range m.Pins {
		if r, e := verifySemanticPin(p, root); e == nil {
			fields[p.Table+"\x00"+p.Column] = r.Field
		}
	}
	return fields
}

// identityPin is the pin an output column keeps: it must read exactly one input column, unchanged.
func identityPin(c lineageColumn, pins map[lineageSource]semanticPin) (semanticPin, bool) {
	if len(c.Direct) != 1 {
		return semanticPin{}, false
	}
	for src, sub := range c.Direct {
		if sub == "IDENTITY" {
			p, ok := pins[src]
			return p, ok
		}
	}
	return semanticPin{}, false
}

// unitProperty is a unit as an ODCS custom property: a UCUM code, or the unit status without one.
func unitProperty(u pinUnit) map[string]any {
	if u.Status == "known" {
		return map[string]any{"property": "unit", "value": u.Code, "vendor": "ucum"}
	}
	return map[string]any{"property": "unitStatus", "value": u.Status, "vendor": odcsVendor}
}

// dataContract builds the ODCS document of a published result. l is the SQL's column lineage, nil when the bound
// plan was not analysed; fields holds the record-mapping fields of pins verified against a registry, units the
// result units of metric pins verified against it, by output column.
func dataContract(m resultMeaning, cols []outputColumn, l *queryLineage, pins map[lineageSource]semanticPin, fields map[string]pinField, units map[string]pinUnit) (map[string]any, error) {
	metrics := map[string]metricPin{}
	for _, p := range m.Metrics {
		metrics[p.Column] = p
	}
	if l != nil {
		if len(l.Columns) != len(cols) {
			return nil, fmt.Errorf("the bound plan has %d output columns, DESCRIBE %d", len(l.Columns), len(cols))
		}
		for i, c := range l.Columns {
			if c.Name != cols[i].Name {
				return nil, fmt.Errorf("output column %d is %s in the bound plan, %s in DESCRIBE", i+1, c.Name, cols[i].Name)
			}
		}
	}
	props := []map[string]any{}
	for i, c := range cols {
		p := map[string]any{"name": c.Name, "physicalType": c.Type}
		if t := odcsLogicalType(c.Type); t != "" {
			p["logicalType"] = t
		}
		if l != nil {
			if pin, ok := identityPin(l.Columns[i], pins); ok {
				p["authoritativeDefinitions"] = []map[string]any{{"type": "businessDefinition",
					"url":         filepath.ToSlash(filepath.Join("releases", pin.ReleaseID, pin.Version, pin.File)) + "#" + pin.FieldID,
					"description": fmt.Sprintf("Bifrost mapping release %s %s (release.json sha256 %s), field %s", pin.ReleaseID, pin.Version, pin.ReleaseSHA, pin.FieldID)}}
				custom := []map[string]any{{"property": "semanticPin", "value": pin, "vendor": odcsVendor}}
				if f, ok := fields[pin.Table+"\x00"+pin.Column]; ok {
					custom = append(custom, unitProperty(f.Unit))
				}
				p["customProperties"] = custom
			}
		}
		if mp, ok := metrics[c.Name]; ok {
			p["authoritativeDefinitions"] = []map[string]any{{"type": "businessDefinition",
				"url":         filepath.ToSlash(filepath.Join("releases", mp.ReleaseID, mp.Version, mp.File)),
				"description": fmt.Sprintf("Bifrost mapping release %s %s (release.json sha256 %s), metric %s %s", mp.ReleaseID, mp.Version, mp.ReleaseSHA, mp.MetricID, mp.MetricVersion)}}
			custom := []map[string]any{{"property": "metricPin", "value": mp, "vendor": odcsVendor}}
			if u, ok := units[c.Name]; ok {
				custom = append(custom, unitProperty(u))
			}
			p["customProperties"] = custom
		}
		props = append(props, p)
	}
	out := olFile(m.Output.Path)
	return map[string]any{
		"apiVersion": odcsAPIVersion, "kind": "DataContract", "id": runUUID(m.TaskID, m.SpecSHA), "version": m.Output.SHA,
		"name": m.TaskID, "status": "active",
		"servers": []map[string]any{{"server": "published", "type": "local", "path": out, "format": "csv",
			"customProperties": []map[string]any{{"property": "header", "value": false, "vendor": "duckdb"}}}},
		"schema": []map[string]any{{"name": m.TaskID, "physicalType": "file", "physicalName": filepath.Base(m.Output.Path), "properties": props}},
		"authoritativeDefinitions": []map[string]any{{"type": "transformationImplementation", "url": out + ".openlineage.json",
			"description": "OpenLineage RunEvent of the task that published this file"}},
	}, nil
}
