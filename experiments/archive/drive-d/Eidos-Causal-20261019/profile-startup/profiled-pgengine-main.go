package main

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5"
	"io"
	"net/http"
	_ "net/http/pprof"
	"os"
	"os/exec"
	"path/filepath"
	"runtime/pprof"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

type Stream struct {
	ID, DB, Kind int
	Start, End   int64
}
type Task struct {
	ID      string
	Stream  Stream
	Pos     int64
	Attempt int
	Kind    string
	Index   int
	Epoch   int64
	Limit   int
}
type Commit struct {
	Task    Task
	Payload []byte
	SHA     string
	After   int64
	Rows    int
}
type Child struct {
	ID, Port int
	Cmd      *exec.Cmd
	Job      uintptr
	mu       sync.Mutex
}

var out string
var db *DB
var dbmu sync.Mutex
var evmu sync.Mutex
var epoch = time.Now().UnixNano()
var nproc int
var streams []Stream
var children []*Child
var collectors chan *Child
var hc = &http.Client{Timeout: 30 * time.Second}
var healthMu sync.Mutex
var healthAt time.Time
var mode = "PAUSED"
var heavy = "PAUSED"
var compactMode = "PAUSED"
var lostAck bool
var liveTasks = map[string]Task{}
var start = time.Now()
var generation int
var stopWork bool

func emit(v any) { evmu.Lock(); defer evmu.Unlock(); b, _ := json.Marshal(v); fmt.Println(string(b)) }
func rpc(port int, path string, v any) error {
	b, _ := json.Marshal(v)
	client := hc
	if path == "/exec" {
		client = &http.Client{Timeout: 10 * time.Minute}
	}
	r, e := client.Post(fmt.Sprintf("http://127.0.0.1:%d%s", port, path), "application/json", bytes.NewReader(b))
	if e != nil {
		return e
	}
	defer r.Body.Close()
	if r.StatusCode != 200 {
		x, _ := io.ReadAll(r.Body)
		return fmt.Errorf("http %d %s", r.StatusCode, x)
	}
	return nil
}
func state() string {
	healthMu.Lock()
	defer healthMu.Unlock()
	if time.Since(healthAt) > 2*time.Second {
		return "PAUSED"
	}
	return mode
}
func heavyState() string {
	healthMu.Lock()
	defer healthMu.Unlock()
	if time.Since(healthAt) > 2*time.Second {
		return "PAUSED"
	}
	return heavy
}

var stateClient = &http.Client{Timeout: 200 * time.Millisecond}
var diagMu sync.Mutex
var lastReasons = map[string]string{}

func remoteMode(role string) string {
	r, e := stateClient.Get("http://127.0.0.1:58100/state")
	reason := "normal"
	m := "PAUSED"
	age := float64(-1)
	if e != nil {
		reason = "hub_http_error"
	} else {
		defer r.Body.Close()
		var x struct {
			Mode        string
			CaptureMode string  `json:"capture_mode"`
			CompactMode string  `json:"compact_mode"`
			Age         float64 `json:"lease_age_ms"`
			Expired     bool    `json:"lease_expired"`
		}
		if json.NewDecoder(r.Body).Decode(&x) != nil {
			reason = "hub_decode_error"
		} else {
			m = x.Mode
			age = x.Age
			if role == "capture" {
				m = x.CaptureMode
			}
			if role == "compact" {
				m = x.CompactMode
			}
			if x.Expired {
				reason = "lease_expired"
			} else {
				reason = "policy_" + m
			}
		}
	}
	if m != "NORMAL" && m != "DEGRADED" && m != "PAUSED" {
		m = "PAUSED"
		reason = "hub_contract_error"
	}
	diagMu.Lock()
	if lastReasons[role] != reason {
		lastReasons[role] = reason
		emit(map[string]any{"type": "permit_diagnostic", "utc": float64(time.Now().UnixNano()) / 1e9, "pid": os.Getpid(), "role": role, "mode": m, "reason": reason, "lease_age_ms": age})
	}
	diagMu.Unlock()
	return m
}
func healthSnapshot() map[string]any {
	healthMu.Lock()
	defer healthMu.Unlock()
	age := time.Since(healthAt)
	a, b, c := mode, heavy, compactMode
	expired := age > 2*time.Second
	if expired {
		a = "PAUSED"
		b = "PAUSED"
		c = "PAUSED"
	}
	return map[string]any{"mode": b, "capture_mode": a, "compact_mode": c, "lease_age_ms": float64(age.Milliseconds()), "lease_expired": expired, "pid": os.Getpid(), "epoch": epoch}
}
func permit() {
	for {
		m := state()
		if m != "PAUSED" {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
}
func schema() {
	db.exec("PRAGMA journal_mode=WAL")
	db.exec("CREATE TABLE IF NOT EXISTS cursors(id INTEGER PRIMARY KEY,position INTEGER NOT NULL)")
	db.exec("CREATE TABLE IF NOT EXISTS raw(id TEXT PRIMARY KEY,stream INTEGER NOT NULL,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL)")
	db.exec("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,attempt INTEGER NOT NULL,epoch INTEGER NOT NULL)")
	db.exec("CREATE TABLE IF NOT EXISTS gens(id INTEGER PRIMARY KEY,sha TEXT NOT NULL,path TEXT NOT NULL)")
	rowsPer, _ := strconv.Atoi(os.Getenv("EIDOS_ROWS"))
	if rowsPer == 0 {
		rowsPer = 60000
	}
	perDB := rowsPer / 2
	for g := 0; g < 2; g++ {
		for k := 0; k < 2; k++ {
			count := perDB * 4 / 5
			if k == 1 {
				count = perDB / 5
			}
			for p := 0; p < 4; p++ {
				i := g*8 + k*4 + p
				base := int64(p * 10000)
				if k == 1 {
					base += 1000000
				}
				s := Stream{i, g, k, base, base + int64(count/4)}
				streams = append(streams, s)
				db.exec("INSERT INTO cursors VALUES(?,?) ON CONFLICT DO NOTHING", i, base)
			}
		}
	}
	generation = int(db.scalar("SELECT COALESCE(MAX(id),0) FROM gens"))
}
func cursor(s Stream) int64 {
	dbmu.Lock()
	defer dbmu.Unlock()
	return db.scalar(fmt.Sprintf("SELECT position FROM cursors WHERE id=%d", s.ID))
}
func commitHTTP(w http.ResponseWriter, r *http.Request) {
	var c Commit
	if e := json.NewDecoder(r.Body).Decode(&c); e != nil {
		http.Error(w, e.Error(), 400)
		return
	}
	dbmu.Lock()
	defer dbmu.Unlock()
	id := c.Task.ID
	if db.scalar("SELECT count(*) FROM raw WHERE id='"+id+"'") > 0 {
		emit(map[string]any{"type": "duplicate_ack", "id": id})
		return
	}
	t, ok := liveTasks[id]
	if !ok || t.Attempt != c.Task.Attempt || c.Task.Epoch != epoch {
		http.Error(w, "stale attempt", 409)
		return
	}
	pos := db.scalar(fmt.Sprintf("SELECT position FROM cursors WHERE id=%d", t.Stream.ID))
	if pos != t.Pos || c.SHA != hash(c.Payload) || c.Rows <= 0 || c.Rows > t.Limit || c.After > t.Stream.End {
		http.Error(w, "invalid commit", 409)
		return
	}
	db.exec("BEGIN IMMEDIATE")
	db.exec("INSERT INTO raw VALUES(?,?,?,?,?,?)", id, t.Stream.ID, c.After, c.Rows, c.Payload, c.SHA)
	db.exec("UPDATE cursors SET position=? WHERE id=?", c.After, t.Stream.ID)
	db.exec("COMMIT")
	delete(liveTasks, id)
	emit(map[string]any{"type": "durable", "utc": float64(time.Now().UnixNano()) / 1e9, "id": id, "stream": t.Stream.ID, "rows": c.Rows, "after": c.After, "pid": os.Getpid()})
	if os.Getenv("EIDOS_LOST_ACK") == "1" && !lostAck {
		lostAck = true
		h, _, _ := w.(http.Hijacker).Hijack()
		h.Close()
		emit(map[string]any{"type": "ack_lost", "id": id})
	}
}
func capture(t Task) error {
	for stateRemote() == "PAUSED" {
		time.Sleep(20 * time.Millisecond)
	}
	dsn := fmt.Sprintf("host=127.0.0.1 port=%d dbname=eidosbench user=postgres password=eidos-bench-only sslmode=disable", 58080+t.Stream.DB)
	cfg, e := pgx.ParseConfig(dsn)
	if e != nil {
		return e
	}
	cfg.RuntimeParams["application_name"] = "eidos-mp-" + t.ID
	cfg.RuntimeParams["statement_timeout"] = "1000"
	cfg.RuntimeParams["log_statement"] = "all"
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	c, e := pgx.ConnectConfig(ctx, cfg)
	if e != nil {
		return e
	}
	m := stateRemote()
	if m == "PAUSED" || (m == "DEGRADED" && t.Stream.Kind == 1) {
		c.Close(context.Background())
		return fmt.Errorf("permit expired")
	}
	if m == "DEGRADED" && t.Limit > 25 {
		t.Limit = 25
	}
	qb := time.Now()
	emit(map[string]any{"type": "source_begin", "utc": float64(qb.UnixNano()) / 1e9, "pid": os.Getpid(), "db": t.Stream.DB, "id": t.ID, "limit": t.Limit, "stream": t.Stream.ID, "kind": t.Stream.Kind})
	rows, e := c.Query(ctx, "SELECT id,station_id,raw_value FROM source_records WHERE id > $1 AND id <= $2 ORDER BY id LIMIT $3", t.Pos, t.Stream.End, t.Limit)
	if e != nil {
		c.Close(context.Background())
		return e
	}
	var b strings.Builder
	count := 0
	after := t.Pos
	for rows.Next() {
		var id int64
		var st, raw int32
		if e = rows.Scan(&id, &st, &raw); e != nil {
			break
		}
		fmt.Fprintf(&b, "%d,%d,%d\n", id, st, raw)
		after = id
		count++
	}
	err := rows.Err()
	rows.Close()
	c.Close(context.Background())
	if e != nil {
		return e
	}
	if err != nil {
		return err
	}
	emit(map[string]any{"type": "source_read", "utc": float64(time.Now().UnixNano()) / 1e9, "pid": os.Getpid(), "id": t.ID, "db": t.Stream.DB, "start": t.Pos, "after": after, "rows": count})
	data := []byte(b.String())
	v := Commit{t, data, hash(data), after, count}
	for attempt := 0; attempt < 3; attempt++ {
		if e = rpc(58100, "/commit", v); e == nil {
			return nil
		}
		time.Sleep(50 * time.Millisecond)
	}
	return e
}
func compact(t Task) error {
	in := os.Getenv("EIDOS_INPUT")
	f, e := os.Open(in)
	if e != nil {
		return e
	}
	defer f.Close()
	path := filepath.Join(out, fmt.Sprintf("gen-%d-%d-%d.gz", t.Index, t.Attempt, epoch))
	tmp := path + ".part"
	g, e := os.Create(tmp)
	if e != nil {
		return e
	}
	gz, e := gzip.NewWriterLevel(g, 9)
	if e != nil {
		return e
	}
	buf := make([]byte, 64*1024)
	var read int64
	for {
		cm := remoteMode("compact")
		for cm == "PAUSED" {
			time.Sleep(20 * time.Millisecond)
			cm = remoteMode("compact")
		}
		chunkStart := time.Now()
		nr, er := f.Read(buf)
		if nr > 0 {
			if _, e = gz.Write(buf[:nr]); e != nil {
				return e
			}
			read += int64(nr)
			rate, _ := strconv.Atoi(os.Getenv("EIDOS_COMPACT_MIB"))
			if rate < 1 {
				rate = 3
			}
			if cm == "DEGRADED" {
				rate = 1
			}
			due := time.Duration(float64(nr) / float64(rate*1024*1024) * float64(time.Second))
			if wait := due - time.Since(chunkStart); wait > 0 {
				time.Sleep(wait)
			}
		}
		if er == io.EOF {
			break
		}
		if er != nil {
			return er
		}
	}
	if e = gz.Close(); e != nil {
		return e
	}
	if e = g.Sync(); e != nil {
		return e
	}
	g.Close()
	if e = os.Rename(tmp, path); e != nil {
		return e
	}
	return rpc(58100, "/generation", map[string]any{"task": t, "path": path, "bytes": read})
}
func stateRemote() string {
	if nproc > 0 {
		return state()
	}
	return remoteMode("capture")
}
func perform(t Task) error {
	if t.Kind == "capture" {
		return capture(t)
	}
	if t.Kind == "oom" {
		var blocks [][]byte
		for {
			v := make([]byte, 4*1024*1024)
			for i := 0; i < len(v); i += 4096 {
				v[i] = 1
			}
			blocks = append(blocks, v)
		}
	}
	return compact(t)
}
func nested(pid int) uintptr {
	k := syscall.NewLazyDLL("kernel32.dll")
	j, _, _ := k.NewProc("CreateJobObjectW").Call(0, 0)
	type basic struct {
		a, b            int64
		flags           uint32
		min, max        uintptr
		active          uint32
		affinity        uintptr
		priority, sched uint32
	}
	type ext struct {
		b              basic
		io             [6]uint64
		pm, jm, pp, pj uintptr
	}
	x := ext{}
	x.b.flags = 0x100 | 0x2000
	x.pm = 256 * 1024 * 1024
	r, _, er := k.NewProc("SetInformationJobObject").Call(j, 9, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x))
	if r == 0 {
		panic(er)
	}
	h, _, _ := k.NewProc("OpenProcess").Call(0x1f0fff, 0, uintptr(pid))
	r, _, er = k.NewProc("AssignProcessToJobObject").Call(j, h)
	k.NewProc("CloseHandle").Call(h)
	if r == 0 {
		panic(er)
	}
	return j
}
func spawn(c *Child) {
	exe, _ := os.Executable()
	cmd := exec.Command(exe, "worker", strconv.Itoa(c.Port))
	if c.ID == 0 {
		cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x4000}
	}
	cmd.Env = os.Environ()
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	must(cmd.Start())
	c.Cmd = cmd
	c.Job = nested(cmd.Process.Pid)
	go cmd.Wait()
	for i := 0; i < 200; i++ {
		r, e := http.Get(fmt.Sprintf("http://127.0.0.1:%d/ping", c.Port))
		if e == nil {
			r.Body.Close()
			emit(map[string]any{"type": "spawn", "worker": c.ID, "pid": cmd.Process.Pid, "utc": float64(time.Now().UnixNano()) / 1e9})
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	panic("child not ready")
}
func dispatch(c *Child, t Task) error {
	t.Epoch = epoch
	dbmu.Lock()
	t.Attempt = int(db.scalar("SELECT COALESCE(MAX(attempt),0) FROM jobs WHERE id='"+t.ID+"'")) + 1
	liveTasks[t.ID] = t
	db.exec("INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET attempt=excluded.attempt,epoch=excluded.epoch", t.ID, t.Attempt, epoch)
	dbmu.Unlock()
	emit(map[string]any{"type": "task_begin", "task": t, "pid": os.Getpid(), "worker": c.ID, "utc": float64(time.Now().UnixNano()) / 1e9})
	var e error
	if nproc == 1 {
		e = perform(t)
	} else {
		c.mu.Lock()
		e = rpc(c.Port, "/exec", t)
		if e != nil && !strings.Contains(e.Error(), "permit expired") {
			c.Cmd.Process.Kill()
			time.Sleep(2 * time.Second)
			if t.Kind == "capture" {
				confirmClosed(t)
			}
			syscall.NewLazyDLL("kernel32.dll").NewProc("CloseHandle").Call(c.Job)
			spawn(c)
		}
		c.mu.Unlock()
	}
	emit(map[string]any{"type": "task_end", "task": t, "error": fmt.Sprint(e), "utc": float64(time.Now().UnixNano()) / 1e9})
	return e
}
func sourceLoop(g int, wg *sync.WaitGroup) {
	defer wg.Done()
	if os.Getenv("EIDOS_NO_SOURCE") == "1" {
		return
	}
	seq, lp, bp := 0, 0, 0
	for {
		permit()
		m := state()
		var choices []Stream
		kind := 0
		if seq%5 == 4 && m == "NORMAL" {
			kind = 1
		}
		for _, s := range streams {
			if s.DB == g && s.Kind == kind && cursor(s) < s.End {
				choices = append(choices, s)
			}
		}
		if len(choices) == 0 {
			pending := false
			for _, s := range streams {
				if s.DB == g && cursor(s) < s.End {
					pending = true
					if m == "NORMAL" {
						choices = append(choices, s)
					}
				}
			}
			if !pending {
				return
			}
			if len(choices) == 0 {
				time.Sleep(100 * time.Millisecond)
				continue
			}
		}
		p := lp
		if kind == 1 {
			p = bp
			bp++
		} else {
			lp++
		}
		s := choices[p%len(choices)]
		gap := 200 * time.Millisecond
		limit := 100
		if m == "DEGRADED" {
			gap = time.Second
			limit = 25
		}
		c := <-collectors
		pos := cursor(s)
		t := Task{fmt.Sprintf("s%d-p%d", s.ID, pos), s, pos, 1, "capture", 0, epoch, limit}
		e := dispatch(c, t)
		collectors <- c
		if e != nil && cursor(s) == pos {
			time.Sleep(100 * time.Millisecond)
			continue
		}
		seq++
		time.Sleep(gap)
	}
}
func main() {
	loadSQLite()
	out = os.Getenv("EIDOS_OUT")
	if len(os.Args) > 1 && os.Args[1] == "worker" {
		port, _ := strconv.Atoi(os.Args[2])
		if pd := os.Getenv("EIDOS_CPU_PROFILE_DIR"); pd != "" && port > 58110 {
			must(os.MkdirAll(pd, 0755))
			pf := filepath.Join(pd, fmt.Sprintf("source-%d.cpu.pprof", port))
			f, e := os.Create(pf)
			must(e)
			must(pprof.StartCPUProfile(f))
			go func() {
				time.Sleep(60 * time.Second)
				pprof.StopCPUProfile()
				must(f.Close())
				must(os.WriteFile(pf+".done", []byte("done"), 0644))
				emit(map[string]any{"type": "cpu_profile_saved", "pid": os.Getpid(), "port": port, "path": pf, "utc": float64(time.Now().UnixNano()) / 1e9})
			}()
		}
		http.HandleFunc("/ping", func(w http.ResponseWriter, r *http.Request) {})
		http.HandleFunc("/exec", func(w http.ResponseWriter, r *http.Request) {
			var t Task
			json.NewDecoder(r.Body).Decode(&t)
			if e := perform(t); e != nil {
				http.Error(w, e.Error(), 500)
			}
		})
		must(http.ListenAndServe(fmt.Sprintf("127.0.0.1:%d", port), nil))
		return
	}
	nproc, _ = strconv.Atoi(os.Args[1])
	db = newDB(filepath.Join(out, "store.sqlite"), false)
	schema()
	collectors = make(chan *Child, 8)
	http.HandleFunc("/commit", commitHTTP)
	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		var x struct{ Mode, Heavy, Compact string }
		if json.NewDecoder(r.Body).Decode(&x) != nil || (x.Mode != "NORMAL" && x.Mode != "DEGRADED" && x.Mode != "PAUSED") {
			http.Error(w, "invalid permit", 400)
			return
		}
		for _, v := range []string{x.Heavy, x.Compact} {
			if v != "" && v != "NORMAL" && v != "DEGRADED" && v != "PAUSED" {
				http.Error(w, "invalid permit", 400)
				return
			}
		}
		healthMu.Lock()
		if mode != x.Mode {
			emit(map[string]any{"type": "governor", "from": mode, "to": x.Mode, "utc": float64(time.Now().UnixNano()) / 1e9})
		}
		h := x.Heavy
		if h == "" {
			h = x.Mode
		}
		if heavy != h {
			emit(map[string]any{"type": "heavy_governor", "from": heavy, "to": h, "utc": float64(time.Now().UnixNano()) / 1e9})
		}
		heavy = h
		cm := x.Compact
		if cm == "" {
			cm = h
		}
		if compactMode != cm {
			emit(map[string]any{"type": "compact_governor", "from": compactMode, "to": cm, "utc": float64(time.Now().UnixNano()) / 1e9})
		}
		compactMode = cm
		mode = x.Mode
		healthAt = time.Now()
		healthMu.Unlock()
	})
	http.HandleFunc("/state", func(w http.ResponseWriter, r *http.Request) {
		if ms, _ := strconv.Atoi(os.Getenv("EIDOS_STATE_DELAY_MS")); ms > 0 {
			time.Sleep(time.Duration(ms) * time.Millisecond)
		}
		json.NewEncoder(w).Encode(healthSnapshot())
	})
	http.HandleFunc("/generation", func(w http.ResponseWriter, r *http.Request) {
		var v struct {
			Task  Task
			Path  string
			Bytes int64
		}
		json.NewDecoder(r.Body).Decode(&v)
		f, e := os.Open(v.Path)
		if e != nil {
			http.Error(w, e.Error(), 500)
			return
		}
		gz, e := gzip.NewReader(f)
		if e != nil {
			f.Close()
			http.Error(w, e.Error(), 500)
			return
		}
		h := sha256.New()
		_, e = io.CopyBuffer(h, gz, make([]byte, 64*1024))
		gz.Close()
		f.Close()
		verifiedSHA := hex.EncodeToString(h.Sum(nil))
		if e != nil || verifiedSHA != os.Getenv("EIDOS_INPUT_SHA") {
			http.Error(w, "bad compact data", 409)
			return
		}
		dbmu.Lock()
		defer dbmu.Unlock()
		if db.scalar(fmt.Sprintf("SELECT count(*) FROM gens WHERE id=%d", v.Task.Index)) > 0 {
			return
		}
		if v.Task.Epoch != epoch || v.Task.Attempt != liveTasks[v.Task.ID].Attempt {
			http.Error(w, "stale generation", 409)
			return
		}
		db.exec("INSERT INTO gens VALUES(?,?,?)", v.Task.Index, verifiedSHA, v.Path)
		delete(liveTasks, v.Task.ID)
		emit(map[string]any{"type": "generation", "index": v.Task.Index, "bytes": v.Bytes, "sha": verifiedSHA, "utc": float64(time.Now().UnixNano()) / 1e9})
	})
	go func() { must(http.ListenAndServe("127.0.0.1:58100", nil)) }()
	if nproc == 1 {
		c := &Child{ID: 0}
		collectors <- c
		collectors <- c
	} else {
		for i := 0; i < nproc-1; i++ {
			c := &Child{ID: i, Port: 58110 + i}
			spawn(c)
			children = append(children, c)
			if i > 0 {
				collectors <- c
			}
		}
	}
	emit(map[string]any{"type": "ready", "pid": os.Getpid(), "processes": nproc, "utc": float64(time.Now().UnixNano()) / 1e9})
	var wg sync.WaitGroup
	wg.Add(3)
	for g := 0; g < 2; g++ {
		go sourceLoop(g, &wg)
	}
	go func() {
		defer wg.Done()
		if os.Getenv("EIDOS_NO_COMPACT") == "1" {
			return
		}
		c := &Child{ID: 0}
		if nproc > 1 {
			c = children[0]
		}
		rounds, _ := strconv.Atoi(os.Getenv("EIDOS_COMPACTIONS"))
		if rounds == 0 {
			rounds = 6
		}
		for i := generation + 1; i <= rounds; i++ {
			t := Task{fmt.Sprintf("compact-%d", i), Stream{}, 0, 1, "compact", i, epoch, 0}
			for dispatch(c, t) != nil {
				t.Attempt++
				time.Sleep(100 * time.Millisecond)
			}
		}
	}()
	wg.Wait()
	emit(map[string]any{"type": "checkpoint_begin", "utc": float64(time.Now().UnixNano()) / 1e9})
	dbmu.Lock()
	db.exec("PRAGMA wal_checkpoint(TRUNCATE)")
	dbmu.Unlock()
	emit(map[string]any{"type": "checkpoint_end", "utc": float64(time.Now().UnixNano()) / 1e9})
	emit(map[string]any{"type": "done", "seconds": time.Since(start).Seconds(), "utc": float64(time.Now().UnixNano()) / 1e9})
	select {}
}

func confirmClosed(t Task) {
	for {
		ctx, cancel := context.WithTimeout(context.Background(), time.Second)
		c, e := pgx.Connect(ctx, fmt.Sprintf("host=127.0.0.1 port=%d dbname=eidosbench user=postgres password=eidos-bench-only sslmode=disable application_name=eidos-mp-audit", 58080+t.Stream.DB))
		var n int
		if e == nil {
			e = c.QueryRow(ctx, "SELECT count(*) FROM pg_stat_activity WHERE application_name=$1", "eidos-mp-"+t.ID).Scan(&n)
			c.Close(context.Background())
		}
		cancel()
		if e == nil && n == 0 {
			emit(map[string]any{"type": "cancel_confirmed", "id": t.ID})
			return
		}
		time.Sleep(200 * time.Millisecond)
	}
}
