// M1 (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §3): on MySQL 8.4, with G0 = the highest
// gno of @@GLOBAL.gtid_executed read just before START TRANSACTION WITH CONSISTENT SNAPSHOT and G1 the
// highest gno read just after it, is every transaction with gno <= G0 visible to the snapshot and
// every visible transaction's gno <= G1?
//
// Unregistered observation on verdandi-cdc-mysql (source, 58120) and verdandi-cdc-mysql-replica
// (replica, 58121), started by experiments/cdc/engine_mysql.py. Uses its own table
// verdandicdc.m1_marker. Writers insert one marker row per autocommit transaction from several
// connections at once; readers on both nodes take snapshots meanwhile and record the marker ids
// they see. Afterwards the source binlog, streamed over the
// replication protocol (go-mysql, as src/cdc/mysql.go), maps every marker id to its gno (the replica keeps
// the source GTIDs), and every snapshot is checked against the rule.
//
//	go run . -out ../results/m1.json [-seconds 60] [-writers 8]
package main

import (
	"context"
	"crypto/tls"
	"database/sql"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	gomysql "github.com/go-mysql-org/go-mysql/mysql"
	"github.com/go-mysql-org/go-mysql/replication"
	_ "github.com/go-sql-driver/mysql"
)

const pw = "verdandi-cdc-only" // local test fixture (experiments/cdc/cdc_matrix.py)

var gtidSet = regexp.MustCompile(`^([0-9a-fA-F-]{36}):1(?:-(\d+))?$`)

func maxGno(set string) (int64, error) {
	set = strings.TrimSpace(strings.ReplaceAll(set, "\n", ""))
	m := gtidSet.FindStringSubmatch(set)
	if m == nil {
		return 0, fmt.Errorf("unsupported GTID set %q", set)
	}
	if m[2] == "" {
		return 1, nil
	}
	return strconv.ParseInt(m[2], 10, 64)
}

type snap struct {
	Node    string  `json:"node"`
	T       float64 `json:"t"`
	G0      int64   `json:"g0"`
	G1      int64   `json:"g1"`
	G2      int64   `json:"g2"` // read after the snapshot's reads, before COMMIT
	Lo      int64   `json:"lo"` // ids <= Lo are counted, ids > Lo are listed
	LoCount int64   `json:"lo_count"`
	Seen    []int64 `json:"-"`
}

type nodeResult struct {
	Snapshots     int      `json:"snapshots"`
	Covered       int      `json:"covered"`         // snapshots whose counted prefix lies entirely at gno <= G0
	MissedBelowG0 int      `json:"missed_below_g0"` // markers with gno <= G0 not visible
	SeenAboveG1   int      `json:"seen_above_g1"`   // visible markers with gno > G1
	SeenAboveG2   int      `json:"seen_above_g2"`   // visible markers with gno > G2 (read after the snapshot's reads)
	MaxOverG1     int64    `json:"max_visible_gno_over_g1"`
	Undecided     int      `json:"undecided"` // markers with G0 < gno <= G1
	UndecidedVis  int      `json:"undecided_visible"`
	MaxWidth      int64    `json:"max_g1_minus_g0"`
	MeanWidth     float64  `json:"mean_g1_minus_g0"`
	NonPrefix     int      `json:"snapshots_not_gno_prefix"` // a visible marker above an invisible one
	Examples      []string `json:"violation_examples,omitempty"`
}

func open(port int) *sql.DB {
	db, err := sql.Open("mysql", fmt.Sprintf("root:%s@tcp(127.0.0.1:%d)/verdandicdc", pw, port))
	must(err)
	db.SetMaxOpenConns(32)
	return db
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	out := flag.String("out", "../results/m1.json", "result file")
	seconds := flag.Int("seconds", 60, "load duration")
	writers := flag.Int("writers", 8, "concurrent writer connections")
	margin := flag.Int64("margin", 4000, "ids below issued-margin are counted, not listed")
	flag.Parse()

	src, rep := open(58120), open(58121)
	must(src.Ping())
	must(rep.Ping())
	var version, replSettings string
	must(src.QueryRow("SELECT @@version").Scan(&version))
	must(rep.QueryRow("SELECT CONCAT(@@replica_parallel_workers, ' workers, preserve_commit_order=', @@replica_preserve_commit_order, ', ', @@replica_parallel_type)").Scan(&replSettings))
	var binlogOrder string
	must(src.QueryRow("SELECT CONCAT('binlog_order_commits=', @@binlog_order_commits, ', sync_binlog=', @@sync_binlog, ', isolation=', @@transaction_isolation)").Scan(&binlogOrder))
	_, err := src.Exec("DROP TABLE IF EXISTS m1_marker")
	must(err)
	_, err = src.Exec("CREATE TABLE m1_marker (id bigint PRIMARY KEY, w int NOT NULL) ENGINE=InnoDB")
	must(err)
	time.Sleep(2 * time.Second)
	var startSet string
	must(src.QueryRow("SELECT @@GLOBAL.gtid_executed").Scan(&startSet))
	startGno, err := maxGno(startSet) // markers of earlier runs sit at or below this gno
	must(err)
	caughtUp(src, rep) // the replica must not still hold an earlier run's table

	var issued atomic.Int64
	var writeErrs atomic.Int64
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(*seconds)*time.Second)
	defer cancel()
	t0 := time.Now()
	var wg sync.WaitGroup
	for w := 0; w < *writers; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			conn, err := src.Conn(context.Background())
			must(err)
			defer conn.Close()
			for ctx.Err() == nil {
				id := issued.Add(1)
				if _, err := conn.ExecContext(context.Background(), "INSERT INTO m1_marker VALUES (?, ?)", id, w); err != nil {
					writeErrs.Add(1)
				}
			}
		}(w)
	}

	var mu sync.Mutex
	var snaps []*snap
	reader := func(name string, db *sql.DB) {
		defer wg.Done()
		conn, err := db.Conn(context.Background())
		must(err)
		defer conn.Close()
		bg := context.Background()
		for ctx.Err() == nil {
			s := &snap{Node: name, Lo: issued.Load() - *margin}
			var g string
			must(conn.QueryRowContext(bg, "SELECT @@GLOBAL.gtid_executed").Scan(&g))
			s.G0, err = maxGno(g)
			must(err)
			_, err = conn.ExecContext(bg, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
			must(err)
			must(conn.QueryRowContext(bg, "SELECT @@GLOBAL.gtid_executed").Scan(&g))
			s.G1, err = maxGno(g)
			must(err)
			s.T = time.Since(t0).Seconds()
			must(conn.QueryRowContext(bg, "SELECT COUNT(*) FROM m1_marker WHERE id <= ?", s.Lo).Scan(&s.LoCount))
			rows, err := conn.QueryContext(bg, "SELECT id FROM m1_marker WHERE id > ? ORDER BY id", s.Lo)
			must(err)
			for rows.Next() {
				var id int64
				must(rows.Scan(&id))
				s.Seen = append(s.Seen, id)
			}
			must(rows.Err())
			rows.Close()
			must(conn.QueryRowContext(bg, "SELECT @@GLOBAL.gtid_executed").Scan(&g))
			s.G2, err = maxGno(g)
			must(err)
			_, err = conn.ExecContext(bg, "COMMIT")
			must(err)
			mu.Lock()
			snaps = append(snaps, s)
			mu.Unlock()
		}
	}
	wg.Add(2)
	go reader("source", src)
	go reader("replica", rep)
	wg.Wait()

	// let the replica catch up, then map marker id -> gno from the source binlog
	srcSet := caughtUp(src, rep)
	gno := binlogMap(startGno, srcSet)
	n := issued.Load()

	res := map[string]*nodeResult{"source": {}, "replica": {}}
	var widths = map[string][]int64{}
	for _, s := range snaps {
		r := res[s.Node]
		r.Snapshots++
		w := s.G1 - s.G0
		widths[s.Node] = append(widths[s.Node], w)
		if w > r.MaxWidth {
			r.MaxWidth = w
		}
		// counted prefix: every marker id <= Lo must be at gno <= G0 and all of them visible
		covered, want := true, int64(0)
		for id := int64(1); id <= s.Lo && id <= n; id++ {
			g, ok := gno[id]
			if !ok {
				continue
			}
			want++
			if g > s.G0 {
				covered = false
			}
		}
		if covered {
			r.Covered++
		}
		if covered && s.LoCount != want {
			r.MissedBelowG0 += int(want - s.LoCount)
			r.Examples = appendEx(r.Examples, fmt.Sprintf("%s t=%.2f counted %d of %d ids <= %d", s.Node, s.T, s.LoCount, want, s.Lo))
		}
		seen := map[int64]bool{}
		for _, id := range s.Seen {
			seen[id] = true
		}
		maxVis, minInvis := int64(0), int64(1<<62)
		for id := s.Lo + 1; id <= n; id++ {
			g, ok := gno[id]
			if !ok {
				continue
			}
			v := seen[id]
			if v && g > maxVis {
				maxVis = g
			}
			if !v && g < minInvis {
				minInvis = g
			}
			switch {
			case g <= s.G0 && !v:
				r.MissedBelowG0++
				r.Examples = appendEx(r.Examples, fmt.Sprintf("%s t=%.2f id %d gno %d <= G0 %d not visible", s.Node, s.T, id, g, s.G0))
			case g > s.G1 && v:
				r.SeenAboveG1++
				if g > s.G2 {
					r.SeenAboveG2++
				}
				if g-s.G1 > r.MaxOverG1 {
					r.MaxOverG1 = g - s.G1
				}
				r.Examples = appendEx(r.Examples, fmt.Sprintf("%s t=%.2f id %d gno %d > G1 %d visible", s.Node, s.T, id, g, s.G1))
			case g > s.G0 && g <= s.G1:
				r.Undecided++
				if v {
					r.UndecidedVis++
				}
			}
		}
		if maxVis > minInvis {
			r.NonPrefix++
		}
	}
	for k, ws := range widths {
		var sum int64
		for _, w := range ws {
			sum += w
		}
		if len(ws) > 0 {
			res[k].MeanWidth = float64(sum) / float64(len(ws))
		}
		sort.Slice(ws, func(i, j int) bool { return ws[i] < ws[j] })
	}
	doc := map[string]any{
		"experiment":        "M1",
		"started_utc":       t0.UTC().Format(time.RFC3339),
		"mysql_version":     version,
		"source_setting":    binlogOrder,
		"replica_setting":   replSettings,
		"seconds":           *seconds,
		"writers":           *writers,
		"markers":           n,
		"markers_in_binlog": len(gno),
		"first_gno_after":   startGno,
		"write_errors":      writeErrs.Load(),
		"nodes":             res,
		"rule_holds":        res["source"].MissedBelowG0+res["source"].SeenAboveG1+res["replica"].MissedBelowG0+res["replica"].SeenAboveG1 == 0,
	}
	b, _ := json.MarshalIndent(doc, "", "  ")
	must(os.WriteFile(*out, append(b, '\n'), 0o644))
	fmt.Println(string(b))
}

// caughtUp waits until the replica has applied everything the source has executed and returns that set.
func caughtUp(src, rep *sql.DB) string {
	var set string
	must(src.QueryRow("SELECT @@GLOBAL.gtid_executed").Scan(&set))
	for end := time.Now().Add(900 * time.Second); ; {
		var ok int
		must(rep.QueryRow("SELECT GTID_SUBSET(?, @@GLOBAL.gtid_executed)", set).Scan(&ok))
		if ok == 1 {
			return set
		}
		if time.Now().After(end) {
			panic("replica did not catch up")
		}
		time.Sleep(200 * time.Millisecond)
	}
}

func appendEx(ex []string, s string) []string {
	if len(ex) < 10 {
		return append(ex, s)
	}
	return ex
}

// binlogMap streams the source binlog over the replication protocol and returns marker id -> gno.
func binlogMap(after int64, srcSet string) map[int64]int64 {
	s := replication.NewBinlogSyncer(replication.BinlogSyncerConfig{
		ServerID: 4242, Flavor: "mysql", Host: "127.0.0.1", Port: 58120, User: "root", Password: pw,
		TLSConfig: &tls.Config{InsecureSkipVerify: true}, Logger: slog.New(slog.NewTextHandler(io.Discard, nil)),
	})
	defer s.Close()
	empty, err := gomysql.ParseGTIDSet("mysql", "")
	must(err)
	stream, err := s.StartSyncGTID(empty)
	must(err)
	last, err := maxGno(srcSet)
	must(err)
	m := map[int64]int64{}
	var cur int64
	for cur < last {
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		ev, err := stream.GetEvent(ctx)
		cancel()
		must(err)
		switch e := ev.Event.(type) {
		case *replication.GTIDEvent:
			cur = e.GNO
		case *replication.RowsEvent:
			if cur <= after || string(e.Table.Table) != "m1_marker" {
				continue
			}
			switch ev.Header.EventType {
			case replication.WRITE_ROWS_EVENTv1, replication.WRITE_ROWS_EVENTv2:
				for _, r := range e.Rows {
					m[r[0].(int64)] = cur
				}
			}
		}
	}
	return m
}
