package main

import (
	"context"
	"crypto/tls"
	"database/sql"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"

	gomysql "github.com/go-mysql-org/go-mysql/mysql"
	"github.com/go-mysql-org/go-mysql/replication"
	"github.com/google/uuid"
)

// MySQL binlog (ROW, GTID) from the source or a replica with log_replica_updates.
// Position = GTID sequence number (8 bytes, big-endian); resume = GTID set "uuid:1-N".
// The test environment resets GTIDs so one source UUID with contiguous numbers holds.

var gtidRange = regexp.MustCompile(`^([0-9a-fA-F-]{36}):1(?:-(\d+))?$`)

func gnoBytes(n int64) []byte {
	b := make([]byte, 8)
	binary.BigEndian.PutUint64(b, uint64(n))
	return b
}

// parseExecuted returns the source UUID and the highest GTID number of a single-UUID set.
func parseExecuted(set string) (string, int64, error) {
	set = strings.TrimSpace(strings.ReplaceAll(set, "\n", ""))
	if set == "" {
		return "", 0, nil
	}
	m := gtidRange.FindStringSubmatch(set)
	if m == nil {
		return "", 0, fmt.Errorf("unsupported GTID set %q (expected one source uuid:1-N)", set)
	}
	n := int64(1)
	if m[2] != "" {
		n, _ = strconv.ParseInt(m[2], 10, 64)
	}
	return strings.ToLower(m[1]), n, nil
}

type mysqlCapturer struct {
	host  string
	port  uint16
	user  string
	pass  string
	dsn   string
	sink  *Sink
	srvID uint32
}

// resync reads gtid_executed first, then a consistent snapshot without any global lock.
// Transactions committed between the two are replayed from the resume set afterwards;
// position-guarded upserts make that overlap converge to the source state.
func (c *mysqlCapturer) resync(ctx context.Context, reason string, gapFrom []byte) (string, error) {
	db, err := sql.Open("mysql", c.dsn)
	if err != nil {
		return "", err
	}
	defer db.Close()
	conn, err := db.Conn(ctx)
	if err != nil {
		return "", err
	}
	defer conn.Close()
	var executed string
	if err = conn.QueryRowContext(ctx, `SELECT @@GLOBAL.gtid_executed`).Scan(&executed); err != nil {
		return "", err
	}
	id, gno, err := parseExecuted(executed)
	if err != nil {
		return "", err
	}
	if _, err = conn.ExecContext(ctx, `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY`); err != nil {
		return "", err
	}
	defer conn.ExecContext(ctx, `ROLLBACK`)
	rows, err := conn.QueryContext(ctx, `SELECT id,val,note,ver FROM cdc_src`)
	if err != nil {
		return "", err
	}
	var snap []Change
	for rows.Next() {
		var ch Change
		if err = rows.Scan(&ch.ID, &ch.Val, &ch.Note, &ch.Ver); err != nil {
			return "", err
		}
		snap = append(snap, ch)
	}
	if err = rows.Err(); err != nil {
		return "", err
	}
	resume := ""
	if id != "" {
		resume = fmt.Sprintf("%s:1-%d", id, gno)
	}
	return resume, c.sink.Resync(ctx, gnoBytes(gno), resume, snap, reason, gapFrom)
}

// testTLS accepts the self-signed certificate the MySQL container generates, and only
// for a loopback test container or a test container named in VERDANDI_CDC_TEST_TLS_HOSTS
// (comma-separated; the protection test reaches containers by name on a private network).
// Any other host must be given a verified TLS setup.
func testTLS(host string) *tls.Config {
	allowed := host == "127.0.0.1" || host == "localhost"
	for _, h := range strings.Split(os.Getenv("VERDANDI_CDC_TEST_TLS_HOSTS"), ",") {
		allowed = allowed || (h != "" && h == host)
	}
	if !allowed {
		panic("unverified TLS is limited to named test containers; configure a CA for " + host)
	}
	return &tls.Config{InsecureSkipVerify: true}
}

func quietLogger() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

func (c *mysqlCapturer) syncer() *replication.BinlogSyncer {
	return replication.NewBinlogSyncer(replication.BinlogSyncerConfig{
		ServerID: c.srvID, Flavor: "mysql", Host: c.host, Port: c.port, User: c.user, Password: c.pass,
		TLSConfig: testTLS(c.host), Logger: quietLogger(),
	})
}

func purged(err error) bool {
	var me *gomysql.MyError
	if errors.As(err, &me) && me.Code == 1236 {
		return true
	}
	return err != nil && strings.Contains(err.Error(), "1236")
}

func mysqlValue(v any) string {
	switch t := v.(type) {
	case nil:
		return ""
	case []byte:
		return string(t)
	default:
		return fmt.Sprint(t)
	}
}

func mysqlChange(table string, names []string, row []any, deleted bool) Change {
	m := map[string]string{}
	for i, v := range row {
		if i < len(names) {
			m[strings.ToLower(names[i])] = mysqlValue(v)
		}
	}
	n := func(k string) int64 { v, _ := strconv.ParseInt(m[k], 10, 64); return v }
	return Change{Table: strings.ToLower(table), ID: n("id"), Val: n("val"), Ver: n("ver"), Note: m["note"],
		Token: m["token"], Ops: n("ops"), Deleted: deleted}
}

func captureMySQL(addr, user, pass, dsn, sinkDSN, slot string, serverID int, seconds int) {
	ctx := context.Background()
	host, portStr, _ := strings.Cut(addr, ":")
	port, err := strconv.Atoi(portStr)
	must(err)
	sink, err := openSink(ctx, sinkDSN, slot)
	must(err)
	defer sink.Close(ctx)
	c := &mysqlCapturer{host: host, port: uint16(port), user: user, pass: pass, dsn: dsn, sink: sink, srvID: uint32(serverID)}
	cursor, resume, have, err := sink.Cursor(ctx)
	must(err)
	if !have {
		resume, err = c.resync(ctx, "initial sync", nil)
		must(err)
	}
	if os.Getenv("VERDANDI_CDC_START") == "slot" && resume != "" {
		// Test mode: resume 3 transactions behind the sink cursor to force re-delivery.
		if id, gno, e := parseExecuted(resume); e == nil && gno > 3 {
			resume = fmt.Sprintf("%s:1-%d", id, gno-3)
		}
	}
	deadline := time.Now().Add(time.Duration(seconds) * time.Second)
	for {
		s := c.syncer()
		set, err := gomysql.ParseGTIDSet("mysql", resume)
		must(err)
		stream, err := s.StartSyncGTID(set)
		must(err)
		event("capture_started", map[string]any{"slot": slot, "start": resume})
		var gno int64
		var sid string
		var changes []Change
		restart := false
		for seconds <= 0 || time.Now().Before(deadline) {
			// An idle collector applies nothing, so Apply never flushes; flush here (at most once a second) so the
			// tail of the lag log and trace is on disk soon after the load stops (as in pg.go, review round 4).
			must(sink.flushLogs(false))
			rctx, cancel := context.WithTimeout(ctx, 2*time.Second)
			ev, err := stream.GetEvent(rctx)
			cancel()
			if errors.Is(err, context.DeadlineExceeded) {
				continue
			}
			if purged(err) {
				// The binlog needed to resume is gone: record the gap, rebuild from a snapshot.
				s.Close()
				must(sink.Gap(ctx, cursor, "binlog purged: "+err.Error()))
				resume, err = c.resync(ctx, "binlog purged", cursor)
				must(err)
				cursor, _, _, err = sink.Cursor(ctx)
				must(err)
				restart = true
				break
			}
			must(err)
			switch e := ev.Event.(type) {
			case *replication.GTIDEvent:
				u, err := uuid.FromBytes(e.SID)
				must(err)
				sid, gno, changes = u.String(), e.GNO, nil
			case *replication.RowsEvent:
				names := e.Table.ColumnNameString()
				table := string(e.Table.Table)
				switch ev.Header.EventType {
				case replication.WRITE_ROWS_EVENTv1, replication.WRITE_ROWS_EVENTv2:
					for _, r := range e.Rows {
						changes = append(changes, mysqlChange(table, names, r, false))
					}
				case replication.UPDATE_ROWS_EVENTv1, replication.UPDATE_ROWS_EVENTv2, replication.PARTIAL_UPDATE_ROWS_EVENT:
					for i := 1; i < len(e.Rows); i += 2 { // before/after pairs
						changes = append(changes, mysqlChange(table, names, e.Rows[i], false))
					}
				case replication.DELETE_ROWS_EVENTv1, replication.DELETE_ROWS_EVENTv2:
					for _, r := range e.Rows {
						changes = append(changes, mysqlChange(table, names, r, true))
					}
				}
			case *replication.XIDEvent:
				if len(changes) > 0 {
					pos := gnoBytes(gno)
					_, err := sink.Apply(ctx, fmt.Sprintf("mysql:%s:%d", sid, gno), pos, fmt.Sprintf("%s:1-%d", sid, gno), changes)
					must(err)
					cursor = pos
				}
				changes = nil
			}
		}
		s.Close()
		if !restart {
			return
		}
	}
}
