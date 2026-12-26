package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strings"
)

// A metric definition is authored in Tyr (kind metric-definition, contract 2.24.0) as an Apache Ossie metric object
// over one record-mapping result, and approved by Bifrost as SQL text: neither runs it. Verdandi decides whether a
// query computes the approved metric by comparing bound plans. The expected query is built from the approved bytes
// alone over a view of the record-mapping's fields; it and the query to be run are bound by the pinned engine, and
// both plans are reduced to one canonical form: aliases and source positions are dropped, every column reference is
// replaced by what it refers to, and a scanned column becomes the approved field it is bound to. Nothing else is
// rewritten and no algebraic equivalence is inferred, so a query written differently is a mismatch, not a match.
//
// The metric profile is one scan, filters, at most one aggregate with grouping keys, projections and sorting, with
// the expressions column_lineage.go analyses (aggregate FILTER and CASE included). The metric column must equal the
// approved expression, and the filters before and after the aggregate and the grouping keys must equal the expected
// query's: a FILTER (WHERE c) moved into a WHERE changes which groups exist and what the denominator counts.

const (
	metricKind     = "metric-definition"
	metricContract = "2.24.0"
	ossieSpec      = "0.2.0.dev0"
	metricView     = "metric_input"
)

// metricRef names, by digest, an approved metric definition: a Bifrost mapping release and the file inside it.
type metricRef struct {
	StreamID   string `json:"stream_id"`
	ReleaseID  string `json:"release_id"`
	Version    string `json:"version"`
	ReleaseSHA string `json:"release_sha256"`
	File       string `json:"file"`
	FileSHA    string `json:"file_sha256"`
	DigestRule string `json:"digest_rule"`
}

// approvedMetric is the metric as the release states it, with the record-mapping fields it reads.
type approvedMetric struct {
	Ref        metricRef
	ID         string
	Version    string
	SemanticID string
	Name       string // the Ossie metric name: the output column the metric is computed into
	SQL        string
	Inputs     []string
	Grain      []string
	ValueType  string
	Unit       pinUnit
	Dataset    string // the record-mapping's file in the release
	DatasetSHA string // its raw-byte digest: a semantic pin into these bytes names the same fields
	Fields     map[string]pinField
	Current    string
	Head       headStatus
}

// metricTypes are the declared types of a record-mapping result field in the view the expected query reads.
var metricTypes = map[string]string{"Double": "DOUBLE", "Int32": "INTEGER", "Boolean": "BOOLEAN", "String": "VARCHAR"}

// loadApprovedMetric re-reads the metric definition the reference names from a Bifrost registry's mappings
// directory, and the record-mapping it is computed over from the same release, checking every digest.
func loadApprovedMetric(root string, ref metricRef, heads *headVerifier) (approvedMetric, error) {
	m := approvedMetric{Ref: ref}
	if ref.DigestRule != pinDigestRule {
		return m, fmt.Errorf("digest rule %q, want %q", ref.DigestRule, pinDigestRule)
	}
	payload, files, e := releasedFile(root, ref.StreamID, ref.ReleaseID, ref.Version, ref.ReleaseSHA, ref.File, ref.FileSHA)
	if e != nil {
		return m, e
	}
	var doc struct {
		Kind          string `json:"kind"`
		SchemaVersion string `json:"schemaVersion"`
		ID            string `json:"id"`
		Version       string `json:"version"`
		SemanticID    string `json:"semanticId"`
		Dataset       struct {
			RecordMappingRef struct{ ID, Version string } `json:"recordMappingRef"`
		} `json:"dataset"`
		Inputs []string `json:"inputs"`
		Grain  struct {
			GroupBy []string `json:"groupBy"`
		} `json:"grain"`
		Result struct {
			ValueType string  `json:"valueType"`
			Unit      pinUnit `json:"unit"`
		} `json:"result"`
		Ossie struct {
			SpecVersion string `json:"specVersion"`
			Metric      struct {
				Name       string `json:"name"`
				Expression struct {
					SQL      string          `json:"sql"`
					Dialects json.RawMessage `json:"dialects"`
				} `json:"expression"`
				CustomExtensions json.RawMessage `json:"custom_extensions"`
			} `json:"metric"`
		} `json:"ossie"`
	}
	if e = json.Unmarshal(payload, &doc); e != nil {
		return m, fmt.Errorf("%s: %w", ref.File, e)
	}
	switch om := doc.Ossie.Metric; {
	case doc.Kind != metricKind || doc.SchemaVersion != metricContract:
		return m, fmt.Errorf("%s: %s %s, want %s %s", ref.File, doc.Kind, doc.SchemaVersion, metricKind, metricContract)
	case doc.Ossie.SpecVersion != ossieSpec:
		return m, fmt.Errorf("%s: Ossie spec %q, want %q", ref.File, doc.Ossie.SpecVersion, ossieSpec)
	case om.Name == "" || strings.TrimSpace(om.Expression.SQL) == "":
		return m, fmt.Errorf("%s: the Ossie metric has no name or no expression.sql", ref.File)
	case om.Expression.Dialects != nil || om.CustomExtensions != nil:
		return m, fmt.Errorf("%s: dialects and custom extensions are not read; only expression.sql is approved", ref.File)
	case metricTypes[doc.Result.ValueType] == "":
		return m, fmt.Errorf("%s: result value type %q", ref.File, doc.Result.ValueType)
	}
	m.ID, m.Version, m.SemanticID = doc.ID, doc.Version, doc.SemanticID
	m.Name, m.SQL = doc.Ossie.Metric.Name, doc.Ossie.Metric.Expression.SQL
	m.Inputs, m.Grain, m.ValueType, m.Unit = doc.Inputs, doc.Grain.GroupBy, doc.Result.ValueType, doc.Result.Unit
	if m.Fields, m.Dataset, e = metricDataset(root, ref, files, doc.Dataset.RecordMappingRef.ID, doc.Dataset.RecordMappingRef.Version); e != nil {
		return m, e
	}
	m.DatasetSHA = files[m.Dataset]
	inputs := map[string]bool{}
	for _, in := range m.Inputs {
		f, ok := m.Fields[in]
		if !ok {
			return m, fmt.Errorf("%s: input %q is not a field of %s", ref.File, in, m.Dataset)
		}
		if metricTypes[f.ValueType] == "" {
			return m, fmt.Errorf("%s: input %q has value type %q", ref.File, in, f.ValueType)
		}
		inputs[in] = true
	}
	for _, g := range m.Grain {
		if !inputs[g] {
			return m, fmt.Errorf("%s: grain key %q is not an input", ref.File, g)
		}
	}
	for id := range m.Fields {
		if !inputs[id] {
			delete(m.Fields, id)
		}
	}
	m.Head, m.Current, e = releaseCurrency(root, ref.StreamID, ref.ReleaseID, ref.Version, ref.ReleaseSHA, heads)
	return m, e
}

// metricDataset finds the record-mapping with the dataset's id and version through the release's proposal, which
// lists every file of the bundle with its kind, id, version and digest, and reads its result fields.
func metricDataset(root string, ref metricRef, files map[string]string, id, version string) (map[string]pinField, string, error) {
	const proposal = "payload/proposal.json"
	b, _, e := releasedFile(root, ref.StreamID, ref.ReleaseID, ref.Version, ref.ReleaseSHA, proposal, files[proposal])
	if e != nil {
		return nil, "", e
	}
	var p struct {
		Files []struct{ Path, Kind, ID, Version, SHA256 string } `json:"files"`
	}
	if e = json.Unmarshal(b, &p); e != nil {
		return nil, "", fmt.Errorf("%s: %w", proposal, e)
	}
	found, sha := "", ""
	for _, f := range p.Files {
		if f.Kind == "record-mapping" && f.ID == id && f.Version == version {
			if found != "" {
				return nil, "", fmt.Errorf("%s lists record-mapping %s %s twice", proposal, id, version)
			}
			found, sha = "payload/"+f.Path, f.SHA256
		}
	}
	if found == "" {
		return nil, "", fmt.Errorf("%s: record-mapping %s %s is not in release %s %s", ref.File, id, version, ref.ReleaseID, ref.Version)
	}
	b, _, e = releasedFile(root, ref.StreamID, ref.ReleaseID, ref.Version, ref.ReleaseSHA, found, sha)
	if e != nil {
		return nil, "", e
	}
	var rm struct {
		Kind         string `json:"kind"`
		ID           string `json:"id"`
		Version      string `json:"version"`
		ResultSchema struct {
			Fields []pinField `json:"fields"`
		} `json:"resultSchema"`
	}
	if e = json.Unmarshal(b, &rm); e != nil {
		return nil, "", fmt.Errorf("%s: %w", found, e)
	}
	if rm.Kind != "record-mapping" || rm.ID != id || rm.Version != version {
		return nil, "", fmt.Errorf("%s: %s %s %s, proposal lists record-mapping %s %s", found, rm.Kind, rm.ID, rm.Version, id, version)
	}
	fields := map[string]pinField{}
	for _, f := range rm.ResultSchema.Fields {
		fields[f.FieldID] = f
	}
	return fields, found, nil
}

func quoteIdent(s string) string { return `"` + strings.ReplaceAll(s, `"`, `""`) + `"` }

// expectedMetric is the query the approved definition alone describes, and the view it reads: the inputs with the
// types their record-mapping fields declare.
func expectedMetric(m approvedMetric) (string, View) {
	view := View{Name: metricView}
	for _, in := range m.Inputs {
		view.Columns = append(view.Columns, in+" "+metricTypes[m.Fields[in].ValueType])
	}
	var grain []string
	for _, g := range m.Grain {
		grain = append(grain, quoteIdent(g))
	}
	sql := "SELECT " + strings.Join(append(append([]string{}, grain...), "("+m.SQL+") AS "+quoteIdent(m.Name)), ", ") + " FROM " + metricView
	if len(grain) > 0 {
		sql += " GROUP BY " + strings.Join(grain, ", ")
	}
	return sql, view
}

// metricShape is a bound plan in canonical form: each part is canonical JSON, the filters and keys sorted.
type metricShape struct {
	Where   []string // filters below the aggregate, or of a query without one
	Groups  []string
	Having  []string // filters above the aggregate
	Columns []metricOutput
}

type metricOutput struct{ Name, Expr string }

type metricCol struct {
	name string
	node any
}

type metricWalk struct {
	views      map[string][]string
	bind       map[lineageSource]string
	where      []string
	groups     []string
	having     []string
	aggregated bool
}

// metricPlan reduces a bound plan of a query over views to its canonical shape. bind maps the view columns the
// approved fields are read from to those fields; any other scanned column stays a view column.
func metricPlan(plan []byte, views []View, bind map[lineageSource]string) (metricShape, error) {
	d := json.NewDecoder(bytes.NewReader(plan))
	d.UseNumber()
	var doc planObj
	if e := d.Decode(&doc); e != nil {
		return metricShape{}, e
	}
	if doc["error"] != false {
		return metricShape{}, fmt.Errorf("duckdb did not plan the query: %v", doc["error_message"])
	}
	plans := planList(doc["plans"])
	if len(plans) != 1 {
		return metricShape{}, fmt.Errorf("%d plans, one query expected", len(plans))
	}
	w := &metricWalk{views: map[string][]string{}, bind: bind}
	for _, v := range views {
		for _, c := range v.Columns {
			w.views[v.Name] = append(w.views[v.Name], strings.Fields(c)[0])
		}
	}
	root, _ := plans[0].(planObj)
	cols, e := w.node(root)
	if e != nil {
		return metricShape{}, e
	}
	s := metricShape{Where: sorted(w.where), Groups: sorted(w.groups), Having: sorted(w.having)}
	for _, c := range cols {
		s.Columns = append(s.Columns, metricOutput{c.name, canonical(c.node)})
	}
	return s, nil
}

func sorted(l []string) []string { out := append([]string{}, l...); sort.Strings(out); return out }

func canonical(node any) string { b, _ := json.Marshal(node); return string(b) }

func (w *metricWalk) node(n planObj) ([]metricCol, error) {
	if n == nil {
		return nil, errors.New("empty plan node")
	}
	typ, _ := n["type"].(string)
	if e := checkExpressions(n); e != nil {
		return nil, fmt.Errorf("%s: %w", typ, e)
	}
	var kids [][]metricCol
	for _, c := range planList(n["children"]) {
		child, _ := c.(planObj)
		cols, e := w.node(child)
		if e != nil {
			return nil, e
		}
		kids = append(kids, cols)
	}
	if typ == "LOGICAL_GET" {
		return w.get(n)
	}
	if len(kids) != 1 {
		return nil, fmt.Errorf("operator %s is outside the metric profile", typ)
	}
	in := kids[0]
	switch typ {
	case "LOGICAL_PROJECTION":
		var out []metricCol
		for _, x := range planList(n["expressions"]) {
			ex, _ := x.(planObj)
			c, e := w.expr(ex, in)
			if e != nil {
				return nil, e
			}
			alias, _ := ex["alias"].(string)
			if i, e := planIndex(ex["index"]); alias == "" && ex["expression_class"] == "BOUND_REF" && e == nil {
				alias = in[i].name
			}
			out = append(out, metricCol{alias, c})
		}
		return out, nil
	case "LOGICAL_FILTER":
		if !planEmpty(n["projection_map"]) {
			return nil, errors.New("filter with a projection map")
		}
		for _, x := range planList(n["expressions"]) {
			ex, _ := x.(planObj)
			c, e := w.expr(ex, in)
			if e != nil {
				return nil, e
			}
			if w.aggregated {
				w.having = append(w.having, canonical(c))
			} else {
				w.where = append(w.where, canonical(c))
			}
		}
		return in, nil
	case "LOGICAL_ORDER_BY":
		if !planEmpty(n["projections"]) {
			return nil, errors.New("order by with projections")
		}
		return in, nil // ordering does not change any value
	case "LOGICAL_AGGREGATE_AND_GROUP_BY":
		return w.aggregate(n, in)
	}
	return nil, fmt.Errorf("operator %s is outside the metric profile", typ)
}

func (w *metricWalk) get(n planObj) ([]metricCol, error) {
	fd, _ := n["function_data"].(planObj)
	table, _ := fd["table"].(string)
	cols, ok := w.views[table]
	if n["name"] != "seq_scan" || !ok || !planEmpty(n["children"]) {
		return nil, fmt.Errorf("scan of %v %q is not a task input", n["name"], table)
	}
	if !planEmpty(n["projection_ids"]) || !planEmpty(tableFilters(n)) {
		return nil, errors.New("scan with pushed-down projections or filters")
	}
	names, types := planList(n["names"]), planList(n["returned_types"])
	if len(names) != len(cols) || len(types) != len(cols) {
		return nil, fmt.Errorf("scan of %s has %d columns, view declares %d", table, len(names), len(cols))
	}
	var out []metricCol
	for _, x := range planList(n["column_indexes"]) {
		ci, _ := x.(planObj)
		i, e := planIndex(ci["index"])
		if e != nil || i < 0 || i >= len(cols) || !planEmpty(ci["child_indexes"]) || names[i] != cols[i] {
			return nil, fmt.Errorf("scan of %s reads a column the view does not declare", table)
		}
		leaf := planObj{"type": types[i]}
		if f, ok := w.bind[lineageSource{table, cols[i]}]; ok {
			leaf["field"] = f
		} else {
			leaf["column"] = table + "." + cols[i]
		}
		out = append(out, metricCol{cols[i], leaf})
	}
	return out, nil
}

func (w *metricWalk) aggregate(n planObj, in []metricCol) ([]metricCol, error) {
	if w.aggregated {
		return nil, errors.New("an aggregate over an aggregate is outside the metric profile")
	}
	if len(planList(n["grouping_sets"])) > 1 || !planEmpty(n["grouping_functions"]) {
		return nil, errors.New("grouping sets, ROLLUP, CUBE and GROUPING() are outside the metric profile")
	}
	var out []metricCol
	for _, g := range planList(n["groups"]) {
		ex, _ := g.(planObj)
		c, e := w.expr(ex, in)
		if e != nil {
			return nil, e
		}
		w.groups = append(w.groups, canonical(c))
		alias, _ := ex["alias"].(string)
		out = append(out, metricCol{alias, c})
	}
	for _, a := range planList(n["expressions"]) {
		ex, _ := a.(planObj)
		if ex["expression_class"] != "BOUND_AGGREGATE" || ex["order_bys"] != nil {
			return nil, errors.New("aggregate with ORDER BY is outside the metric profile")
		}
		c, e := w.expr(ex, in)
		if e != nil {
			return nil, e
		}
		out = append(out, metricCol{"", c})
	}
	w.aggregated = true
	return out, nil
}

// expr is one bound expression in canonical form over the columns of its operator's child: a reference becomes the
// expression it refers to; aliases and source positions are dropped; every other field is kept as the engine wrote it.
func (w *metricWalk) expr(ex planObj, in []metricCol) (any, error) {
	var walk func(v any) (any, error)
	walk = func(v any) (any, error) {
		switch t := v.(type) {
		case planObj:
			class, isExpr := t["expression_class"].(string)
			if isExpr && !lineageExpressions[class] {
				return nil, fmt.Errorf("expression %s is outside the metric profile", class)
			}
			if class == "BOUND_REF" {
				i, e := planIndex(t["index"])
				if e != nil || i < 0 || i >= len(in) {
					return nil, fmt.Errorf("column reference %v out of range", t["index"])
				}
				return in[i].node, nil
			}
			out := planObj{}
			for k, x := range t {
				if isExpr && (k == "alias" || k == "query_location") {
					continue
				}
				c, e := walk(x)
				if e != nil {
					return nil, e
				}
				out[k] = c
			}
			return out, nil
		case []any:
			out := make([]any, len(t))
			for i, x := range t {
				c, e := walk(x)
				if e != nil {
					return nil, e
				}
				out[i] = c
			}
			return out, nil
		}
		return v, nil
	}
	if _, ok := ex["expression_class"].(string); !ok {
		return nil, errors.New("not an expression")
	}
	return walk(ex)
}

// metricVerdict says whether a query computes the approved metric, and why not. Expression is the SHA-256 of the
// approved metric column's canonical form, the same for every query that matches.
type metricVerdict struct {
	Match       bool     `json:"match"`
	Reasons     []string `json:"reasons,omitempty"`
	ExpectedSQL string   `json:"expectedSql"`
	Expression  string   `json:"expressionSha256"`
	PlanEngine  string   `json:"planEngine"`
}

// metricBinding checks the columns a query reads the approved fields from: each binds one input, at most once, from a
// view column of the type the field declares.
func metricBinding(m approvedMetric, views []View, bind map[lineageSource]string) []string {
	declared := map[lineageSource]string{}
	for _, v := range views {
		for _, c := range v.Columns {
			f := strings.Fields(c)
			declared[lineageSource{v.Name, f[0]}] = strings.ToUpper(f[1])
		}
	}
	var reasons []string
	seen := map[string]lineageSource{}
	var srcs []lineageSource
	for s := range bind {
		srcs = append(srcs, s)
	}
	sort.Slice(srcs, func(i, j int) bool { return srcs[i].View+"."+srcs[i].Column < srcs[j].View+"."+srcs[j].Column })
	for _, s := range srcs {
		f := bind[s]
		field, ok := m.Fields[f]
		switch t, isColumn := declared[s]; {
		case !ok:
			reasons = append(reasons, fmt.Sprintf("metric.binding: %s.%s is bound to %q, not an input of the metric", s.View, s.Column, f))
		case !isColumn:
			reasons = append(reasons, fmt.Sprintf("metric.binding: %s.%s is not a column of the query's views", s.View, s.Column))
		case t != metricTypes[field.ValueType]:
			reasons = append(reasons, fmt.Sprintf("metric.input-type: %s.%s is %s, field %s is %s", s.View, s.Column, t, f, field.ValueType))
		}
		if prev, twice := seen[f]; twice {
			reasons = append(reasons, fmt.Sprintf("metric.binding: field %s is bound to %s.%s and %s.%s", f, prev.View, prev.Column, s.View, s.Column))
		}
		seen[f] = s
	}
	return reasons
}

// unboundColumns lists the view columns a canonical part reads that no approved field is bound to.
func unboundColumns(parts ...string) []string {
	found := map[string]bool{}
	var walk func(v any)
	walk = func(v any) {
		switch t := v.(type) {
		case map[string]any:
			if c, ok := t["column"].(string); ok && t["type"] != nil && len(t) == 2 {
				found[c] = true
			}
			for _, x := range t {
				walk(x)
			}
		case []any:
			for _, x := range t {
				walk(x)
			}
		}
	}
	for _, p := range parts {
		var v any
		if json.Unmarshal([]byte(p), &v) == nil {
			walk(v)
		}
	}
	var out []string
	for c := range found {
		out = append(out, c)
	}
	sort.Strings(out)
	return out
}

// compareMetric judges the query's shape against the expected one.
func compareMetric(m approvedMetric, expected, got metricShape) []string {
	column := func(s metricShape, name string) (string, bool) {
		for _, c := range s.Columns {
			if c.Name == name {
				return c.Expr, true
			}
		}
		return "", false
	}
	want, _ := column(expected, m.Name)
	var reasons []string
	have, ok := column(got, m.Name)
	if !ok {
		reasons = append(reasons, fmt.Sprintf("metric.column-missing: the query has no output column %s", m.Name))
	} else if have != want {
		reasons = append(reasons, "metric.expression-differs: "+m.Name+" is not the approved expression")
	}
	read := append(append(append([]string{have}, got.Where...), got.Groups...), got.Having...)
	for _, c := range unboundColumns(read...) {
		reasons = append(reasons, "metric.unbound-column: "+c+" is read but not bound to an approved field")
	}
	for _, p := range []struct {
		code       string
		want, have []string
	}{{"metric.where-differs", expected.Where, got.Where}, {"metric.groups-differ", expected.Groups, got.Groups},
		{"metric.having-differs", expected.Having, got.Having}} {
		if strings.Join(p.want, "\x00") != strings.Join(p.have, "\x00") {
			reasons = append(reasons, fmt.Sprintf("%s: %d expected, %d in the query", p.code, len(p.want), len(p.have)))
		}
	}
	outputs := map[string]bool{}
	for _, c := range got.Columns {
		outputs[c.Expr] = true
	}
	for _, g := range m.Grain {
		if e, _ := column(expected, g); !outputs[e] {
			reasons = append(reasons, "metric.grain-not-output: the query does not output grain key "+g)
		}
	}
	return reasons
}

// verifyMetricPlans judges a query's bound plan against the expected query's. An expected plan outside the profile is
// an error: the approved definition cannot be checked. A query outside it is a mismatch.
func verifyMetricPlans(m approvedMetric, expectedPlan, plan []byte, views []View, bind map[lineageSource]string) (metricVerdict, error) {
	sql, view := expectedMetric(m)
	v := metricVerdict{ExpectedSQL: sql, PlanEngine: duckdbPinned}
	self := map[lineageSource]string{}
	for _, in := range m.Inputs {
		self[lineageSource{metricView, in}] = in
	}
	expected, e := metricPlan(expectedPlan, []View{view}, self)
	if e != nil {
		return v, fmt.Errorf("the approved metric %s %s: %w", m.ID, m.Version, e)
	}
	// expression.sql is spliced into the expected query, so its bound plan must still be that query: no filters, the
	// grain as keys and as outputs, and the metric as the one other column.
	var outputs []string
	for _, c := range expected.Columns {
		outputs = append(outputs, c.Name)
	}
	if len(expected.Where) > 0 || len(expected.Having) > 0 || len(expected.Groups) != len(m.Grain) ||
		strings.Join(outputs, "\x00") != strings.Join(append(append([]string{}, m.Grain...), m.Name), "\x00") {
		return v, fmt.Errorf("the approved metric %s %s: expression.sql is not one expression over %s", m.ID, m.Version, metricView)
	}
	for _, c := range expected.Columns {
		if c.Name == m.Name {
			v.Expression = rawSHA([]byte(c.Expr))
		}
	}
	v.Reasons = metricBinding(m, views, bind)
	got, e := metricPlan(plan, views, bind)
	if e != nil {
		v.Reasons = append(v.Reasons, "metric.outside-profile: "+e.Error())
	} else {
		v.Reasons = append(v.Reasons, compareMetric(m, expected, got)...)
	}
	v.Match = len(v.Reasons) == 0
	return v, nil
}

// verifyMetric binds the expected query and the task's SQL with the pinned engine and judges the task's SQL.
func verifyMetric(duckdb string, m approvedMetric, w Work, bind map[lineageSource]string) (metricVerdict, error) {
	views, e := taskViews(w)
	if e != nil {
		return metricVerdict{}, e
	}
	sql, view := expectedMetric(m)
	expectedPlan, e := boundPlan(duckdb, Work{SQL: sql, Views: []View{view}, Inputs: make([]Obj, 1)})
	if e != nil {
		return metricVerdict{}, e
	}
	plan, e := boundPlan(duckdb, w)
	if e != nil {
		return metricVerdict{}, e
	}
	return verifyMetricPlans(m, expectedPlan, plan, views, bind)
}
