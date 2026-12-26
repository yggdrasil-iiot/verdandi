package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"time"

	"verdandifanout/internal/control"
	"verdandifanout/internal/local"

	"github.com/jackc/pgx/v5"
)

// Capture metrics for the Governor (docs/VERTICAL-SLICE-PG-INTAKE-DESIGN-20261028.md §3.5). With
// VERDANDI_CAPTURE_SLOT set, the controller switches to the streaming capture policy and samples once per second:
//   - source (VERDANDI_CAPTURE_SOURCE): catalog queries on pg_replication_slots over one monitoring connection
//     (application_name verdandi-capture-metrics), for the slot's state and for the slots the Governor reports
//     (control.UnexpectedSlots; VERDANDI_CAPTURE_KNOWN_SLOTS declares the source's own slots, see
//     control.ParseKnownSlots);
//     it reads no table data; with VERDANDI_SCHEMA_CATALOG set, also the schema check (schema_check.go);
//   - sink (VERDANDI_CAPTURE_SINK): cursor, latest coverage record and the time since the last sink commit.
func startCaptureMetrics(c *control.Controller) {
	slot := os.Getenv("VERDANDI_CAPTURE_SLOT")
	if slot == "" {
		return
	}
	c.Streaming = true
	c.CapturePolicy = control.DefaultCapturePolicy
	// Both may be "@<path>" references (dsnRef), so that no password is in the environment.
	source := mustDSN(os.Getenv("VERDANDI_CAPTURE_SOURCE"))
	sink := mustDSN(os.Getenv("VERDANDI_CAPTURE_SINK"))
	if isMySQLDSN(source) {
		go captureLoopMySQL(c, slot, source, sink, newSchemaChecker(c, source))
		event("capture_metrics_started", map[string]any{"slot": slot, "source_engine": "mysql"})
		return
	}
	if isOracleDSN(source) {
		go captureLoopOracle(c, slot, source, sink, newSchemaChecker(c, source))
		event("capture_metrics_started", map[string]any{"slot": slot, "source_engine": "oracle"})
		return
	}
	if isMSSQLDSN(source) {
		go captureLoopMSSQL(c, slot, source, sink, parseCaptureInstances(os.Getenv("VERDANDI_CAPTURE_INSTANCES")))
		event("capture_metrics_started", map[string]any{"slot": slot, "source_engine": "mssql"})
		return
	}
	cfg, e := pgx.ParseConfig(source)
	if e != nil {
		panic(fmt.Errorf("VERDANDI_CAPTURE_SOURCE: %w", e))
	}
	known, e := control.ParseKnownSlots(os.Getenv("VERDANDI_CAPTURE_KNOWN_SLOTS"))
	if e != nil {
		panic(fmt.Errorf("VERDANDI_CAPTURE_KNOWN_SLOTS: %w", e))
	}
	expected := append([]control.Slot{{Name: slot, Type: "logical", Plugin: "pgoutput", Database: cfg.Database}}, known...)
	go captureLoop(c, slot, expected, source, sink, newSchemaChecker(c, source))
	event("capture_metrics_started", map[string]any{"slot": slot, "expected_slots": expected})
}

func lsnValue(s string) (int64, bool) {
	hi, lo, ok := strings.Cut(s, "/")
	if !ok {
		return 0, false
	}
	h, e1 := strconv.ParseUint(hi, 16, 32)
	l, e2 := strconv.ParseUint(lo, 16, 32)
	return int64(h<<32 | l), e1 == nil && e2 == nil
}

type monitor struct {
	dsn  string
	conn *pgx.Conn
}

func (m *monitor) get(ctx context.Context) (*pgx.Conn, error) {
	if m.conn != nil && !m.conn.IsClosed() {
		return m.conn, nil
	}
	cfg, e := pgx.ParseConfig(m.dsn)
	if e != nil {
		return nil, e
	}
	cfg.RuntimeParams["application_name"] = "verdandi-capture-metrics"
	cfg.ConnectTimeout = 2 * time.Second
	m.conn, e = pgx.ConnectConfig(ctx, cfg)
	return m.conn, e
}

func (m *monitor) fail() {
	if m.conn != nil {
		m.conn.Close(context.Background())
		m.conn = nil
	}
}

func captureLoop(c *control.Controller, slot string, expected []control.Slot, sourceDSN, sinkDSN string, schema *schemaChecker) {
	src, sink := &monitor{dsn: sourceDSN}, &monitor{dsn: sinkDSN}
	observe := func(ctx context.Context, a *control.Approval) (control.SourceSchema, string, error) {
		conn, e := src.get(ctx)
		if e == nil {
			var s control.SourceSchema
			var head string
			if s, head, e = observeSchema(ctx, conn, a.Names(), a.Publication); e == nil {
				return s, head, nil
			}
		}
		src.fail()
		return control.SourceSchema{}, "", e
	}
	for n := 1; ; n++ {
		c.UpdateCapture(sampleCapture(src, sink, slot, expected))
		schema.sample(n, observe, sink)
		time.Sleep(time.Second)
	}
}

func sampleCapture(src, sink *monitor, slot string, expected []control.Slot) control.CaptureMetrics {
	m := control.CaptureMetrics{At: time.Now(), SinkLagBytes: -1}
	// Each side has its own deadline, so a slow source cannot make the sink sample fail too.
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	var head string
	if conn, e := src.get(ctx); e != nil {
		m.Error = "source: " + e.Error()
		src.fail()
	} else if e = conn.QueryRow(ctx, `SELECT (CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END)::text,
			coalesce(pg_wal_lsn_diff(CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END, s.confirmed_flush_lsn), 0)::bigint,
			coalesce(pg_wal_lsn_diff(CASE WHEN pg_is_in_recovery() THEN pg_last_wal_replay_lsn() ELSE pg_current_wal_lsn() END, s.restart_lsn), 0)::bigint,
			coalesce(s.wal_status, 'missing'), coalesce(s.conflicting, false), pg_size_bytes(current_setting('max_slot_wal_keep_size'))
		FROM (SELECT 1) x LEFT JOIN pg_replication_slots s ON s.slot_name = $1`, slot).Scan(
		&head, &m.SlotLagBytes, &m.RetainedWALBytes, &m.WALStatus, &m.Conflicting, &m.WALCapBytes); e != nil {
		m.Error = "source: " + e.Error()
		src.fail()
	} else {
		m.SourceOK = true
		if all, e := sourceSlots(ctx, conn); e != nil {
			m.Error = "source slots: " + e.Error()
		} else {
			m.SlotsChecked, m.UnexpectedSlots = true, control.UnexpectedSlots(all, expected)
		}
	}
	sampleSink(sink, slot, &m)
	if h, ok := lsnValue(head); ok && m.SourceOK && m.SinkOK {
		if p, ok := lsnValue(m.SinkPosition); ok {
			m.SinkLagBytes = max(h-p, 0)
		}
	}
	return m
}

// sampleSink reads the sink side of a sample: cursor, latest coverage record and the time since the last commit.
func sampleSink(sink *monitor, slot string, m *control.CaptureMetrics) {
	var resume, coverage *string
	var age *float64
	ctx, cancelSink := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancelSink()
	if conn, e := sink.get(ctx); e != nil {
		m.Error = strings.TrimPrefix(m.Error+"; sink: "+e.Error(), "; ")
		sink.fail()
	} else if e = conn.QueryRow(ctx, `SELECT c.resume,
			(SELECT state FROM sink_coverage WHERE slot = $1 ORDER BY seq DESC LIMIT 1),
			(SELECT extract(epoch FROM clock_timestamp() - max(applied_utc)) * 1000 FROM sink_txns WHERE slot = $1)::float8
		FROM (SELECT 1) x LEFT JOIN sink_cursor c ON c.slot = $1`, slot).Scan(&resume, &coverage, &age); e != nil {
		m.Error = strings.TrimPrefix(m.Error+"; sink: "+e.Error(), "; ")
		sink.fail()
	} else {
		m.SinkOK = true
		if resume != nil {
			m.SinkPosition = *resume
		}
		if coverage != nil {
			m.Coverage = *coverage
		}
		if age != nil {
			m.SinkCommitAgeMS = int64(*age)
		}
	}
}

// sourceSlots lists every replication slot on the source, with the user of the session holding it.
func sourceSlots(ctx context.Context, conn *pgx.Conn) ([]control.Slot, error) {
	rows, e := conn.Query(ctx, `SELECT s.slot_name::text, s.slot_type, coalesce(s.plugin::text, ''), coalesce(s.database::text, ''),
			s.active, coalesce(a.usename::text, '')
		FROM pg_replication_slots s LEFT JOIN pg_stat_activity a ON a.pid = s.active_pid ORDER BY 1`)
	if e != nil {
		return nil, e
	}
	var all []control.Slot
	for rows.Next() {
		var s control.Slot
		if e = rows.Scan(&s.Name, &s.Type, &s.Plugin, &s.Database, &s.Active, &s.User); e != nil {
			rows.Close()
			return nil, e
		}
		all = append(all, s)
	}
	return all, rows.Err()
}

// collectorJob runs a collector command line in a Local Executor Job with a memory limit (§3.5), passing its
// output through, and exits with the collector's exit code. Killing this process closes the Job and with it
// the collector.
//
//	collector-job <memory-mib> <program> [args...]
func collectorJob(mem int, args []string) {
	cmd := exec.Command(args[0], args[1:]...)
	cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	job := (local.Executor{}).Start(cmd, mem, false)
	event("collector_job_started", map[string]any{"pid": cmd.Process.Pid, "memory_mib": mem})
	err := cmd.Wait()
	peak := local.PeakJobMemoryMiB(job)
	(local.Executor{}).Close(job)
	code := 0
	if x, ok := err.(*exec.ExitError); ok {
		code = x.ExitCode()
	} else if err != nil {
		panic(fmt.Errorf("collector job: %w", err))
	}
	event("collector_job_exit", map[string]any{"exit": code, "peak_job_mib": peak, "memory_mib": mem})
	os.Exit(code)
}
