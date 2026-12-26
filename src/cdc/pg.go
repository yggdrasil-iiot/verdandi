package main

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"strconv"
	"time"

	"github.com/jackc/pglogrepl"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgproto3"
)

// PostgreSQL logical decoding (pgoutput) from a primary or a physical standby.
// Position = commit LSN (8 bytes, big-endian); resume = transaction end LSN.

func lsnBytes(l pglogrepl.LSN) []byte {
	b := make([]byte, 8)
	binary.BigEndian.PutUint64(b, uint64(l))
	return b
}

func pgColumns(rel *pglogrepl.RelationMessage, t *pglogrepl.TupleData) map[string]string {
	out := map[string]string{}
	for i, c := range t.Columns {
		if c.DataType == 't' {
			out[rel.Columns[i].Name] = string(c.Data)
		}
	}
	return out
}

func pgChange(rel *pglogrepl.RelationMessage, m map[string]string, deleted bool) Change {
	n := func(k string) int64 { v, _ := strconv.ParseInt(m[k], 10, 64); return v }
	return Change{Table: rel.RelationName, ID: n("id"), Val: n("val"), Ver: n("ver"), Note: m["note"],
		Token: m["token"], Ops: n("ops"), Deleted: deleted}
}

type pgCapturer struct {
	slot, sourceDSN string
	repl            *pgconn.PgConn
	sink            *Sink
	acked           pglogrepl.LSN
}

func (c *pgCapturer) ack(ctx context.Context, lsn pglogrepl.LSN) error {
	if lsn > c.acked {
		c.acked = lsn
	}
	return pglogrepl.SendStandbyStatusUpdate(ctx, c.repl, pglogrepl.StandbyStatusUpdate{
		WALWritePosition: c.acked, WALFlushPosition: c.acked, WALApplyPosition: c.acked})
}

// resync creates the slot with an exported snapshot and copies cdc_src inside it.
func (c *pgCapturer) resync(ctx context.Context, reason string, gapFrom []byte) (pglogrepl.LSN, error) {
	res, e := pglogrepl.CreateReplicationSlot(ctx, c.repl, c.slot, "pgoutput",
		pglogrepl.CreateReplicationSlotOptions{SnapshotAction: "EXPORT_SNAPSHOT", Mode: pglogrepl.LogicalReplication})
	if e != nil {
		return 0, fmt.Errorf("create slot: %w", e)
	}
	point, e := pglogrepl.ParseLSN(res.ConsistentPoint)
	if e != nil {
		return 0, e
	}
	src, e := pgx.Connect(ctx, c.sourceDSN)
	if e != nil {
		return 0, e
	}
	defer src.Close(ctx)
	stx, e := src.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if e != nil {
		return 0, e
	}
	defer stx.Rollback(ctx)
	if _, e = stx.Exec(ctx, "SET TRANSACTION SNAPSHOT '"+res.SnapshotName+"'"); e != nil {
		return 0, fmt.Errorf("import snapshot: %w", e)
	}
	rows, e := stx.Query(ctx, "SELECT id,val,note,ver FROM cdc_src")
	if e != nil {
		return 0, e
	}
	var snap []Change
	for rows.Next() {
		var ch Change
		if e = rows.Scan(&ch.ID, &ch.Val, &ch.Note, &ch.Ver); e != nil {
			return 0, e
		}
		snap = append(snap, ch)
	}
	if e = rows.Err(); e != nil {
		return 0, e
	}
	return point, c.sink.Resync(ctx, lsnBytes(point), point.String(), snap, reason, gapFrom)
}

func (c *pgCapturer) start(ctx context.Context) (pglogrepl.LSN, error) {
	cursor, resume, have, e := c.sink.Cursor(ctx)
	if e != nil {
		return 0, e
	}
	src, e := pgx.Connect(ctx, c.sourceDSN)
	if e != nil {
		return 0, e
	}
	var walStatus *string
	var conflicting *bool
	found := true
	e = src.QueryRow(ctx, `SELECT wal_status, conflicting FROM pg_replication_slots WHERE slot_name=$1`, c.slot).Scan(&walStatus, &conflicting)
	src.Close(ctx)
	if errors.Is(e, pgx.ErrNoRows) {
		found = false
	} else if e != nil {
		return 0, e
	}
	lost := found && ((walStatus != nil && *walStatus == "lost") || (conflicting != nil && *conflicting))
	openGap, e := c.sink.OpenGap(ctx)
	if e != nil {
		return 0, e
	}
	switch {
	case !found && !have:
		return c.resync(ctx, "initial sync", nil)
	case !have:
		// Crash between slot creation and the snapshot's sink commit: nothing captured yet.
		if e = pglogrepl.DropReplicationSlot(ctx, c.repl, c.slot, pglogrepl.DropReplicationSlotOptions{}); e != nil {
			return 0, fmt.Errorf("drop orphan slot: %w", e)
		}
		event("orphan_slot_dropped", map[string]any{"slot": c.slot})
		return c.resync(ctx, "initial sync after orphan slot", nil)
	case openGap:
		// Crash during a gap resync: the replacement slot starts ahead of the old cursor,
		// so resuming from the cursor would skip changes. Redo the resync.
		if found {
			if e = pglogrepl.DropReplicationSlot(ctx, c.repl, c.slot, pglogrepl.DropReplicationSlotOptions{}); e != nil {
				return 0, fmt.Errorf("drop slot of unfinished resync: %w", e)
			}
		}
		event("unfinished_resync_restarted", map[string]any{"slot": c.slot})
		return c.resync(ctx, "resync restarted after crash", cursor)
	case !found || lost:
		reason := "slot missing"
		if lost {
			reason = fmt.Sprintf("slot invalidated wal_status=%v conflicting=%v", deref(walStatus), derefBool(conflicting))
			if e = pglogrepl.DropReplicationSlot(ctx, c.repl, c.slot, pglogrepl.DropReplicationSlotOptions{}); e != nil {
				return 0, fmt.Errorf("drop lost slot: %w", e)
			}
		}
		if e = c.sink.Gap(ctx, cursor, reason); e != nil {
			return 0, e
		}
		return c.resync(ctx, reason, cursor)
	}
	return pglogrepl.ParseLSN(resume)
}

func deref(s *string) string {
	if s == nil {
		return "null"
	}
	return *s
}
func derefBool(b *bool) string {
	if b == nil {
		return "null"
	}
	return strconv.FormatBool(*b)
}

func capturePG(replDSN, sourceDSN, sinkDSN, slot string, seconds int) {
	ctx := context.Background()
	repl, e := pgconn.Connect(ctx, replDSN)
	must(e)
	defer repl.Close(ctx)
	sink, e := openSink(ctx, sinkDSN, slot)
	must(e)
	defer sink.Close(ctx)
	c := &pgCapturer{slot: slot, sourceDSN: sourceDSN, repl: repl, sink: sink}
	startLSN, e := c.start(ctx)
	must(e)
	c.acked = startLSN
	requested := startLSN
	if os.Getenv("VERDANDI_CDC_START") == "slot" {
		// Test mode: resume from the slot's confirmed position instead of the sink cursor,
		// as an at-least-once transport would, so re-delivery must be absorbed by the sink.
		requested = 0
	}
	must(pglogrepl.StartReplication(ctx, repl, slot, requested, pglogrepl.StartReplicationOptions{
		PluginArgs: []string{"proto_version '1'", "publication_names 'verdandi_pub'"}}))
	event("capture_started", map[string]any{"slot": slot, "start": startLSN.String()})
	relations := map[uint32]*pglogrepl.RelationMessage{}
	var xid uint32
	var changes []Change
	deadline := time.Now().Add(time.Duration(seconds) * time.Second)
	nextStatus := time.Now().Add(5 * time.Second)
	for seconds <= 0 || time.Now().Before(deadline) {
		if time.Now().After(nextStatus) {
			must(c.ack(ctx, c.acked))
			// An idle collector applies nothing, so Apply never flushes; without this the tail of the lag
			// log and trace stays buffered until exit (review round 4).
			must(sink.flushLogs(false))
			nextStatus = time.Now().Add(5 * time.Second)
		}
		rctx, cancel := context.WithDeadline(ctx, nextStatus)
		raw, e := repl.ReceiveMessage(rctx)
		cancel()
		if e != nil {
			if pgconn.Timeout(e) {
				continue
			}
			panic(e)
		}
		if er, ok := raw.(*pgproto3.ErrorResponse); ok {
			panic(fmt.Errorf("replication error: %s %s", er.Code, er.Message))
		}
		msg, ok := raw.(*pgproto3.CopyData)
		if !ok {
			continue
		}
		switch msg.Data[0] {
		case pglogrepl.PrimaryKeepaliveMessageByteID:
			k, e := pglogrepl.ParsePrimaryKeepaliveMessage(msg.Data[1:])
			must(e)
			if k.ReplyRequested {
				nextStatus = time.Time{} // reply with the sink-committed position only
			}
		case pglogrepl.XLogDataByteID:
			x, e := pglogrepl.ParseXLogData(msg.Data[1:])
			must(e)
			m, e := pglogrepl.Parse(x.WALData)
			must(e)
			switch m := m.(type) {
			case *pglogrepl.RelationMessage:
				relations[m.RelationID] = m
			case *pglogrepl.BeginMessage:
				xid, changes = m.Xid, nil
			case *pglogrepl.InsertMessage:
				r := relations[m.RelationID]
				changes = append(changes, pgChange(r, pgColumns(r, m.Tuple), false))
			case *pglogrepl.UpdateMessage:
				r := relations[m.RelationID]
				changes = append(changes, pgChange(r, pgColumns(r, m.NewTuple), false))
			case *pglogrepl.DeleteMessage:
				r := relations[m.RelationID]
				changes = append(changes, pgChange(r, pgColumns(r, m.OldTuple), true))
			case *pglogrepl.CommitMessage:
				key := fmt.Sprintf("pg:%s:%d", m.CommitLSN, xid)
				_, e := sink.Apply(ctx, key, lsnBytes(m.CommitLSN), m.TransactionEndLSN.String(), changes)
				must(e)
				must(c.ack(ctx, m.TransactionEndLSN))
				changes = nil
			}
		}
	}
}
