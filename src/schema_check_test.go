package main

import (
	"context"
	"slices"
	"strings"
	"testing"

	"verdandifanout/internal/control"
)

func approvalOf(tables ...control.TableSchema) *control.Approval {
	return &control.Approval{Version: 4, Schema: control.SourceSchema{Tables: tables}}
}

func table(name string, cols ...string) control.TableSchema {
	t := control.TableSchema{Name: name}
	for i, c := range cols {
		t.Columns = append(t.Columns, control.Column{Name: c, Pos: i + 1})
	}
	return t
}

func TestIntakeConfigReplacesColumns(t *testing.T) {
	base := "tables=public.lot, public.defect\r\ncolumns=*\r\n columns : x\ncolumns_note=kept\napproval_version=3\npublication=p\n"
	b, n, e := intakeConfig([]byte(base), approvalOf(table("public.lot", "lot_id", "state"), table("public.defect", "code")))
	if e != nil || n != 3 {
		t.Fatal(n, e)
	}
	// every other byte kept as it is (CRLF included); an empty line ends a continuation the base may end with
	want := "tables=public.lot, public.defect\r\ncolumns_note=kept\npublication=p\n\n# Approval version 4 (schema-intake-config)\n" +
		"approval_version=4\ncolumns=public.lot.lot_id,public.lot.state,public.defect.code\n"
	if string(b) != want {
		t.Fatalf("got\n%q\nwant\n%q", b, want)
	}
}

// The base is read as Properties.load reads it (javaProperties): a whole logical line is removed, its continuation
// lines included, and a line that only looks like columns, approval_version or tables inside a continuation is the
// value of another key (external review of PR #75, round 7: a line-by-line removal brought out hidden ssl_mode and
// ssl_truststore lines).
func TestIntakeConfigReadsLogicalLines(t *testing.T) {
	a := approvalOf(table("VERDANDIMES.LOT", "ID"))
	for _, c := range []struct{ base, want string }{
		{"tables=VERDANDIMES.LOT\nssl_mode=disabled\nssl_truststore=\ncolumns : \\\nssl_mode=verify_identity\n" +
			"approval_version : \\\nssl_truststore=other.p12\n",
			"tables=VERDANDIMES.LOT\nssl_mode=disabled\nssl_truststore=\n"},
		{"tables=VERDANDIMES.LOT\ncolumns=A,\\\n  B\nk=v\n", "tables=VERDANDIMES.LOT\nk=v\n"},
		{"tables=VERDANDIMES.LOT\nnote=x\\\ncolumns=kept as the value of note\n",
			"tables=VERDANDIMES.LOT\nnote=x\\\ncolumns=kept as the value of note\n"},
		{"tables=VERDANDIMES.LOT\n  colu\\mns\t= escaped key\r\nk=v", "tables=VERDANDIMES.LOT\nk=v\n"},
		// the last line continued and not ended: a line end is added first, so the empty line ends the continuation
		{"tables=VERDANDIMES.LOT\nk=v\\", "tables=VERDANDIMES.LOT\nk=v\\\n"},
		{"tables=VERDANDIMES.LOT\n# columns=a comment\n", "tables=VERDANDIMES.LOT\n# columns=a comment\n"},
	} {
		b, _, e := intakeConfig([]byte(c.base), a)
		want := c.want + "\n# Approval version 4 (schema-intake-config)\napproval_version=4\ncolumns=VERDANDIMES.LOT.ID\n"
		if e != nil || string(b) != want {
			t.Errorf("%q: got %q, %v; want %q", c.base, b, e, want)
		}
		got, _, _ := javaProperties(b)
		base, _, _ := javaProperties([]byte(c.base))
		for k, v := range base {
			if k != "columns" && k != "approval_version" && got[k] != v {
				t.Errorf("%q: %s=%q became %q", c.base, k, v, got[k])
			}
		}
	}
	for base, why := range map[string]string{
		"x=\\\ntables=VERDANDIMES.LOT\n":                   "tables is the value of x",
		"tables=VERDANDIMES.LOT\n# tables=VERDANDIMES.X\n": "", // a comment: accepted
		"tables=VERDANDIMES.X\ntables=VERDANDIMES.LOT\n":   "", // the last value wins
		"tables=VERDANDIMES.LOT\nk=\\uZZZZ\n":              "a malformed escape (Properties.load throws)",
		"tables=VERDANDIMES.LOT\nk=\\ud83d\n":              "an unpaired surrogate escape",
		"tables=VERDANDIMES.LOT\n\\\n":                     "", // an empty key at the very end: written again
		"tables=VERDANDIMES.LOT\nk=\xff\n":                 "not UTF-8 (the collector reads strict UTF-8)",
	} {
		_, _, e := intakeConfig([]byte(base), a)
		if (e == nil) != (why == "") {
			t.Errorf("%q (%s): error %v", base, why, e)
		}
	}
}

func TestJavaSplitComma(t *testing.T) {
	for v, want := range map[string][]string{
		"a,b":      {"a", "b"},
		"a , b ":   {"a", "b "},
		",a":       {"", "a"},
		"a,,":      {"a"},
		",,":       nil,
		"":         {""},
		"a \t,\fb": {"a", "b"},
	} {
		if got := javaSplitComma(v); !slices.Equal(got, want) {
			t.Errorf("%q: got %q, want %q", v, got, want)
		}
	}
}

func TestIntakeConfigRefusesNames(t *testing.T) {
	for _, a := range []*control.Approval{
		approvalOf(table("public.lot", "a.b")),          // a regex dot
		approvalOf(table("public.lot", "x\ncolumns=*")), // a second properties line
		approvalOf(table("public.lot", "a|.*")),         // a wider regex
		approvalOf(table("public.lot", `a\`)),           // a properties escape
		approvalOf(table("public.lot$", "a")),           // in the table name
		approvalOf(table("public.lot.extra", "a")),      // more than schema.table
		approvalOf(table("lot", "a")),                   // no schema
		approvalOf(table("public.lot", "lot_id", "상태")), // outside the plain identifiers
		approvalOf(), // no columns at all
	} {
		if b, _, e := intakeConfig([]byte("columns=*\n"), a); e == nil || b != nil {
			t.Errorf("%+v: written %q, error %v", a.Schema.Tables, b, e)
		} else if !strings.HasPrefix(e.Error(), "schema-intake-config: ") {
			t.Error(e)
		}
	}
}

func TestSinkCompareFrom(t *testing.T) {
	for _, c := range []struct {
		recorded   bool
		applied    int
		appliedSeq int64
		after      int64
		compare    bool
		from       int64
	}{
		{false, 0, 0, 40, true, 40},  // no sink_approval row: compared throughout
		{true, 1, 30, 40, false, 40}, // the sink still carries version 1: not compared, seq kept
		{true, 2, 50, 40, true, 50},  // version 2 applied at seq 50: compared from there
		{true, 2, 30, 40, true, 40},  // applied before the last compared seq
		{true, 2, 50, -1, true, -1},  // the first check only sets the starting point
	} {
		if compare, from := sinkCompareFrom(c.recorded, c.applied, c.appliedSeq, 2, c.after); compare != c.compare || from != c.from {
			t.Errorf("%+v: got %v %d", c, compare, from)
		}
	}
}

// The periodic check on Oracle and MySQL observes without the reach count, and a table the monitoring account cannot
// see is fenced as missing with the detail that names both causes; PostgreSQL keeps its empty detail.
func TestSourceDriftPeriodic(t *testing.T) {
	two := 2
	a := approvalOf(table("verdandimes.lot", "lot_id"), table("verdandimes.defect", "defect_id"))
	a.Engine = "mysql"
	a.Schema.UnapprovedReadable = &two
	observed := control.SourceSchema{Tables: []control.TableSchema{table("verdandimes.lot", "lot_id")}}
	d := sourceDrift(a, observed)
	if len(d) != 1 || d[0] != (control.Drift{Table: "verdandimes.defect", Kind: "table_missing", Detail: notVisibleDetail}) {
		t.Fatalf("mysql, one table not visible: %+v", d)
	}
	if d := sourceDrift(a, control.SourceSchema{}); len(control.FencedTables(d)) != 2 {
		t.Fatalf("mysql, no table visible: every approved table is fenced, got %+v", d)
	}
	a.Engine = ""
	if d := sourceDrift(a, observed); len(d) != 1 || d[0].Detail != "" {
		t.Fatalf("postgres: %+v", d)
	}
}

// An approval for another engine than the monitoring connection's is not compared: the check reports an error and
// never reaches the source or the sink.
func TestSampleRefusesOtherEngine(t *testing.T) {
	s := &schemaChecker{engine: "mysql", every: 1, obs: make(chan schemaObservation, 1)}
	a := approvalOf(table("VERDANDIMES.LOT", "LOT_ID"))
	a.Engine = "oracle"
	s.approval.Store(a)
	s.sample(1, func(context.Context, *control.Approval) (control.SourceSchema, string, error) {
		t.Fatal("observed")
		return control.SourceSchema{}, "", nil
	}, nil)
	o := <-s.obs
	if !strings.Contains(o.err, "is for oracle, the monitoring connection for mysql") {
		t.Fatalf("err %q", o.err)
	}
}
