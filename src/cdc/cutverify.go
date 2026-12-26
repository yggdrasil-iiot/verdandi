package main

import (
	"context"
	"crypto/sha256"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"strings"

	"github.com/jackc/pgx/v5"
)

// verifyCut checks one point-in-time copy written by `verdandifanout cut`
// (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.3) independently of the cut code:
//   - files: every object still has the manifest's SHA-256, size and row count;
//   - history: the copy equals the state replayed from raw_changes up to the snapshot position P, which
//     holds however far the sink has moved since the cut;
//   - source (when a source DSN is given): the copy equals the source tables read now, which is the
//     source state at P only while nothing was written to the source after P.
type cutManifest struct {
	ID       string `json:"id"`
	Position string `json:"position"`
	Tables   []struct {
		Name    string   `json:"name"`
		Key     string   `json:"key"`
		Columns []string `json:"columns"`
	} `json:"tables"`
	Objects []struct {
		Table string `json:"table"`
		Path  string
		SHA   string
		Bytes int64
		Rows  int64
	} `json:"objects"`
}

type diff struct{ Missing, Extra, Differ int }

func (d *diff) compare(want, got map[string][]string, same func(a, b []string) bool) {
	for k, a := range want {
		if b, ok := got[k]; !ok {
			d.Missing++
		} else if !same(a, b) {
			d.Differ++
		}
	}
	for k := range got {
		if _, ok := want[k]; !ok {
			d.Extra++
		}
	}
}

// cutText renders a JSON value as the cut writes it.
func cutText(v any) string {
	switch x := v.(type) {
	case string:
		return x
	case json.Number:
		return x.String()
	case bool:
		if x {
			return "true"
		}
		return "false"
	}
	return "<null>"
}

// sameAsSource compares a source row (to_jsonb) with copy text, by the source value's JSON type.
func sameAsSource(src []any, text []string) bool {
	for i, v := range src {
		var c any = text[i]
		if _, ok := v.(json.Number); ok {
			c = json.Number(text[i])
		}
		if !sameValue(v, c) {
			return false
		}
	}
	return true
}

func verifyCut(manifestPath, sinkDSN, sourceDSN string) {
	var m cutManifest
	b, e := os.ReadFile(manifestPath)
	must(e)
	must(json.Unmarshal(b, &m))
	pos, e := hex.DecodeString(m.Position)
	must(e)
	ctx := context.Background()
	sink, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer sink.Close(ctx)
	// The source side reads every row of a table as JSON: to_jsonb on PostgreSQL, JSON_OBJECT on MySQL (a
	// go-sql-driver DSN; DATETIME as RFC 3339 UTC, the text the MySQL collector writes) and on Oracle (an oracle://
	// DSN; TIMESTAMP as the Oracle collector's text, as verify oraclemes) and on SQL Server (a sqlserver:// DSN; FOR
	// JSON with the time columns as verify mssqlmes reads them).
	var src func(table string) []map[string]any
	if isMySQLDSN(sourceDSN) {
		v := openMySQLVerify(ctx, sourceDSN)
		defer v.close()
		src = func(table string) []map[string]any { return v.rows(ctx, table) }
	} else if isOracleDSN(sourceDSN) {
		v := openOracleVerify(ctx, sourceDSN)
		defer v.close()
		src = func(table string) []map[string]any { return v.rows(ctx, table) }
	} else if isMSSQLDSN(sourceDSN) {
		v := openMSSQLVerify(ctx, sourceDSN)
		defer v.close()
		src = func(table string) []map[string]any { return v.rows(ctx, table) }
	} else if sourceDSN != "" {
		c, e := pgx.Connect(ctx, sourceDSN)
		must(e)
		defer c.Close(ctx)
		src = func(table string) []map[string]any {
			sr, e := c.Query(ctx, `SELECT to_jsonb(t)::text FROM `+pgx.Identifier(strings.Split(table, ".")).Sanitize()+` t`)
			must(e)
			var out []map[string]any
			for sr.Next() {
				var raw []byte
				must(sr.Scan(&raw))
				out = append(out, decodeRow(raw))
			}
			must(sr.Err())
			return out
		}
	}
	filesBad, rows := 0, int64(0)
	var hist, source diff
	for i, t := range m.Tables {
		o := m.Objects[i]
		f, e := os.Open(o.Path)
		must(e)
		h := sha256.New()
		r := csv.NewReader(io.TeeReader(f, h))
		r.FieldsPerRecord = len(t.Columns)
		keyAt := -1
		for j, c := range t.Columns {
			if c == t.Key {
				keyAt = j
			}
		}
		if keyAt < 0 {
			panic("key column not in columns: " + t.Name)
		}
		copyRows := map[string][]string{}
		for {
			rec, e := r.Read()
			if e == io.EOF {
				break
			}
			must(e)
			copyRows[rec[keyAt]] = rec
		}
		info, e := f.Stat()
		must(e)
		f.Close()
		if o.Table != t.Name || hex.EncodeToString(h.Sum(nil)) != o.SHA || info.Size() != o.Bytes || int64(len(copyRows)) != o.Rows {
			filesBad++
		}
		rows += int64(len(copyRows))

		replay := map[string][]string{}
		hr, e := sink.Query(ctx, `SELECT DISTINCT ON (pk) pk::text, row::text FROM raw_changes WHERE tbl=$1 AND src_pos <= $2
			ORDER BY pk, src_pos DESC, src_seq DESC, seq DESC`, t.Name, pos)
		must(e)
		for hr.Next() {
			var pk, row []byte
			must(hr.Scan(&pk, &row))
			if row == nil { // deleted at P
				continue
			}
			v := decodeRow(row)
			rec := make([]string, len(t.Columns))
			for j, c := range t.Columns {
				rec[j] = cutText(v[c])
			}
			replay[jsonKey(decodeRow(pk)[t.Key])] = rec
		}
		must(hr.Err())
		hist.compare(replay, copyRows, func(a, b []string) bool {
			for j := range a {
				if a[j] != b[j] {
					return false
				}
			}
			return true
		})

		if src != nil {
			want := map[string][]any{}
			for _, v := range src(t.Name) {
				vals := make([]any, len(t.Columns))
				for j, c := range t.Columns {
					vals[j] = v[c]
				}
				want[jsonKey(v[t.Key])] = vals
			}
			for k, a := range want {
				if c, ok := copyRows[k]; !ok {
					source.Missing++
				} else if !sameAsSource(a, c) {
					source.Differ++
				}
			}
			for k := range copyRows {
				if _, ok := want[k]; !ok {
					source.Extra++
				}
			}
		}
	}
	res := map[string]any{"id": m.ID, "position": m.Position, "rows": rows, "files_bad": filesBad,
		"history_missing": hist.Missing, "history_extra": hist.Extra, "history_differ": hist.Differ}
	equal := filesBad == 0 && hist == (diff{})
	if src != nil {
		res["source_missing"], res["source_extra"], res["source_differ"] = source.Missing, source.Extra, source.Differ
		equal = equal && source == (diff{})
	}
	res["equal"] = equal
	event("verify_cut", res)
}
