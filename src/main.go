package main

import (
	"bufio"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unsafe"
)

var outMu sync.Mutex

func event(k string, v map[string]any) {
	outMu.Lock()
	defer outMu.Unlock()
	v["type"] = k
	v["utc"] = time.Now().UnixNano()
	json.NewEncoder(os.Stdout).Encode(v)
}
func js(path string, v any) {
	b, e := json.MarshalIndent(v, "", "  ")
	must(e)
	f, e := os.Create(path + ".part")
	must(e)
	_, e = f.Write(b)
	must(e)
	must(f.Sync())
	must(f.Close())
	must(os.Rename(path+".part", path))
}
func readjs(path string, v any) { b, e := os.ReadFile(path); must(e); must(json.Unmarshal(b, v)) }
func digest(path string) (string, int64) {
	f, e := os.Open(path)
	must(e)
	defer f.Close()
	h := sha256.New()
	n, e := io.Copy(h, f)
	must(e)
	return hex.EncodeToString(h.Sum(nil)), n
}
func syncFile(path string) {
	f, e := os.OpenFile(path, os.O_RDWR, 0)
	must(e)
	must(f.Sync())
	must(f.Close())
}
func q(s string) string { return "'" + strings.ReplaceAll(filepath.ToSlash(s), "'", "''") + "'" }

type Obj struct {
	Path  string
	SHA   string
	Bytes int64
	Rows  int64
}
type Task struct {
	Name   string
	Inputs []string
	Expr   string
}
type Work struct {
	Mode, Name, Root, URL, SQL, Output, Fault string
	Attempt                                   int
	Managed                                   bool
	Barrier                                   bool
	Inputs                                    []Obj
	Views                                     []View `json:",omitempty"`
	// SourceLSN is the source position of the inputs (a snapshot's source_lsn); MinSourceLSN, when set, is the
	// oldest source position the request accepts (task_service.go freshness).
	SourceLSN    string `json:",omitempty"`
	MinSourceLSN string `json:",omitempty"`
	// Snapshot links the inputs to their point-in-time copy; SemanticPins are copied from its manifest by the
	// task service (result_meaning.go), never taken from the caller.
	Snapshot     *SnapshotRef  `json:",omitempty"`
	SemanticPins []semanticPin `json:",omitempty"`
	// Metric claims that the SQL computes this approved metric; it is checked before publication (metric_pin.go).
	Metric *metricRef `json:",omitempty"`
}

// View names one input for the SQL and declares its CSV columns as "name TYPE" (DuckDB types), in file order.
// Without views the inputs are the two-column-set fan-out fixtures L and R.
type View struct {
	Name    string
	Columns []string
}

func (v View) valid() bool {
	ident := func(s string) bool {
		if s == "" {
			return false
		}
		for i, r := range s {
			if !(r == '_' || r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || i > 0 && r >= '0' && r <= '9') {
				return false
			}
		}
		return true
	}
	if !ident(v.Name) || len(v.Columns) == 0 {
		return false
	}
	for _, c := range v.Columns {
		f := strings.Fields(c)
		if len(f) != 2 || !ident(f[0]) || !ident(f[1]) {
			return false
		}
	}
	return true
}

func plan() []Task {
	return []Task{{"AB", []string{"A", "B"}, "SELECT l.id,l.v+r.v AS v,l.pad FROM L l JOIN R r USING(id)"}, {"BC", []string{"B", "C"}, "SELECT l.id,l.v*2+r.v AS v,l.pad FROM L l JOIN R r USING(id)"}, {"A1", []string{"A"}, "SELECT id,v*7 AS v,pad FROM L"}, {"A2", []string{"A"}, "SELECT id,v*v AS v,pad FROM L"}, {"M", []string{"AB", "BC"}, "SELECT l.id,l.v*3+r.v AS v,l.pad FROM L l JOIN R r USING(id)"}}
}
func capture(root, src string) {
	must(os.MkdirAll(root, 0755))
	loadSQLite()
	d := newDB(filepath.Join(root, "catalog.sqlite"), false)
	defer d.close()
	d.exec("PRAGMA journal_mode=WAL")
	d.exec("CREATE TABLE IF NOT EXISTS captured(name TEXT PRIMARY KEY,path TEXT,sha TEXT,n INTEGER,bytes INTEGER,cursor INTEGER)")
	objs := map[string]Obj{}
	var queries, reads int
	for _, name := range []string{"A", "B", "C"} {
		target := filepath.Join(root, name+".csv")
		f, e := os.Create(target + ".part")
		must(e)
		w := bufio.NewWriterSize(f, 256*1024)
		var n int64
		if name == "A" {
			in, e := os.Open(filepath.Join(src, "A.csv"))
			must(e)
			sc := bufio.NewScanner(in)
			for sc.Scan() {
				_, e = fmt.Fprintln(w, sc.Text())
				must(e)
				n++
			}
			must(sc.Err())
			must(in.Close())
			reads++
		} else {
			sdb := newDB(filepath.Join(src, name+".sqlite"), false)
			for {
				sql := fmt.Sprintf("SELECT id,v,pad FROM records WHERE id>%d ORDER BY id LIMIT 20000", n)
				st := sdb.stmt(sql)
				queries++
				count := 0
				for {
					rc, _, _ := step.Call(st)
					if rc == 101 {
						break
					}
					if rc != 100 {
						sdb.check(rc)
					}
					id, _, _ := colInt.Call(st, 0)
					v, _, _ := colInt.Call(st, 1)
					nb, _, _ := colBytes.Call(st, 2)
					p, _, _ := colBlob.Call(st, 2)
					pad := string(unsafe.Slice((*byte)(unsafe.Pointer(p)), int(nb)))
					_, e = fmt.Fprintf(w, "%d,%d,%s\n", id, v, pad)
					must(e)
					n = int64(id)
					count++
				}
				finalize.Call(st)
				if count < 20000 {
					break
				}
			}
			sdb.close()
		}
		must(w.Flush())
		must(f.Sync())
		must(f.Close())
		must(os.Rename(target+".part", target))
		sha, size := digest(target)
		o := Obj{target, sha, size, n}
		objs[name] = o
		d.exec("BEGIN IMMEDIATE")
		d.exec("INSERT INTO captured VALUES(?,?,?,?,?,?)", name, target, sha, n, size, n)
		d.exec("COMMIT")
		event("captured", map[string]any{"name": name, "object": o})
	}
	js(filepath.Join(root, "capture.json"), objs)
	js(filepath.Join(root, "source-audit.json"), map[string]any{"selects": queries, "file_opens": reads, "rows_each": objs["A"].Rows})
	event("done", map[string]any{"capture": true})
}
func worker(path string) {
	var w Work
	readjs(path, &w)
	must(os.MkdirAll(w.Root, 0755))
	if w.Managed {
		must(inputIntegrity(w.Inputs))
	}
	paths := []string{}
	for i, o := range w.Inputs {
		p := o.Path
		if w.Mode == "copy" {
			p = filepath.Join(w.Root, fmt.Sprintf("input%d.csv", i))
			resp, e := http.Get(w.URL + "/blob/" + o.SHA)
			must(e)
			if resp.StatusCode != 200 {
				panic("blob HTTP")
			}
			f, e := os.Create(p)
			must(e)
			n, e := io.Copy(f, resp.Body)
			must(e)
			must(resp.Body.Close())
			must(f.Sync())
			must(f.Close())
			if n != o.Bytes {
				panic("short payload")
			}
		}
		paths = append(paths, p)
	}
	if w.Barrier {
		resp, e := http.Get(w.URL + "/gate")
		must(e)
		must(resp.Body.Close())
	}
	event("inputs_ready", map[string]any{"name": w.Name, "worker_pid": os.Getpid()})
	sql := "SET threads=1; SET memory_limit='32MB'; SET max_temp_directory_size='2GB'; SET temp_directory=" + q(filepath.Join(w.Root, "spill")) + "; SET enable_progress_bar=false; SET preserve_insertion_order=false; PRAGMA enable_profiling='json'; SET profiling_output=" + q(filepath.Join(w.Root, "profile.json")) + "; "
	for i, p := range paths {
		name, cols := "L", "'id':'BIGINT','v':'BIGINT','pad':'VARCHAR'"
		if i == 1 {
			name = "R"
		}
		if len(w.Views) > 0 {
			name, cols = w.Views[i].Name, ""
			for j, c := range w.Views[i].Columns {
				f := strings.Fields(c)
				if j > 0 {
					cols += ","
				}
				cols += "'" + f[0] + "':'" + f[1] + "'"
			}
		}
		sql += "CREATE VIEW " + name + " AS SELECT * FROM read_csv(" + q(p) + ",header=false,buffer_size=1048576,columns={" + cols + "}); "
	}
	sql += "COPY (" + w.SQL + ") TO " + q(w.Output) + " (FORMAT CSV, HEADER false);"
	exe, _ := os.Executable()
	engine := filepath.Join(filepath.Dir(exe), "duckdb.exe")
	if w.Managed && w.Metric != nil {
		must(recordExecution(engine, w.SQL, w.Root))
	}
	cmd := exec.Command(engine, "-batch", ":memory:")
	cmd.Stdin = strings.NewReader(sql)
	cmd.Stderr = os.Stderr
	cmd.Stdout = os.Stderr
	must(cmd.Start())
	event("engine_started", map[string]any{"name": w.Name, "attempt": w.Attempt, "worker_pid": os.Getpid(), "engine_pid": cmd.Process.Pid})
	stopMonitor := make(chan struct{})
	monitorDone := make(chan struct{})
	go monitorEngine(cmd.Process.Pid, w.Name, stopMonitor, monitorDone)
	err := cmd.Wait()
	close(stopMonitor)
	<-monitorDone
	must(err)
	syncFile(w.Output)
	event("staging_ready", map[string]any{"name": w.Name, "attempt": w.Attempt, "worker_pid": os.Getpid()})
	if w.Fault == w.Name && w.Attempt == 1 {
		time.Sleep(3 * time.Second)
	}
	sha, size := digest(w.Output)
	if w.Managed {
		js(filepath.Join(w.Root, "completion.json"), Obj{Path: w.Output, SHA: sha, Bytes: size})
	}
	event("result", map[string]any{"name": w.Name, "sha": sha, "bytes": size})
}
func run(root, raw, mode, fault string) {
	must(os.MkdirAll(root, 0755))
	loadSQLite()
	db := newDB(filepath.Join(root, "catalog.sqlite"), false)
	defer db.close()
	db.exec("PRAGMA journal_mode=WAL")
	db.exec("CREATE TABLE IF NOT EXISTS published(name TEXT PRIMARY KEY,path TEXT,sha TEXT,bytes INTEGER,rows INTEGER,attempt INTEGER)")
	var objs map[string]Obj
	readjs(filepath.Join(raw, "capture.json"), &objs)
	allowed := map[string]string{}
	for _, o := range objs {
		allowed[o.SHA] = o.Path
	}
	var mu sync.Mutex
	var wire atomic.Int64
	var control atomic.Int64
	policy := os.Getenv("VERDANDI_POLICY")
	limit := 4
	if policy == "serial" {
		limit = 1
	}
	if policy == "bounded" {
		limit = 2
	}
	if n, _ := strconv.Atoi(os.Getenv("VERDANDI_WORKER_LIMIT")); n > 0 {
		limit = n
	}
	slots := make(chan struct{}, limit)
	budget := newBudget(384)
	barrier := make(chan struct{})
	var arrived atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/gate", func(w http.ResponseWriter, r *http.Request) {
		if arrived.Add(1) == 4 {
			close(barrier)
		}
		<-barrier
	})
	mux.HandleFunc("/blob/", func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		p, ok := allowed[strings.TrimPrefix(r.URL.Path, "/blob/")]
		mu.Unlock()
		if !ok {
			http.NotFound(w, r)
			return
		}
		f, e := os.Open(p)
		if e != nil {
			http.Error(w, e.Error(), 500)
			return
		}
		defer f.Close()
		n, _ := io.Copy(w, f)
		wire.Add(n)
	})
	listener, e := net.Listen("tcp", "127.0.0.1:0")
	must(e)
	server := &http.Server{Handler: mux}
	go server.Serve(listener)
	defer server.Close()
	url := "http://" + listener.Addr().String()
	start := time.Now()
	results := map[string]any{}
	var dbMu sync.Mutex
	execute := func(t Task) {
		t0 := time.Now()
		slots <- struct{}{}
		defer func() { <-slots }()
		reservation := 192
		if len(t.Inputs) == 1 {
			reservation = 96
		}
		if policy == "bounded" {
			waitNormal()
			budget.acquire(reservation)
			defer budget.release(reservation)
			event("reserved", map[string]any{"name": t.Name, "mib": reservation})
		}
		var inputs []Obj
		mu.Lock()
		for _, name := range t.Inputs {
			inputs = append(inputs, objs[name])
		}
		mu.Unlock()
		for attempt := 1; attempt <= 3; attempt++ {
			dir := filepath.Join(root, t.Name, fmt.Sprint(attempt))
			must(os.MkdirAll(dir, 0755))
			w := Work{Mode: mode, Name: t.Name, Root: dir, URL: url, SQL: t.Expr, Output: filepath.Join(dir, "output.part.csv"), Fault: fault, Attempt: attempt, Barrier: policy == "barrier" && t.Name != "M", Inputs: inputs}
			b, _ := json.Marshal(w)
			control.Add(int64(len(b)))
			wp := filepath.Join(dir, "work.json")
			js(wp, w)
			exe, _ := os.Executable()
			cmd := exec.Command(exe, "worker", wp)
			pipe, e := cmd.StdoutPipe()
			must(e)
			cmd.Stderr = os.Stderr
			var job uintptr
			if policy == "bounded" {
				waitNormal()
				paceLaunch()
				job = startJob(cmd, reservation)
			} else {
				must(cmd.Start())
			}
			event("task_started", map[string]any{"name": t.Name, "attempt": attempt, "worker_pid": cmd.Process.Pid})
			scan := bufio.NewScanner(pipe)
			for scan.Scan() {
				var ev map[string]any
				must(json.Unmarshal(scan.Bytes(), &ev))
				kind := ev["type"].(string)
				delete(ev, "type")
				event(kind, ev)
				control.Add(int64(len(scan.Bytes())))
			}
			must(scan.Err())
			err := cmd.Wait()
			closeJob(job)
			if err != nil {
				event("retry", map[string]any{"name": t.Name, "attempt": attempt, "error": err.Error()})
				if attempt == 3 {
					panic(err)
				}
				continue
			}
			sha, size := digest(w.Output)
			dest := filepath.Join(root, sha+".csv")
			must(os.Rename(w.Output, dest))
			o := Obj{dest, sha, size, inputs[0].Rows}
			dbMu.Lock()
			db.exec("BEGIN IMMEDIATE")
			db.exec("INSERT INTO published VALUES(?,?,?,?,?,?)", t.Name, dest, sha, size, o.Rows, attempt)
			db.exec("COMMIT")
			dbMu.Unlock()
			mu.Lock()
			objs[t.Name] = o
			allowed[sha] = dest
			results[t.Name] = map[string]any{"seconds": time.Since(t0).Seconds(), "attempts": attempt, "object": o}
			mu.Unlock()
			event("published", map[string]any{"name": t.Name, "attempt": attempt, "sha": sha})
			return
		}
	}
	tasks := plan()
	var wg sync.WaitGroup
	for _, t := range tasks[:4] {
		wg.Add(1)
		go func(t Task) { defer wg.Done(); execute(t) }(t)
	}
	wg.Wait()
	execute(tasks[4])
	js(filepath.Join(root, "outputs.json"), objs)
	summary := map[string]any{"mode": mode, "fault": fault, "wall_s": time.Since(start).Seconds(), "payload_http_bytes": wire.Load(), "control_json_bytes": control.Load(), "tasks": results}
	js(filepath.Join(root, "summary.json"), summary)
	kind := "done"
	if os.Getenv("VERDANDI_COMBO") == "1" {
		kind = "dag_done"
	}
	event(kind, summary)
}
func main() {
	switch os.Args[1] {
	case "breaker-replay":
		target := .03
		if len(os.Args) > 5 {
			v, e := strconv.ParseFloat(os.Args[5], 64)
			must(e)
			target = v
		}
		breakerReplay(os.Args[2], os.Args[3], os.Args[4], target)
	case "control-only":
		startController(os.Args[2])
		select {}
	case "startup":
		startup()
	case "idle-worker":
		idleWorker()
	case "surrogate":
		surrogate(os.Args[2], os.Args[3])
	case "combo":
		combo(os.Args[2], os.Args[3], os.Args[4])
	case "pgseed":
		pgseed(os.Args[2], os.Args[3])
	case "collector-job":
		mem, e := strconv.Atoi(os.Args[2])
		must(e)
		collectorJob(mem, os.Args[3:])
	case "collector-supervise":
		mem, e := strconv.Atoi(os.Args[2])
		must(e)
		poll, e := strconv.Atoi(os.Args[6])
		must(e)
		collectorSupervise(mem, os.Args[3], os.Args[4], os.Args[5], time.Duration(poll)*time.Second, os.Args[7:])
	case "cut":
		a, f := splitFlags(os.Args[2:])
		cut(a[0], a[1], a[2], a[3], f["--registry"], headVerifierFor(f["--head-trust"]))
	case "schema-approve":
		schemaApprove(os.Args[2], mustDSN(os.Args[3]), os.Args[4], os.Args[5], os.Args[6])
	case "schema-intake-config":
		schemaIntakeConfig(os.Args[2], os.Args[3], os.Args[4])
	case "verify-pins":
		a, f := splitFlags(os.Args[2:], "--advance")
		verifyPins(a[0], a[1], f["--head-trust"], f["--trusted-heads"], f["--advance"] != "")
	case "result-meanings":
		a, f := splitFlags(os.Args[2:])
		registry := ""
		if len(a) > 1 {
			registry = a[1]
		}
		resultMeanings(a[0], registry, f["--head-trust"])
	case "capture":
		capture(os.Args[2], os.Args[3])
	case "worker":
		worker(os.Args[2])
	case "run":
		run(os.Args[2], os.Args[3], os.Args[4], os.Args[5])
	}
}
