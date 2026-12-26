package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"runtime/metrics"
	"runtime/trace"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

var dll *syscall.DLL
var open, closeDB, errmsg, busy, prepare, step, finalize, bindInt, bindText, bindBlob, colInt, colBlob, colBytes *syscall.Proc

func loadSQLite() {
	exe, e := os.Executable()
	must(e)
	dll, e = syscall.LoadDLL(filepath.Join(filepath.Dir(exe), "sqlite3.dll"))
	must(e)
	initProc := dll.MustFindProc("sqlite3_initialize")
	rc, _, _ := initProc.Call()
	if rc != 0 {
		panic("sqlite init")
	}
	open = dll.MustFindProc("sqlite3_open_v2")
	closeDB = dll.MustFindProc("sqlite3_close")
	errmsg = dll.MustFindProc("sqlite3_errmsg")
	busy = dll.MustFindProc("sqlite3_busy_timeout")
	prepare = dll.MustFindProc("sqlite3_prepare_v2")
	step = dll.MustFindProc("sqlite3_step")
	finalize = dll.MustFindProc("sqlite3_finalize")
	bindInt = dll.MustFindProc("sqlite3_bind_int64")
	bindText = dll.MustFindProc("sqlite3_bind_text")
	bindBlob = dll.MustFindProc("sqlite3_bind_blob")
	colInt = dll.MustFindProc("sqlite3_column_int64")
	colBlob = dll.MustFindProc("sqlite3_column_blob")
	colBytes = dll.MustFindProc("sqlite3_column_bytes")
}
func must(e error) {
	if e != nil {
		panic(e)
	}
}
func z(s string) *byte { b, e := syscall.BytePtrFromString(s); must(e); return b }

type DB struct{ p uintptr }

func (d *DB) check(rc uintptr) {
	if rc != 0 {
		p, _, _ := errmsg.Call(d.p)
		b := unsafe.Slice((*byte)(unsafe.Pointer(p)), 4096)
		n := 0
		for n < len(b) && b[n] != 0 {
			n++
		}
		panic(fmt.Sprintf("sqlite %d %s", rc, string(b[:n])))
	}
}
func newDB(path string, init bool) *DB {
	d := &DB{}
	p := z(path)
	rc, _, _ := open.Call(uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(&d.p)), 2|4|65536, 0)
	runtime.KeepAlive(p)
	d.check(rc)
	rc, _, _ = busy.Call(d.p, 10000)
	d.check(rc)
	d.exec("PRAGMA synchronous=FULL")
	d.exec("PRAGMA wal_autocheckpoint=0")
	if init {
		d.exec("PRAGMA journal_mode=WAL")
		d.exec("CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)")
		d.exec("INSERT INTO cursor VALUES(1,0) ON CONFLICT DO NOTHING")
		d.exec("CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL)")
		d.exec("CREATE TABLE IF NOT EXISTS results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL)")
	}
	return d
}
func (d *DB) close() { closeDB.Call(d.p) }
func (d *DB) stmt(sql string) uintptr {
	var s uintptr
	p := z(sql)
	rc, _, _ := prepare.Call(d.p, uintptr(unsafe.Pointer(p)), ^uintptr(0), uintptr(unsafe.Pointer(&s)), 0)
	runtime.KeepAlive(p)
	d.check(rc)
	return s
}
func (d *DB) exec(sql string, args ...any) {
	s := d.stmt(sql)
	defer finalize.Call(s)
	for i, v := range args {
		var rc uintptr
		switch t := v.(type) {
		case int:
			rc, _, _ = bindInt.Call(s, uintptr(i+1), uintptr(t))
		case int64:
			rc, _, _ = bindInt.Call(s, uintptr(i+1), uintptr(t))
		case string:
			b := []byte(t)
			rc, _, _ = bindText.Call(s, uintptr(i+1), uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)), ^uintptr(0))
			runtime.KeepAlive(b)
		case []byte:
			rc, _, _ = bindBlob.Call(s, uintptr(i+1), uintptr(unsafe.Pointer(&t[0])), uintptr(len(t)), ^uintptr(0))
			runtime.KeepAlive(t)
		default:
			panic("bind type")
		}
		d.check(rc)
	}
	for {
		rc, _, _ := step.Call(s)
		if rc == 100 {
			continue
		}
		if rc != 101 {
			d.check(rc)
		}
		break
	}
}
func (d *DB) scalar(sql string) int64 {
	s := d.stmt(sql)
	defer finalize.Call(s)
	rc, _, _ := step.Call(s)
	if rc != 100 {
		d.check(rc)
	}
	v, _, _ := colInt.Call(s, 0)
	return int64(v)
}

type Batch struct {
	id, n   int64
	payload []byte
}

func (d *DB) next() *Batch {
	s := d.stmt("SELECT b.id,b.n,b.payload FROM batches b LEFT JOIN results r ON r.batch_id=b.id WHERE r.batch_id IS NULL ORDER BY b.id LIMIT 1")
	defer finalize.Call(s)
	rc, _, _ := step.Call(s)
	if rc == 101 {
		return nil
	}
	if rc != 100 {
		d.check(rc)
	}
	id, _, _ := colInt.Call(s, 0)
	n, _, _ := colInt.Call(s, 1)
	length, _, _ := colBytes.Call(s, 2)
	p, _, _ := colBlob.Call(s, 2)
	data := append([]byte(nil), unsafe.Slice((*byte)(unsafe.Pointer(p)), int(length))...)
	return &Batch{int64(id), int64(n), data}
}
func hash(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
func emit(v any)           { b, e := json.Marshal(v); must(e); fmt.Println(string(b)) }
func collect(a []string) {
	mode, input, path := a[1], a[2], a[3]
	size, e := strconv.Atoi(a[4])
	must(e)
	max, e := strconv.ParseInt(a[5], 10, 64)
	must(e)
	init := newDB(path, true)
	init.close()
	d := newDB(path, false)
	defer d.close()
	pos := d.scalar("SELECT position FROM cursor WHERE id=1")
	batchid := d.scalar("SELECT COALESCE(MAX(id),0) FROM batches")
	var conn *pgx.Conn
	var reader *bufio.Reader
	var f *os.File
	if mode == "db" {
		conn, e = pgx.Connect(context.Background(), os.Getenv("EIDOS_PG"))
		must(e)
		defer conn.Close(context.Background())
		_, e = conn.Prepare(context.Background(), "capture", "SELECT id,station_id,raw_value FROM source_records WHERE id > $1 AND id <= $2 ORDER BY id LIMIT $3")
		must(e)
	} else {
		f, e = os.Open(input)
		must(e)
		defer f.Close()
		_, e = f.Seek(pos, io.SeekStart)
		must(e)
		reader = bufio.NewReaderSize(f, 65536)
	}
	track := os.Getenv("EIDOS_GC") == "1"
	var tf *os.File
	emit(map[string]any{"type": "ready", "lang": "go", "position": pos, "pid": os.Getpid(), "qpc_frequency": qpf()})
	for os.Getenv("EIDOS_GATE") != "" {
		if _, e = os.Stat(os.Getenv("EIDOS_GATE")); e == nil {
			break
		}
		time.Sleep(2 * time.Millisecond)
	}
	if track {
		tf, e = os.Create(os.Getenv("EIDOS_GO_TRACE"))
		must(e)
		must(trace.Start(tf))
		trace.Log(context.Background(), "eidos_sync", fmt.Sprintf("%d", qpc()))
		defer tf.Close()
		defer trace.Stop()
	}
	start := time.Now()
	cpu0 := cpu100()
	cycles0 := cycles()
	total := 0
	initialGc := gcstat(true)
	for {
		observed := time.Now().UnixMicro()
		rb := qpc()
		rc := cycles()
		g0 := gcstat(track)
		var sb strings.Builder
		n := 0
		after := pos
		if mode == "file" {
			for n < size {
				line, err := reader.ReadString('\n')
				if err == io.EOF && len(line) == 0 {
					break
				}
				must(err)
				sb.WriteString(line)
				after += int64(len(line))
				n++
			}
		} else {
			rows, err := conn.Query(context.Background(), "capture", pos, max, size)
			must(err)
			for rows.Next() {
				var id int64
				var station, raw int32
				must(rows.Scan(&id, &station, &raw))
				after = id
				sb.WriteString(strconv.FormatInt(id, 10))
				sb.WriteByte(',')
				sb.WriteString(strconv.FormatInt(int64(station), 10))
				sb.WriteByte(',')
				sb.WriteString(strconv.FormatInt(int64(raw), 10))
				sb.WriteByte('\n')
				n++
			}
			must(rows.Err())
			rows.Close()
		}
		re := qpc()
		readCycles := cycles() - rc
		g1 := gcstat(track)
		if n == 0 {
			break
		}
		payload := []byte(sb.String())
		sha := hash(payload)
		cb := qpc()
		cc := cycles()
		g2 := gcstat(track)
		d.exec("BEGIN IMMEDIATE")
		batchid++
		d.exec("INSERT INTO batches VALUES(?,?,?,?,?,?,?)", batchid, after, n, payload, sha, observed, time.Now().UnixMicro())
		d.exec("UPDATE cursor SET position=? WHERE id=1", after)
		if os.Getenv("EIDOS_FAULT_BATCH") == strconv.FormatInt(batchid, 10) {
			emit(map[string]any{"type": "fault_window", "batch": batchid})
			time.Sleep(30 * time.Second)
		}
		d.exec("COMMIT")
		ce := qpc()
		commitCycles := cycles() - cc
		g3 := gcstat(track)
		pos = after
		total += n
if track { emit(map[string]any{"type": "batch", "batch": batchid, "position": pos, "n": n, "read_begin": rb, "read_end": re, "commit_begin": cb, "commit_end": ce, "read_cycles": readCycles, "commit_cycles": commitCycles, "read_ms": float64(re-rb) * 1000 / float64(qpf()), "commit_ms": float64(ce-cb) * 1000 / float64(qpf()), "gc_before_read": g0, "gc_after_read": g1, "gc_before_commit": g2, "gc_after_commit": g3}) } else { emit(map[string]any{"type": "batch", "batch": batchid, "position": pos, "n": n, "read_begin": rb, "read_end": re, "commit_begin": cb, "commit_end": ce, "read_cycles": readCycles, "commit_cycles": commitCycles, "read_ms": float64(re-rb) * 1000 / float64(qpf()), "commit_ms": float64(ce-cb) * 1000 / float64(qpf())}) }
	}
	cpu1 := cpu100()
	cyc1 := cycles()
	lastGc := gcstat(true)
	emit(map[string]any{"type": "done", "rows": total, "position": pos, "elapsed_ms": float64(time.Since(start).Nanoseconds()) / 1e6, "qpc": qpc(), "cpu_100ns": cpu1 - cpu0, "cycles": cyc1 - cycles0, "gc_initial": initialGc, "gc": lastGc})
	if track {
		trace.Log(context.Background(), "eidos_sync", fmt.Sprintf("%d", qpc()))
	}
}

var kernel = syscall.NewLazyDLL("kernel32.dll")
var counter = kernel.NewProc("QueryPerformanceCounter")
var frequency = kernel.NewProc("QueryPerformanceFrequency")
var procCycles = kernel.NewProc("QueryProcessCycleTime")
var procTimes = kernel.NewProc("GetProcessTimes")

func qpc() int64 { var v int64; counter.Call(uintptr(unsafe.Pointer(&v))); return v }
func qpf() int64 { var v int64; frequency.Call(uintptr(unsafe.Pointer(&v))); return v }
func cycles() uint64 {
	var v uint64
	procCycles.Call(^uintptr(0), uintptr(unsafe.Pointer(&v)))
	return v
}
func cpu100() uint64 {
	var a, b, k, u uint64
	procTimes.Call(^uintptr(0), uintptr(unsafe.Pointer(&a)), uintptr(unsafe.Pointer(&b)), uintptr(unsafe.Pointer(&k)), uintptr(unsafe.Pointer(&u)))
	return k + u
}
func gcstat(on bool) map[string]any {
	if !on {
		return nil
	}
	names := []string{"/cpu/classes/gc/total:cpu-seconds", "/cpu/classes/gc/mark/assist:cpu-seconds", "/cpu/classes/gc/mark/dedicated:cpu-seconds", "/cpu/classes/gc/mark/idle:cpu-seconds", "/cpu/classes/gc/pause:cpu-seconds", "/gc/cycles/total:gc-cycles", "/gc/heap/allocs:bytes", "/memory/classes/heap/objects:bytes"}
	s := make([]metrics.Sample, len(names))
	for i, n := range names {
		s[i].Name = n
	}
	metrics.Read(s)
	out := map[string]any{}
	for _, v := range s {
		switch v.Value.Kind() {
		case metrics.KindFloat64:
			out[v.Name] = v.Value.Float64()
		case metrics.KindUint64:
			out[v.Name] = v.Value.Uint64()
		}
	}
	return out
}

func worker(a []string) {
	d := newDB(a[1], false)
	defer d.close()
	emit(map[string]any{"type": "worker_ready", "pid": os.Getpid()})
	processed := 0
	for {
		b := d.next()
		if b == nil {
			if _, e := os.Stat(a[1] + ".stop"); e == nil {
				break
			}
			time.Sleep(5 * time.Millisecond)
			continue
		}
		var sb strings.Builder
		for _, line := range strings.Split(string(b.payload), "\n") {
			if line == "" {
				continue
			}
			p := strings.Split(line, ",")
			raw, e := strconv.ParseInt(p[2], 10, 64)
			must(e)
			calibrated := raw*10 - 25
			sb.WriteString(p[0])
			sb.WriteByte(',')
			sb.WriteString(p[1])
			sb.WriteByte(',')
			sb.WriteString(strconv.FormatInt(calibrated, 10))
			sb.WriteByte('\n')
		}
		bytes := []byte(sb.String())
		d.exec("BEGIN IMMEDIATE")
		d.exec("INSERT OR IGNORE INTO results VALUES(?,?,?,?,?)", b.id, b.n, bytes, hash(bytes), time.Now().UnixMicro())
		d.exec("COMMIT")
		processed++
		emit(map[string]any{"type": "worker_commit", "batch": b.id, "done_us": time.Now().UnixMicro()})
	}
	emit(map[string]any{"type": "worker_done", "batches": processed})
}
func main() {
	defer func() {
		if r := recover(); r != nil {
			fmt.Fprintln(os.Stderr, r)
			os.Exit(2)
		}
	}()
	a := os.Args[1:]
	loadSQLite()
	switch a[0] {
	case "collect":
		collect(a)
	case "worker":
		worker(a)
	case "hog":
		var blocks [][]byte
		for {
			b := make([]byte, 4*1024*1024)
			for i := 0; i < len(b); i += 4096 {
				b[i] = 1
			}
			blocks = append(blocks, b)
			runtime.KeepAlive(blocks)
		}
	case "spin":
		for {
		}
	}
}
