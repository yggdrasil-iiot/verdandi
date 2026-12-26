package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"sync"
	"syscall"
	"time"
	"unsafe"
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

var kernel = syscall.NewLazyDLL("kernel32.dll")
var ntdll = syscall.NewLazyDLL("ntdll.dll")

func closeJob(j uintptr) {
	if j != 0 {
		kernel.NewProc("CloseHandle").Call(j)
		event("job_closed", map[string]any{"job": j})
	}
}
func startJob(cmd *exec.Cmd, mem int) uintptr {
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 4}
	must(cmd.Start())
	j, _, e := kernel.NewProc("CreateJobObjectW").Call(0, 0)
	if j == 0 {
		panic(e)
	}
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
	x.b.flags = 0x200 | 0x2000
	if len(cmd.Args) > 1 && cmd.Args[1] == "worker" {
		x.b.flags |= 0x20
		x.b.priority = 0x4000
	}
	x.jm = uintptr(mem) * 1024 * 1024
	r, _, e := kernel.NewProc("SetInformationJobObject").Call(j, 9, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x))
	if r == 0 {
		panic(e)
	}
	if os.Getenv("EIDOS_STRICT") == "1" && mem == 384 {
		x := struct{ Flags, Rate uint32 }{5, 10000}
		r, _, e := kernel.NewProc("SetInformationJobObject").Call(j, 15, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x))
		if r == 0 {
			panic(e)
		}
	}
	var applied ext
	qr, _, qe := kernel.NewProc("QueryInformationJobObject").Call(j, 9, uintptr(unsafe.Pointer(&applied)), unsafe.Sizeof(applied), 0)
	if qr == 0 || applied.jm != x.jm {
		panic(qe)
	}
	h, _, e := kernel.NewProc("OpenProcess").Call(0x1f0fff, 0, uintptr(cmd.Process.Pid))
	if h == 0 {
		panic(e)
	}
	r, _, e = kernel.NewProc("AssignProcessToJobObject").Call(j, h)
	if r == 0 {
		panic(e)
	}
	r, _, e = ntdll.NewProc("NtResumeProcess").Call(h)
	kernel.NewProc("CloseHandle").Call(h)
	if r != 0 {
		panic(e)
	}
	event("job_limit", map[string]any{"pid": cmd.Process.Pid, "memory_mib": int(applied.jm) / (1024 * 1024), "job": j, "suspended_assign": true, "priority_class": applied.b.priority})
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
	if os.Getenv("EIDOS_COMBO") != "1" {
		return "NORMAL"
	}
	client := &http.Client{Timeout: 200 * time.Millisecond}
	r, e := client.Get("http://127.0.0.1:58100/state")
	if e != nil {
		healthDiag("hub_http_error", -1)
		return "PAUSED"
	}
	defer r.Body.Close()
	var v struct {
		Mode    string
		Age     float64 `json:"lease_age_ms"`
		Expired bool    `json:"lease_expired"`
	}
	if json.NewDecoder(r.Body).Decode(&v) != nil {
		healthDiag("hub_decode_error", -1)
		return "PAUSED"
	}
	if v.Mode != "NORMAL" && v.Mode != "DEGRADED" && v.Mode != "PAUSED" {
		healthDiag("hub_contract_error", v.Age)
		return "PAUSED"
	}
	reason := "policy_" + v.Mode
	if v.Expired {
		reason = "lease_expired"
	}
	healthDiag(reason, v.Age)
	return v.Mode
}
func waitNormal() {
	for currentHealth() != "NORMAL" {
		time.Sleep(100 * time.Millisecond)
	}
}
func monitorEngine(pid int, name string, stop, done chan struct{}) {
	defer close(done)
	if os.Getenv("EIDOS_COMBO") != "1" {
		<-stop
		return
	}
	h, _, _ := kernel.NewProc("OpenProcess").Call(0x800, 0, uintptr(pid))
	if h == 0 {
		<-stop
		return
	}
	defer kernel.NewProc("CloseHandle").Call(h)
	paused := false
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-stop:
			if paused {
				ntdll.NewProc("NtResumeProcess").Call(h)
			}
			return
		case <-ticker.C:
			pause := currentHealth() != "NORMAL"
			if pause != paused {
				op := "NtSuspendProcess"
				if !pause {
					op = "NtResumeProcess"
				}
				r, _, _ := ntdll.NewProc(op).Call(h)
				if r == 0 {
					paused = pause
					event("engine_pause", map[string]any{"name": name, "pid": pid, "paused": paused})
				}
			}
		}
	}
}
func combo(root, raw, fault string) {
	must(os.MkdirAll(root, 0755))
	bg := filepath.Join(root, "background")
	must(os.MkdirAll(bg, 0755))
	os.Setenv("EIDOS_COMBO", "1")
	os.Setenv("EIDOS_OUT", bg)
	os.Setenv("EIDOS_ROWS", "60000")
	os.Setenv("EIDOS_COMPACTIONS", "3")
	input := filepath.Join(raw, "B.csv")
	inputSHA, _ := digest(input)
	os.Setenv("EIDOS_INPUT", input)
	os.Setenv("EIDOS_INPUT_SHA", inputSHA)
	cmd := exec.Command(filepath.Join(filepath.Dir(os.Args[0]), "eidos-bg.exe"), "4")
	pipe, e := cmd.StdoutPipe()
	must(e)
	cmd.Stderr = os.Stderr
	j := startJob(cmd, 384)
	defer closeJob(j)
	ready := make(chan struct{})
	complete := make(chan struct{})
	log, e := os.Create(filepath.Join(root, "background-events.jsonl"))
	must(e)
	defer log.Close()
	go func() {
		sc := bufio.NewScanner(pipe)
		for sc.Scan() {
			log.Write(append(append([]byte{}, sc.Bytes()...), byte('\n')))
			var v map[string]any
			must(json.Unmarshal(sc.Bytes(), &v))
			k := v["type"].(string)
			if k == "ready" {
				close(ready)
			}
			if k == "done" {
				close(complete)
			}
			event("pg_"+k, v)
		}
	}()
	<-ready
	rounds := 6
	if x := os.Getenv("EIDOS_DAG_ROUNDS"); x != "" {
		rounds, _ = strconv.Atoi(x)
	}
	if os.Getenv("EIDOS_NO_COMPUTE") == "1" {
		rounds = 0
	}
	for i := 1; i <= rounds; i++ {
		event("round", map[string]any{"index": i})
		f := ""
		if i == 1 {
			f = fault
		}
		run(filepath.Join(root, fmt.Sprintf("round-%02d", i)), raw, "ref", f)
	}
	<-complete
	event("done", map[string]any{"rounds": rounds, "background_done": true})
	cmd.Process.Kill()
	cmd.Wait()
}

var launchMu sync.Mutex
var lastLaunch time.Time

func paceLaunch() {
	if os.Getenv("EIDOS_PACED") != "1" {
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
