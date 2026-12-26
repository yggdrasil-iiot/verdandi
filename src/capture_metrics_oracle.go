package main

import (
	"context"
	"database/sql"
	"strconv"
	"strings"
	"time"

	"verdandifanout/internal/control"

	_ "github.com/sijms/go-ora/v2"
)

// Capture metrics on an Oracle source (step 6 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md): VERDANDI_CAPTURE_SOURCE
// as an oracle:// DSN (go-ora) selects this sampler. LogMiner keeps no subscriber state on the source, so the slot
// fields take the redo's meaning:
//   - source: one monitoring connection (verdandi_monitor in the PDB, experiments/vslice/mes_env_oracle.py: CREATE
//     SESSION and SELECT on V_$DATABASE, V_$LOG and V_$ARCHIVED_LOG, no table) reads the current SCN and the oldest
//     SCN still in redo (the online groups and the archived logs not deleted, the query of OracleMain's gap check);
//   - WALStatus "reserved" while that oldest SCN is at or below the collector's restart SCN (the sink cursor's resume
//     text), "lost" once the redo the collector needs to resume is gone (it then records GAP and resyncs);
//   - SinkLagSCN is the current SCN minus the restart SCN: SCNs, not transactions or bytes (the SCN also advances
//     without captured changes); SinkLagBytes is not measured (-1); RetainedWALBytes and WALCapBytes stay 0 (redo is
//     retained by the archived logs' own deletion policy, not by the collector), so RETAINED_WAL_WARNING does not
//     apply;
//   - the slot listing is not checked (no slot exists).
// The sink side is the same as on PostgreSQL.

const oracleOldestRedo = `SELECT MIN(f) FROM (
	SELECT first_change# f FROM v$archived_log WHERE name IS NOT NULL AND deleted = 'NO' AND status = 'A'
	UNION ALL SELECT first_change# FROM v$log)`

func isOracleDSN(dsn string) bool { return strings.HasPrefix(strings.ToLower(dsn), "oracle://") }

// scnValue is an Oracle SCN written as a decimal number (the Oracle collector's resume text and an Oracle cut's
// source_lsn).
func scnValue(s string) (int64, bool) {
	s = strings.TrimSpace(s)
	if s == "" || strings.Trim(s, "0123456789") != "" {
		return 0, false
	}
	v, e := strconv.ParseInt(s, 10, 64)
	return v, e == nil
}

type oracleMonitor struct {
	dsn string
	db  *sql.DB
}

func (m *oracleMonitor) get() (*sql.DB, error) {
	if m.db != nil {
		return m.db, nil
	}
	db, e := sql.Open("oracle", m.dsn)
	if e != nil {
		return nil, e
	}
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)
	m.db = db
	return db, nil
}

func (m *oracleMonitor) fail() {
	if m.db != nil {
		m.db.Close()
		m.db = nil
	}
}

func captureLoopOracle(c *control.Controller, slot, sourceDSN, sinkDSN string, schema *schemaChecker) {
	src, sink := &oracleMonitor{dsn: sourceDSN}, &monitor{dsn: sinkDSN}
	// The schema check runs on the same single monitoring connection, without the reach count (schema_observe_engines.go).
	observe := func(ctx context.Context, a *control.Approval) (control.SourceSchema, string, error) {
		db, e := src.get()
		if e == nil {
			var s control.SourceSchema
			var head string
			if s, head, e = observeSchemaOracle(ctx, db, a.Names(), false); e == nil {
				return s, head, nil
			}
		}
		src.fail()
		return control.SourceSchema{}, "", e
	}
	for n := 1; ; n++ {
		c.UpdateCapture(sampleCaptureOracle(src, sink, slot))
		schema.sample(n, observe, sink)
		time.Sleep(time.Second)
	}
}

// oracleRedoStatus: "missing" with nothing retained yet (the collector starts from a snapshot), "reserved" while the
// oldest SCN in redo is at or below the restart SCN, "lost" otherwise.
func oracleRedoStatus(sinkOK bool, restart string, oldest int64) string {
	r, ok := scnValue(restart)
	switch {
	case !sinkOK || !ok:
		return "missing"
	case oldest <= r:
		return "reserved"
	}
	return "lost"
}

func sampleCaptureOracle(src *oracleMonitor, sink *monitor, slot string) control.CaptureMetrics {
	m := control.CaptureMetrics{At: time.Now(), SinkLagBytes: -1}
	sampleSink(sink, slot, &m)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	db, e := src.get()
	var current, oldest int64
	if e == nil {
		e = db.QueryRowContext(ctx, `SELECT current_scn, (`+oracleOldestRedo+`) FROM v$database`).Scan(&current, &oldest)
	}
	if e != nil {
		m.Error = strings.TrimPrefix(m.Error+"; source: "+e.Error(), "; ")
		src.fail()
		return m
	}
	m.SourceOK = true
	m.WALStatus = oracleRedoStatus(m.SinkOK, m.SinkPosition, oldest)
	if r, ok := scnValue(m.SinkPosition); ok && m.SinkOK {
		m.SinkLagSCN = max(current-r, 0)
	}
	return m
}
