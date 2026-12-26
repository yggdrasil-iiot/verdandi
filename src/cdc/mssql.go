package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/hex"
	"fmt"
	"os"
	"sort"
	"time"
)

// SQL Server CDC: the capture job copies committed changes from the transaction log
// into change tables; this reader polls them. Position = __$start_lsn (10 bytes, the
// commit LSN, already big-endian); within a transaction __$seqval orders the rows.
// There is no server-side subscriber state: the CDC cleanup job's retention is the
// limit, and a cursor below the capture instance's min LSN is a gap.

var mssqlInstances = []struct{ instance, table, cols string }{
	{"dbo_cdc_src", "cdc_src", "id, val, note, ver, CAST(NULL AS varchar(64)), CAST(0 AS int)"},
	{"dbo_cdc_audit", "cdc_audit", "CAST(0 AS bigint), CAST(0 AS bigint), CAST(N'' AS nvarchar(1)), CAST(0 AS bigint), token, ops"},
}

type mssqlRow struct {
	lsn, seq []byte
	op       int
	ch       Change
}

func lsnScalar(ctx context.Context, db *sql.DB, q string, args ...any) ([]byte, error) {
	var b []byte
	err := db.QueryRowContext(ctx, q, args...).Scan(&b)
	return b, err
}

// resyncMSSQL takes the captured max LSN first, then reads cdc_src. Every change with a
// higher LSN is replayed afterwards, so a READ COMMITTED read converges without
// enabling snapshot isolation on the source. NOLOCK is not used: it could read rolled
// back values that are never replayed.
func resyncMSSQL(ctx context.Context, db *sql.DB, sink *Sink, reason string, gapFrom []byte) ([]byte, error) {
	point, err := lsnScalar(ctx, db, `SELECT sys.fn_cdc_get_max_lsn()`)
	if err != nil {
		return nil, err
	}
	rows, err := db.QueryContext(ctx, `SELECT id,val,note,ver FROM dbo.cdc_src`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var snap []Change
	for rows.Next() {
		var ch Change
		if err = rows.Scan(&ch.ID, &ch.Val, &ch.Note, &ch.Ver); err != nil {
			return nil, err
		}
		snap = append(snap, ch)
	}
	if err = rows.Err(); err != nil {
		return nil, err
	}
	return point, sink.Resync(ctx, point, hex.EncodeToString(point), snap, reason, gapFrom)
}

func captureMSSQL(dsn, sinkDSN, slot string, seconds int) {
	ctx := context.Background()
	db, err := sql.Open("sqlserver", dsn)
	must(err)
	defer db.Close()
	sink, err := openSink(ctx, sinkDSN, slot)
	must(err)
	defer sink.Close(ctx)
	cursor, _, have, err := sink.Cursor(ctx)
	must(err)
	if !have {
		cursor, err = resyncMSSQL(ctx, db, sink, "initial sync", nil)
		must(err)
	}
	if os.Getenv("VERDANDI_CDC_START") == "slot" {
		// Test mode: resume from 3 applied transactions back to force re-delivery.
		var back []byte
		if sink.conn.QueryRow(ctx, `SELECT src_pos FROM sink_txns WHERE slot=$1 ORDER BY src_pos DESC OFFSET 3 LIMIT 1`, slot).Scan(&back) == nil {
			cursor = back
		}
	}
	event("capture_started", map[string]any{"slot": slot, "start": hex.EncodeToString(cursor)})
	deadline := time.Now().Add(time.Duration(seconds) * time.Second)
	for seconds <= 0 || time.Now().Before(deadline) {
		// An idle collector applies nothing, so Apply never flushes; flush here (at most once a second) so the
		// tail of the lag log and trace is on disk soon after the load stops (as in pg.go, review round 4).
		must(sink.flushLogs(false))
		from, err := lsnScalar(ctx, db, `SELECT sys.fn_cdc_increment_lsn(@p1)`, cursor)
		must(err)
		to, err := lsnScalar(ctx, db, `SELECT sys.fn_cdc_get_max_lsn()`)
		must(err)
		// A change table cleaned past our position means lost changes: gap, then resync.
		lost := ""
		for _, ci := range mssqlInstances {
			min, err := lsnScalar(ctx, db, `SELECT sys.fn_cdc_get_min_lsn(@p1)`, ci.instance)
			must(err)
			if bytes.Compare(min, from) > 0 {
				lost = fmt.Sprintf("%s min_lsn %x > next %x", ci.instance, min, from)
			}
		}
		if lost != "" {
			must(sink.Gap(ctx, cursor, "CDC retention cleanup: "+lost))
			cursor, err = resyncMSSQL(ctx, db, sink, "CDC retention cleanup", cursor)
			must(err)
			continue
		}
		if bytes.Compare(from, to) > 0 {
			time.Sleep(500 * time.Millisecond)
			continue
		}
		var all []mssqlRow
		for _, ci := range mssqlInstances {
			q := fmt.Sprintf(`SELECT __$start_lsn, __$seqval, __$operation, %s FROM cdc.fn_cdc_get_all_changes_%s(@p1, @p2, N'all')`, ci.cols, ci.instance)
			rs, err := db.QueryContext(ctx, q, from, to)
			must(err)
			for rs.Next() {
				var r mssqlRow
				var token sql.NullString
				var ops int64
				must(rs.Scan(&r.lsn, &r.seq, &r.op, &r.ch.ID, &r.ch.Val, &r.ch.Note, &r.ch.Ver, &token, &ops))
				r.ch.Table, r.ch.Token, r.ch.Ops, r.ch.Deleted = ci.table, token.String, ops, r.op == 1
				all = append(all, r)
			}
			must(rs.Err())
			rs.Close()
		}
		sort.Slice(all, func(i, j int) bool {
			if c := bytes.Compare(all[i].lsn, all[j].lsn); c != 0 {
				return c < 0
			}
			return bytes.Compare(all[i].seq, all[j].seq) < 0
		})
		for i := 0; i < len(all); {
			j := i
			var changes []Change
			for ; j < len(all) && bytes.Equal(all[j].lsn, all[i].lsn); j++ {
				changes = append(changes, all[j].ch)
			}
			key := "mssql:" + hex.EncodeToString(all[i].lsn)
			_, err := sink.Apply(ctx, key, all[i].lsn, hex.EncodeToString(all[i].lsn), changes)
			must(err)
			cursor = all[i].lsn
			i = j
		}
		// Advance past LSNs that carried no changes for our tables.
		cursor = to
	}
}
