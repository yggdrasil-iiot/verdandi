package main

import (
	"bytes"
	"eidosfanout/internal/control"
	"eidosfanout/internal/local"
	"encoding/json"
	"fmt"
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
	r, e := c.Post(os.Getenv("EIDOS_CONTROL_URL")+path, "application/json", bytes.NewReader(b))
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

func startController(root string) {
	event("local_root_limits", (local.Executor{}).RootLimits())

	n, _ := strconv.Atoi(os.Getenv("EIDOS_WORKER_LIMIT"))
	if n <= 0 {
		n = 1
	}

	var limits map[string]control.Limit
	raw, e := os.ReadFile(filepath.Join(filepath.Dir(os.Args[0]), "frozen-limits.json"))
	must(e)
	must(json.Unmarshal(raw, &limits))

	// CPU is normalized to millicores; Windows outer Job remains 10% of the machine.

	cpu := 800 // conservative scheduling estimate; outer Job independently enforces system CPU 10%

	c, e := control.New(filepath.Join(root, "admission.jsonl"), control.Resources{MemoryMiB: 768, CPUMilli: cpu, SpillMiB: 4096, Slots: n}, limits)
	must(e)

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
	mux.HandleFunc("/status", func(w http.ResponseWriter, r *http.Request) { json.NewEncoder(w).Encode(c.Status()) })

	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		fmt.Fprint(w, dashboard)
	})

	// /submit is a one-shot external workload request, default REJECTED with no waiting.

	mux.HandleFunc("/submit", func(w http.ResponseWriter, r *http.Request) {
		var q struct {
			Request  control.Request `json:"request"`
			WorkFile string          `json:"work_file"`
		}
		if json.NewDecoder(r.Body).Decode(&q) != nil {
			http.Error(w, "invalid request", 400)
			return
		}
		abs, _ := filepath.Abs(q.WorkFile)
		rel, e := filepath.Rel(root, abs)
		if q.Request.Role != "compute" || q.Request.Resources.Slots != 1 {
			http.Error(w, "external submit requires one compute slot", 400)
			return
		}
		if e != nil || rel == ".." || len(rel) > 3 && rel[:3] == "..\\" {
			http.Error(w, "work file must belong to run directory", 400)
			return
		}
		d := c.Admit(q.Request)
		if d.Outcome == "ADMITTED" && d.Reason != "IDEMPOTENT" {
			cmd := exec.Command(os.Args[0], "worker", abs)
			cmd.Stdout = os.Stdout
			cmd.Stderr = os.Stderr
			job := (local.Executor{}).Start(cmd, q.Request.Resources.MemoryMiB, false)
			go func() {
				err := cmd.Wait()
				(local.Executor{}).Close(job)
				c.Release(q.Request.ID)
				event("external_execution_finished", map[string]any{"id": q.Request.ID, "error": fmt.Sprint(err)})
			}()
		}
		json.NewEncoder(w).Encode(d)
	})

	go func() { must(http.ListenAndServe("127.0.0.1:58102", mux)) }()
	os.Setenv("EIDOS_CONTROL_URL", "http://127.0.0.1:58102")

	go func() {
		cl := http.Client{Timeout: 200 * time.Millisecond}
		for {
			time.Sleep(200 * time.Millisecond)
			m, a, b, _ := c.Modes()
			body, _ := json.Marshal(map[string]string{"Mode": a, "Heavy": m, "Compact": b})
			r, e := cl.Post("http://127.0.0.1:58100/health", "application/json", bytes.NewReader(body))
			if e == nil {
				r.Body.Close()
			}
		}
	}()

	event("controller_ready", map[string]any{"url": "http://127.0.0.1:58102", "slots": n, "capacity": c.Capacity})

}

const dashboard = `<!doctype html><meta charset="utf-8"><title>Eidos capacity status</title><style>body{font:18px system-ui;margin:40px;background:#101722;color:white}.RED{background:#952c31}.GREEN{background:#146550}.YELLOW{background:#775e13}.badge{padding:18px;display:inline-block;margin:10px}pre{white-space:pre-wrap}a{color:#99dfff}</style><h1>Eidos 처리 용량 · Local Executor</h1><p>최근 요청 판정과 현재 운영 보호 상태를 구분합니다. 검증 용량은 별도 시험 판정 전까지 미확정입니다.</p><div id="summary"></div><pre id="detail"></pre><script>async function update(){try{let s=await(await fetch('/status')).json();document.querySelector('#summary').innerHTML='<span class="badge '+s.request_color+'">최근 요청 '+s.request_color+'</span><span class="badge '+s.operating_color+'">운영 '+s.operating_color+'</span><p>수락 '+s.admitted+' · 거부 판정(재시도 포함) '+s.rejected+' · 추가 join 추정 '+s.estimated_additional_join+' · 검증 용량 미확정</p>';document.querySelector('#detail').textContent=JSON.stringify(s,null,2)}catch(e){document.querySelector('#summary').innerHTML='<span class="badge RED">RED: 상태 계측 불가</span>'}}setInterval(update,1000);update()</script>`
