// binlogimg prints the row-image column bitmaps of one GTID's rows events, read from a MySQL server's
// own binary log over the replication protocol (the mysql:8.4 image has no mysqlbinlog).
// Usage: binlogimg <host> <port> <user> <password> <uuid> <gno>
// Test-only: TLS is not verified and only 127.0.0.1 is accepted.
package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"fmt"
	"os"
	"strconv"
	"time"

	gomysql "github.com/go-mysql-org/go-mysql/mysql"
	"github.com/go-mysql-org/go-mysql/replication"
	"github.com/google/uuid"
)

func bits(b []byte, n int) []int {
	var out []int
	for i := 0; i < n; i++ {
		if b[i/8]&(1<<(uint(i)%8)) != 0 {
			out = append(out, i+1)
		}
	}
	return out
}

func main() {
	host, user, pass, sid := os.Args[1], os.Args[3], os.Args[4], os.Args[5]
	if host != "127.0.0.1" {
		panic("test-only tool: host must be 127.0.0.1")
	}
	port, _ := strconv.Atoi(os.Args[2])
	gno, _ := strconv.ParseInt(os.Args[6], 10, 64)
	s := replication.NewBinlogSyncer(replication.BinlogSyncerConfig{ServerID: 9801, Flavor: "mysql", Host: host,
		Port: uint16(port), User: user, Password: pass, TLSConfig: &tls.Config{InsecureSkipVerify: true}})
	defer s.Close()
	set, err := gomysql.ParseGTIDSet("mysql", fmt.Sprintf("%s:1-%d", sid, gno-1))
	if err != nil {
		panic(err)
	}
	st, err := s.StartSyncGTID(set)
	if err != nil {
		panic(err)
	}
	var cur int64
	var events []map[string]any
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	for {
		ev, err := st.GetEvent(ctx)
		if err != nil {
			panic(err)
		}
		switch e := ev.Event.(type) {
		case *replication.GTIDEvent:
			u, _ := uuid.FromBytes(e.SID)
			if u.String() == sid {
				cur = e.GNO
			} else {
				cur = 0
			}
		case *replication.RowsEvent:
			if cur == gno {
				n := int(e.ColumnCount)
				var rows [][]any
				rows = append(rows, e.Rows...)
				events = append(events, map[string]any{"type": ev.Header.EventType.String(), "table": string(e.Table.Table),
					"columns": n, "before_image_columns": bits(e.ColumnBitmap1, n),
					"after_image_columns": bits(e.ColumnBitmap2, n), "rows": rows})
			}
		case *replication.XIDEvent:
			if cur == gno {
				b, _ := json.MarshalIndent(map[string]any{"gtid": fmt.Sprintf("%s:%d", sid, gno), "events": events}, "", "  ")
				fmt.Println(string(b))
				return
			}
		}
	}
}
