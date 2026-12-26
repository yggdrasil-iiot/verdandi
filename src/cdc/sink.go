package main

import (
	"bufio"
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"

	"github.com/jackc/pgx/v5"
)

// The sink is engine-neutral. A source position is an opaque byte string whose
// byte order equals commit order for that engine (PostgreSQL LSN, MySQL GTID
// sequence, SQL Server LSN, Oracle SCN, all big-endian). Within a transaction,
// src_seq orders the changes.
const sinkSchema = `
CREATE TABLE IF NOT EXISTS sink_rows(id bigint PRIMARY KEY, val bigint, note text, ver bigint, deleted boolean NOT NULL,
  src_pos bytea NOT NULL, src_seq int NOT NULL);
CREATE TABLE IF NOT EXISTS sink_audit(token text PRIMARY KEY, txn_key text NOT NULL, src_pos bytea NOT NULL);
CREATE TABLE IF NOT EXISTS sink_txns(txn_key text PRIMARY KEY, src_pos bytea NOT NULL, events int NOT NULL,
  slot text NOT NULL, applied_utc timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sink_cursor(slot text PRIMARY KEY, src_pos bytea NOT NULL, resume text NOT NULL DEFAULT '',
  resyncs int NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sink_coverage(seq bigserial PRIMARY KEY, slot text NOT NULL, state text NOT NULL,
  from_pos bytea, to_pos bytea, detail text, utc timestamptz NOT NULL DEFAULT now());`

// Position-guarded upsert: an older or equal (pos, seq) never overwrites a newer one.
const upsert = `INSERT INTO sink_rows AS s(id,val,note,ver,deleted,src_pos,src_seq) VALUES($1,$2,$3,$4,$5,$6,$7)
ON CONFLICT(id) DO UPDATE SET val=EXCLUDED.val,note=EXCLUDED.note,ver=EXCLUDED.ver,deleted=EXCLUDED.deleted,
  src_pos=EXCLUDED.src_pos,src_seq=EXCLUDED.src_seq
WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)`

// Change is one row change of a captured table. Table is "cdc_src" or "cdc_audit".
type Change struct {
	Table        string
	ID, Val, Ver int64
	Note, Token  string
	Ops          int64
	Deleted      bool
}

type Sink struct {
	conn       *pgx.Conn
	slot       string
	applied    int
	duplicates int
	lagLog     *bufio.Writer // VERDANDI_CDC_LAGLOG: "token,sink_commit_mono_ns" per applied audit row
	lagFile    *os.File
	trace      *bufio.Writer // VERDANDI_CDC_TRACE: one traceRec per Apply call, for the C2s replay
	traceFile  *os.File
	flushedAt  int64 // CLOCK_MONOTONIC ns of the last lag/trace flush
}

// flushEvery bounds what a killed collector loses from the lag log and trace. Pilot P7 showed that a
// flush per transaction to the bind-mounted output directory slowed the collector until its lag
// diverged at 400 transactions/s; a lost tail shows up as unmatched tokens, never as wrong lag.
const flushEvery = int64(1e9)

func (s *Sink) flushLogs(force bool) error {
	now := monoNow()
	if !force && now-s.flushedAt < flushEvery {
		return nil
	}
	s.flushedAt = now
	for _, w := range []*bufio.Writer{s.lagLog, s.trace} {
		if w != nil {
			if err := w.Flush(); err != nil {
				return err
			}
		}
	}
	return nil
}

// traceRec is one sink call as the collector made it: when (CLOCK_MONOTONIC), and the exact
// arguments, so a replay drives the same sink code path with the same transactions.
type traceRec struct {
	MonoNS  int64    `json:"t"`
	TxnKey  string   `json:"key"`
	Pos     string   `json:"pos"` // hex
	Resume  string   `json:"resume"`
	Changes []Change `json:"changes"`
}

func openSink(ctx context.Context, dsn, slot string) (*Sink, error) {
	c, e := pgx.Connect(ctx, dsn)
	if e != nil {
		return nil, e
	}
	if _, e = c.Exec(ctx, sinkSchema); e != nil {
		return nil, e
	}
	s := &Sink{conn: c, slot: slot}
	if path := os.Getenv("VERDANDI_CDC_LAGLOG"); path != "" {
		// Records when each audit token's transaction was committed to the sink, on
		// CLOCK_MONOTONIC, for the end-to-end lag in plan v2.1 §9.
		if s.lagFile, e = os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644); e != nil {
			return nil, e
		}
		s.lagLog = bufio.NewWriterSize(s.lagFile, 1<<16)
	}
	if path := os.Getenv("VERDANDI_CDC_TRACE"); path != "" {
		if s.traceFile, e = os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644); e != nil {
			return nil, e
		}
		s.trace = bufio.NewWriterSize(s.traceFile, 1<<16)
	}
	return s, nil
}

// Cursor returns the last committed position and the engine's resume token.
func (s *Sink) Cursor(ctx context.Context) (pos []byte, resume string, ok bool, err error) {
	err = s.conn.QueryRow(ctx, `SELECT src_pos, resume FROM sink_cursor WHERE slot=$1`, s.slot).Scan(&pos, &resume)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, "", false, nil
	}
	return pos, resume, err == nil, err
}

// OpenGap reports whether the latest coverage record is a GAP that no resync has closed yet.
func (s *Sink) OpenGap(ctx context.Context) (bool, error) {
	var state string
	err := s.conn.QueryRow(ctx, `SELECT state FROM sink_coverage WHERE slot=$1 ORDER BY seq DESC LIMIT 1`, s.slot).Scan(&state)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	return state == "GAP", err
}

// Apply writes one source transaction, its key and the new cursor atomically.
// A re-delivered transaction (same key) changes nothing and reports dup=true.
func (s *Sink) Apply(ctx context.Context, txnKey string, pos []byte, resume string, changes []Change) (dup bool, err error) {
	if s.trace != nil {
		// Recorded at call time, before the sink work, so replay reproduces the arrival pattern.
		b, _ := json.Marshal(traceRec{monoNow(), txnKey, hex.EncodeToString(pos), resume, changes})
		s.trace.Write(append(b, '\n'))
	}
	checkpoint("before_sink_commit")
	tx, err := s.conn.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `INSERT INTO sink_txns(txn_key,src_pos,events,slot) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING`,
		txnKey, pos, len(changes), s.slot)
	if err != nil {
		return false, err
	}
	if dup = tag.RowsAffected() == 0; !dup {
		for i, c := range changes {
			if c.Table == "cdc_audit" {
				if !c.Deleted {
					_, err = tx.Exec(ctx, `INSERT INTO sink_audit VALUES($1,$2,$3) ON CONFLICT DO NOTHING`, c.Token, txnKey, pos)
				}
			} else {
				_, err = tx.Exec(ctx, upsert, c.ID, c.Val, c.Note, c.Ver, c.Deleted, pos, i)
			}
			if err != nil {
				return false, err
			}
		}
	}
	if _, err = tx.Exec(ctx, `INSERT INTO sink_cursor(slot,src_pos,resume) VALUES($1,$2,$3)
ON CONFLICT(slot) DO UPDATE SET src_pos=EXCLUDED.src_pos,resume=EXCLUDED.resume WHERE sink_cursor.src_pos<EXCLUDED.src_pos`,
		s.slot, pos, resume); err != nil {
		return false, err
	}
	if err = tx.Commit(ctx); err != nil {
		return false, err
	}
	if s.lagLog != nil && !dup {
		now := monoNow()
		for _, c := range changes {
			if c.Table == "cdc_audit" && !c.Deleted {
				fmt.Fprintf(s.lagLog, "%s,%d\n", c.Token, now)
			}
		}
	}
	if err := s.flushLogs(false); err != nil {
		return false, err
	}
	if dup {
		s.duplicates++
		event("duplicate_skipped", map[string]any{"txn": txnKey})
	} else {
		s.applied++
	}
	checkpoint("after_sink_commit_before_ack")
	return dup, nil
}

func (s *Sink) Gap(ctx context.Context, from []byte, reason string) error {
	_, err := s.conn.Exec(ctx, `INSERT INTO sink_coverage(slot,state,from_pos,detail) VALUES($1,'GAP',$2,$3)`, s.slot, from, reason)
	if err == nil {
		event("gap_detected", map[string]any{"from": fmt.Sprintf("%x", from), "reason": reason})
	}
	return err
}

// Resync applies a consistent snapshot of cdc_src taken at point. Rows absent from
// the snapshot are tombstoned at point, closing any gap with the source state.
func (s *Sink) Resync(ctx context.Context, point []byte, resume string, rows []Change, reason string, gapFrom []byte) error {
	tx, err := s.conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err = tx.Exec(ctx, `CREATE TEMP TABLE snap(id bigint PRIMARY KEY, val bigint, note text, ver bigint) ON COMMIT DROP`); err != nil {
		return err
	}
	src := make([][]any, len(rows))
	for i, r := range rows {
		src[i] = []any{r.ID, r.Val, r.Note, r.Ver}
	}
	if _, err = tx.CopyFrom(ctx, pgx.Identifier{"snap"}, []string{"id", "val", "note", "ver"}, pgx.CopyFromRows(src)); err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, `INSERT INTO sink_rows AS s(id,val,note,ver,deleted,src_pos,src_seq) SELECT id,val,note,ver,false,$1,0 FROM snap
ON CONFLICT(id) DO UPDATE SET val=EXCLUDED.val,note=EXCLUDED.note,ver=EXCLUDED.ver,deleted=false,src_pos=EXCLUDED.src_pos,src_seq=0
WHERE (s.src_pos,s.src_seq) < (EXCLUDED.src_pos,EXCLUDED.src_seq)`, point); err != nil {
		return err
	}
	tomb, err := tx.Exec(ctx, `UPDATE sink_rows s SET deleted=true,src_pos=$1,src_seq=0 WHERE NOT s.deleted AND (s.src_pos,s.src_seq)<($1,0)
AND NOT EXISTS (SELECT 1 FROM snap WHERE snap.id=s.id)`, point)
	if err != nil {
		return err
	}
	state := "INITIAL_SNAPSHOT"
	if gapFrom != nil {
		state = "GAP_RESYNCED"
	}
	if _, err = tx.Exec(ctx, `INSERT INTO sink_coverage(slot,state,from_pos,to_pos,detail) VALUES($1,$2,$3,$4,$5)`,
		s.slot, state, gapFrom, point, fmt.Sprintf("%s; snapshot rows=%d tombstoned=%d", reason, len(rows), tomb.RowsAffected())); err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, `INSERT INTO sink_cursor(slot,src_pos,resume,resyncs) VALUES($1,$2,$3,1)
ON CONFLICT(slot) DO UPDATE SET src_pos=EXCLUDED.src_pos,resume=EXCLUDED.resume,resyncs=sink_cursor.resyncs+1`, s.slot, point, resume); err != nil {
		return err
	}
	checkpoint("during_resync")
	if err = tx.Commit(ctx); err != nil {
		return err
	}
	event("resync", map[string]any{"state": state, "point": fmt.Sprintf("%x", point), "rows": len(rows), "tombstoned": tomb.RowsAffected(), "reason": reason})
	return nil
}

func (s *Sink) Close(ctx context.Context) {
	if s.lagLog != nil {
		s.lagLog.Flush()
		s.lagFile.Close()
	}
	if s.trace != nil {
		s.trace.Flush()
		s.traceFile.Close()
	}
	event("capture_stopped", map[string]any{"applied": s.applied, "duplicates_skipped": s.duplicates})
	s.conn.Close(ctx)
}
