package main

import (
	"bytes"
	"verdandifanout/internal/control"
	"verdandifanout/internal/local"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

var executionMu sync.Mutex

var executionTokens = map[uintptr]string{}

var sequence uint64

func controlCall(path string, in, out any) error {
	b, _ := json.Marshal(in)
	c := http.Client{Timeout: 2 * time.Second}
	r, e := c.Post(os.Getenv("VERDANDI_CONTROL_URL")+path, "application/json", bytes.NewReader(b))
	if e != nil {
		return e
	}
	defer r.Body.Close()
	if r.StatusCode != 200 {
		return fmt.Errorf("controller %s status %d", path, r.StatusCode)
	}
	if out != nil {
		return json.NewDecoder(r.Body).Decode(out)
	}
	return nil
}

func reserveFor(cmd *exec.Cmd, mem int) string {

	executionMu.Lock()
	sequence++
	id := fmt.Sprintf("%d-%d", os.Getpid(), sequence)
	executionMu.Unlock()

	role := "compute"
	slots := 1
	cpu := 400
	spill := 2048
	if mem == 96 {
		cpu = 200
	}
	if mem == 384 {
		role = "background"
		slots = 0
		cpu = 400
		spill = 0
	}

	r := control.Request{ID: id, Role: role, Resources: control.Resources{MemoryMiB: mem, CPUMilli: cpu, SpillMiB: spill, Slots: slots}}

	until := time.Now().Add(420 * time.Second)

	for time.Now().Before(until) {
		var d control.Decision
		if e := controlCall("/admit", r, &d); e == nil {
			event("admission_decision", map[string]any{"decision": d})
			if d.Outcome == "ADMITTED" {
				return id
			}
			if d.Reason == "TASK_TOO_LARGE" || d.Reason == "INVALID_REQUEST" || d.Reason == "AUDIT_UNAVAILABLE" {
				panic(d.Reason)
			}
		}
		time.Sleep(500 * time.Millisecond)
	}

	panic("bounded internal ready queue deadline exceeded")

}

func startController(root string) *taskService {
	absolute, err := filepath.Abs(root)
	must(err)
	root = absolute
	if stat, err := os.Stat(filepath.Join(root, "admission.jsonl")); err == nil && stat.Size() > 0 && os.Args[1] != "control-only" && os.Args[1] != "combo" {
		panic("restart recovery requires managed control-only mode")
	}
	event("local_root_limits", (local.Executor{}).RootForRun(root))

	n, _ := strconv.Atoi(os.Getenv("VERDANDI_WORKER_LIMIT"))
	if n <= 0 {
		n = 1
	}

	var limits map[string]control.Limit
	raw, e := os.ReadFile(filepath.Join(filepath.Dir(os.Args[0]), "frozen-limits.json"))
	must(e)
	must(json.Unmarshal(raw, &limits))

	// CPU is normalized to millicores; Windows outer Job remains 10% of the machine.

	cpu := 800 // conservative scheduling estimate; outer Job independently enforces system CPU 10%

	c, e := control.NewRecover(filepath.Join(root, "admission.jsonl"), control.Resources{MemoryMiB: 768, CPUMilli: cpu, SpillMiB: 4096, Slots: n}, limits)
	must(e)
	if v, e := strconv.ParseFloat(os.Getenv("VERDANDI_SOURCE_BUDGET"), 64); e == nil && v > 0 {
		c.SourceBudget = v // rows per second granted with a source-read permit; unset: every permit refused
	}
	if s := os.Getenv("VERDANDI_SOURCE_LEASE_S"); s != "" {
		// the source-read lease TTL (unset: 10 s). It must outlast the snapshot priority window and leave a collector
		// (renews every 2 s, each ask up to 500 ms) two missed renewals.
		v, e := strconv.ParseFloat(s, 64)
		ttl := time.Duration(v * float64(time.Second))
		if e != nil || ttl <= control.SnapshotPriorityWindow || ttl < 5*time.Second {
			panic(fmt.Sprintf("VERDANDI_SOURCE_LEASE_S=%q: must be a number of seconds, at least 5 and above the snapshot priority window (%s)",
				s, control.SnapshotPriorityWindow))
		}
		c.SourceLeaseTTL = ttl
	}
	if v, e := strconv.ParseFloat(os.Getenv("VERDANDI_RECONCILE_STARVE_S"), 64); e == nil && v > 0 {
		c.StarveAfter = time.Duration(v * float64(time.Second)) // reconciler wait for another lease before STARVED (unset: 1 h)
	}
	c.StartLeaseQuarantine(time.Now()) // a lease the previous process granted ends before this one grants any
	// Source-read breaker in shadow mode (internal/control/breaker.go): on only with its calibrated thresholds.
	bt, e1 := strconv.ParseFloat(os.Getenv("VERDANDI_BREAKER_T_MS"), 64)
	bb, e2 := strconv.ParseFloat(os.Getenv("VERDANDI_BREAKER_BOUNDARY"), 64)
	bh, e3 := strconv.ParseFloat(os.Getenv("VERDANDI_BREAKER_HARD"), 64)
	if e1 == nil && e2 == nil && e3 == nil {
		cfg := control.DefaultBreaker()
		cfg.T, cfg.Boundary, cfg.Hard = bt, bb, bh
		c.Breaker, c.BreakerKey = control.NewBreaker(cfg), os.Getenv("VERDANDI_BREAKER_KEY")
		event("breaker_shadow", map[string]any{"config": cfg, "key": c.BreakerKey})
	}
	startCaptureMetrics(c)

	mux := http.NewServeMux()
	mux.HandleFunc("/metrics", func(w http.ResponseWriter, r *http.Request) {
		var m control.Metrics
		if json.NewDecoder(r.Body).Decode(&m) != nil {
			http.Error(w, "invalid metrics", 400)
			return
		}
		c.Update(m)
		json.NewEncoder(w).Encode(c.Status())
	})

	mux.HandleFunc("/admit", func(w http.ResponseWriter, r *http.Request) {
		var q control.Request
		if json.NewDecoder(r.Body).Decode(&q) != nil {
			http.Error(w, "invalid request", 400)
			return
		}
		json.NewEncoder(w).Encode(c.Admit(q))
	})

	mux.HandleFunc("/release", func(w http.ResponseWriter, r *http.Request) {
		var q struct {
			ID string `json:"id"`
		}
		json.NewDecoder(r.Body).Decode(&q)
		if !c.Release(q.ID) {
			http.Error(w, "audit unavailable", 503)
			return
		}
		json.NewEncoder(w).Encode(map[string]bool{"ok": true})
	})

	mux.HandleFunc("/credit", func(w http.ResponseWriter, r *http.Request) {
		var q struct {
			Kind string `json:"kind"`
		}
		if json.NewDecoder(r.Body).Decode(&q) != nil {
			http.Error(w, "invalid", 400)
			return
		}
		json.NewEncoder(w).Encode(c.Credit(q.Kind))
	})
	mux.HandleFunc("/source-permit", func(w http.ResponseWriter, r *http.Request) {
		var q struct {
			Holder string `json:"holder"`
			Kind   string `json:"kind"` // "snapshot" or "reconcile" (default)
		}
		if json.NewDecoder(r.Body).Decode(&q) != nil || q.Holder == "" {
			http.Error(w, "invalid", 400)
			return
		}
		json.NewEncoder(w).Encode(c.SourcePermit(q.Holder, q.Kind))
	})
	mux.HandleFunc("/source-permit/release", func(w http.ResponseWriter, r *http.Request) {
		var q struct {
			Holder string `json:"holder"`
		}
		if json.NewDecoder(r.Body).Decode(&q) != nil || q.Holder == "" {
			http.Error(w, "invalid", 400)
			return
		}
		c.ReleaseSourcePermit(q.Holder)
		json.NewEncoder(w).Encode(map[string]bool{"ok": true})
	})
	mux.HandleFunc("/status", func(w http.ResponseWriter, r *http.Request) { json.NewEncoder(w).Encode(c.Status()) })

	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		fmt.Fprint(w, dashboard)
	})

	// Managed external tasks retain one reservation across bounded automatic attempts.
	tasks := newTaskService(root, c)
	mux.HandleFunc("/submit", tasks.submit)
	mux.HandleFunc("/tasks", tasks.status)
	mux.HandleFunc("/test/checkpoint", tasks.armCheckpoint)

	// The address is bound before controller_ready, so a port in use stops the start instead of a later panic.
	addr, e := controlListenAddr(os.Getenv("VERDANDI_CONTROL_LISTEN"))
	must(e)
	ln, e := net.Listen("tcp", addr)
	must(e)
	go func() { must(http.Serve(ln, mux)) }()
	url := "http://" + addr
	os.Setenv("VERDANDI_CONTROL_URL", url)
	tasks.resumeAll()

	go func() {
		cl := http.Client{Timeout: 200 * time.Millisecond}
		for {
			time.Sleep(200 * time.Millisecond)
			// The pgengine of combo mode listens on 58100; outside it nothing of this program does, so nothing is
			// sent (VERDANDI_COMBO is set by combo after the controller starts, hence checked on every turn).
			if os.Getenv("VERDANDI_COMBO") != "1" {
				continue
			}
			m, a, b, _ := c.Modes()
			body, _ := json.Marshal(map[string]string{"Mode": a, "Heavy": m, "Compact": b})
			r, e := cl.Post("http://127.0.0.1:58100/health", "application/json", bytes.NewReader(body))
			if e == nil {
				r.Body.Close()
			}
		}
	}()

	event("controller_ready", map[string]any{"url": url, "slots": n, "capacity": c.Capacity, "epoch": tasks.epoch})
	return tasks

}

const dashboard = `<!doctype html><meta charset="utf-8"><title>Verdandi capacity status</title><style>body{font:18px system-ui;margin:40px;background:#101722;color:white}.RED{background:#952c31}.GREEN{background:#146550}.YELLOW{background:#775e13}.badge{padding:18px;display:inline-block;margin:10px}pre{white-space:pre-wrap}a{color:#99dfff}</style><h1>Verdandi 처리 용량 · Local Executor</h1><p>최근 요청 판정과 현재 운영 보호 상태를 구분합니다. 검증 용량은 별도 시험 판정 전까지 미확정입니다.</p><div id="summary"></div><pre id="detail"></pre><script>async function update(){try{let s=await(await fetch('/status')).json();document.querySelector('#summary').innerHTML='<span class="badge '+s.request_color+'">최근 요청 '+s.request_color+'</span><span class="badge '+s.operating_color+'">운영 '+s.operating_color+'</span><p>수락 '+s.admitted+' · 거부 판정(재시도 포함) '+s.rejected+' · 추가 join 추정 '+s.estimated_additional_join+' · 검증 용량 미확정</p>';document.querySelector('#detail').textContent=JSON.stringify(s,null,2)}catch(e){document.querySelector('#summary').innerHTML='<span class="badge RED">RED: 상태 계측 불가</span>'}}setInterval(update,1000);update()</script>`

// controlListenAddr is the controller's HTTP address: VERDANDI_CONTROL_LISTEN as host:port with a loopback IP host
// (ledger I-31: several kits on one host need different ports), 127.0.0.1:58102 when unset. The interface has no
// authentication, so any other host is refused.
func controlListenAddr(v string) (string, error) {
	if v == "" {
		return "127.0.0.1:58102", nil
	}
	host, port, e := net.SplitHostPort(v)
	if e != nil {
		return "", fmt.Errorf("VERDANDI_CONTROL_LISTEN %q: %w", v, e)
	}
	ip := net.ParseIP(host)
	if ip == nil || !ip.IsLoopback() {
		return "", fmt.Errorf("VERDANDI_CONTROL_LISTEN %q: the host must be a loopback IP address such as 127.0.0.1", v)
	}
	n, e := strconv.Atoi(port)
	if e != nil || n < 1 || n > 65535 {
		return "", fmt.Errorf("VERDANDI_CONTROL_LISTEN %q: port 1-65535 needed", v)
	}
	return net.JoinHostPort(host, port), nil
}
