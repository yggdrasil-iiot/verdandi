package control

import (
	"encoding/json"
	"slices"
	"testing"
	"time"
)

func lotSchema() SourceSchema {
	pub := []string{"lot_id", "product", "state"}
	return SourceSchema{Tables: []TableSchema{{Name: "public.lot", OID: 16400, ReplIdent: "d",
		Columns: []Column{{"lot_id", 1, "bigint", true}, {"product", 2, "text", false}, {"state", 3, "text", false}},
		PK:      []string{"lot_id"}, Published: &pub}}, UnapprovedPublished: 1}
}

// edit returns a deep copy of lotSchema changed by f.
func edit(f func(t *TableSchema, s *SourceSchema)) SourceSchema {
	var s SourceSchema
	b, _ := json.Marshal(lotSchema())
	json.Unmarshal(b, &s)
	f(&s.Tables[0], &s)
	return s
}

func kinds(d []Drift) []string {
	var k []string
	for _, x := range d {
		k = append(k, x.Kind)
	}
	return k
}

func TestCompareSchema(t *testing.T) {
	if d := CompareSchema(lotSchema(), lotSchema()); len(d) != 0 {
		t.Fatal("unchanged schema drifted", d)
	}
	for name, c := range map[string]struct {
		f    func(t *TableSchema, s *SourceSchema)
		want []string
	}{
		"column added": {func(t *TableSchema, _ *SourceSchema) {
			t.Columns = append(t.Columns, Column{"probe", 4, "integer", false})
		}, []string{"column_added"}},
		"column removed": {func(t *TableSchema, _ *SourceSchema) { t.Columns = t.Columns[:2] }, []string{"column_removed"}},
		"type":           {func(t *TableSchema, _ *SourceSchema) { t.Columns[1].Type = "character varying(20)" }, []string{"column_type"}},
		"not null":       {func(t *TableSchema, _ *SourceSchema) { t.Columns[1].NotNull = true }, []string{"column_not_null"}},
		"primary key":    {func(t *TableSchema, _ *SourceSchema) { t.PK = []string{"lot_id", "product"} }, []string{"primary_key"}},
		"no primary key": {func(t *TableSchema, _ *SourceSchema) { t.PK = []string{} }, []string{"primary_key"}},
		"replica identity": {func(t *TableSchema, _ *SourceSchema) { t.ReplIdent = "f" },
			[]string{"replica_identity"}},
		"left publication": {func(t *TableSchema, _ *SourceSchema) { t.Published = nil }, []string{"publication_membership"}},
		"publication columns": {func(t *TableSchema, _ *SourceSchema) { *t.Published = (*t.Published)[:2] },
			[]string{"publication_columns"}},
		"recreated": {func(t *TableSchema, _ *SourceSchema) { t.OID++ }, []string{"table_recreated"}},
		"dropped":   {func(_ *TableSchema, s *SourceSchema) { s.Tables = nil }, []string{"table_missing"}},
		"unapproved table published": {func(_ *TableSchema, s *SourceSchema) { s.UnapprovedPublished = 2 },
			[]string{"unapproved_published_count"}},
	} {
		d := CompareSchema(lotSchema(), edit(c.f))
		if !slices.Equal(kinds(d), c.want) {
			t.Errorf("%s: drift %v, want %v", name, d, c.want)
		}
		if edit(c.f).Fingerprint() == lotSchema().Fingerprint() {
			t.Errorf("%s: fingerprint unchanged", name)
		}
	}
	// The unapproved count fences no table and carries no name.
	d := CompareSchema(lotSchema(), edit(func(_ *TableSchema, s *SourceSchema) { s.UnapprovedPublished = 2 }))
	if len(FencedTables(d)) != 0 || d[0].Table != "" || d[0].Detail != "1 -> 2" {
		t.Fatal("unapproved count named or fenced a table", d)
	}
}

func TestSinkKeyDrift(t *testing.T) {
	a := lotSchema()
	if d := SinkKeyDrift(a, map[string][]string{"public.lot": {"state", "lot_id", "product"}}); len(d) != 0 {
		t.Fatal("matching keys drifted", d)
	}
	if d := SinkKeyDrift(a, map[string][]string{"public.other": {"x"}}); len(d) != 0 {
		t.Fatal("unapproved table compared", d)
	}
	d := SinkKeyDrift(a, map[string][]string{"public.lot": {"lot_id", "product", "probe", "state"}})
	if !slices.Equal(kinds(d), []string{"sink_keys"}) || !slices.Equal(FencedTables(d), []string{"public.lot"}) {
		t.Fatal("added key not fenced", d)
	}
}

func TestSchemaDriftAuditedOnChangeOnly(t *testing.T) {
	c := streaming(t)
	c.UpdateCapture(healthyCapture())
	start := c.seq
	at := time.Now()
	drift := []Drift{{"public.lot", "column_added", "probe"}}
	c.UpdateSchema(SchemaCheck{At: at, ApprovalVersion: 1})
	c.UpdateSchema(SchemaCheck{At: at, ApprovalVersion: 1, Drift: drift, Fenced: []string{"public.lot"}})
	c.UpdateSchema(SchemaCheck{At: at, ApprovalVersion: 1, Drift: drift, Fenced: []string{"public.lot"}})
	c.UpdateSchema(SchemaCheck{At: at, Error: "source: timeout"}) // unreadable: keeps the last known drift
	if !slices.Equal(c.Schema.Drift, drift) || !slices.Equal(c.Schema.Fenced, []string{"public.lot"}) {
		t.Fatal("failed check dropped the drift", c.Schema)
	}
	c.UpdateSchema(SchemaCheck{At: at, ApprovalVersion: 2})
	if got := c.seq - start; got != 2 {
		t.Fatalf("%d audit entries, want 2 (drift appeared, drift cleared)", got)
	}
	if v := c.captureVerdict(time.Now()); v != "" {
		t.Fatal("schema drift changed the capture verdict", v)
	}
	if c.Status()["schema_state"] == nil {
		t.Fatal("status has no schema state")
	}
}
