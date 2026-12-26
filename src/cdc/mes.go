package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	mrand "math/rand"
	"strings"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
)

// MES-style source of the vertical slice (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.1):
// lot, inspection, defect, plus mes_audit as the captured ground truth (one token per transaction).
// The retained sink keeps generic rows (state_rows, raw_changes) written by src/intake-pg.

var mesTables = []struct{ name, pk string }{
	{"public.lot", "lot_id"}, {"public.inspection", "insp_id"}, {"public.defect", "defect_id"},
}

var (
	mesProducts = []string{"P100", "P200", "P300", "P400"}
	mesLines    = []string{"LINE-1", "LINE-2", "LINE-3"}
	mesStations = []string{"ST-10", "ST-20", "ST-30", "ST-40", "ST-50", "ST-60"}
	mesCodes    = []string{"D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08"}
	mesStates   = []string{"RUN", "HOLD", "DONE"}
)

func pick(rng *mrand.Rand, s []string) string { return s[rng.Intn(len(s))] }

// measure returns a reading and its result against fixed limits (about 5% outside).
func measure(rng *mrand.Rand) (float64, string) {
	v := float64(int64((10+rng.NormFloat64())*1000)) / 1000
	if v < 8.04 || v > 11.96 {
		return v, "FAIL"
	}
	return v, "PASS"
}

func lotID(n int64) string { return fmt.Sprintf("L%07d", n) }

// mesSeedRows is the seed history: about 10 inspections and 1 defect per lot.
func mesSeedRows(lots int, seed int64) (lotRows, inspRows, defRows [][]any) {
	rng := mrand.New(mrand.NewSource(seed))
	start := time.Now().Add(-30 * 24 * time.Hour).UTC()
	insp, def := int64(1), int64(1)
	for i := int64(1); i <= int64(lots); i++ {
		at := start.Add(time.Duration(i) * time.Minute)
		lotRows = append(lotRows, []any{lotID(i), pick(rng, mesProducts), pick(rng, mesLines), at, "DONE"})
		for k := 0; k < 5+rng.Intn(11); k++ {
			v, r := measure(rng)
			inspRows = append(inspRows, []any{insp, lotID(i), pick(rng, mesStations), at.Add(time.Duration(k) * time.Second), v, r})
			insp++
		}
		for k := 0; k < rng.Intn(3); k++ {
			defRows = append(defRows, []any{def, lotID(i), pick(rng, mesStations), pick(rng, mesCodes), 1 + rng.Intn(5)})
			def++
		}
	}
	return
}

// mesSeed fills an empty source with lots of history (mesSeedRows); MySQL for a go-sql-driver DSN, Oracle for an
// oracle:// URL, SQL Server for a sqlserver:// URL.
func mesSeed(dsn string, lots int, seed int64) {
	lotRows, inspRows, defRows := mesSeedRows(lots, seed)
	seeded := true
	switch {
	case isMSSQLDSN(dsn):
		mesSeedMSSQL(dsn, lotRows, inspRows, defRows)
	case isOracleDSN(dsn):
		mesSeedOracle(dsn, lotRows, inspRows, defRows)
	case isMySQLDSN(dsn):
		mesSeedMySQL(dsn, lotRows, inspRows, defRows)
	default:
		seeded = false
	}
	if seeded {
		event("mes_seeded", map[string]any{"lots": len(lotRows), "inspections": len(inspRows), "defects": len(defRows)})
		return
	}
	ctx := context.Background()
	c, e := pgx.Connect(ctx, dsn)
	must(e)
	defer c.Close(ctx)
	tx, e := c.Begin(ctx)
	must(e)
	_, e = tx.CopyFrom(ctx, pgx.Identifier{"lot"}, []string{"lot_id", "product", "line", "started_at", "state"}, pgx.CopyFromRows(lotRows))
	must(e)
	_, e = tx.CopyFrom(ctx, pgx.Identifier{"inspection"}, []string{"insp_id", "lot_id", "station", "measured_at", "value", "result"}, pgx.CopyFromRows(inspRows))
	must(e)
	_, e = tx.CopyFrom(ctx, pgx.Identifier{"defect"}, []string{"defect_id", "lot_id", "station", "code", "qty"}, pgx.CopyFromRows(defRows))
	must(e)
	must(tx.Commit(ctx))
	event("mes_seeded", map[string]any{"lots": len(lotRows), "inspections": len(inspRows), "defects": len(defRows)})
}

// mesWriter commits random MES transactions at a fixed rate: new lots, inspections, defects,
// lot state changes, re-measurements and defect deletions, each with one mes_audit token.
func mesWriter(dsn string, seconds int, rate float64, maxOps int, seed int64) {
	// One connection, closed loop at rate: the transaction mix of mes-load (mesTxn) on PostgreSQL or MySQL (a
	// go-sql-driver DSN).
	ctx := context.Background()
	db, e := openMesDB(ctx, dsn, 1)
	must(e)
	defer db.close()
	var lots, insp, def atomic.Int64
	n, e := db.count(ctx, `SELECT count(*) FROM lot`) // lot ids are dense: lots are never deleted
	must(e)
	lots.Store(n)
	n, e = db.count(ctx, `SELECT COALESCE(MAX(insp_id),0) FROM inspection`)
	must(e)
	insp.Store(n)
	n, e = db.count(ctx, `SELECT COALESCE(MAX(defect_id),0) FROM defect`)
	must(e)
	def.Store(n)
	c, e := db.conn(ctx)
	must(e)
	defer func() { c.close() }()
	rng := mrand.New(mrand.NewSource(seed))
	end := time.Now().Add(time.Duration(seconds) * time.Second)
	interval := time.Duration(float64(time.Second) / rate)
	tick := time.Now()
	commits, failures := 0, 0
	for time.Now().Before(end) {
		time.Sleep(time.Until(tick))
		tick = tick.Add(interval)
		if e := mesTxn(ctx, c, rng, maxOps, &lots, &insp, &def); e == nil {
			commits++
		} else {
			failures++
			if failures < 5 {
				event("writer_error", map[string]any{"error": e.Error()})
			}
			if c.broken() {
				c.close()
				c, e = db.conn(ctx)
				must(e)
			}
		}
	}
	event("writer_done", map[string]any{"commits": commits, "failures": failures, "next_id": lots.Load()})
}

// jsonKey renders a primary key value the same way for source rows and sink keys.
func jsonKey(v any) string {
	b, _ := json.Marshal(v)
	return string(bytes.Trim(b, `"`))
}

// sameValue compares column values that took different paths: to_jsonb on the source,
// Debezium's converters on the sink (timestamps as UTC strings, doubles in Java notation).
func sameValue(a, b any) bool {
	switch x := a.(type) {
	case json.Number:
		y, ok := b.(json.Number)
		if !ok {
			return false
		}
		if i, e := x.Int64(); e == nil {
			if j, e := y.Int64(); e == nil {
				return i == j
			}
		}
		f, e1 := x.Float64()
		g, e2 := y.Float64()
		return e1 == nil && e2 == nil && f == g
	case string:
		y, ok := b.(string)
		if !ok {
			return false
		}
		if x == y {
			return true
		}
		t, e1 := time.Parse(time.RFC3339Nano, x)
		u, e2 := time.Parse(time.RFC3339Nano, y)
		return e1 == nil && e2 == nil && t.Equal(u)
	default:
		return a == b
	}
}

func sameRow(a, b map[string]any) bool {
	if len(a) != len(b) {
		return false
	}
	for k, v := range a {
		if w, ok := b[k]; !ok || !sameValue(v, w) {
			return false
		}
	}
	return true
}

func decodeRow(raw []byte) map[string]any {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var m map[string]any
	must(d.Decode(&m))
	return m
}

// verifyMES compares every MES table with the retained current state, checks the audit tokens
// streamed since the last snapshot, and checks that the change history ends in that state.
// Engine mysqlmes reads the MySQL MES source (experiments/vslice/mes_env_mysql.py, tables verdandimes.*) with
// JSON_OBJECT, DATETIME as RFC 3339 UTC like the reconciler's MySQL adapter; oraclemes the Oracle one
// (experiments/vslice/mes_env_oracle.py, VERDANDIMES.*, upper-case names) likewise (mes_db_oracle.go); mssqlmes the
// SQL Server one (experiments/vslice/mes_env_mssql.py, dbo.*) with FOR JSON (mes_db_mssql.go).
func verifyMES(engine, sourceDSN, sinkDSN, slot string) {
	ctx := context.Background()
	var src mesVerifySource
	switch engine {
	case "mysqlmes":
		src = openMySQLVerify(ctx, sourceDSN)
	case "oraclemes":
		src = openOracleVerify(ctx, sourceDSN)
	case "mssqlmes":
		src = openMSSQLVerify(ctx, sourceDSN)
	default:
		c, e := pgx.Connect(ctx, sourceDSN)
		must(e)
		src = pgVerify{c}
	}
	defer src.close()
	sink, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer sink.Close(ctx)
	missing, extra, differ, sourceRows, sinkRows := 0, 0, 0, 0, 0
	for _, t := range mesTables {
		name, pk := t.name, t.pk
		switch engine {
		case "mysqlmes":
			name = "verdandimes." + strings.TrimPrefix(t.name, "public.")
		case "mssqlmes":
			name = "dbo." + strings.TrimPrefix(t.name, "public.")
		case "oraclemes": // Oracle's stored (upper-case) names, in the sink as in the source's JSON_OBJECT keys
			name, pk = strings.ToUpper("verdandimes."+strings.TrimPrefix(t.name, "public.")), strings.ToUpper(t.pk)
		}
		a := map[string]map[string]any{}
		for _, m := range src.rows(ctx, name) {
			a[jsonKey(m[pk])] = m
		}
		b := map[string]map[string]any{}
		prs, e := sink.Query(ctx, `SELECT pk::text, row::text FROM state_rows WHERE tbl=$1 AND NOT deleted`, name)
		must(e)
		for prs.Next() {
			var k, row []byte
			must(prs.Scan(&k, &row))
			b[jsonKey(decodeRow(k)[pk])] = decodeRow(row)
		}
		must(prs.Err())
		for k, r := range a {
			if s, ok := b[k]; !ok {
				missing++
			} else if !sameRow(r, s) {
				differ++
			}
		}
		for k := range b {
			if _, ok := a[k]; !ok {
				extra++
			}
		}
		sourceRows += len(a)
		sinkRows += len(b)
	}
	var since time.Time
	must(sink.QueryRow(ctx, `SELECT coalesce(max(utc), 'epoch') FROM sink_coverage WHERE slot=$1 AND to_pos IS NOT NULL`, slot).Scan(&since))
	seen := map[string]bool{}
	trs, e := sink.Query(ctx, `SELECT token FROM sink_audit`)
	must(e)
	for trs.Next() {
		var t string
		must(trs.Scan(&t))
		seen[t] = true
	}
	must(trs.Err())
	audit, notInStream := 0, 0
	for _, t := range src.tokens(ctx, since) {
		audit++
		if !seen[t] {
			notInStream++
		}
	}
	// The latest history entry of every key must be its current state, and every key with history must have a state.
	var historyMismatch, historyOrphans, changes int
	must(sink.QueryRow(ctx, `SELECT count(*) FROM state_rows s, LATERAL (SELECT row, deleted FROM raw_changes r
		WHERE r.tbl=s.tbl AND r.pk=s.pk ORDER BY src_pos DESC, src_seq DESC, seq DESC LIMIT 1) l
		WHERE l.row IS DISTINCT FROM s.row OR l.deleted IS DISTINCT FROM s.deleted`).Scan(&historyMismatch))
	must(sink.QueryRow(ctx, `SELECT count(*) FROM (SELECT DISTINCT tbl, pk FROM raw_changes) r
		WHERE NOT EXISTS (SELECT 1 FROM state_rows s WHERE s.tbl=r.tbl AND s.pk=r.pk)`).Scan(&historyOrphans))
	must(sink.QueryRow(ctx, `SELECT count(*) FROM raw_changes`).Scan(&changes))
	var gaps, resynced, txns int
	must(sink.QueryRow(ctx, `SELECT count(*) FILTER (WHERE state='GAP'), count(*) FILTER (WHERE state='GAP_RESYNCED') FROM sink_coverage WHERE slot=$1`, slot).Scan(&gaps, &resynced))
	must(sink.QueryRow(ctx, `SELECT count(*) FROM sink_txns WHERE slot=$1`, slot).Scan(&txns))
	event("verify", map[string]any{"engine": engine, "source_rows": sourceRows, "sink_live_rows": sinkRows, "missing": missing, "extra": extra,
		"differ": differ, "state_equal": missing == 0 && extra == 0 && differ == 0 && historyMismatch == 0 && historyOrphans == 0,
		"history_mismatch": historyMismatch, "history_orphans": historyOrphans, "raw_changes": changes,
		"audit_txns": audit, "audit_txns_not_in_stream": notInStream, "sink_txns": txns, "gaps": gaps, "gap_resynced": resynced})
}
