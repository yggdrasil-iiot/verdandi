package control

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"time"
)

// Schema list and drift check (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4, V1). The approval scope
// is a version of the approved tables as observed when the owner approved them; each check observes the same
// fields again through the monitoring account and compares. Only the approved tables are named: the source's
// other tables in the publication are counted, never named, here or in the catalog.

// Column is one column of an approved table: name, position, type (format_type) and NOT NULL.
type Column struct {
	Name    string `json:"name"`
	Pos     int    `json:"pos"`
	Type    string `json:"type"`
	NotNull bool   `json:"not_null"`
}

// TableSchema is the observed shape of one approved table. OID tells a table recreated under the same name
// apart. Published is nil when the table is not in the publication, else its published columns.
type TableSchema struct {
	Name      string    `json:"name"`
	OID       int64     `json:"oid"`
	ReplIdent string    `json:"replica_identity"`
	Columns   []Column  `json:"columns"`
	PK        []string  `json:"pk"`
	Published *[]string `json:"published"`
}

// SourceSchema is one observation: the approved tables found on the source, sorted by name, and the number
// of other tables in the publication. A source without a publication (Oracle, MySQL) leaves UnapprovedPublished 0
// and Published nil, and counts in UnapprovedReadable the other non-system tables the observing account can read;
// the field is omitted for PostgreSQL, so PostgreSQL fingerprints are unchanged.
type SourceSchema struct {
	Tables              []TableSchema `json:"tables"`
	UnapprovedPublished int           `json:"unapproved_published"`
	UnapprovedReadable  *int          `json:"unapproved_readable,omitempty"`
}

// Approval is one version of the approval scope. Engine (postgres, oracle, mysql) and Source (host:port/database,
// no credentials) say where the tables were observed; approvals recorded before they existed have neither and are
// PostgreSQL approvals.
type Approval struct {
	Version     int          `json:"version"`
	Approver    string       `json:"approver"`
	ApprovedUTC int64        `json:"approved_utc"`
	Publication string       `json:"publication"`
	Engine      string       `json:"engine,omitempty"`
	Source      string       `json:"source,omitempty"`
	Schema      SourceSchema `json:"schema"`
}

// EngineName is Engine, or postgres for an approval recorded without one.
func (a Approval) EngineName() string {
	if a.Engine == "" {
		return "postgres"
	}
	return a.Engine
}

// ColumnNames lists, per approved table, its column names in position order.
func (a Approval) ColumnNames() map[string][]string {
	m := map[string][]string{}
	for _, t := range a.Schema.Tables {
		for _, c := range t.Columns {
			m[t.Name] = append(m[t.Name], c.Name)
		}
	}
	return m
}

// Names lists the approved tables.
func (a Approval) Names() []string {
	var n []string
	for _, t := range a.Schema.Tables {
		n = append(n, t.Name)
	}
	return n
}

// Fingerprint is the SHA-256 of the fields in a fixed order (tables by name, columns by position).
func (s SourceSchema) Fingerprint() string {
	b, _ := json.Marshal(s)
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// Drift is one difference from the approval scope. Table is "" for a change of the unapproved count, which
// names no table and fences none.
type Drift struct {
	Table  string `json:"table"`
	Kind   string `json:"kind"`
	Detail string `json:"detail"`
}

func columnsByName(cs []Column) map[string]Column {
	m := map[string]Column{}
	for _, c := range cs {
		m[c.Name] = c
	}
	return m
}

// CompareSchema lists every difference of the observation from the approval scope, in a fixed order.
func CompareSchema(approved, observed SourceSchema) []Drift {
	var d []Drift
	seen := map[string]TableSchema{}
	for _, t := range observed.Tables {
		seen[t.Name] = t
	}
	for _, a := range approved.Tables {
		o, ok := seen[a.Name]
		if !ok {
			d = append(d, Drift{a.Name, "table_missing", ""})
			continue
		}
		if o.OID != a.OID {
			d = append(d, Drift{a.Name, "table_recreated", fmt.Sprintf("oid %d -> %d", a.OID, o.OID)})
		}
		ac, oc := columnsByName(a.Columns), columnsByName(o.Columns)
		for _, c := range a.Columns {
			x, ok := oc[c.Name]
			switch {
			case !ok:
				d = append(d, Drift{a.Name, "column_removed", c.Name})
			case x.Type != c.Type:
				d = append(d, Drift{a.Name, "column_type", fmt.Sprintf("%s %s -> %s", c.Name, c.Type, x.Type)})
			case x.NotNull != c.NotNull:
				d = append(d, Drift{a.Name, "column_not_null", fmt.Sprintf("%s %t -> %t", c.Name, c.NotNull, x.NotNull)})
			case x.Pos != c.Pos:
				d = append(d, Drift{a.Name, "column_position", fmt.Sprintf("%s %d -> %d", c.Name, c.Pos, x.Pos)})
			}
		}
		for _, c := range o.Columns {
			if _, ok := ac[c.Name]; !ok {
				d = append(d, Drift{a.Name, "column_added", c.Name})
			}
		}
		if !slices.Equal(a.PK, o.PK) {
			d = append(d, Drift{a.Name, "primary_key", fmt.Sprintf("%v -> %v", a.PK, o.PK)})
		}
		if a.ReplIdent != o.ReplIdent {
			d = append(d, Drift{a.Name, "replica_identity", a.ReplIdent + " -> " + o.ReplIdent})
		}
		switch {
		case (a.Published == nil) != (o.Published == nil):
			d = append(d, Drift{a.Name, "publication_membership", fmt.Sprintf("published %t -> %t", a.Published != nil, o.Published != nil)})
		case a.Published != nil && !slices.Equal(*a.Published, *o.Published):
			d = append(d, Drift{a.Name, "publication_columns", fmt.Sprintf("%v -> %v", *a.Published, *o.Published)})
		}
	}
	if approved.UnapprovedPublished != observed.UnapprovedPublished {
		d = append(d, Drift{"", "unapproved_published_count", fmt.Sprintf("%d -> %d", approved.UnapprovedPublished, observed.UnapprovedPublished)})
	}
	if a, o := approved.UnapprovedReadable, observed.UnapprovedReadable; a != nil && o != nil && *a != *o {
		d = append(d, Drift{"", "unapproved_readable_count", fmt.Sprintf("%d -> %d", *a, *o)})
	}
	return d
}

// SinkKeyDrift compares the JSON keys of newly retained rows, per table, with the approved columns (§4.4 (b)).
// It sees only added and removed columns, and only once such rows are retained.
func SinkKeyDrift(approved SourceSchema, keys map[string][]string) []Drift {
	var d []Drift
	for _, a := range approved.Tables {
		k, ok := keys[a.Name]
		if !ok {
			continue
		}
		var want []string
		for _, c := range a.Columns {
			want = append(want, c.Name)
		}
		slices.Sort(want)
		got := slices.Sorted(slices.Values(k))
		if !slices.Equal(want, got) {
			d = append(d, Drift{a.Name, "sink_keys", fmt.Sprintf("%v -> %v", want, got)})
		}
	}
	return d
}

// FencedTables are the approved tables a drift names; new point-in-time copies of them are refused.
func FencedTables(d []Drift) []string {
	var t []string
	for _, x := range d {
		if x.Table != "" && !slices.Contains(t, x.Table) {
			t = append(t, x.Table)
		}
	}
	slices.Sort(t)
	return t
}

// SchemaCheck is the result of one check, as the controller reports it.
type SchemaCheck struct {
	At              time.Time `json:"at"`
	ApprovalVersion int       `json:"approval_version"`
	WALHead         string    `json:"wal_head"`
	Fingerprint     string    `json:"fingerprint"`
	Drift           []Drift   `json:"drift"`
	Fenced          []string  `json:"fenced"`
	Error           string    `json:"error,omitempty"`
}

func driftKeys(d []Drift) string {
	k := make([]string, len(d))
	for i, x := range d {
		k[i] = x.Table + "|" + x.Kind + "|" + x.Detail
	}
	return strings.Join(k, ";")
}

// UpdateSchema records a check; a change of the drift is audited as SCHEMA_DRIFT_CHANGED. A failed check keeps
// the last known drift. Drift does not change the capture verdict: it fences new copies, not capture.
func (c *Controller) UpdateSchema(s SchemaCheck) {
	c.mu.Lock()
	defer c.mu.Unlock()
	prev := c.Schema
	if s.Error != "" {
		s.Drift, s.Fenced = prev.Drift, prev.Fenced
	} else if driftKeys(s.Drift) != driftKeys(prev.Drift) {
		c.audit("SCHEMA_DRIFT_CHANGED", map[string]any{"drift": s.Drift, "fenced": s.Fenced, "previous": prev.Drift,
			"approval_version": s.ApprovalVersion, "wal_head": s.WALHead, "fingerprint": s.Fingerprint})
	}
	c.Schema = s
}

func (c *Controller) schemaStatus() any {
	if c.Schema.At.IsZero() {
		return nil
	}
	return c.Schema
}
