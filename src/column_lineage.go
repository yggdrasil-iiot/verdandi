package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// Output column lineage of a task's SQL, read from DuckDB's own bound plan (json_serialize_plan with
// optimize := false), so aliases, CTEs, star expansion and casts are resolved by the engine that runs the task.
// The plan is bound over empty tables declared like the task's views, because plans that read CSV files do not
// serialize. The plan JSON has no stability guarantee, so the engine is pinned (duckdbPinned, which
// config/native-dependencies.json also records) and testdata/duckdb-plans holds golden plans of that engine.
//
// Only the operators and expression classes handled below are analysed; anything else, anywhere in the plan,
// leaves the whole query without column lineage. A column read straight from an input is IDENTITY, an expression
// over inputs is TRANSFORMATION, an aggregate is AGGREGATION (OpenLineage ColumnLineageDatasetFacet 1-2-0
// subtypes). Filters, join conditions, grouping keys and sort keys affect the whole result and are reported once
// for the dataset as INDIRECT. Conditions that choose the values of one column only, an aggregate's FILTER and a
// CASE's WHEN, are INDIRECT FILTER and CONDITIONAL on that column.

const duckdbPinned = "v1.5.6 (Variegata) 069cc9f9b5"

const lineageDerivation = "duckdb-bound-plan"

type lineageSource struct{ View, Column string }

// lineageColumn is one output column: the inputs its values are computed from, with the strongest subtype, and
// the inputs of conditions that choose which values it takes.
type lineageColumn struct {
	Name     string
	Direct   map[lineageSource]string
	Indirect map[lineageSource]map[string]bool
}

type queryLineage struct {
	Columns  []lineageColumn
	Indirect map[lineageSource]map[string]bool
}

var subtypeRank = map[string]int{"IDENTITY": 0, "TRANSFORMATION": 1, "AGGREGATION": 2}

var lineageExpressions = map[string]bool{"BOUND_REF": true, "BOUND_CONSTANT": true, "BOUND_CAST": true, "BOUND_FUNCTION": true,
	"BOUND_OPERATOR": true, "BOUND_COMPARISON": true, "BOUND_CONJUNCTION": true, "BOUND_BETWEEN": true, "BOUND_AGGREGATE": true,
	"BOUND_CASE": true}

var lineageJoins = map[string]bool{"INNER": true, "LEFT": true, "RIGHT": true, "FULL": true, "SEMI": true, "ANTI": true}

type planObj = map[string]any

func planList(v any) []any { l, _ := v.([]any); return l }

func tableFilters(n planObj) any {
	f, ok := n["table_filters"].(planObj)
	if !ok {
		return n["table_filters"]
	}
	return f["filters"]
}

// planEmpty is true for an absent field or an empty list; any other value is something the walk does not know.
func planEmpty(v any) bool {
	l, ok := v.([]any)
	return v == nil || ok && len(l) == 0
}

func planIndex(v any) (int, error) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, fmt.Errorf("index %v is not a number", v)
	}
	i, e := strconv.Atoi(n.String())
	return i, e
}

// taskViews lists the names and columns the task's SQL sees, as runWorker declares them.
func taskViews(w Work) ([]View, error) {
	if len(w.Views) == 0 {
		v := func(n string) View { return View{n, []string{"id BIGINT", "v BIGINT", "pad VARCHAR"}} }
		return []View{v("L"), v("R")}[:min(2, len(w.Inputs))], nil
	}
	if len(w.Views) != len(w.Inputs) {
		return nil, fmt.Errorf("%d views for %d inputs", len(w.Views), len(w.Inputs))
	}
	for _, v := range w.Views {
		if !v.valid() {
			return nil, fmt.Errorf("view %q is not valid", v.Name)
		}
	}
	return w.Views, nil
}

// duckdbPath is the engine next to the executable, as runWorker uses it, unless VERDANDI_DUCKDB names another.
func duckdbPath() string {
	if p := os.Getenv("VERDANDI_DUCKDB"); p != "" {
		return p
	}
	exe, _ := os.Executable()
	return filepath.Join(filepath.Dir(exe), "duckdb.exe")
}

// boundPlan asks the pinned DuckDB for the unoptimized bound plan of a task's SQL.
func boundPlan(duckdb string, w Work) ([]byte, error) {
	return pinnedQuery(duckdb, w, "SELECT json_serialize_plan("+q(w.SQL)+", optimize := false);")
}

// pinnedQuery runs one statement in the pinned DuckDB over empty tables declared like the task's views.
func pinnedQuery(duckdb string, w Work, stmt string) ([]byte, error) {
	version, e := exec.Command(duckdb, "-version").Output()
	if e != nil {
		return nil, fmt.Errorf("duckdb: %w", e)
	}
	if v := strings.TrimSpace(string(version)); v != duckdbPinned {
		return nil, fmt.Errorf("duckdb is %s, plans are read for %s", v, duckdbPinned)
	}
	views, e := taskViews(w)
	if e != nil {
		return nil, e
	}
	var script strings.Builder
	for _, v := range views {
		cols := []string{}
		for _, c := range v.Columns {
			f := strings.Fields(c)
			cols = append(cols, f[0]+" "+f[1])
		}
		script.WriteString("CREATE TABLE " + v.Name + "(" + strings.Join(cols, ", ") + ");\n")
	}
	script.WriteString(stmt + "\n")
	// -safe: the task's SQL reaches the script text (DESCRIBE), so dot commands and file access are refused.
	cmd := exec.Command(duckdb, "-safe", "-batch", "-list", "-noheader", ":memory:")
	cmd.Stdin = strings.NewReader(script.String())
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, e := cmd.Output()
	if e != nil {
		return nil, fmt.Errorf("duckdb: %v %s", e, strings.TrimSpace(stderr.String()))
	}
	return bytes.TrimSpace(out), nil
}

// planLineage walks a bound plan of a query over views.
func planLineage(plan []byte, views []View) (queryLineage, error) {
	d := json.NewDecoder(bytes.NewReader(plan))
	d.UseNumber()
	var doc planObj
	if e := d.Decode(&doc); e != nil {
		return queryLineage{}, e
	}
	if doc["error"] != false {
		return queryLineage{}, fmt.Errorf("duckdb did not plan the query: %v", doc["error_message"])
	}
	plans := planList(doc["plans"])
	if len(plans) != 1 {
		return queryLineage{}, fmt.Errorf("%d plans, one query expected", len(plans))
	}
	known := map[string][]string{}
	for _, v := range views {
		for _, c := range v.Columns {
			known[v.Name] = append(known[v.Name], strings.Fields(c)[0])
		}
	}
	w := &planWalk{views: known, ctes: map[string][]lineageColumn{}, indirect: map[lineageSource]map[string]bool{}}
	root, _ := plans[0].(planObj)
	cols, e := w.node(root)
	if e != nil {
		return queryLineage{}, e
	}
	seen := map[string]bool{}
	for _, c := range cols {
		if c.Name == "" {
			return queryLineage{}, errors.New("an output column has no name; give every computed column an alias")
		}
		if seen[c.Name] {
			return queryLineage{}, fmt.Errorf("output column %s appears twice", c.Name)
		}
		seen[c.Name] = true
	}
	return queryLineage{cols, w.indirect}, nil
}

type planWalk struct {
	views    map[string][]string
	ctes     map[string][]lineageColumn
	indirect map[lineageSource]map[string]bool
}

// addIndirect records every input of c, read for its values or its conditions, as affecting the whole result.
func (w *planWalk) addIndirect(c lineageColumn, subtype string) {
	markIndirect(w.indirect, keys(c.Direct), subtype)
	markIndirect(w.indirect, keys(c.Indirect), subtype)
}

func keys[V any](m map[lineageSource]V) map[lineageSource]bool {
	out := map[lineageSource]bool{}
	for s := range m {
		out[s] = true
	}
	return out
}

func markIndirect(into map[lineageSource]map[string]bool, sources map[lineageSource]bool, subtype string) {
	for s := range sources {
		if into[s] == nil {
			into[s] = map[string]bool{}
		}
		into[s][subtype] = true
	}
}

// mergeIndirect adds the conditional inputs of from to into, allocating into when it is nil.
func mergeIndirect(into, from map[lineageSource]map[string]bool) map[lineageSource]map[string]bool {
	if into == nil {
		into = map[lineageSource]map[string]bool{}
	}
	for s, subs := range from {
		for t := range subs {
			markIndirect(into, map[lineageSource]bool{s: true}, t)
		}
	}
	return into
}

// emptyNil keeps a column without conditional inputs at a nil map, as a scanned column has.
func emptyNil(m map[lineageSource]map[string]bool) map[lineageSource]map[string]bool {
	if len(m) == 0 {
		return nil
	}
	return m
}

// checkExpressions refuses a node whose own fields hold an expression class the walk does not analyse.
func checkExpressions(v any) error {
	switch t := v.(type) {
	case planObj:
		if c, ok := t["expression_class"].(string); ok && !lineageExpressions[c] {
			return fmt.Errorf("expression %s is not analysed", c)
		}
		for k, x := range t {
			if k == "children" {
				if _, isExpr := t["expression_class"]; !isExpr {
					continue
				}
			}
			if e := checkExpressions(x); e != nil {
				return e
			}
		}
	case []any:
		for _, x := range t {
			if e := checkExpressions(x); e != nil {
				return e
			}
		}
	}
	return nil
}

func (w *planWalk) children(n planObj) ([][]lineageColumn, error) {
	var out [][]lineageColumn
	for _, c := range planList(n["children"]) {
		child, _ := c.(planObj)
		cols, e := w.node(child)
		if e != nil {
			return nil, e
		}
		out = append(out, cols)
	}
	return out, nil
}

func (w *planWalk) node(n planObj) ([]lineageColumn, error) {
	if n == nil {
		return nil, errors.New("empty plan node")
	}
	typ, _ := n["type"].(string)
	if e := checkExpressions(n); e != nil {
		return nil, fmt.Errorf("%s: %w", typ, e)
	}
	if typ == "LOGICAL_MATERIALIZED_CTE" {
		kids := planList(n["children"])
		if len(kids) != 2 {
			return nil, errors.New("CTE without definition and query")
		}
		def, _ := kids[0].(planObj)
		cols, e := w.node(def)
		if e != nil {
			return nil, e
		}
		w.ctes[fmt.Sprint(n["table_index"])] = cols
		query, _ := kids[1].(planObj)
		return w.node(query)
	}
	kids, e := w.children(n)
	if e != nil {
		return nil, e
	}
	one := func() ([]lineageColumn, error) {
		if len(kids) != 1 {
			return nil, fmt.Errorf("%s with %d children", typ, len(kids))
		}
		return kids[0], nil
	}
	switch typ {
	case "LOGICAL_GET":
		return w.get(n)
	case "LOGICAL_CTE_REF":
		cols, ok := w.ctes[fmt.Sprint(n["cte_index"])]
		if !ok {
			return nil, fmt.Errorf("CTE %v is not defined", n["cte_index"])
		}
		names := planList(n["bound_columns"])
		if len(names) != len(cols) {
			return nil, errors.New("CTE reference does not match its definition")
		}
		out := make([]lineageColumn, len(cols))
		for i, c := range cols {
			out[i] = lineageColumn{fmt.Sprint(names[i]), c.Direct, c.Indirect}
		}
		return out, nil
	case "LOGICAL_PROJECTION":
		in, e := one()
		if e != nil {
			return nil, e
		}
		var out []lineageColumn
		for _, x := range planList(n["expressions"]) {
			ex, _ := x.(planObj)
			d, e := exprSources(ex, in)
			if e != nil {
				return nil, e
			}
			alias, _ := ex["alias"].(string)
			if i, e := planIndex(ex["index"]); alias == "" && ex["expression_class"] == "BOUND_REF" && e == nil {
				alias = in[i].Name // a reference without alias keeps its column's name, as when hidden sort keys are dropped
			}
			d.Name = alias
			out = append(out, d)
		}
		return out, nil
	case "LOGICAL_FILTER":
		in, e := one()
		if e != nil {
			return nil, e
		}
		if !planEmpty(n["projection_map"]) {
			return nil, errors.New("filter with a projection map")
		}
		for _, x := range planList(n["expressions"]) {
			ex, _ := x.(planObj)
			d, e := exprSources(ex, in)
			if e != nil {
				return nil, e
			}
			w.addIndirect(d, "FILTER")
		}
		return in, nil
	case "LOGICAL_ORDER_BY":
		in, e := one()
		if e != nil {
			return nil, e
		}
		if !planEmpty(n["projections"]) {
			return nil, errors.New("order by with projections")
		}
		for _, o := range planList(n["orders"]) {
			ex, _ := o.(planObj)["expression"].(planObj)
			d, e := exprSources(ex, in)
			if e != nil {
				return nil, e
			}
			w.addIndirect(d, "SORT")
		}
		return in, nil
	case "LOGICAL_LIMIT", "LOGICAL_DISTINCT":
		return one()
	case "LOGICAL_CROSS_PRODUCT":
		if len(kids) != 2 {
			return nil, errors.New("cross product without two sides")
		}
		return append(append([]lineageColumn{}, kids[0]...), kids[1]...), nil
	case "LOGICAL_COMPARISON_JOIN":
		return w.join(n, kids)
	case "LOGICAL_AGGREGATE_AND_GROUP_BY":
		return w.aggregate(n, kids)
	case "LOGICAL_UNION":
		if len(kids) != 2 || len(kids[0]) != len(kids[1]) {
			return nil, errors.New("union sides differ")
		}
		out := make([]lineageColumn, len(kids[0]))
		for i := range out {
			out[i] = lineageColumn{kids[0][i].Name, mergeSources(kids[0][i].Direct, kids[1][i].Direct, ""),
				emptyNil(mergeIndirect(mergeIndirect(nil, kids[0][i].Indirect), kids[1][i].Indirect))}
		}
		return out, nil
	}
	return nil, fmt.Errorf("operator %s is not analysed", typ)
}

func (w *planWalk) get(n planObj) ([]lineageColumn, error) {
	fd, _ := n["function_data"].(planObj)
	table, _ := fd["table"].(string)
	cols, ok := w.views[table]
	if n["name"] != "seq_scan" || !ok {
		return nil, fmt.Errorf("scan of %v %q is not a task input", n["name"], table)
	}
	if !planEmpty(n["projection_ids"]) || !planEmpty(tableFilters(n)) {
		return nil, errors.New("scan with pushed-down projections or filters")
	}
	names := planList(n["names"])
	if len(names) != len(cols) {
		return nil, fmt.Errorf("scan of %s has %d columns, view declares %d", table, len(names), len(cols))
	}
	var out []lineageColumn
	for _, x := range planList(n["column_indexes"]) {
		ci, _ := x.(planObj)
		i, e := planIndex(ci["index"])
		if e != nil || i < 0 || i >= len(cols) || !planEmpty(ci["child_indexes"]) || names[i] != cols[i] {
			return nil, fmt.Errorf("scan of %s reads a column the view does not declare", table)
		}
		out = append(out, lineageColumn{Name: cols[i], Direct: map[lineageSource]string{{table, cols[i]}: "IDENTITY"}})
	}
	return out, nil
}

func (w *planWalk) join(n planObj, kids [][]lineageColumn) ([]lineageColumn, error) {
	jt, _ := n["join_type"].(string)
	if len(kids) != 2 || !lineageJoins[jt] {
		return nil, fmt.Errorf("join %s is not analysed", jt)
	}
	if !planEmpty(n["left_projection_map"]) || !planEmpty(n["right_projection_map"]) || !planEmpty(n["duplicate_eliminated_columns"]) ||
		n["predicate"] != nil || n["delim_flipped"] != false {
		return nil, errors.New("join with projection maps, a residual predicate or duplicate elimination")
	}
	for _, c := range planList(n["conditions"]) {
		cond, _ := c.(planObj)
		l, _ := cond["left"].(planObj)
		r, _ := cond["right"].(planObj)
		dl, e := exprSources(l, kids[0])
		if e != nil {
			return nil, e
		}
		dr, e := exprSources(r, kids[1])
		if e != nil {
			return nil, e
		}
		w.addIndirect(dl, "JOIN")
		w.addIndirect(dr, "JOIN")
	}
	if jt == "SEMI" || jt == "ANTI" {
		return kids[0], nil
	}
	return append(append([]lineageColumn{}, kids[0]...), kids[1]...), nil
}

func (w *planWalk) aggregate(n planObj, kids [][]lineageColumn) ([]lineageColumn, error) {
	if len(kids) != 1 || len(planList(n["grouping_sets"])) > 1 || !planEmpty(n["grouping_functions"]) {
		return nil, errors.New("grouping sets, ROLLUP, CUBE and GROUPING() are not analysed")
	}
	var out []lineageColumn
	for _, g := range planList(n["groups"]) {
		ex, _ := g.(planObj)
		d, e := exprSources(ex, kids[0])
		if e != nil {
			return nil, e
		}
		w.addIndirect(d, "GROUP_BY")
		d.Name, _ = ex["alias"].(string)
		out = append(out, d)
	}
	for _, a := range planList(n["expressions"]) {
		ex, _ := a.(planObj)
		if ex["expression_class"] != "BOUND_AGGREGATE" || ex["order_bys"] != nil {
			return nil, errors.New("aggregate with ORDER BY is not analysed")
		}
		d, e := exprSources(ex, kids[0])
		if e != nil {
			return nil, e
		}
		out = append(out, d)
	}
	return out, nil
}

// merge joins two column sources, raising every subtype to at least floor ("" keeps them).
func mergeSources(a, b map[lineageSource]string, floor string) map[lineageSource]string {
	out := map[lineageSource]string{}
	for _, m := range []map[lineageSource]string{a, b} {
		for s, t := range m {
			if subtypeRank[floor] > subtypeRank[t] {
				t = floor
			}
			if cur, ok := out[s]; !ok || subtypeRank[t] > subtypeRank[cur] {
				out[s] = t
			}
		}
	}
	return out
}

// exprSources gives the inputs of one bound expression over the columns of its operator's children. The inputs of
// an aggregate's FILTER and of a CASE's WHEN conditions are not values of the expression: they are its INDIRECT
// FILTER and CONDITIONAL inputs.
func exprSources(ex planObj, in []lineageColumn) (lineageColumn, error) {
	class, _ := ex["expression_class"].(string)
	switch class {
	case "BOUND_REF":
		i, e := planIndex(ex["index"])
		if e != nil || i < 0 || i >= len(in) {
			return lineageColumn{}, fmt.Errorf("column reference %v out of range", ex["index"])
		}
		return lineageColumn{Direct: mergeSources(in[i].Direct, nil, ""), Indirect: emptyNil(mergeIndirect(nil, in[i].Indirect))}, nil
	case "BOUND_CONSTANT":
		return lineageColumn{Direct: map[lineageSource]string{}}, nil
	case "":
		return lineageColumn{}, errors.New("not an expression")
	}
	if !lineageExpressions[class] {
		return lineageColumn{}, fmt.Errorf("expression %s is not analysed", class)
	}
	floor := "TRANSFORMATION"
	if class == "BOUND_AGGREGATE" {
		floor = "AGGREGATION"
	}
	out := lineageColumn{Direct: map[lineageSource]string{}}
	var walk func(v any, condition string) error
	walk = func(v any, condition string) error {
		switch t := v.(type) {
		case planObj:
			if _, ok := t["expression_class"]; ok {
				d, e := exprSources(t, in)
				if e != nil {
					return e
				}
				out.Indirect = mergeIndirect(out.Indirect, d.Indirect)
				if condition != "" {
					markIndirect(out.Indirect, keys(d.Direct), condition)
				} else {
					out.Direct = mergeSources(out.Direct, d.Direct, floor)
				}
				return nil
			}
			for k, x := range t {
				c := condition
				if class == "BOUND_CASE" && k == "when_expr" {
					c = "CONDITIONAL"
				}
				if e := walk(x, c); e != nil {
					return e
				}
			}
		case []any:
			for _, x := range t {
				if e := walk(x, condition); e != nil {
					return e
				}
			}
		}
		return nil
	}
	for k, v := range ex {
		condition := ""
		if class == "BOUND_AGGREGATE" && k == "filter" {
			condition = "FILTER"
		}
		if k != "return_type" && k != "arguments" && k != "original_arguments" {
			if e := walk(v, condition); e != nil {
				return lineageColumn{}, e
			}
		}
	}
	out.Indirect = emptyNil(out.Indirect)
	return out, nil
}

// taskLineage computes the column lineage of a task's SQL with the pinned engine.
func taskLineage(duckdb string, w Work) (queryLineage, error) {
	views, e := taskViews(w)
	if e != nil {
		return queryLineage{}, e
	}
	plan, e := boundPlan(duckdb, w)
	if e != nil {
		return queryLineage{}, e
	}
	return planLineage(plan, views)
}

// columnLineageFacet renders a query's lineage as ColumnLineageDatasetFacet fields: views become the input files
// they read, in the order of the task's inputs.
func columnLineageFacet(l queryLineage, views []View, inputs []Obj) map[string]any {
	paths := map[string]string{}
	for i, v := range views {
		paths[v.Name] = olFile(inputs[i].Path)
	}
	type field struct {
		src lineageSource
		ts  [][2]string // type, subtype
	}
	render := func(fs []field) []map[string]any {
		sort.Slice(fs, func(i, j int) bool {
			a, b := fs[i].src, fs[j].src
			return paths[a.View]+"\x00"+a.Column < paths[b.View]+"\x00"+b.Column
		})
		out := []map[string]any{}
		for _, f := range fs {
			sort.Slice(f.ts, func(i, j int) bool { return f.ts[i][0]+"\x00"+f.ts[i][1] < f.ts[j][0]+"\x00"+f.ts[j][1] })
			ts := []map[string]any{}
			for _, t := range f.ts {
				ts = append(ts, map[string]any{"type": t[0], "subtype": t[1]})
			}
			out = append(out, map[string]any{"namespace": olFileSpace, "name": paths[f.src.View], "field": f.src.Column, "transformations": ts})
		}
		return out
	}
	fields := map[string]any{}
	for _, c := range l.Columns {
		bySource := map[lineageSource]*field{}
		at := func(s lineageSource) *field {
			if bySource[s] == nil {
				bySource[s] = &field{src: s}
			}
			return bySource[s]
		}
		for s, t := range c.Direct {
			at(s).ts = append(at(s).ts, [2]string{"DIRECT", t})
		}
		for s, subs := range c.Indirect {
			for t := range subs {
				at(s).ts = append(at(s).ts, [2]string{"INDIRECT", t})
			}
		}
		var fs []field
		for _, f := range bySource {
			fs = append(fs, *f)
		}
		fields[c.Name] = map[string]any{"inputFields": render(fs)}
	}
	var ds []field
	for s, subs := range l.Indirect {
		f := field{src: s}
		for t := range subs {
			f.ts = append(f.ts, [2]string{"INDIRECT", t})
		}
		ds = append(ds, f)
	}
	return map[string]any{"fields": fields, "dataset": render(ds)}
}
