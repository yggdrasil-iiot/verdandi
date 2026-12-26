// O1 (docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md §6, docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md §4.2):
// on an Oracle 26ai Free primary, does a single statement read AS OF SCN s see exactly the commits whose
// LogMiner commit SCN is <= s, with no undecided range?
//
// Two statement modes, run by different reader connections at the same time:
//
//	asof   s = V$DATABASE.CURRENT_SCN read just before; the statement reads the table AS OF SCN s.
//	       Rule under test: a marker is visible if and only if its commit SCN <= s.
//	back   as asof, but s = CURRENT_SCN - k for a random k in [1, 400]: s lies among commits already made, so
//	       markers whose commit SCN equals s (the boundary case itself) occur.
//	plain  no AS OF clause (statement-level read consistency at the statement's own SCN); L0 and L1 are
//	       CURRENT_SCN read just before and just after. Rule under test, as in S1: every marker with
//	       commit SCN <= L0 is visible, and every visible marker has commit SCN <= L1.
//
// Unregistered observation on verdandi-prot-oracle (58240, experiments/protect/protect_oracle.py). Uses its own
// table O1.O1_MARKER in FREEPDB1 with ALL COLUMNS supplemental logging. Writers insert one marker row per
// autocommit transaction from several connections at once; readers run the statement meanwhile and record the
// marker ids they see. Afterwards LogMiner (online catalog, committed data only, from the CDB root as C##CDC, as
// src/cdc/oracle.go) maps every marker id to its commit SCN, and every statement is checked against its rule.
//
//	go run . -out ../results/o1.json [-seconds 60] [-writers 8] [-readers 4]
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"flag"
	"fmt"
	"math/rand/v2"
	"os"
	"regexp"
	"sort"
	"strconv"
	"sync"
	"sync/atomic"
	"time"

	_ "github.com/sijms/go-ora/v2"
)

// local test fixtures (experiments/protect/protect_env.py PW)
const (
	pdbDSN = "oracle://o1:verdandi-prot-only@127.0.0.1:58240/FREEPDB1"
	sysPDB = "oracle://system:verdandi-prot-only@127.0.0.1:58240/FREEPDB1"
	sysCDB = "oracle://system:verdandi-prot-only@127.0.0.1:58240/FREE"
	cdcCDB = "oracle://c%23%23cdc:verdandi-prot-only@127.0.0.1:58240/FREE"
)

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func scn(ctx context.Context, c *sql.Conn) int64 {
	var s int64
	must(c.QueryRowContext(ctx, "SELECT CURRENT_SCN FROM V$DATABASE").Scan(&s))
	return s
}

type stmt struct {
	Reader  int     `json:"reader"`
	Mode    string  `json:"mode"`
	T       float64 `json:"t"`
	L0      int64   `json:"l0"` // asof, back: s
	L1      int64   `json:"l1"` // asof, back: s
	Lo      int64   `json:"lo"` // ids <= Lo are counted, ids > Lo are listed
	Hi      int64   `json:"hi"` // ids issued by the time L1 was read
	LoCount int64   `json:"lo_count"`
	Seen    []int64 `json:"-"`
}

type modeResult struct {
	Statements    int      `json:"statements"`
	MissedBelowL0 int      `json:"missed_at_or_below_l0"` // markers with commit SCN <= L0 not visible
	SeenAboveL1   int      `json:"seen_above_l1"`         // visible markers with commit SCN > L1
	MaxOverL1     int      `json:"max_visible_markers_above_l1"`
	AtL0          int      `json:"markers_with_commit_scn_equal_l0"` // the boundary case itself
	AtL0Seen      int      `json:"markers_with_commit_scn_equal_l0_seen"`
	AboveL1Unseen int      `json:"markers_above_l1_unseen"` // the far side of the boundary, for scale
	Undecided     int      `json:"undecided"`               // L0 < commit SCN <= L1 (plain only)
	UndecidedVis  int      `json:"undecided_visible"`
	MaxUndecided  int      `json:"max_undecided_per_statement"`
	MeanUndecided float64  `json:"mean_undecided_per_statement"`
	PrefixBad     int      `json:"statements_with_counted_prefix_above_l0"`
	Examples      []string `json:"violation_examples,omitempty"`
}

var redoID = regexp.MustCompile(`(?i)values\s*\(\s*'?(\d+)`)

func main() {
	out := flag.String("out", "../results/o1.json", "result file")
	seconds := flag.Int("seconds", 60, "load duration")
	writers := flag.Int("writers", 8, "concurrent writer connections")
	readers := flag.Int("readers", 6, "concurrent reader connections; by reader number mod 3: asof, plain, back")
	margin := flag.Int64("margin", 4000, "ids below issued-margin are counted, not listed")
	flag.Parse()
	bg := context.Background()

	sp, err := sql.Open("oracle", sysPDB)
	must(err)
	for _, q := range []string{
		// A dedicated schema, so the run touches no other fixture.
		"BEGIN EXECUTE IMMEDIATE 'DROP USER o1 CASCADE'; EXCEPTION WHEN OTHERS THEN IF SQLCODE != -1918 THEN RAISE; END IF; END;",
		`CREATE USER o1 IDENTIFIED BY "verdandi-prot-only" QUOTA UNLIMITED ON users`,
		"GRANT CREATE SESSION, CREATE TABLE TO o1",
		"CREATE TABLE o1.o1_marker (id NUMBER(19) PRIMARY KEY, w NUMBER(10) NOT NULL)",
		"ALTER TABLE o1.o1_marker ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS",
		"GRANT SELECT_CATALOG_ROLE TO o1", // V$DATABASE.CURRENT_SCN; SYSTEM cannot grant SYS.V_$DATABASE directly
	} {
		_, err = sp.Exec(q)
		must(err)
	}
	var version, undo string
	must(sp.QueryRow("SELECT banner_full FROM v$version").Scan(&version))
	must(sp.QueryRow("SELECT value FROM v$parameter WHERE name = 'undo_retention'").Scan(&undo))
	sp.Close()

	db, err := sql.Open("oracle", pdbDSN)
	must(err)
	db.SetMaxOpenConns(64)
	must(db.Ping())
	ctl, err := db.Conn(bg)
	must(err)
	// AS OF SCN close after the table's creation fails with ORA-01466 (the SCN-to-time mapping is coarse), so the
	// run starts a few seconds later and the back mode never reads before scnStart.
	time.Sleep(5 * time.Second)
	scnStart := scn(bg, ctl)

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
				if _, err := conn.ExecContext(bg, "INSERT INTO o1.o1_marker VALUES (:1, :2)", id, w); err != nil {
					writeErrs.Add(1)
				}
			}
		}(w)
	}
	asof := "SELECT id FROM o1.o1_marker AS OF SCN :1 WHERE id > :2 UNION ALL SELECT -COUNT(*) FROM o1.o1_marker AS OF SCN :3 WHERE id <= :4"
	plain := "SELECT id FROM o1.o1_marker WHERE id > :1 UNION ALL SELECT -COUNT(*) FROM o1.o1_marker WHERE id <= :2"
	var mu sync.Mutex
	var stmts []*stmt
	for r := 0; r < *readers; r++ {
		wg.Add(1)
		go func(r int) {
			defer wg.Done()
			conn, err := db.Conn(bg)
			must(err)
			defer conn.Close()
			mode := []string{"asof", "plain", "back"}[r%3]
			rnd := rand.New(rand.NewPCG(uint64(r), 1))
			for ctx.Err() == nil {
				s := &stmt{Reader: r, Mode: mode, Lo: issued.Load() - *margin}
				s.L0 = scn(bg, conn)
				if mode == "back" {
					s.L0 = max(s.L0-1-rnd.Int64N(400), scnStart+1) // never before the table existed (ORA-01466)
				}
				s.T = time.Since(t0).Seconds()
				var rows *sql.Rows
				if mode != "plain" {
					rows, err = conn.QueryContext(bg, asof, s.L0, s.Lo, s.L0, s.Lo)
				} else {
					rows, err = conn.QueryContext(bg, plain, s.Lo, s.Lo)
				}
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
				if mode != "plain" {
					s.L1 = s.L0
				} else {
					s.L1 = scn(bg, conn)
				}
				s.Hi = issued.Load()
				mu.Lock()
				stmts = append(stmts, s)
				mu.Unlock()
			}
		}(r)
	}
	wg.Wait()
	n := issued.Load()
	var committed int64
	must(ctl.QueryRowContext(bg, "SELECT COUNT(*) FROM o1.o1_marker").Scan(&committed))

	// LogMiner maps every committed marker to its commit SCN. The current redo is archived first so that the
	// whole run is in archived logs plus the (then nearly empty) online log.
	sc, err := sql.Open("oracle", sysCDB)
	must(err)
	_, err = sc.Exec("ALTER SYSTEM ARCHIVE LOG CURRENT")
	must(err)
	sc.Close()
	cp, err := sql.Open("oracle", cdcCDB)
	must(err)
	cdb, err := cp.Conn(bg)
	must(err)
	scnEnd := scn(bg, cdb)
	_, err = cdb.ExecContext(bg, `DECLARE n PLS_INTEGER := 0;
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
END;`, sql.Named("startscn", scnStart), sql.Named("endscn", scnEnd))
	must(err)
	commitSCN := map[int64]int64{}
	// COMMIT_SCN of each insert row, cross-checked against the SCN of its transaction's COMMIT record.
	type xid struct{ u, s, q int64 }
	insXID := map[int64]xid{}
	commitRec := map[xid]int64{}
	rows, err := cdb.QueryContext(bg, `SELECT OPERATION_CODE, SCN, COMMIT_SCN, XIDUSN, XIDSLT, XIDSQN, SQL_REDO FROM V$LOGMNR_CONTENTS
WHERE (SRC_CON_NAME = 'FREEPDB1' AND SEG_OWNER = 'O1' AND TABLE_NAME = 'O1_MARKER' AND OPERATION_CODE = 1) OR OPERATION_CODE = 7`)
	must(err)
	for rows.Next() {
		var op int
		var s, cs sql.NullInt64
		var x xid
		var redo sql.NullString
		must(rows.Scan(&op, &s, &cs, &x.u, &x.s, &x.q, &redo))
		if op == 7 {
			commitRec[x] = s.Int64
			continue
		}
		m := redoID.FindStringSubmatch(redo.String)
		if m == nil {
			panic("unparsed redo " + redo.String)
		}
		id, _ := strconv.ParseInt(m[1], 10, 64)
		commitSCN[id] = cs.Int64
		insXID[id] = x
	}
	must(rows.Err())
	rows.Close()
	_, _ = cdb.ExecContext(bg, "BEGIN DBMS_LOGMNR.END_LOGMNR; END;")
	commitMismatch := 0
	for id, x := range insXID {
		if c, ok := commitRec[x]; !ok || c != commitSCN[id] {
			commitMismatch++
		}
	}
	if int64(len(commitSCN)) != committed {
		panic(fmt.Sprintf("LogMiner mapped %d markers, %d committed", len(commitSCN), committed))
	}

	// prefix tables: committed markers with id <= k and their highest commit SCN
	preCount := make([]int64, n+1)
	preMax := make([]int64, n+1)
	for id := int64(1); id <= n; id++ {
		preCount[id], preMax[id] = preCount[id-1], preMax[id-1]
		if v, ok := commitSCN[id]; ok {
			preCount[id]++
			if v > preMax[id] {
				preMax[id] = v
			}
		}
	}

	res := map[string]*modeResult{"asof": {}, "plain": {}, "back": {}}
	sums := map[string]int{}
	for _, s := range stmts {
		r := res[s.Mode]
		r.Statements++
		seen := map[int64]bool{}
		for _, id := range s.Seen {
			seen[id] = true
		}
		l0, l1 := s.L0, s.L1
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
		for _, id := range s.Seen {
			if _, ok := commitSCN[id]; !ok && len(r.Examples) < 8 {
				r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d seen but not mined", s.Reader, s.T, id))
			}
		}
		for id := s.Lo + 1; id <= s.Hi; id++ {
			v, ok := commitSCN[id]
			if !ok {
				continue
			}
			if v == l0 {
				r.AtL0++
				if seen[id] {
					r.AtL0Seen++
				}
			}
			switch {
			case v <= l0:
				if !seen[id] {
					r.MissedBelowL0++
					if len(r.Examples) < 8 {
						r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d commit scn %d <= L0 %d not seen", s.Reader, s.T, id, v, l0))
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
						r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f: id %d commit scn %d > L1 %d seen", s.Reader, s.T, id, v, l1))
					}
				} else {
					r.AboveL1Unseen++
				}
			}
		}
		r.SeenAboveL1 += above
		if above > r.MaxOverL1 {
			r.MaxOverL1 = above
		}
		r.Undecided += und
		sums[s.Mode] += und
		if und > r.MaxUndecided {
			r.MaxUndecided = und
		}
	}
	for m, r := range res {
		if r.Statements > 0 {
			r.MeanUndecided = float64(sums[m]) / float64(r.Statements)
		}
	}
	sort.Slice(stmts, func(i, j int) bool { return stmts[i].T < stmts[j].T })
	report := map[string]any{
		"experiment": "O1", "version": version, "undo_retention": undo, "seconds": *seconds, "writers": *writers,
		"readers": *readers, "markers_issued": n, "markers_committed": committed, "markers_mined": len(commitSCN),
		"commit_scn_vs_commit_record_mismatch": commitMismatch, "write_errors": writeErrs.Load(),
		"scn_start": scnStart, "scn_end": scnEnd, "statements": len(stmts), "modes": res,
	}
	b, err := json.MarshalIndent(report, "", "  ")
	must(err)
	must(os.WriteFile(*out, b, 0o644))
	fmt.Println(string(b))
	ctl.Close()
	db.Close()
	sp, err = sql.Open("oracle", sysPDB)
	must(err)
	_, _ = sp.Exec("DROP USER o1 CASCADE")
}
