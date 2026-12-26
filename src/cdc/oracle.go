package main

import (
	"context"
	"database/sql"
	"encoding/binary"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

// Oracle LogMiner (online catalog, committed data only) over archived and online redo.
// Position = commit SCN (8 bytes) + XID (usn, slot, seq; 4 bytes each), big-endian, so
// two transactions sharing a commit SCN still order strictly. Resume = the SCN mining
// must start from: the older of the last window end and the start SCN of the oldest
// transaction still open, so a long transaction is never cut at its beginning.
// Re-mined transactions are absorbed by the transaction key.

const oraOwner, oraPDB = "VERDANDI", "FREEPDB1"

// When LogMiner cannot say where a partial transaction began (START_SCN 0), the window
// start steps back, first by oraBackoffMin and doubling on each retry. The first redo of
// a transaction can sit a little below V$TRANSACTION.START_SCN, so small steps usually
// suffice; a step below the oldest available redo becomes a gap.
const oraBackoffMin = 64

func oraPos(commitSCN, usn, slt, sqn uint64) []byte {
	b := make([]byte, 20)
	binary.BigEndian.PutUint64(b, commitSCN)
	binary.BigEndian.PutUint32(b[8:], uint32(usn))
	binary.BigEndian.PutUint32(b[12:], uint32(slt))
	binary.BigEndian.PutUint32(b[16:], uint32(sqn))
	return b
}

func oraSCN(ctx context.Context, db *sql.Conn) (uint64, error) {
	var s uint64
	err := db.QueryRowContext(ctx, `SELECT CURRENT_SCN FROM V$DATABASE`).Scan(&s)
	return s, err
}

// oldestOpen returns the start SCN of the oldest open transaction, or fallback if none.
func oldestOpen(ctx context.Context, db *sql.Conn, fallback uint64) (uint64, error) {
	var s sql.NullInt64
	if err := db.QueryRowContext(ctx, `SELECT MIN(START_SCN) FROM V$TRANSACTION`).Scan(&s); err != nil {
		return 0, err
	}
	if s.Valid && uint64(s.Int64) < fallback {
		return uint64(s.Int64), nil
	}
	return fallback, nil
}

// mineBound returns an SCN no greater than the start of any transaction that is not yet
// committed when it returns. It reads the current SCN before sampling V$TRANSACTION:
// a transaction open at the sample has START_SCN >= the minimum found, and one that
// starts after the sample has START_SCN >= the SCN read first. Sampling open
// transactions after a window's end SCN instead would miss one that commits in between.
func mineBound(ctx context.Context, db *sql.Conn) (uint64, error) {
	scn, err := oraSCN(ctx, db)
	if err != nil {
		return 0, err
	}
	return oldestOpen(ctx, db, scn)
}

// oldestAvailable returns the lowest SCN still covered by archived or online redo.
func oldestAvailable(ctx context.Context, db *sql.Conn) (uint64, error) {
	var s sql.NullInt64
	err := db.QueryRowContext(ctx, `SELECT MIN(f) FROM (
  SELECT FIRST_CHANGE# f FROM V$ARCHIVED_LOG WHERE NAME IS NOT NULL AND DELETED='NO' AND STATUS='A'
  UNION ALL SELECT FIRST_CHANGE# FROM V$LOG WHERE ARCHIVED='NO')`).Scan(&s)
	return uint64(s.Int64), err
}

// resyncOracle reads cdc_src AS OF SCN point: an exact snapshot without locks. Mining
// restarts at the older of point and the oldest transaction open at that moment.
func resyncOracle(ctx context.Context, cdb, pdb *sql.Conn, sink *Sink, reason string, gapFrom []byte) (uint64, error) {
	from, err := mineBound(ctx, cdb) // before point: covers transactions open at point
	if err != nil {
		return 0, err
	}
	point, err := oraSCN(ctx, cdb)
	if err != nil {
		return 0, err
	}
	rows, err := pdb.QueryContext(ctx, fmt.Sprintf(`SELECT ID, VAL, NOTE, VER FROM %s.CDC_SRC AS OF SCN %d`, oraOwner, point))
	if err != nil {
		return 0, err
	}
	defer rows.Close()
	var snap []Change
	for rows.Next() {
		var ch Change
		if err = rows.Scan(&ch.ID, &ch.Val, &ch.Note, &ch.Ver); err != nil {
			return 0, err
		}
		snap = append(snap, ch)
	}
	if err = rows.Err(); err != nil {
		return 0, err
	}
	return from, sink.Resync(ctx, oraPos(point, 0, 0, 0), strconv.FormatUint(from, 10), snap, reason, gapFrom)
}

const oraAddLogs = `DECLARE n PLS_INTEGER := 0;
BEGIN
  FOR r IN (SELECT NAME FROM V$ARCHIVED_LOG WHERE NAME IS NOT NULL AND DELETED='NO' AND STATUS='A'
              AND NEXT_CHANGE# > :startscn AND FIRST_CHANGE# <= :endscn
              AND SEQUENCE# NOT IN (SELECT SEQUENCE# FROM V$LOG WHERE ARCHIVED='NO')
            ORDER BY SEQUENCE#) LOOP
    DBMS_LOGMNR.ADD_LOGFILE(r.NAME, CASE n WHEN 0 THEN DBMS_LOGMNR.NEW ELSE DBMS_LOGMNR.ADDFILE END); n := n + 1;
  END LOOP;
  FOR r IN (SELECT MIN(f.MEMBER) NAME FROM V$LOG l JOIN V$LOGFILE f ON f.GROUP# = l.GROUP#
            WHERE l.ARCHIVED='NO' GROUP BY l.SEQUENCE# ORDER BY l.SEQUENCE#) LOOP
    DBMS_LOGMNR.ADD_LOGFILE(r.NAME, CASE n WHEN 0 THEN DBMS_LOGMNR.NEW ELSE DBMS_LOGMNR.ADDFILE END); n := n + 1;
  END LOOP;
  DBMS_LOGMNR.START_LOGMNR(STARTSCN => :startscn, ENDSCN => :endscn,
    OPTIONS => DBMS_LOGMNR.DICT_FROM_ONLINE_CATALOG + DBMS_LOGMNR.COMMITTED_DATA_ONLY);
END;`

func oraMine(col string) string {
	r := fmt.Sprintf("DBMS_LOGMNR.MINE_VALUE(REDO_VALUE,'%s')", col)
	u := fmt.Sprintf("DBMS_LOGMNR.MINE_VALUE(UNDO_VALUE,'%s')", col)
	return "COALESCE(" + r + "," + u + ")"
}

var oraContents = fmt.Sprintf(`SELECT OPERATION_CODE, COMMIT_SCN, START_SCN, XIDUSN, XIDSLT, XIDSQN, TABLE_NAME, %s, %s, %s, %s, %s, %s
FROM V$LOGMNR_CONTENTS
WHERE (SRC_CON_NAME = '%s' AND SEG_OWNER = '%s' AND TABLE_NAME IN ('CDC_SRC','CDC_AUDIT') AND OPERATION_CODE IN (1,2,3))
   OR OPERATION_CODE = 7`,
	oraMine(oraOwner+".CDC_SRC.ID"), oraMine(oraOwner+".CDC_SRC.VAL"), oraMine(oraOwner+".CDC_SRC.NOTE"),
	oraMine(oraOwner+".CDC_SRC.VER"), oraMine(oraOwner+".CDC_AUDIT.TOKEN"), oraMine(oraOwner+".CDC_AUDIT.OPS"), oraPDB, oraOwner)

func captureOracle(cdbDSN, pdbDSN, sinkDSN, slot string, seconds int) {
	ctx := context.Background()
	cdbPool, err := sql.Open("oracle", cdbDSN)
	must(err)
	defer cdbPool.Close()
	pdbPool, err := sql.Open("oracle", pdbDSN)
	must(err)
	defer pdbPool.Close()
	cdb, err := cdbPool.Conn(ctx) // LogMiner state is per session
	must(err)
	pdb, err := pdbPool.Conn(ctx)
	must(err)
	sink, err := openSink(ctx, sinkDSN, slot)
	must(err)
	defer sink.Close(ctx)
	cursor, resume, have, err := sink.Cursor(ctx)
	must(err)
	var mineFrom uint64
	if !have {
		mineFrom, err = resyncOracle(ctx, cdb, pdb, sink, "initial sync", nil)
		must(err)
	} else {
		mineFrom, err = strconv.ParseUint(resume, 10, 64)
		must(err)
	}
	if os.Getenv("VERDANDI_CDC_START") == "slot" && mineFrom > 2000 {
		mineFrom -= 2000 // test mode: re-mine an earlier range to force re-delivery
	}
	event("capture_started", map[string]any{"slot": slot, "start": mineFrom})
	deadline := time.Now().Add(time.Duration(seconds) * time.Second)
	var backoff uint64
	for seconds <= 0 || time.Now().Before(deadline) {
		// An idle collector applies nothing, so Apply never flushes; flush here (at most once a second) so the
		// tail of the lag log and trace is on disk soon after the load stops (as in pg.go, review round 4).
		must(sink.flushLogs(false))
		next, err := mineBound(ctx, cdb) // sampled before end: the next window's start
		must(err)
		end, err := oraSCN(ctx, cdb)
		must(err)
		avail, err := oldestAvailable(ctx, cdb)
		must(err)
		if avail > mineFrom {
			// Redo needed from mineFrom is gone: record the gap, rebuild from a snapshot.
			must(sink.Gap(ctx, cursor, fmt.Sprintf("redo unavailable: need SCN %d, oldest available %d", mineFrom, avail)))
			mineFrom, err = resyncOracle(ctx, cdb, pdb, sink, "archived redo deleted", cursor)
			must(err)
			cursor, _, _, err = sink.Cursor(ctx)
			must(err)
			continue
		}
		if end <= mineFrom {
			time.Sleep(time.Second)
			continue
		}
		if _, err = cdb.ExecContext(ctx, oraAddLogs, sql.Named("startscn", mineFrom), sql.Named("endscn", end)); err != nil {
			// Missing or unreadable redo (deleted outside Oracle's knowledge included).
			if msg := err.Error(); strings.Contains(msg, "ORA-01291") || strings.Contains(msg, "ORA-01292") ||
				strings.Contains(msg, "ORA-01284") || strings.Contains(msg, "ORA-00308") || strings.Contains(msg, "ORA-27037") {
				must(sink.Gap(ctx, cursor, "LogMiner: "+err.Error()))
				mineFrom, err = resyncOracle(ctx, cdb, pdb, sink, "LogMiner missing log", cursor)
				must(err)
				continue
			}
			panic(err)
		}
		rs, err := cdb.QueryContext(ctx, oraContents)
		must(err)
		pending := map[string][]Change{}
		// A transaction that started before this window's start is returned only from the
		// window start on (its earlier redo was not mined). Applying it would publish a
		// partial transaction that the key would later shadow, so stop at the first one,
		// pull the window start back to its START_SCN and mine again.
		var retryFrom uint64
		for rs.Next() {
			var op int
			var cscn, sscn sql.NullInt64
			var usn, slt, sqn uint64
			var table, id, val, note, ver, tok, ops sql.NullString
			must(rs.Scan(&op, &cscn, &sscn, &usn, &slt, &sqn, &table, &id, &val, &note, &ver, &tok, &ops))
			if retryFrom != 0 {
				continue
			}
			xid := fmt.Sprintf("%d.%d.%d", usn, slt, sqn)
			if op != 7 {
				n := func(s sql.NullString) int64 { v, _ := strconv.ParseInt(strings.Trim(s.String, "'"), 10, 64); return v }
				pending[xid] = append(pending[xid], Change{Table: strings.ToLower(table.String), ID: n(id), Val: n(val), Ver: n(ver),
					Note: strings.Trim(note.String, "'"), Token: strings.Trim(tok.String, "'"), Ops: n(ops), Deleted: op == 2})
				continue
			}
			changes := pending[xid]
			delete(pending, xid)
			if len(changes) == 0 || !cscn.Valid {
				continue
			}
			// START_SCN below the window start, or 0 (start not in the mined range), means
			// the transaction began before the window: its earlier redo was not mined.
			if !sscn.Valid || uint64(sscn.Int64) < mineFrom {
				retryFrom = uint64(sscn.Int64)
				if retryFrom == 0 || retryFrom >= mineFrom {
					backoff = max(backoff*2, oraBackoffMin)
					retryFrom = mineFrom - min(mineFrom-1, backoff) // start unknown: step back
				}
				event("partial_transaction", map[string]any{"xid": xid, "start_scn": sscn.Int64, "window_start": mineFrom, "retry_from": retryFrom})
				continue
			}
			pos := oraPos(uint64(cscn.Int64), usn, slt, sqn)
			// resume stays at this window's start until the window completes.
			_, err := sink.Apply(ctx, fmt.Sprintf("oracle:%d:%s", cscn.Int64, xid), pos, strconv.FormatUint(mineFrom, 10), changes)
			must(err)
			cursor = pos
		}
		must(rs.Err())
		rs.Close()
		_, err = cdb.ExecContext(ctx, `BEGIN DBMS_LOGMNR.END_LOGMNR; END;`)
		must(err)
		if retryFrom != 0 {
			mineFrom = retryFrom // re-mine from the partial transaction's start; applied ones dedupe
			_, err = sink.conn.Exec(ctx, `UPDATE sink_cursor SET resume=$2 WHERE slot=$1`, slot, strconv.FormatUint(mineFrom, 10))
			must(err)
			continue
		}
		backoff = 0 // a complete window ends the step-back sequence
		if next > mineFrom {
			mineFrom = next
			// Persist the advanced mining start with the cursor (no-op if nothing applied).
			_, err = sink.conn.Exec(ctx, `UPDATE sink_cursor SET resume=$2 WHERE slot=$1`, slot, strconv.FormatUint(mineFrom, 10))
			must(err)
		}
		time.Sleep(time.Second)
	}
}
