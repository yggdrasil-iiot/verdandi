package main

import (
	"verdandifanout/internal/local"
	"encoding/json"
	"net/http"
	"os"
	"os/exec"
	"sync"

	"time"
)

type memBudget struct {
	mu        sync.Mutex
	cond      *sync.Cond
	used, max int
}

func newBudget(n int) *memBudget { b := &memBudget{max: n}; b.cond = sync.NewCond(&b.mu); return b }
func (b *memBudget) acquire(n int) {
	b.mu.Lock()
	defer b.mu.Unlock()
	for b.used+n > b.max {
		b.cond.Wait()
	}
	b.used += n
	event("reservation_total", map[string]any{"used_mib": b.used, "max_mib": b.max})
}
func (b *memBudget) release(n int) {
	b.mu.Lock()
	b.used -= n
	b.cond.Broadcast()
	event("reservation_total", map[string]any{"used_mib": b.used, "max_mib": b.max})
	b.mu.Unlock()
}

func closeJob(j uintptr) {
	if j == 0 {
		return
	}
	executionMu.Lock()
	token := executionTokens[j]
	delete(executionTokens, j)
	executionMu.Unlock()
	(local.Executor{}).Close(j)
	if token != "" {
		must(controlCall("/release", map[string]string{"id": token}, nil))
	}
	event("job_closed", map[string]any{"job": j})
}

func startJob(cmd *exec.Cmd, mem int) uintptr {
	token := ""
	if os.Getenv("VERDANDI_CONTROL_URL") != "" {
		token = reserveFor(cmd, mem)
	}
	j := (local.Executor{}).Start(cmd, mem, mem == 384)
	executionMu.Lock()
	executionTokens[j] = token
	executionMu.Unlock()
	event("job_limit", map[string]any{"pid": cmd.Process.Pid, "memory_mib": mem, "job": j, "suspended_assign": true, "reservation_id": token})
	return j
}

var healthDiagMu sync.Mutex
var healthReason string

func healthDiag(reason string, age float64) {
	healthDiagMu.Lock()
	defer healthDiagMu.Unlock()
	if healthReason != reason {
		healthReason = reason
		event("health_diagnostic", map[string]any{"pid": os.Getpid(), "role": "compute", "reason": reason, "lease_age_ms": age})
	}
}
func currentHealth() string {
	target := os.Getenv("VERDANDI_CONTROL_URL")
	direct := target != ""
	if direct {
		target += "/status"
	} else if os.Getenv("VERDANDI_COMBO") == "1" {
		target = "http://127.0.0.1:58100/state"
	} else {
		return "NORMAL"
	}
	client := &http.Client{Timeout: 200 * time.Millisecond}
	r, e := client.Get(target)
	if e != nil {
		healthDiag("governor_http_error", -1)
		return "PAUSED"
	}
	defer r.Body.Close()
	var v struct {
		Mode      string
		Age       float64 `json:"lease_age_ms"`
		MetricAge float64 `json:"metric_age_ms"`
		Expired   bool    `json:"lease_expired"`
	}
	if r.StatusCode != 200 || json.NewDecoder(r.Body).Decode(&v) != nil {
		healthDiag("governor_contract_error", -1)
		return "PAUSED"
	}
	if direct {
		v.Age = v.MetricAge
	}
	if v.Age > 2000 || v.Expired {
		healthDiag("metrics_stale", v.Age)
		return "PAUSED"
	}
	if v.Mode != "NORMAL" && v.Mode != "DEGRADED" && v.Mode != "PAUSED" {
		healthDiag("invalid_mode", v.Age)
		return "PAUSED"
	}
	healthDiag("policy_"+v.Mode, v.Age)
	return v.Mode
}

func waitNormal() {
	for currentHealth() != "NORMAL" {
		time.Sleep(100 * time.Millisecond)
	}
}
func monitorEngine(pid int, name string, stop, done chan struct{}) {
	defer close(done)
	if os.Getenv("VERDANDI_COMBO") != "1" && os.Getenv("VERDANDI_CONTROL_URL") == "" {
		<-stop
		return
	}
	engine, e := local.OpenEngine(pid)
	if e != nil {
		<-stop
		return
	}
	defer engine.Close()
	paused := false
	tick := time.NewTicker(100 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-stop:
			if paused {
				engine.SetPaused(false)
			}
			return
		case <-tick.C:
			pause := currentHealth() != "NORMAL"
			if pause != paused && engine.SetPaused(pause) == nil {
				paused = pause
				event("engine_pause", map[string]any{"name": name, "pid": pid, "paused": paused, "policy_owner": "Go Governor", "execution_owner": "Local Executor"})
			}
		}
	}
}

var launchMu sync.Mutex
var lastLaunch time.Time

func paceLaunch() {
	if os.Getenv("VERDANDI_PACED") != "1" {
		return
	}
	launchMu.Lock()
	defer launchMu.Unlock()
	if d := 750*time.Millisecond - time.Since(lastLaunch); d > 0 {
		time.Sleep(d)
	}
	waitNormal()
	lastLaunch = time.Now()
	event("launch_credit", map[string]any{"spacing_ms": 750})
}
