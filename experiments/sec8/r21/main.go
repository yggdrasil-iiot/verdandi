// R21 (docs/O1-ORACLE-SCN-VISIBILITY-20261113.md §6, docs/ENGINE-ENVIRONMENT-NOTES.md §7): does the O1 rule hold
// beyond inserts? On an Oracle 26ai Free primary, a single statement read AS OF SCN s should show every row exactly
// as the commits whose LogMiner commit SCN is <= s left it: updates, deletes, a delete and an insert of the same key
// in one transaction, multi-statement transactions (all of their rows or none), and never a rolled-back change.
//
// Each writer connection owns the rows whose id mod writers is its number, so each row's history is serial. Every
// write sets v to a value never used before (a global counter), so a read value names the write it came from.
// Operations, chosen at random per transaction:
//
//	update  one row, one statement, commit
//	multi   UPDATE of 4 rows in 4 statements, one commit
//	reins   DELETE of a row and INSERT of the same id with a new v, one transaction
//	delete  DELETE of a row (commit); its next operation inserts it again (commit)
//	rollback UPDATE of 2 rows, then ROLLBACK: their values must never be read
//
// Readers (by reader number mod 2): asof (s = CURRENT_SCN just before) and back (s = CURRENT_SCN - k, k in [1,400],
// so commits with commit SCN = s occur). Each reads the whole table AS OF SCN s in one statement.
//
// Afterwards LogMiner (online catalog, committed data only, from the CDB root as C##CDC, as src/cdc/oracle.go) gives
// every row change with its commit SCN, in commit order; the expected state at each s is replayed from the seed
// (rows 1..rows, v = 0, committed before the start SCN) and compared row by row with what the statement read.
//
//	go run . -out ../results/r21.json [-seconds 60] [-writers 8] [-readers 4] [-rows 2000]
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
	pdbDSN = "oracle://r21:verdandi-prot-only@127.0.0.1:58240/FREEPDB1"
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

type read struct {
	Reader int
	Mode   string
	T      float64
	S      int64
	Rows   map[int64]int64 // id -> v
}

// change: one mined row change of a committed transaction.
type change struct {
	commit int64
	op     int // 1 insert, 2 delete, 3 update
	id, v  int64
	txn    string
}

type modeResult struct {
	Statements       int            `json:"statements"`
	RowsCompared     int            `json:"rows_compared"`
	WrongValue       int            `json:"rows_with_wrong_value"`
	MissingRow       int            `json:"rows_expected_not_read"`
	ExtraRow         int            `json:"rows_read_not_expected"`
	RolledBackSeen   int            `json:"rolled_back_values_read"`
	SplitMulti       int            `json:"multi_transactions_seen_in_part"`
	AtS              int            `json:"rows_changed_at_commit_scn_equal_s"`
	AtSVisible       int            `json:"rows_changed_at_commit_scn_equal_s_visible"`
	ChangesAboveS    int            `json:"changes_within_1000_scn_above_s"`
	StatementsWrong  int            `json:"statements_with_any_violation"`
	Examples         []string       `json:"violation_examples,omitempty"`
	ByOperationAtOrB map[string]int `json:"changes_within_1000_scn_at_or_below_s_by_operation"`
}

var (
	reIns = regexp.MustCompile(`(?i)^insert into .*values\s*\(\s*'?(\d+)'?\s*,\s*'?(\d+)'?`)
	reDel = regexp.MustCompile(`(?i)^delete from .*"ID"\s*=\s*'?(\d+)'?`)
	reUpd = regexp.MustCompile(`(?i)^update .*set\s+"V"\s*=\s*'?(\d+)'?.*"ID"\s*=\s*'?(\d+)'?`)
)

func main() {
	out := flag.String("out", "../results/r21.json", "result file")
	seconds := flag.Int("seconds", 60, "load duration")
	writers := flag.Int("writers", 8, "concurrent writer connections")
	readers := flag.Int("readers", 4, "concurrent reader connections; by reader number mod 2: asof, back")
	nrows := flag.Int64("rows", 2000, "seeded rows")
	flag.Parse()
	bg := context.Background()

	sp, err := sql.Open("oracle", sysPDB)
	must(err)
	for _, q := range []string{
		"BEGIN EXECUTE IMMEDIATE 'DROP USER r21 CASCADE'; EXCEPTION WHEN OTHERS THEN IF SQLCODE != -1918 THEN RAISE; END IF; END;",
		`CREATE USER r21 IDENTIFIED BY "verdandi-prot-only" QUOTA UNLIMITED ON users`,
		"GRANT CREATE SESSION, CREATE TABLE TO r21",
		"CREATE TABLE r21.r21_row (id NUMBER(19) PRIMARY KEY, v NUMBER(19) NOT NULL)",
		"ALTER TABLE r21.r21_row ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS",
		"GRANT SELECT_CATALOG_ROLE TO r21",
		fmt.Sprintf("INSERT INTO r21.r21_row SELECT LEVEL, 0 FROM dual CONNECT BY LEVEL <= %d", *nrows),
		"COMMIT",
	} {
		_, err = sp.Exec(q)
		must(err)
	}
	var version string
	must(sp.QueryRow("SELECT banner_full FROM v$version").Scan(&version))
	sp.Close()

	db, err := sql.Open("oracle", pdbDSN)
	must(err)
	db.SetMaxOpenConns(64)
	must(db.Ping())
	ctl, err := db.Conn(bg)
	must(err)
	time.Sleep(5 * time.Second) // AS OF close after the table's creation fails with ORA-01466 (O1)
	scnStart := scn(bg, ctl)

	var ver, writeErrs atomic.Int64
	var rolledMu sync.Mutex
	rolled := map[int64]bool{}
	opsDone := map[string]*atomic.Int64{}
	for _, k := range []string{"update", "multi", "reins", "delete", "insert", "rollback"} {
		opsDone[k] = &atomic.Int64{}
	}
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
			rnd := rand.New(rand.NewPCG(uint64(w), 7))
			var own []int64
			for id := int64(w) + 1; id <= *nrows; id += int64(*writers) {
				own = append(own, id)
			}
			gone := map[int64]bool{} // deleted by this writer, inserted again by its next operation
			pick := func() int64 {
				for {
					id := own[rnd.IntN(len(own))]
					if !gone[id] {
						return id
					}
				}
			}
			tx := func(f func(*sql.Tx) error, commit bool) {
				t, err := conn.BeginTx(bg, nil)
				must(err)
				if err := f(t); err != nil {
					writeErrs.Add(1)
					_ = t.Rollback()
					return
				}
				if commit {
					if err := t.Commit(); err != nil {
						writeErrs.Add(1)
					}
				} else {
					must(t.Rollback())
				}
			}
			upd := func(t *sql.Tx, id int64) error {
				_, err := t.ExecContext(bg, "UPDATE r21.r21_row SET v = :1 WHERE id = :2", ver.Add(1), id)
				return err
			}
			for ctx.Err() == nil {
				for id := range gone {
					tx(func(t *sql.Tx) error {
						_, err := t.ExecContext(bg, "INSERT INTO r21.r21_row VALUES (:1, :2)", id, ver.Add(1))
						return err
					}, true)
					delete(gone, id)
					opsDone["insert"].Add(1)
				}
				switch p := rnd.IntN(10); {
				case p < 3:
					tx(func(t *sql.Tx) error { return upd(t, pick()) }, true)
					opsDone["update"].Add(1)
				case p < 5:
					ids := map[int64]bool{}
					for len(ids) < 4 {
						ids[pick()] = true
					}
					tx(func(t *sql.Tx) error {
						for id := range ids {
							if err := upd(t, id); err != nil {
								return err
							}
						}
						return nil
					}, true)
					opsDone["multi"].Add(1)
				case p < 7:
					id := pick()
					tx(func(t *sql.Tx) error {
						if _, err := t.ExecContext(bg, "DELETE FROM r21.r21_row WHERE id = :1", id); err != nil {
							return err
						}
						_, err := t.ExecContext(bg, "INSERT INTO r21.r21_row VALUES (:1, :2)", id, ver.Add(1))
						return err
					}, true)
					opsDone["reins"].Add(1)
				case p < 8:
					id := pick()
					tx(func(t *sql.Tx) error {
						_, err := t.ExecContext(bg, "DELETE FROM r21.r21_row WHERE id = :1", id)
						return err
					}, true)
					gone[id] = true
					opsDone["delete"].Add(1)
				default:
					a, b := pick(), pick()
					tx(func(t *sql.Tx) error {
						for _, id := range []int64{a, b} {
							v := ver.Add(1)
							rolledMu.Lock()
							rolled[v] = true
							rolledMu.Unlock()
							if _, err := t.ExecContext(bg, "UPDATE r21.r21_row SET v = :1 WHERE id = :2", v, id); err != nil {
								return err
							}
						}
						return nil
					}, false)
					opsDone["rollback"].Add(1)
				}
			}
			for id := range gone { // leave every row present
				tx(func(t *sql.Tx) error {
					_, err := t.ExecContext(bg, "INSERT INTO r21.r21_row VALUES (:1, :2)", id, ver.Add(1))
					return err
				}, true)
				opsDone["insert"].Add(1)
			}
		}(w)
	}
	var mu sync.Mutex
	var reads []*read
	for r := 0; r < *readers; r++ {
		wg.Add(1)
		go func(r int) {
			defer wg.Done()
			conn, err := db.Conn(bg)
			must(err)
			defer conn.Close()
			mode := []string{"asof", "back"}[r%2]
			rnd := rand.New(rand.NewPCG(uint64(r), 1))
			for ctx.Err() == nil {
				rd := &read{Reader: r, Mode: mode, Rows: map[int64]int64{}}
				rd.S = scn(bg, conn)
				if mode == "back" {
					rd.S = max(rd.S-1-rnd.Int64N(400), scnStart+1)
				}
				rd.T = time.Since(t0).Seconds()
				rows, err := conn.QueryContext(bg, "SELECT id, v FROM r21.r21_row AS OF SCN :1", rd.S)
				must(err)
				for rows.Next() {
					var id, v int64
					must(rows.Scan(&id, &v))
					rd.Rows[id] = v
				}
				must(rows.Err())
				rows.Close()
				mu.Lock()
				reads = append(reads, rd)
				mu.Unlock()
			}
		}(r)
	}
	wg.Wait()
	final := map[int64]int64{}
	{
		rows, err := ctl.QueryContext(bg, "SELECT id, v FROM r21.r21_row")
		must(err)
		for rows.Next() {
			var id, v int64
			must(rows.Scan(&id, &v))
			final[id] = v
		}
		rows.Close()
	}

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
	// Committed data only: transactions in commit order, each one's changes in redo order.
	var changes []change
	rows, err := cdb.QueryContext(bg, `SELECT OPERATION_CODE, COMMIT_SCN, XIDUSN||'.'||XIDSLT||'.'||XIDSQN, SQL_REDO FROM V$LOGMNR_CONTENTS
WHERE SRC_CON_NAME = 'FREEPDB1' AND SEG_OWNER = 'R21' AND TABLE_NAME = 'R21_ROW' AND OPERATION_CODE IN (1, 2, 3)`)
	must(err)
	unparsed := 0
	for rows.Next() {
		var op int
		var cs sql.NullInt64
		var x string
		var redo sql.NullString
		must(rows.Scan(&op, &cs, &x, &redo))
		c := change{commit: cs.Int64, op: op, txn: x}
		var m []string
		switch op {
		case 1:
			if m = reIns.FindStringSubmatch(redo.String); m != nil {
				c.id, _ = strconv.ParseInt(m[1], 10, 64)
				c.v, _ = strconv.ParseInt(m[2], 10, 64)
			}
		case 2:
			if m = reDel.FindStringSubmatch(redo.String); m != nil {
				c.id, _ = strconv.ParseInt(m[1], 10, 64)
			}
		case 3:
			if m = reUpd.FindStringSubmatch(redo.String); m != nil {
				c.v, _ = strconv.ParseInt(m[1], 10, 64)
				c.id, _ = strconv.ParseInt(m[2], 10, 64)
			}
		}
		if m == nil {
			unparsed++
			if unparsed <= 3 {
				fmt.Println("unparsed redo:", redo.String)
			}
			continue
		}
		changes = append(changes, c)
	}
	must(rows.Err())
	rows.Close()
	_, _ = cdb.ExecContext(bg, "BEGIN DBMS_LOGMNR.END_LOGMNR; END;")
	if unparsed > 0 {
		panic(fmt.Sprintf("%d redo rows unparsed", unparsed))
	}
	sort.SliceStable(changes, func(i, j int) bool { return changes[i].commit < changes[j].commit })

	// Replay: the state after all changes must equal the table read at the end.
	apply := func(st map[int64]int64, c change) {
		if c.op == 2 {
			delete(st, c.id)
		} else {
			st[c.id] = c.v
		}
	}
	seed := func() map[int64]int64 {
		st := map[int64]int64{}
		for id := int64(1); id <= *nrows; id++ {
			st[id] = 0
		}
		return st
	}
	end := seed()
	minedRolled := 0
	for _, c := range changes {
		apply(end, c)
		if rolled[c.v] && c.op != 2 {
			minedRolled++
		}
	}
	finalMismatch := 0
	for id, v := range final {
		if end[id] != v {
			finalMismatch++
		}
	}
	finalMismatch += abs(len(final) - len(end))

	sort.Slice(reads, func(i, j int) bool { return reads[i].S < reads[j].S })
	res := map[string]*modeResult{"asof": {ByOperationAtOrB: map[string]int{}}, "back": {ByOperationAtOrB: map[string]int{}}}
	// Changes per transaction, for the multi-transaction atomicity count.
	type txnInfo struct {
		commit int64
		ch     []change
	}
	txns := map[string]*txnInfo{}
	for _, c := range changes {
		t := txns[c.txn]
		if t == nil {
			t = &txnInfo{commit: c.commit}
			txns[c.txn] = t
		}
		t.ch = append(t.ch, c)
	}
	opName := map[int]string{1: "insert", 2: "delete", 3: "update"}
	byV := map[int64]change{}
	for _, c := range changes {
		if c.op != 2 {
			byV[c.v] = c
		}
	}
	st := seed()
	k := 0
	for _, rd := range reads { // reads in s order: the replay advances once
		for k < len(changes) && changes[k].commit <= rd.S {
			apply(st, changes[k])
			k++
		}
		r := res[rd.Mode]
		r.Statements++
		bad := 0
		note := func(f string, a ...any) {
			bad++
			if len(r.Examples) < 8 {
				r.Examples = append(r.Examples, fmt.Sprintf("reader %d t=%.1f s=%d: ", rd.Reader, rd.T, rd.S)+fmt.Sprintf(f, a...))
			}
		}
		for id, want := range st {
			got, ok := rd.Rows[id]
			r.RowsCompared++
			switch {
			case !ok:
				r.MissingRow++
				note("id %d expected v %d, not read", id, want)
			case got != want:
				r.WrongValue++
				note("id %d expected v %d, read %d", id, want, got)
			}
		}
		for id, got := range rd.Rows {
			if _, ok := st[id]; !ok {
				r.ExtraRow++
				note("id %d read v %d, expected absent", id, got)
			}
			if rolled[got] {
				r.RolledBackSeen++
				note("id %d read rolled-back v %d", id, got)
			}
		}
		for id, got := range rd.Rows { // a value of a multi-row transaction committed after s
			if c, ok := byV[got]; ok && c.commit > rd.S && len(txns[c.txn].ch) > 1 {
				r.SplitMulti++
				note("txn %s (commit %d > s) value %d of id %d read", c.txn, c.commit, got, id)
			}
		}
		// Changes with commit SCN = s that take effect at s: the last change of their row among those (a delete and
		// an insert of the same row in one transaction share the commit SCN; only the insert is the row's state).
		atS := map[int64]change{}
		for i := sort.Search(len(changes), func(i int) bool { return changes[i].commit >= rd.S }); i < len(changes) && changes[i].commit == rd.S; i++ {
			atS[changes[i].id] = changes[i]
		}
		for _, c := range atS {
			r.AtS++
			if c.op == 2 {
				if _, ok := rd.Rows[c.id]; !ok {
					r.AtSVisible++
				}
			} else if rd.Rows[c.id] == c.v {
				r.AtSVisible++
			}
		}
		for i := k - 1; i >= 0 && changes[i].commit > rd.S-1000; i-- {
			r.ByOperationAtOrB[opName[changes[i].op]]++
		}
		for _, c := range changes[k:] {
			if c.commit > rd.S+1000 {
				break
			}
			r.ChangesAboveS++
		}
		if bad > 0 {
			r.StatementsWrong++
		}
	}
	ops := map[string]int64{}
	for k, v := range opsDone {
		ops[k] = v.Load()
	}
	report := map[string]any{
		"experiment": "R21", "version": version, "seconds": *seconds, "writers": *writers, "readers": *readers,
		"rows": *nrows, "operations": ops, "write_errors": writeErrs.Load(), "rolled_back_values": len(rolled),
		"mined_changes": len(changes), "mined_transactions": len(txns), "mined_rolled_back_values": minedRolled,
		"final_state_vs_replay_mismatch": finalMismatch, "scn_start": scnStart, "scn_end": scnEnd,
		"statements": len(reads), "modes": res,
	}
	b, err := json.MarshalIndent(report, "", "  ")
	must(err)
	must(os.WriteFile(*out, b, 0o644))
	fmt.Println(string(b))
	ctl.Close()
	db.Close()
	sp, err = sql.Open("oracle", sysPDB)
	must(err)
	_, _ = sp.Exec("DROP USER r21 CASCADE")
}

func abs(x int) int {
	if x < 0 {
		return -x
	}
	return x
}
