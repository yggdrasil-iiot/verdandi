package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"time"

	"github.com/jackc/pgx/v5"
)

// Point-in-time copy of the retained sink (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.3).
// cut reads only the sink, in one REPEATABLE READ transaction: the committed position P of the slot's
// cursor and the current state of the selected tables at P. Each table becomes an immutable CSV segment
// (no header, columns as in the spec); the manifest and the catalog record P, the source LSN, the
// coverage state and every object. A cut is refused while the latest coverage record is an open GAP,
// while schema drift fences one of its tables, and while the sink carries an older approval version than the
// catalog's latest.
//
//	cut <root> <sink-dsn> <slot> <spec.json>
//
// The snapshot ID is P plus the spec hash, so cutting an unchanged sink again returns the registered
// snapshot. The whole cut runs inside one catalog write transaction: snapshot folders that the catalog
// does not list are leftovers of an interrupted cut and are removed first.

type cutTable struct {
	Name    string   `json:"name"`
	Key     string   `json:"key"`
	Columns []string `json:"columns"`
}
type cutSpec struct {
	Tables       []cutTable    `json:"tables"`
	SemanticPins []semanticPin `json:"semantic_pins,omitempty"`
}
type cutObject struct {
	Table string `json:"table"`
	Obj
}
type cutManifest struct {
	ID         string      `json:"id"`
	Slot       string      `json:"slot"`
	Position   string      `json:"position"`
	SourceLSN  string      `json:"source_lsn"`
	SpecSHA    string      `json:"spec_sha"`
	Tables     []cutTable  `json:"tables"`
	Coverage   string      `json:"coverage"`
	CoverageAt int64       `json:"coverage_seq"`
	SinkTxns   int64       `json:"sink_txns"`
	Objects    []cutObject `json:"objects"`
	CreatedUTC int64       `json:"created_utc"`
	// Pins travel with the snapshot unchanged; they are part of the spec, so they are also in spec_sha and the ID.
	SemanticPins []semanticPin `json:"semantic_pins,omitempty"`
	// HeadObservations are the signed stream heads the cut verified, by stream: a floor for later checks.
	HeadObservations map[string]headObservation `json:"head_observations,omitempty"`
}

const cutRefused = 3

// cutValue renders one JSON column value as CSV text: strings as they are, numbers in the literal the
// sink stored. NULL cannot be told apart from an empty string in CSV, so it is refused.
func cutValue(v any, table, column string) string {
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
	default:
		panic(fmt.Sprintf("cut: %s.%s is %v; only non-NULL scalar columns are supported", table, column, v))
	}
}

func cutID(pos []byte, specSHA string) string { return hex.EncodeToString(pos) + "-" + specSHA[:8] }

func newCutManifest(id, slot string, pos []byte, lsn, specSHA string, spec cutSpec, covState string, covSeq, txns int64) cutManifest {
	return cutManifest{ID: id, Slot: slot, Position: hex.EncodeToString(pos), SourceLSN: lsn, SpecSHA: specSHA,
		Tables: spec.Tables, Coverage: covState, CoverageAt: covSeq, SinkTxns: txns, CreatedUTC: time.Now().UnixNano(),
		SemanticPins: spec.SemanticPins}
}

// observeHeads verifies the head of every pinned stream and keeps the signed heads that pass.
func observeHeads(pins []semanticPin, registry string, heads *headVerifier) map[string]headObservation {
	var obs map[string]headObservation
	tried := map[string]bool{}
	for _, p := range pins {
		if tried[p.StreamID] {
			continue
		}
		tried[p.StreamID] = true
		s, e := heads.check(registry, p.StreamID)
		if e != nil || !s.Signed || s.Reason != "" {
			detail := map[string]any{"stream": p.StreamID}
			if e != nil {
				detail["error"] = e.Error()
			} else {
				headDetail(detail, s)
			}
			event("cut_head_not_observed", detail)
			continue
		}
		if obs == nil {
			obs = map[string]headObservation{}
		}
		obs[p.StreamID] = headObservation{s.Version, s.StatementSHA}
	}
	return obs
}

// cut takes a snapshot; given a registry, it also records the signed heads of the pinned streams it verified.
func cut(root, sinkDSN, slot, specPath, registry string, heads *headVerifier) {
	raw, e := os.ReadFile(specPath)
	must(e)
	var spec cutSpec
	must(json.Unmarshal(raw, &spec))
	if len(spec.Tables) == 0 {
		panic("cut: spec lists no tables")
	}
	if e = checkPinColumns(spec); e != nil {
		panic("cut: " + e.Error())
	}
	var observed map[string]headObservation
	if registry != "" {
		observed = observeHeads(spec.SemanticPins, registry, heads)
	}
	sum := sha256.Sum256(raw)
	specSHA := hex.EncodeToString(sum[:])
	root, e = filepath.Abs(root)
	must(e)
	dir := filepath.Join(root, "snapshots")
	must(os.MkdirAll(dir, 0755))

	loadSQLite()
	db := newDB(filepath.Join(root, "catalog.sqlite"), false)
	defer db.close()
	db.exec("PRAGMA journal_mode=WAL")
	db.exec("CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY,slot TEXT NOT NULL,position TEXT NOT NULL,source_lsn TEXT NOT NULL,spec_sha TEXT NOT NULL,manifest TEXT NOT NULL,manifest_sha TEXT NOT NULL,created_utc INTEGER NOT NULL)")
	db.exec("CREATE TABLE IF NOT EXISTS snapshot_objects(snapshot_id TEXT NOT NULL,tbl TEXT NOT NULL,path TEXT NOT NULL,sha TEXT NOT NULL,bytes INTEGER NOT NULL,rows INTEGER NOT NULL,PRIMARY KEY(snapshot_id,tbl))")
	createSchemaTables(db)
	db.exec("BEGIN IMMEDIATE")
	committed := false
	defer func() {
		if !committed {
			db.exec("ROLLBACK")
		}
	}()
	entries, e := os.ReadDir(dir)
	must(e)
	for _, d := range entries {
		if db.scalar("SELECT count(*) FROM snapshots WHERE id="+q(d.Name())) == 0 {
			must(os.RemoveAll(filepath.Join(dir, d.Name())))
			event("cut_leftover_removed", map[string]any{"name": d.Name()})
		}
	}

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	cfg, e := pgx.ParseConfig(sinkDSN)
	must(e)
	cfg.RuntimeParams["application_name"] = "verdandi-cut"
	c, e := pgx.ConnectConfig(ctx, cfg)
	must(e)
	defer c.Close(ctx)
	tx, e := c.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	must(e)
	defer tx.Rollback(ctx)

	refuse := func(reason string, detail map[string]any) {
		detail["reason"] = reason
		detail["slot"] = slot
		event("cut_refused", detail)
		tx.Rollback(ctx)
		c.Close(ctx)
		db.exec("ROLLBACK")
		db.close()
		os.Exit(cutRefused)
	}
	var pos []byte
	var lsn string
	if e = tx.QueryRow(ctx, `SELECT src_pos, resume FROM sink_cursor WHERE slot=$1`, slot).Scan(&pos, &lsn); e == pgx.ErrNoRows {
		refuse("no_snapshot", map[string]any{})
	}
	must(e)
	var covSeq int64
	var covState string
	if e = tx.QueryRow(ctx, `SELECT seq, state FROM sink_coverage WHERE slot=$1 ORDER BY seq DESC LIMIT 1`, slot).Scan(&covSeq, &covState); e == pgx.ErrNoRows {
		refuse("no_snapshot", map[string]any{})
	}
	must(e)
	if covState == "GAP" {
		refuse("open_gap", map[string]any{"coverage_seq": covSeq, "cursor": lsn})
	}
	// Schema drift fences a table until a new approval version (schema_check.go); registered copies stay usable.
	var fenced []string
	for _, t := range spec.Tables {
		if db.scalar("SELECT count(*) FROM schema_fences WHERE tbl="+q(t.Name)) > 0 {
			fenced = append(fenced, t.Name)
		}
	}
	if len(fenced) > 0 {
		refuse("schema_drift", map[string]any{"tables": fenced})
	}
	// The reconciler judged these tables DIVERGED (docs/RECONCILIATION-DESIGN-20261030.md §4) until an operator
	// re-collection and an equal pass; registered copies stay usable.
	var reconciled bool
	must(tx.QueryRow(ctx, `SELECT to_regclass('sink_reconcile_tables') IS NOT NULL`).Scan(&reconciled))
	if reconciled {
		var diverged []string
		for _, t := range spec.Tables {
			var n int
			must(tx.QueryRow(ctx, `SELECT count(*) FROM sink_reconcile_tables WHERE slot=$1 AND tbl=$2 AND state='DIVERGED'`,
				slot, t.Name).Scan(&n))
			if n > 0 {
				diverged = append(diverged, t.Name)
			}
		}
		if len(diverged) > 0 {
			refuse("reconcile_diverged", map[string]any{"tables": diverged})
		}
	}
	// The sink rows must carry the latest approval version, which the collector records in sink_approval once it
	// runs with that version's columns (an approval lifts the fences at once). A collector run with columns=*
	// records no version, and a sink written before sink_approval existed has none; neither is held here.
	var tracked bool
	must(tx.QueryRow(ctx, `SELECT to_regclass('sink_approval') IS NOT NULL`).Scan(&tracked))
	// After an approval snapshot the rows hold the source state of the snapshot, so the sink is that of one source
	// position again only once the cursor reaches consistent_pos (the collector's Sink.approvalResync); on an idle
	// source the collector lowers consistent_pos to the cursor once it finds no captured commit left up to it
	// (Handler.quiet).
	if a := latestApproval(db); a != nil && tracked {
		var applied int
		var consistent []byte
		e = tx.QueryRow(ctx, `SELECT version, consistent_pos FROM sink_approval WHERE slot=$1`, slot).Scan(&applied, &consistent)
		switch {
		case e == pgx.ErrNoRows:
		case e != nil:
			must(e)
		case applied < a.Version:
			refuse("approval_not_applied", map[string]any{"approval_version": a.Version, "sink_version": applied})
		case consistent != nil && bytes.Compare(pos, consistent) < 0:
			refuse("approval_catching_up", map[string]any{"approval_version": a.Version, "cursor": lsn,
				"consistent": hex.EncodeToString(consistent)})
		}
	}

	id := cutID(pos, specSHA)
	if db.scalar("SELECT count(*) FROM snapshots WHERE id="+q(id)) > 0 {
		event("cut_exists", map[string]any{"id": id, "manifest": filepath.Join(dir, id, "manifest.json")})
		return
	}
	var txns int64
	must(tx.QueryRow(ctx, `SELECT count(*) FROM sink_txns WHERE slot=$1`, slot).Scan(&txns))

	final := filepath.Join(dir, id)
	part := final + ".part"
	must(os.MkdirAll(part, 0755))
	m := newCutManifest(id, slot, pos, lsn, specSHA, spec, covState, covSeq, txns)
	m.HeadObservations = observed
	for _, t := range spec.Tables {
		name := t.Name + ".csv"
		f, e := os.Create(filepath.Join(part, name))
		must(e)
		bw := bufio.NewWriterSize(f, 256*1024)
		w := csv.NewWriter(bw)
		rows, e := tx.Query(ctx, `SELECT row::text FROM state_rows WHERE tbl=$1 AND NOT deleted ORDER BY pk`, t.Name)
		must(e)
		var n int64
		rec := make([]string, len(t.Columns))
		for rows.Next() {
			var r []byte
			must(rows.Scan(&r))
			d := json.NewDecoder(bytes.NewReader(r))
			d.UseNumber()
			var row map[string]any
			must(d.Decode(&row))
			for i, col := range t.Columns {
				rec[i] = cutValue(row[col], t.Name, col)
			}
			must(w.Write(rec))
			n++
		}
		must(rows.Err())
		w.Flush()
		must(w.Error())
		must(bw.Flush())
		must(f.Sync())
		must(f.Close())
		sha, size := digest(filepath.Join(part, name))
		m.Objects = append(m.Objects, cutObject{t.Name, Obj{Path: filepath.Join(final, name), SHA: sha, Bytes: size, Rows: n}})
	}
	must(tx.Commit(ctx))
	js(filepath.Join(part, "manifest.json"), m)
	must(os.Rename(part, final))
	manifest := filepath.Join(final, "manifest.json")
	msha, _ := digest(manifest)
	db.exec("INSERT INTO snapshots VALUES(?,?,?,?,?,?,?,?)", id, slot, m.Position, lsn, specSHA, manifest, msha, m.CreatedUTC)
	for _, o := range m.Objects {
		db.exec("INSERT INTO snapshot_objects VALUES(?,?,?,?,?,?)", id, o.Table, o.Path, o.SHA, o.Bytes, o.Rows)
	}
	db.exec("COMMIT")
	committed = true
	objs := map[string]any{}
	for _, o := range m.Objects {
		objs[o.Table] = map[string]any{"rows": o.Rows, "bytes": o.Bytes, "sha": o.SHA}
	}
	event("cut", map[string]any{"id": id, "position": m.Position, "source_lsn": lsn, "coverage": covState, "sink_txns": txns,
		"manifest": manifest, "manifest_sha": msha, "objects": objs})
}
