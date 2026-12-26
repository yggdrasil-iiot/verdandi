// S1 (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §6, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §3.2):
// on a SQL Server 2022 primary, which log position read just before and just after a single READ COMMITTED
// statement bounds the commit LSNs (__$start_lsn) of the changes that statement saw?
//
// Candidates, each read once before (L0) and once after (L1) the statement:
//
//	logend  sys.dm_db_log_stats(DB_ID()).log_end_lsn (the database's log end)
//	cdcmax  sys.fn_cdc_get_max_lsn() (the highest commit LSN the capture job has written)
//
// Rule under test, per candidate: every marker with commit LSN <= L0 is visible to the statement, and every
// visible marker has commit LSN <= L1.
//
// Unregistered observation on verdandi-cdc-mssql (58130, experiments/cdc/engine_mssql.py). Uses its own table
// dbo.s1_marker with CDC enabled. Writers insert one marker row per autocommit transaction from several
// connections at once; readers run the statement meanwhile and record the marker ids they see. Afterwards the
// change table maps every marker id to its commit LSN, and every statement is checked against the rule.
//
//	go run . -out ../results/s1.json [-seconds 60] [-writers 8] [-lockhint]
//
// The rule rests on locking READ COMMITTED. With READ_COMMITTED_SNAPSHOT on, READ COMMITTED reads row versions
// instead; -lockhint forces locking reads with the READCOMMITTEDLOCK table hint.
package main

import (
	"context"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	_ "github.com/microsoft/go-mssqldb"
)

const dsn = "sqlserver://sa:Verdandi-cdc-only1@127.0.0.1:58130?database=verdandicdc&encrypt=disable" // local test fixture (engine_mssql.py)

var candidates = []string{"logend", "cdcmax"}

// bounds reads every candidate position as 20 upper-case hex digits (binary(10)), comparable as strings.
func bounds(ctx context.Context, c *sql.Conn) map[string]string {
	var logend, cdcmax string
	must(c.QueryRowContext(ctx, "SELECT log_end_lsn FROM sys.dm_db_log_stats(DB_ID())").Scan(&logend))
	var b []byte
	must(c.QueryRowContext(ctx, "SELECT sys.fn_cdc_get_max_lsn()").Scan(&b))
	cdcmax = strings.ToUpper(hex.EncodeToString(b))
	return map[string]string{"logend": colonLSN(logend), "cdcmax": cdcmax}
}

// colonLSN turns "0000002C:00000110:0001" (VLF:block:slot) into the binary(10) hex form of __$start_lsn.
func colonLSN(s string) string {
	p := strings.Split(strings.TrimSpace(s), ":")
	if len(p) != 3 || len(p[0]) != 8 || len(p[1]) != 8 || len(p[2]) != 4 {
		panic("unexpected log_end_lsn " + s)
	}
	return strings.ToUpper(p[0] + p[1] + p[2])
}

type stmt struct {
	Reader  int               `json:"reader"`
	T       float64           `json:"t"`
	L0      map[string]string `json:"l0"`
	L1      map[string]string `json:"l1"`
	Lo      int64             `json:"lo"` // ids <= Lo are counted, ids > Lo are listed
	Hi      int64             `json:"hi"` // ids issued by the time L1 was read
	LoCount int64             `json:"lo_count"`
	Seen    []int64           `json:"-"`
}

type candResult struct {
	MissedBelowL0 int      `json:"missed_at_or_below_l0"` // markers with LSN <= L0 not visible
	SeenAboveL1   int      `json:"seen_above_l1"`         // visible markers with LSN > L1
	MaxOverL1     int      `json:"max_visible_markers_above_l1"`
	Undecided     int      `json:"undecided"` // markers with L0 < LSN <= L1
	UndecidedVis  int      `json:"undecided_visible"`
	MaxUndecided  int      `json:"max_undecided_per_statement"`
	MeanUndecided float64  `json:"mean_undecided_per_statement"`
	PrefixBad     int      `json:"statements_with_counted_prefix_above_l0"`
	Examples      []string `json:"violation_examples,omitempty"`
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func main() {
	out := flag.String("out", "../results/s1.json", "result file")
	seconds := flag.Int("seconds", 60, "load duration")
	writers := flag.Int("writers", 8, "concurrent writer connections")
	readers := flag.Int("readers", 2, "concurrent reader connections")
	margin := flag.Int64("margin", 4000, "ids below issued-margin are counted, not listed")
	hint := flag.Bool("lockhint", false, "read WITH (READCOMMITTEDLOCK): locking READ COMMITTED even when READ_COMMITTED_SNAPSHOT is on")
	flag.Parse()

	db, err := sql.Open("sqlserver", dsn)
	must(err)
	db.SetMaxOpenConns(64)
	must(db.Ping())
	bg := context.Background()
	var version, settings string
	must(db.QueryRow("SELECT LEFT(@@VERSION, 80)").Scan(&version))
	must(db.QueryRow(`SELECT CONCAT('read_committed_snapshot=', is_read_committed_snapshot_on, ', snapshot_isolation=',
		snapshot_isolation_state_desc, ', recovery=', recovery_model_desc) FROM sys.databases WHERE name = DB_NAME()`).Scan(&settings))

	if _, err := db.Exec("IF OBJECT_ID('dbo.s1_marker') IS NOT NULL BEGIN EXEC sys.sp_cdc_disable_table @source_schema = N'dbo', @source_name = N's1_marker', @capture_instance = N'all'; DROP TABLE dbo.s1_marker; END"); err != nil {
		must(err)
	}
	_, err = db.Exec("CREATE TABLE dbo.s1_marker (id bigint PRIMARY KEY, w int NOT NULL)")
	must(err)
	_, err = db.Exec("EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N's1_marker', @role_name = NULL, @capture_instance = N'dbo_s1_marker'")
	must(err)
	time.Sleep(3 * time.Second)

	var issued, writeErrs atomic.Int64
	ctx, cancel := context.WithTimeout(bg, time.Duration(*seconds)*time.Second)
	defer cancel()
	t0 := time.Now()
	var wg sync.WaitGroup
	for w := 0; w < *writers; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			conn, err := db.Conn(bg)
			must(err)
			defer conn.Close()
			for ctx.Err() == nil {
				id := issued.Add(1)
				if _, err := conn.ExecContext(bg, "INSERT INTO dbo.s1_marker VALUES (@p1, @p2)", id, w); err != nil {
					writeErrs.Add(1)
				}
			}
		}(w)
	}
	query := "SELECT id FROM dbo.s1_marker WHERE id > @p1 UNION ALL SELECT -COUNT_BIG(*) FROM dbo.s1_marker WHERE id <= @p1"
	if *hint {
		query = strings.ReplaceAll(query, "dbo.s1_marker", "dbo.s1_marker WITH (READCOMMITTEDLOCK)")
	}
	var mu sync.Mutex
	var stmts []*stmt
	for r := 0; r < *readers; r++ {
		wg.Add(1)
		go func(r int) {
			defer wg.Done()
			conn, err := db.Conn(bg)
			must(err)
			defer conn.Close()
			_, err = conn.ExecContext(bg, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
			must(err)
			for ctx.Err() == nil {
				s := &stmt{Reader: r, Lo: issued.Load() - *margin}
				s.L0 = bounds(bg, conn)
				s.T = time.Since(t0).Seconds()
				// One statement: the listed ids above Lo, then the count of ids <= Lo as a negative number.
				rows, err := conn.QueryContext(bg, query, s.Lo)
				must(err)
				for rows.Next() {
					var id int64
					must(rows.Scan(&id))
					if id <= 0 {
						s.LoCount = -id
					} else {
						s.Seen = append(s.Seen, id)
					}
				}
				must(rows.Err())
				rows.Close()
				s.L1 = bounds(bg, conn)
				s.Hi = issued.Load()
				mu.Lock()
				stmts = append(stmts, s)
				mu.Unlock()
			}
		}(r)
	}
	wg.Wait()
	n := issued.Load()

	// The capture job maps every committed marker to its commit LSN.
	lsn := map[int64]string{}
	end := time.Now().Add(180 * time.Second)
	var committed int64
	must(db.QueryRow("SELECT COUNT_BIG(*) FROM dbo.s1_marker").Scan(&committed))
	for {
		var c int64
		must(db.QueryRow("SELECT COUNT_BIG(*) FROM cdc.dbo_s1_marker_CT WHERE __$operation = 2").Scan(&c))
		if c >= committed {
			break
		}
		if time.Now().After(end) {
			panic(fmt.Sprintf("capture job behind: %d of %d", c, committed))
		}
		time.Sleep(time.Second)
	}
	rows, err := db.Query("SELECT id, __$start_lsn FROM cdc.dbo_s1_marker_CT WHERE __$operation = 2")
	must(err)
	for rows.Next() {
		var id int64
		var b []byte
		must(rows.Scan(&id, &b))
		lsn[id] = strings.ToUpper(hex.EncodeToString(b))
	}
	must(rows.Err())
	rows.Close()

	// prefix tables: committed markers with id <= k and their highest commit LSN
	preCount := make([]int64, n+1)
	preMax := make([]string, n+1)
	for id := int64(1); id <= n; id++ {
		preCount[id], preMax[id] = preCount[id-1], preMax[id-1]
		if v, ok := lsn[id]; ok {
			preCount[id]++
			if v > preMax[id] {
				preMax[id] = v
			}
		}
	}

	res := map[string]*candResult{}
	for _, c := range candidates {
		r := &candResult{}
		res[c] = r
		var sumUnd int
		for _, s := range stmts {
			seen := map[int64]bool{}
			for _, id := range s.Seen {
				seen[id] = true
			}
			l0, l1 := s.L0[c], s.L1[c]
			// counted prefix: all ids <= Lo that committed must lie at LSN <= L0 for the count to be checkable
			var prefixCommitted int64
			prefixAbove := false
			if s.Lo > 0 {
				prefixCommitted = preCount[s.Lo]
				prefixAbove = preMax[s.Lo] > l0
			}
			if prefixAbove {
				r.PrefixBad++
			} else if s.LoCount != prefixCommitted {
				r.MissedBelowL0 += int(prefixCommitted - s.LoCount)
				if len(r.Examples) < 8 {
					r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: prefix <= %d counted %d of %d", s.Reader, s.T, s.Lo, s.LoCount, prefixCommitted))
				}
			}
			und, above := 0, 0
			for id := s.Lo + 1; id <= s.Hi; id++ {
				v, ok := lsn[id]
				if !ok {
					if seen[id] {
						r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d seen but not in the change table", s.Reader, s.T, id))
					}
					continue
				}
				switch {
				case v <= l0:
					if !seen[id] {
						r.MissedBelowL0++
						if len(r.Examples) < 8 {
							r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d lsn %s <= L0 %s not seen", s.Reader, s.T, id, v, l0))
						}
					}
				case v <= l1:
					und++
					if seen[id] {
						r.UndecidedVis++
					}
				default:
					if seen[id] {
						above++
						if len(r.Examples) < 8 {
							r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d lsn %s > L1 %s seen", s.Reader, s.T, id, v, l1))
						}
					}
				}
			}
			r.SeenAboveL1 += above
			if above > r.MaxOverL1 {
				r.MaxOverL1 = above
			}
			r.Undecided += und
			sumUnd += und
			if und > r.MaxUndecided {
				r.MaxUndecided = und
			}
		}
		if len(stmts) > 0 {
			r.MeanUndecided = float64(sumUnd) / float64(len(stmts))
		}
	}
	sort.Slice(stmts, func(i, j int) bool { return stmts[i].T < stmts[j].T })
	report := map[string]any{
		"experiment": "S1", "version": version, "settings": settings, "seconds": *seconds, "writers": *writers,
		"readers": *readers, "lock_hint": *hint, "markers_issued": n, "markers_committed": committed, "write_errors": writeErrs.Load(),
		"statements": len(stmts), "candidates": res,
	}
	b, err := json.MarshalIndent(report, "", "  ")
	must(err)
	must(os.WriteFile(*out, b, 0o644))
	fmt.Println(string(b))
	_, _ = db.Exec("EXEC sys.sp_cdc_disable_table @source_schema = N'dbo', @source_name = N's1_marker', @capture_instance = N'all'; DROP TABLE dbo.s1_marker")
}
