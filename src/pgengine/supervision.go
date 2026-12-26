package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"github.com/jackc/pgx/v5"
	"os"
	"os/exec"
	"strconv"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

var wk = syscall.NewLazyDLL("kernel32.dll")

func setActorCPU(j uintptr, n uint32) {
	x := struct{ Flags, Rate uint32 }{5, n}
	r, _, e := wk.NewProc("SetInformationJobObject").Call(j, 15, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x))
	if r == 0 {
		panic(e)
	}
	var a struct{ Flags, Rate uint32 }
	r, _, e = wk.NewProc("QueryInformationJobObject").Call(j, 15, uintptr(unsafe.Pointer(&a)), unsafe.Sizeof(a), 0)
	if r == 0 || a.Rate != n {
		panic(e)
	}
}
func resumeActor(pid int) {
	h, _, e := wk.NewProc("OpenProcess").Call(0x1f0fff, 0, uintptr(pid))
	if h == 0 {
		panic(e)
	}
	r, _, e := syscall.NewLazyDLL("ntdll.dll").NewProc("NtResumeProcess").Call(h)
	wk.NewProc("CloseHandle").Call(h)
	if r != 0 {
		panic(e)
	}
}
func processCPU(h uintptr) float64 {
	var a, b, k, u uint64
	r, _, _ := wk.NewProc("GetProcessTimes").Call(h, uintptr(unsafe.Pointer(&a)), uintptr(unsafe.Pointer(&b)), uintptr(unsafe.Pointer(&k)), uintptr(unsafe.Pointer(&u)))
	if r == 0 {
		return 0
	}
	return float64(k+u) / 1e7
}
func watchActor(c *Child, pid int) func() {
	if c.ID == 0 {
		return func() {}
	}
	stop, done := make(chan struct{}), make(chan struct{})
	var once sync.Once
	go func() {
		defer close(done)
		h, _, _ := wk.NewProc("OpenProcess").Call(0x101001, 0, uintptr(pid))
		if h == 0 {
			return
		}
		defer wk.NewProc("CloseHandle").Call(h)
		last := processCPU(h)
		tick := time.NewTicker(time.Second)
		defer tick.Stop()
		for {
			select {
			case <-stop:
				return
			case <-tick.C:
				ended, _, _ := wk.NewProc("WaitForSingleObject").Call(h, 0)
				if ended == 0 {
					return
				}
				now := processCPU(h)
				delta := now - last
				last = now
				if delta > .08 && time.Now().UnixNano()-c.progress.Load() > int64(3*time.Second) {
					emit(map[string]any{"type": "adapter_watchdog", "pid": pid, "worker": c.ID, "cpu_delta_s": delta, "utc": float64(time.Now().UnixNano()) / 1e9})
					wk.NewProc("TerminateProcess").Call(h, 77)
					return
				}
			}
		}
	}()
	return func() { once.Do(func() { close(stop) }); <-done }
}
func sessionProbe() {
	dbn, _ := strconv.Atoi(os.Args[2])
	id := os.Args[3]
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	cfg, e := pgx.ParseConfig(fmt.Sprintf("host=127.0.0.1 port=%d dbname=verdandibench user=postgres password=verdandi-bench-only sslmode=disable application_name=verdandi-session-fence", 58080+dbn))
	if e != nil {
		os.Exit(2)
	}
	cfg.RuntimeParams["statement_timeout"] = "500"
	c, e := pgx.ConnectConfig(ctx, cfg)
	if e != nil {
		os.Exit(2)
	}
	var n int
	e = c.QueryRow(ctx, "SELECT count(*) FROM pg_stat_activity WHERE application_name=$1", "eidos-mp-"+id).Scan(&n)
	cc, stop := context.WithTimeout(context.Background(), 250*time.Millisecond)
	c.Close(cc)
	stop()
	if e != nil {
		os.Exit(2)
	}
	emit(map[string]any{"type": "session_fence", "closed": n == 0, "count": n})
	if n != 0 {
		os.Exit(3)
	}
}
func confirmClosed(t Task) {
	if os.Getenv("VERDANDI_STRICT") != "1" {
		legacyConfirmClosed(t)
		return
	}
	for {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		exe, _ := os.Executable()
		cmd := exec.CommandContext(ctx, exe, "check-session", strconv.Itoa(t.Stream.DB), t.ID)
		cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 4}
		var b bytes.Buffer
		cmd.Stdout = &b
		cmd.Stderr = os.Stderr
		e := cmd.Start()
		if e == nil {
			j := nested(cmd.Process.Pid, 99)
			resumeActor(cmd.Process.Pid)
			e = cmd.Wait()
			wk.NewProc("CloseHandle").Call(j)
		}
		cancel()
		var v struct{ Closed bool }
		if e == nil && json.Unmarshal(bytes.TrimSpace(b.Bytes()), &v) == nil && v.Closed {
			emit(map[string]any{"type": "cancel_confirmed", "id": t.ID, "method": "bounded helper process", "utc": float64(time.Now().UnixNano()) / 1e9})
			return
		}
		time.Sleep(time.Second)
	}
}
