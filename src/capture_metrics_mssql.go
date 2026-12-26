package main

import (
	"context"
	"database/sql"
	"encoding/hex"
	"strings"
	"time"

	"verdandifanout/internal/control"

	_ "github.com/microsoft/go-mssqldb"
)

// Capture metrics on a SQL Server source (step 6 of docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3.5):
// VERDANDI_CAPTURE_SOURCE as a sqlserver:// DSN selects this sampler. CDC keeps no per-reader state on the source;
// the change rows stay until the CDC cleanup job removes them, whoever has read them. The slot fields take that
// meaning:
//   - source: one monitoring connection (verdandi_monitor, experiments/vslice/mes_env_mssql.py: a database user with
//     SELECT on cdc.change_tables (capture_instance, start_lsn) and no table privilege) reads each capture instance's
//     low-water mark (cdc.change_tables.start_lsn, which the cleanup moves; sys.fn_cdc_get_min_lsn returns 0 without
//     SELECT on the captured columns, so it is not used);
//   - VERDANDI_CAPTURE_INSTANCES (comma-separated) names the collector's capture instances: only their low-water marks
//     count, and one of them absent from cdc.change_tables makes the status "missing". Unset, every capture instance
//     in the database counts (an unrelated instance can then report "lost" for changes the collector never reads);
//   - WALStatus "reserved" while every counted low-water mark is at or below the collector's restart LSN (the sink
//     cursor's resume text, the position its last gap check passed, src/intake-pg SqlServerMain), "lost" once the
//     cleanup removed change rows past it (the collector then records GAP and resyncs);
//   - no lag is measured: an LSN distance is not a count of bytes, transactions or changes, so SinkLagBytes is -1;
//     RetainedWALBytes and WALCapBytes stay 0 (the cleanup's retention bounds the change rows, not the collector),
//     so RETAINED_WAL_WARNING does not apply;
//   - the slot listing is not checked (no slot exists), and the schema check does not run on SQL Server yet.
// The sink side is the same as on PostgreSQL.

const mssqlLowWater = `SELECT capture_instance, CONVERT(varchar(22), start_lsn, 1) FROM cdc.change_tables`

// parseCaptureInstances reads VERDANDI_CAPTURE_INSTANCES: names separated by commas, blanks dropped.
func parseCaptureInstances(s string) []string {
	var out []string
	for _, p := range strings.Split(s, ",") {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	return out
}

// mssqlLowWaterOf picks the highest low-water mark among the expected capture instances (all rows when none is
// expected) and the number counted; ok is false when an expected instance has no row or a counted mark is unreadable.
func mssqlLowWaterOf(rows map[string]string, expected []string) (high string, n int, ok bool) {
	var hb []byte
	take := func(v string) bool {
		b, okB := mssqlLSN(v)
		if !okB {
			return false
		}
		if hb == nil || string(b) > string(hb) {
			hb, high = b, v
		}
		n++
		return true
	}
	if len(expected) == 0 {
		for _, v := range rows {
			if !take(v) {
				return "", 0, false
			}
		}
		return high, n, true
	}
	for _, ci := range expected {
		v, present := rows[ci]
		if !present || !take(v) {
			return "", 0, false
		}
	}
	return high, n, true
}

func isMSSQLDSN(dsn string) bool { return strings.HasPrefix(strings.ToLower(dsn), "sqlserver://") }

// mssqlLSN reads a SQL Server LSN as Debezium writes it (0000002a:00000be8:004c, the collector's resume text) or as
// CONVERT(varchar, lsn, 1) writes it (0x0000002A00000BE8004C) into its 10 bytes, which compare as the LSNs do.
func mssqlLSN(s string) ([]byte, bool) {
	s = strings.TrimSpace(s)
	if p := strings.Split(s, ":"); len(p) == 3 {
		if len(p[0]) != 8 || len(p[1]) != 8 || len(p[2]) != 4 {
			return nil, false
		}
		s = p[0] + p[1] + p[2]
	} else if strings.HasPrefix(s, "0x") || strings.HasPrefix(s, "0X") {
		s = s[2:]
	} else {
		return nil, false
	}
	if len(s) != 20 {
		return nil, false
	}
	b, e := hex.DecodeString(s)
	return b, e == nil
}

// mssqlChangeStatus: "missing" with nothing retained yet (the collector starts from a snapshot), no capture instance
// counted or an expected one absent, "reserved" while the highest counted low-water mark is at or below the restart
// LSN, "lost" otherwise.
func mssqlChangeStatus(sinkOK bool, restart, lowWater string, instances int) string {
	r, ok := mssqlLSN(restart)
	w, okW := mssqlLSN(lowWater)
	switch {
	case !sinkOK || !ok || !okW || instances == 0:
		return "missing"
	case string(w) <= string(r):
		return "reserved"
	}
	return "lost"
}

type mssqlMonitor struct {
	dsn string
	db  *sql.DB
}

func (m *mssqlMonitor) get() (*sql.DB, error) {
	if m.db != nil {
		return m.db, nil
	}
	db, e := sql.Open("sqlserver", m.dsn)
	if e != nil {
		return nil, e
	}
	db.SetMaxOpenConns(1)
	db.SetMaxIdleConns(1)
	m.db = db
	return db, nil
}

func (m *mssqlMonitor) fail() {
	if m.db != nil {
		m.db.Close()
		m.db = nil
	}
}

func captureLoopMSSQL(c *control.Controller, slot, sourceDSN, sinkDSN string, instances []string) {
	src, sink := &mssqlMonitor{dsn: sourceDSN}, &monitor{dsn: sinkDSN}
	for {
		c.UpdateCapture(sampleCaptureMSSQL(src, sink, slot, instances))
		time.Sleep(time.Second)
	}
}

func sampleCaptureMSSQL(src *mssqlMonitor, sink *monitor, slot string, instances []string) control.CaptureMetrics {
	m := control.CaptureMetrics{At: time.Now(), SinkLagBytes: -1}
	sampleSink(sink, slot, &m)
	rows, e := readLowWater(src)
	if e != nil {
		m.Error = strings.TrimPrefix(m.Error+"; source: "+e.Error(), "; ")
		src.fail()
		return m
	}
	m.SourceOK = true
	low, n, ok := mssqlLowWaterOf(rows, instances)
	if !ok {
		low, n = "", 0
	}
	m.WALStatus = mssqlChangeStatus(m.SinkOK, m.SinkPosition, low, n)
	return m
}

func readLowWater(src *mssqlMonitor) (map[string]string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	db, e := src.get()
	if e != nil {
		return nil, e
	}
	r, e := db.QueryContext(ctx, mssqlLowWater)
	if e != nil {
		return nil, e
	}
	defer r.Close()
	rows := map[string]string{}
	for r.Next() {
		var ci string
		var low sql.NullString
		if e := r.Scan(&ci, &low); e != nil {
			return nil, e
		}
		rows[ci] = low.String
	}
	return rows, r.Err()
}
