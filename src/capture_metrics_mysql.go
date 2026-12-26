package main

import (
	"context"
	"database/sql"
	"strconv"
	"strings"
	"time"

	"verdandifanout/internal/control"

	_ "github.com/go-sql-driver/mysql"
)

// Capture metrics on a MySQL source (step 7 of docs/DIRECTION-CORE-CLAIMS-20261112.md): VERDANDI_CAPTURE_SOURCE in
// the go-sql-driver form (user:password@tcp(host:port)/db) selects this sampler. MySQL keeps no replication slot, so
// the slot fields take the binlog's meaning:
//   - source: one monitoring connection reads @@GLOBAL.gtid_executed (the head) and asks whether
//     @@GLOBAL.gtid_purged lies within the collector's restart set; a monitoring account needs no privilege for
//     either, and it reads no table data;
//   - WALStatus "reserved" while every binlog the collector needs to resume is kept, "lost" once one is purged
//     (the collector then records GAP and resyncs, src/intake-pg MySqlMain);
//   - SinkLagBytes is not measured (-1): the sink position is a GTID, not a binlog byte offset; the lag in
//     transactions is SinkLagTxns. RetainedWALBytes and WALCapBytes stay 0 (MySQL retains binlogs by
//     time, binlog_expire_logs_seconds, not by a slot), so RETAINED_WAL_WARNING does not apply;
//   - the slot listing is not checked (seeing other accounts' binlog dump threads needs PROCESS).
// The sink side is the same as on PostgreSQL.

func isMySQLDSN(dsn string) bool {
	return !strings.HasPrefix(dsn, "postgres://") && !strings.HasPrefix(dsn, "postgresql://") && strings.Contains(dsn, "@tcp(")
}

// sourcePosition orders the source positions of one family: a PostgreSQL LSN (X/Y, family ""), the GTID set of
// one MySQL server read from its first transaction, uuid:1-N (the collector's resume text and a MySQL cut's
// source_lsn), as N with the server uuid as the family, or an Oracle SCN in decimal (family "oracle-scn",
// src/capture_metrics_oracle.go). Positions of different families do not compare.
func sourcePosition(s string) (string, int64, bool) {
	if v, ok := lsnValue(s); ok {
		return "", v, true
	}
	if v, ok := scnValue(s); ok {
		return "oracle-scn", v, true
	}
	uuid, iv, ok := strings.Cut(strings.TrimSpace(s), ":")
	if !ok || uuid == "" || strings.ContainsAny(iv, ":,") {
		return "", 0, false
	}
	lo, hi, rng := strings.Cut(iv, "-")
	if !rng {
		hi = lo
	}
	if lo != "1" {
		return "", 0, false
	}
	n, e := strconv.ParseInt(hi, 10, 64)
	if e != nil || n < 1 {
		return "", 0, false
	}
	return uuid, n, true
}

// gtidHead is the highest transaction number of server uuid in a GTID set (gtid_executed may list several servers
// and intervals, separated by commas and newlines).
func gtidHead(set, uuid string) (int64, bool) {
	for _, part := range strings.Split(set, ",") {
		u, ivs, ok := strings.Cut(strings.TrimSpace(part), ":")
		if !ok || u != uuid {
			continue
		}
		var head int64
		for _, iv := range strings.Split(ivs, ":") {
			_, hi, rng := strings.Cut(iv, "-")
			if !rng {
				hi = iv
			}
			n, e := strconv.ParseInt(hi, 10, 64)
			if e != nil {
				return 0, false
			}
			head = max(head, n)
		}
		return head, head > 0
	}
	return 0, false
}

// mysqlRestartSet is the GTID set the collector resumes from for a sink position uuid:1-N: Debezium restarts inside
// the last committed transaction, so its set leaves out N (MySqlMain's gap check); empty for N <= 1.
func mysqlRestartSet(pos string) string {
	uuid, n, ok := sourcePosition(pos)
	if !ok || uuid == "" || n <= 1 {
		return ""
	}
	return uuid + ":1-" + strconv.FormatInt(n-1, 10)
}

type mysqlMonitor struct {
	dsn string
	db  *sql.DB
}

func (m *mysqlMonitor) get() (*sql.DB, error) {
	if m.db != nil {
		return m.db, nil
	}
	db, e := sql.Open("mysql", m.dsn)
	if e != nil {
		return nil, e
	}
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)
	m.db = db
	return db, nil
}

func (m *mysqlMonitor) fail() {
	if m.db != nil {
		m.db.Close()
		m.db = nil
	}
}

func captureLoopMySQL(c *control.Controller, slot, sourceDSN, sinkDSN string, schema *schemaChecker) {
	src, sink := &mysqlMonitor{dsn: sourceDSN}, &monitor{dsn: sinkDSN}
	// The schema check runs on the same single monitoring connection, without the reach count (schema_observe_engines.go).
	observe := func(ctx context.Context, a *control.Approval) (control.SourceSchema, string, error) {
		db, e := src.get()
		if e == nil {
			var s control.SourceSchema
			var head string
			if s, head, e = observeSchemaMySQL(ctx, db, a.Names(), false); e == nil {
				return s, head, nil
			}
		}
		src.fail()
		return control.SourceSchema{}, "", e
	}
	for n := 1; ; n++ {
		c.UpdateCapture(sampleCaptureMySQL(src, sink, slot))
		schema.sample(n, observe, sink)
		time.Sleep(time.Second)
	}
}

func sampleCaptureMySQL(src *mysqlMonitor, sink *monitor, slot string) control.CaptureMetrics {
	m := control.CaptureMetrics{At: time.Now(), SinkLagBytes: -1}
	sampleSink(sink, slot, &m)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	db, e := src.get()
	var executed string
	var covered sql.NullBool
	if e == nil {
		e = db.QueryRowContext(ctx, `SELECT @@GLOBAL.gtid_executed, GTID_SUBSET(@@GLOBAL.gtid_purged, ?)`,
			mysqlRestartSet(m.SinkPosition)).Scan(&executed, &covered)
	}
	if e != nil {
		m.Error = strings.TrimPrefix(m.Error+"; source: "+e.Error(), "; ")
		src.fail()
		return m
	}
	m.SourceOK = true
	switch {
	case !m.SinkOK || m.SinkPosition == "":
		m.WALStatus = "missing" // nothing retained yet: the collector starts from a snapshot
	case covered.Valid && covered.Bool:
		m.WALStatus = "reserved"
	default:
		m.WALStatus = "lost"
	}
	if uuid, p, ok := sourcePosition(m.SinkPosition); ok && uuid != "" {
		if h, ok := gtidHead(executed, uuid); ok {
			m.SinkLagTxns = max(h-p, 0)
		}
	}
	return m
}
