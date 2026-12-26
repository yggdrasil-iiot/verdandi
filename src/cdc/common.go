package main

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"fmt"
	mrand "math/rand"
	"os"
	"strconv"
	"strings"
	"time"

	_ "github.com/go-sql-driver/mysql"
	"github.com/jackc/pgx/v5"
	_ "github.com/jackc/pgx/v5/stdlib"
	_ "github.com/microsoft/go-mssqldb"
	_ "github.com/sijms/go-ora/v2"
)

func event(kind string, v map[string]any) {
	v["type"] = kind
	v["utc"] = time.Now().UnixNano()
	json.NewEncoder(os.Stdout).Encode(v)
}

func must(e error) {
	if e != nil {
		panic(e)
	}
}

// fault: "<point>:<n>" exits the process at the n-th time a transaction reaches point.
var faultPoint, faultN = func() (string, int) {
	p, n, ok := strings.Cut(os.Getenv("VERDANDI_CDC_FAULT"), ":")
	if !ok {
		return "", 0
	}
	v, _ := strconv.Atoi(n)
	return p, v
}()
var faultSeen = map[string]int{}

func checkpoint(point string) {
	if point != faultPoint {
		return
	}
	faultSeen[point]++
	if faultSeen[point] == faultN {
		event("fault_exit", map[string]any{"point": point, "n": faultN})
		os.Exit(77)
	}
}

// dialect holds the per-engine SQL for the shared writer and verifier.
// Placeholders are numbered in order of appearance.
type dialect struct {
	driver string
	ph     func(i int) string
	concat func(a, b string) string
	// utc turns a placeholder carrying "YYYY-MM-DD HH:MM:SS.ffffff" (UTC) into a timestamp.
	// Passing the cutoff as text avoids drivers shifting time.Time into a session zone.
	utc func(p string) string
}

var dialects = map[string]dialect{
	"pg": {"pgx", func(i int) string { return fmt.Sprintf("$%d", i) }, func(a, b string) string { return a + "||" + b },
		func(p string) string { return "CAST(" + p + " AS timestamp) AT TIME ZONE 'UTC'" }},
	"mysql": {"mysql", func(int) string { return "?" }, func(a, b string) string { return "CONCAT(" + a + "," + b + ")" },
		func(p string) string { return "CAST(" + p + " AS DATETIME(6))" }},
	"mssql": {"sqlserver", func(i int) string { return fmt.Sprintf("@p%d", i) }, func(a, b string) string { return a + "+" + b },
		func(p string) string { return "CAST(" + p + " AS datetime2(6))" }},
	"oracle": {"oracle", func(i int) string { return fmt.Sprintf(":%d", i) }, func(a, b string) string { return a + "||" + b },
		func(p string) string { return "TO_TIMESTAMP(" + p + ", 'YYYY-MM-DD HH24:MI:SS.FF6')" }},
}

func token() string {
	b := make([]byte, 12)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// writer commits random insert/update/delete transactions on cdc_src. Each transaction
// also inserts one cdc_audit row (token, changed rows): the captured ground truth.
func writer(engine, dsn string, seconds int, rate float64, maxOps int, seed int64) {
	d := dialects[engine]
	db, e := sql.Open(d.driver, dsn)
	must(e)
	defer db.Close()
	ctx := context.Background()
	rng := mrand.New(mrand.NewSource(seed))
	var next int64
	must(db.QueryRowContext(ctx, `SELECT COALESCE(MAX(id),0)+1 FROM cdc_src`).Scan(&next))
	ins := fmt.Sprintf(`INSERT INTO cdc_src(id,val,note,ver) VALUES(%s,%s,%s,1)`, d.ph(1), d.ph(2), d.ph(3))
	upd := fmt.Sprintf(`UPDATE cdc_src SET val=%s,ver=ver+1,note=%s WHERE id=%s`, d.ph(1), d.concat("note", "'u'"), d.ph(2))
	del := fmt.Sprintf(`DELETE FROM cdc_src WHERE id=%s`, d.ph(1))
	aud := fmt.Sprintf(`INSERT INTO cdc_audit(token,ops) VALUES(%s,%s)`, d.ph(1), d.ph(2))
	end := time.Now().Add(time.Duration(seconds) * time.Second)
	interval := time.Duration(float64(time.Second) / rate)
	tick := time.Now()
	commits, failures := 0, 0
	for time.Now().Before(end) {
		time.Sleep(time.Until(tick))
		tick = tick.Add(interval)
		tx, e := db.BeginTx(ctx, nil)
		must(e)
		ok, changed := true, int64(0)
		for i, n := 0, 1+rng.Intn(maxOps); i < n && ok; i++ {
			var r sql.Result
			switch x := rng.Intn(10); {
			case x < 5 || next < 50:
				r, e = tx.ExecContext(ctx, ins, next, rng.Int63n(1e6), fmt.Sprintf("n%d", next))
				next++
			case x < 8:
				r, e = tx.ExecContext(ctx, upd, rng.Int63n(1e6), 1+rng.Int63n(next-1))
			default:
				r, e = tx.ExecContext(ctx, del, 1+rng.Int63n(next-1))
			}
			if ok = e == nil; ok {
				n, _ := r.RowsAffected()
				changed += n
			}
		}
		if ok {
			_, e = tx.ExecContext(ctx, aud, token(), changed)
			ok = e == nil
		}
		if ok && tx.Commit() == nil {
			commits++
		} else {
			tx.Rollback()
			failures++
			if e != nil && failures < 5 {
				event("writer_error", map[string]any{"error": e.Error()})
			}
		}
	}
	event("writer_done", map[string]any{"commits": commits, "failures": failures, "next_id": next})
}

// verify compares the sink with the source state and the source audit tokens.
// Tokens committed before the last snapshot are covered by that snapshot, not the stream.
func verify(engine, sourceDSN, sinkDSN, slot string) {
	ctx := context.Background()
	d := dialects[engine]
	src, e := sql.Open(d.driver, sourceDSN)
	must(e)
	defer src.Close()
	sink, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	type row struct {
		val, ver int64
		note     string
	}
	a := map[int64]row{}
	rs, e := src.QueryContext(ctx, `SELECT id,val,note,ver FROM cdc_src`)
	must(e)
	for rs.Next() {
		var id int64
		var r row
		must(rs.Scan(&id, &r.val, &r.note, &r.ver))
		a[id] = r
	}
	must(rs.Err())
	b := map[int64]row{}
	prs, e := sink.Query(ctx, `SELECT id,val,note,ver FROM sink_rows WHERE NOT deleted`)
	must(e)
	for prs.Next() {
		var id int64
		var r row
		must(prs.Scan(&id, &r.val, &r.note, &r.ver))
		b[id] = r
	}
	must(prs.Err())
	missing, extra, differ := 0, 0, 0
	for id, r := range a {
		if s, ok := b[id]; !ok {
			missing++
		} else if s != r {
			differ++
		}
	}
	for id := range b {
		if _, ok := a[id]; !ok {
			extra++
		}
	}
	var since time.Time
	must(sink.QueryRow(ctx, `SELECT coalesce(max(utc), 'epoch') FROM sink_coverage WHERE slot=$1 AND to_pos IS NOT NULL`, slot).Scan(&since))
	seen := map[string]bool{}
	trs, e := sink.Query(ctx, `SELECT token FROM sink_audit`)
	must(e)
	for trs.Next() {
		var t string
		must(trs.Scan(&t))
		seen[t] = true
	}
	must(trs.Err())
	ars, e := src.QueryContext(ctx, fmt.Sprintf(`SELECT token FROM cdc_audit WHERE created >= %s`, d.utc(d.ph(1))),
		since.UTC().Format("2006-01-02 15:04:05.000000"))
	must(e)
	audit, notInStream := 0, 0
	for ars.Next() {
		var t string
		must(ars.Scan(&t))
		audit++
		if !seen[t] {
			notInStream++
		}
	}
	must(ars.Err())
	var gaps, resynced, txns int
	must(sink.QueryRow(ctx, `SELECT count(*) FILTER (WHERE state='GAP'), count(*) FILTER (WHERE state='GAP_RESYNCED') FROM sink_coverage WHERE slot=$1`, slot).Scan(&gaps, &resynced))
	must(sink.QueryRow(ctx, `SELECT count(*) FROM sink_txns WHERE slot=$1`, slot).Scan(&txns))
	event("verify", map[string]any{"engine": engine, "source_rows": len(a), "sink_live_rows": len(b), "missing": missing, "extra": extra,
		"differ": differ, "state_equal": missing == 0 && extra == 0 && differ == 0, "audit_txns": audit,
		"audit_txns_not_in_stream": notInStream, "sink_txns": txns, "gaps": gaps, "gap_resynced": resynced})
}
