// Command verdandi-load is the open-loop operational load generator for the source
// protection test (plan v2/v2.1). Every request has a fixed scheduled time; latency is
// measured from that time, so a slow source cannot hide delay by slowing the sender.
//
// Each scheduled request ends in exactly one outcome and is written to the request log:
// ok, error class, timeout (deadline = scheduled + timeout), dropped (connection queue
// full) or incomplete (still pending when the drain deadline passes). Timestamps use
// CLOCK_MONOTONIC so other processes on the same VM kernel can be compared directly.
package main

import (
	"bufio"
	"compress/gzip"
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	mrand "math/rand"
	"net"
	"net/http"
	"os"
	"os/signal"
	"sort"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgconn/ctxwatch"
	"github.com/jackc/pgx/v5/stdlib"
	mssql "github.com/microsoft/go-mssqldb"
	_ "github.com/sijms/go-ora/v2"
	"github.com/sijms/go-ora/v2/network"
	"golang.org/x/sys/unix"
)

// mono returns CLOCK_MONOTONIC in nanoseconds; comparable across processes on one kernel.
func mono() int64 {
	var ts unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts); err != nil {
		panic(err)
	}
	return ts.Nano()
}

type config struct {
	Engine     string        `json:"engine"`
	DSN        string        `json:"dsn"`
	Rate       float64       `json:"rate"`       // total scheduled transactions per second
	Conns      int           `json:"conns"`      // connections, each with its own schedule
	WriteFrac  float64       `json:"write_frac"` // remaining share is PK reads
	MaxOps     int           `json:"max_ops"`    // row operations per write transaction (1..MaxOps)
	ReinsFrac  float64       `json:"reins_frac"` // share of write ops that delete and re-insert the same id
	IDSpace    int64         `json:"id_space"`   // preloaded ids 1..IDSpace
	QueueCap   int           `json:"queue_cap"`  // per-connection pending requests before dropping
	Timeout    time.Duration `json:"timeout"`    // from the scheduled time
	Drain      time.Duration `json:"drain"`      // after the schedule ends
	Duration   time.Duration `json:"duration"`   // schedule length; 0 = until SIGTERM
	Heartbeat  time.Duration `json:"heartbeat"`  // independent timer period
	Seed       int64         `json:"seed"`
	Out        string        `json:"out"`         // directory for requests.csv.gz, heartbeat.csv.gz, markers.jsonl
	MarkerAddr string        `json:"marker_addr"` // HTTP listen address for /mark?label=
}

type dialect struct {
	driver                     string
	read, upd, del, ins, audit string
}

var dialects = map[string]dialect{
	"pg": {"pgx",
		`SELECT val FROM cdc_src WHERE id=$1`,
		`UPDATE cdc_src SET val=$1, ver=ver+1 WHERE id=$2`,
		`DELETE FROM cdc_src WHERE id=$1`,
		`INSERT INTO cdc_src(id,val,note,ver) VALUES($1,$2,$3,1)`,
		`INSERT INTO cdc_audit(token,ops) VALUES($1,$2)`},
	"mysql": {"mysql",
		`SELECT val FROM cdc_src WHERE id=?`,
		`UPDATE cdc_src SET val=?, ver=ver+1 WHERE id=?`,
		`DELETE FROM cdc_src WHERE id=?`,
		`INSERT INTO cdc_src(id,val,note,ver) VALUES(?,?,?,1)`,
		`INSERT INTO cdc_audit(token,ops) VALUES(?,?)`},
	"mssql": {"sqlserver",
		`SELECT val FROM cdc_src WHERE id=@p1`,
		`UPDATE cdc_src SET val=@p1, ver=ver+1 WHERE id=@p2`,
		`DELETE FROM cdc_src WHERE id=@p1`,
		`INSERT INTO cdc_src(id,val,note,ver) VALUES(@p1,@p2,@p3,1)`,
		`INSERT INTO cdc_audit(token,ops) VALUES(@p1,@p2)`},
	"oracle": {"oracle",
		`SELECT val FROM cdc_src WHERE id=:1`,
		`UPDATE cdc_src SET val=:1, ver=ver+1 WHERE id=:2`,
		`DELETE FROM cdc_src WHERE id=:1`,
		`INSERT INTO cdc_src(id,val,note,ver) VALUES(:1,:2,:3,1)`,
		`INSERT INTO cdc_audit(token,ops) VALUES(:1,:2)`},
}

// Outcome codes written to the request log.
const (
	ok         = "ok"
	timeout    = "timeout"
	dropped    = "dropped"
	incomplete = "incomplete"
)

// classify maps a driver error to a class. Deadlock and serialization failures are
// kept and reported; they are not excluded from the verdict (plan v2.1 §2).
func classify(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return timeout
	}
	var pe *pgconn.PgError
	if errors.As(err, &pe) {
		switch pe.Code {
		case "40P01":
			return "err_deadlock"
		case "40001":
			return "err_serialization"
		case "57014":
			return timeout
		}
		if strings.HasPrefix(pe.Code, "08") {
			return "err_connection"
		}
		return "err_server_" + pe.Code
	}
	var me *mysql.MySQLError
	if errors.As(err, &me) {
		switch me.Number {
		case 1213:
			return "err_deadlock"
		case 1205:
			return "err_lock_timeout"
		case 3024, 1317:
			return timeout
		}
		return fmt.Sprintf("err_server_%d", me.Number)
	}
	var se mssql.Error
	if errors.As(err, &se) {
		switch se.Number {
		case 1205:
			return "err_deadlock"
		case 1222:
			return "err_lock_timeout"
		}
		return fmt.Sprintf("err_server_%d", se.Number)
	}
	var oe *network.OracleError
	if errors.As(err, &oe) {
		switch oe.ErrCode {
		case 60:
			return "err_deadlock"
		case 8177:
			return "err_serialization"
		case 1013:
			return timeout
		}
		return fmt.Sprintf("err_server_ora%05d", oe.ErrCode)
	}
	var ne net.Error
	if errors.As(err, &ne) || errors.Is(err, sql.ErrConnDone) {
		return "err_connection"
	}
	return "err_other"
}

type request struct {
	id    int64
	conn  int
	write bool
	sched int64 // CLOCK_MONOTONIC ns
}

type result struct {
	request
	start, end int64 // CLOCK_MONOTONIC ns; 0 when never started
	outcome    string
	rows       int64
	token      string
}

type recorder struct {
	mu sync.Mutex
	gz *gzip.Writer
	bw *bufio.Writer
	f  *os.File
}

func newRecorder(path, header string) *recorder {
	f, err := os.Create(path)
	must(err)
	gz, _ := gzip.NewWriterLevel(f, gzip.BestSpeed)
	bw := bufio.NewWriterSize(gz, 1<<20)
	bw.WriteString(header + "\n")
	return &recorder{gz: gz, bw: bw, f: f}
}

func (r *recorder) line(s string) {
	r.mu.Lock()
	r.bw.WriteString(s)
	r.mu.Unlock()
}

func (r *recorder) close() {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.bw.Flush()
	r.gz.Close()
	r.f.Close()
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func token() string {
	b := make([]byte, 12)
	rand.Read(b)
	return hex.EncodeToString(b)
}

type worker struct {
	cfg  config
	d    dialect
	db   *sql.DB
	rng  *mrand.Rand
	conn int
}

// execute runs one request against its deadline and returns the outcome.
func (w *worker) execute(q request) result {
	res := result{request: q}
	deadline := time.Duration(q.sched + int64(w.cfg.Timeout) - mono())
	if deadline <= 0 {
		res.outcome = timeout // expired while queued
		return res
	}
	ctx, cancel := context.WithTimeout(context.Background(), deadline)
	defer cancel()
	res.start = mono()
	var err error
	if !q.write {
		var v int64
		err = w.db.QueryRowContext(ctx, w.d.read, 1+w.rng.Int63n(w.cfg.IDSpace)).Scan(&v)
		if errors.Is(err, sql.ErrNoRows) {
			err = nil // the id is between its delete and re-insert in another transaction
		}
	} else {
		res.rows, res.token, err = w.write(ctx)
	}
	res.end = mono()
	if err != nil && ctx.Err() == context.DeadlineExceeded {
		// Past the deadline the driver may report the closed connection or an aborted commit
		// instead of the deadline itself; the request still timed out (pilot P1).
		res.outcome = timeout
	} else if err != nil {
		res.outcome = classify(err)
	} else {
		res.outcome = ok
	}
	return res
}

// write touches distinct ids in ascending order (to avoid harness-made deadlocks),
// keeps the row count fixed (delete and re-insert the same id), and adds one audit row.
func (w *worker) write(ctx context.Context) (int64, string, error) {
	n := 1 + w.rng.Intn(w.cfg.MaxOps)
	seen := map[int64]bool{}
	ids := make([]int64, 0, n)
	for len(ids) < n {
		id := 1 + w.rng.Int63n(w.cfg.IDSpace)
		if !seen[id] {
			seen[id] = true
			ids = append(ids, id)
		}
	}
	sort.Slice(ids, func(i, j int) bool { return ids[i] < ids[j] })
	tx, err := w.db.BeginTx(ctx, nil)
	if err != nil {
		return 0, "", err
	}
	defer tx.Rollback()
	var rows int64
	for _, id := range ids {
		var r sql.Result
		if w.rng.Float64() < w.cfg.ReinsFrac {
			if r, err = tx.ExecContext(ctx, w.d.del, id); err != nil {
				return rows, "", err
			}
			n, _ := r.RowsAffected()
			rows += n
			if n == 0 {
				// A concurrent transaction deleted and re-inserted this id first; its new row
				// already keeps the id space full, and inserting would be a harness-made
				// duplicate-key error (pilot P4).
				continue
			}
			r, err = tx.ExecContext(ctx, w.d.ins, id, w.rng.Int63n(1e9), fmt.Sprintf("r%0190d", id))
		} else {
			r, err = tx.ExecContext(ctx, w.d.upd, w.rng.Int63n(1e9), id)
		}
		if err != nil {
			return rows, "", err
		}
		n, _ := r.RowsAffected()
		rows += n
	}
	tok := token()
	if _, err = tx.ExecContext(ctx, w.d.audit, tok, rows); err != nil {
		return rows, "", err
	}
	return rows, tok, tx.Commit()
}

// openDB opens the pool. For PostgreSQL a request that passes its deadline is cancelled with a
// cancel request and its connection is kept: pgx's default closes the connection, and in pilot P9
// the reconnects (SCRAM authentication on every one) saturated the source's CPUs, which caused more
// timeouts and more reconnects for 28 minutes. That failure was made by the harness, not the source.
func openDB(d dialect, dsn string) (*sql.DB, error) {
	if d.driver != "pgx" {
		return sql.Open(d.driver, dsn)
	}
	cc, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, err
	}
	cc.BuildContextWatcherHandler = func(c *pgconn.PgConn) ctxwatch.Handler {
		// The socket deadline follows only if the server ignores the cancel for 10 s.
		return &pgconn.CancelRequestContextWatcherHandler{Conn: c, DeadlineDelay: 10 * time.Second}
	}
	return stdlib.OpenDB(*cc), nil
}

func main() {
	path := flag.String("config", "", "JSON config file")
	mode := flag.String("mode", "load", "load (open-loop generator) or sample (source/cgroup sampler)")
	flag.Parse()
	if *mode == "sample" {
		runSampler(*path)
		return
	}
	raw, err := os.ReadFile(*path)
	must(err)
	cfg := config{Conns: 8, WriteFrac: .6, MaxOps: 5, ReinsFrac: .3, IDSpace: 1000000, QueueCap: 1000,
		Timeout: 5 * time.Second, Drain: 30 * time.Second, Heartbeat: 50 * time.Millisecond, MarkerAddr: ":7070"}
	must(json.Unmarshal(raw, &cfg))
	d, found := dialects[cfg.Engine]
	if !found {
		panic("unsupported engine " + cfg.Engine)
	}
	must(os.MkdirAll(cfg.Out, 0o755))
	db, err := openDB(d, cfg.DSN)
	must(err)
	db.SetMaxOpenConns(cfg.Conns)
	db.SetMaxIdleConns(cfg.Conns)
	must(db.Ping())

	reqs := newRecorder(cfg.Out+"/requests.csv.gz", "id,conn,kind,sched_ns,start_ns,end_ns,outcome,rows,token")
	beats := newRecorder(cfg.Out+"/heartbeat.csv.gz", "expected_ns,actual_ns,late_us")
	markers, err := os.Create(cfg.Out + "/markers.jsonl")
	must(err)
	var markMu sync.Mutex
	mark := func(label string) {
		markMu.Lock()
		defer markMu.Unlock()
		json.NewEncoder(markers).Encode(map[string]any{"label": label, "mono_ns": mono(), "realtime_ns": time.Now().UnixNano()})
		markers.Sync()
	}
	http.HandleFunc("/mark", func(rw http.ResponseWriter, r *http.Request) {
		mark(r.URL.Query().Get("label"))
		fmt.Fprintln(rw, "ok")
	})
	go http.ListenAndServe(cfg.MarkerAddr, nil)

	stop := make(chan struct{})
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGTERM, syscall.SIGINT)
	go func() { <-sig; close(stop) }()

	// Independent heartbeat: how late a fixed-period timer fires on this VM.
	hbDone := make(chan struct{})
	go func() {
		defer close(hbDone)
		next := mono() + int64(cfg.Heartbeat)
		for {
			select {
			case <-stop:
				return
			default:
			}
			time.Sleep(time.Duration(next - mono()))
			now := mono()
			beats.line(fmt.Sprintf("%d,%d,%d\n", next, now, (now-next)/1000))
			next += int64(cfg.Heartbeat)
			if now-next > int64(time.Second) { // a long stall: keep the schedule, record the gap once
				next = now + int64(cfg.Heartbeat)
			}
		}
	}()

	mark("start")
	start := mono()
	end := int64(0)
	if cfg.Duration > 0 {
		end = start + int64(cfg.Duration)
	}
	interval := int64(float64(cfg.Conns) / cfg.Rate * 1e9)
	master := mrand.New(mrand.NewSource(cfg.Seed))
	var wg sync.WaitGroup
	var idMu sync.Mutex
	var nextID int64
	for c := 0; c < cfg.Conns; c++ {
		queue := make(chan request, cfg.QueueCap)
		w := &worker{cfg: cfg, d: d, db: db, rng: mrand.New(mrand.NewSource(master.Int63())), conn: c}
		phase := master.Int63n(interval)
		writeRng := mrand.New(mrand.NewSource(master.Int63()))
		wg.Add(1)
		go func() { // executor: runs queued requests in order, never skipping one
			defer wg.Done()
			drainUntil := int64(0)
			for q := range queue {
				if drainUntil != 0 && mono() > drainUntil {
					reqs.line(fmt.Sprintf("%d,%d,%s,%d,0,0,%s,0,\n", q.id, q.conn, kind(q.write), q.sched, incomplete))
					continue
				}
				r := w.execute(q)
				reqs.line(fmt.Sprintf("%d,%d,%s,%d,%d,%d,%s,%d,%s\n", r.id, r.conn, kind(r.write), r.sched, r.start, r.end, r.outcome, r.rows, r.token))
				if drainUntil == 0 && (end != 0 && mono() > end || isClosed(stop)) {
					drainUntil = mono() + int64(cfg.Drain)
				}
			}
		}()
		wg.Add(1)
		go func(c int) { // scheduler: fixed arrivals; a full queue drops and records
			defer wg.Done()
			defer close(queue)
			for t := start + phase; end == 0 || t < end; t += interval {
				if isClosed(stop) {
					return
				}
				if d := t - mono(); d > 0 {
					time.Sleep(time.Duration(d))
				}
				idMu.Lock()
				nextID++
				q := request{id: nextID, conn: c, write: writeRng.Float64() < cfg.WriteFrac, sched: t}
				idMu.Unlock()
				select {
				case queue <- q:
				default:
					reqs.line(fmt.Sprintf("%d,%d,%s,%d,0,0,%s,0,\n", q.id, q.conn, kind(q.write), q.sched, dropped))
				}
			}
		}(c)
	}
	wg.Wait()
	mark("end")
	// The number of requests the schedulers allocated: every id from 1 to this must be in requests.csv
	// (completeness check, plan v3.3 §6.1).
	markMu.Lock()
	json.NewEncoder(markers).Encode(map[string]any{"label": "allocated", "mono_ns": mono(), "realtime_ns": time.Now().UnixNano(), "requests": nextID})
	markers.Sync()
	markMu.Unlock()
	if !isClosed(stop) {
		close(stop)
	}
	<-hbDone
	reqs.close()
	beats.close()
	markers.Close()
}

func kind(write bool) string {
	if write {
		return "w"
	}
	return "r"
}

func isClosed(c chan struct{}) bool {
	select {
	case <-c:
		return true
	default:
		return false
	}
}
