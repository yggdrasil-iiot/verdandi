package local

import (
	"fmt"
	"os/exec"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

var kernel = syscall.NewLazyDLL("kernel32.dll")
var ntdll = syscall.NewLazyDLL("ntdll.dll")

type Executor struct{}

func must(e error) {
	if e != nil {
		panic(e)
	}
}
func (Executor) Start(cmd *exec.Cmd, mem int, background bool) (j uintptr) {
	defer func() {
		if r := recover(); r != nil {
			if cmd.Process != nil {
				cmd.Process.Kill()
			}
			if j != 0 {
				kernel.NewProc("CloseHandle").Call(j)
			}
			panic(r)
		}
	}()
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 4}
	must(cmd.Start())
	var e error
	j, _, e = kernel.NewProc("CreateJobObjectW").Call(0, 0)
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
	if background {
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
	if applied.jm != uintptr(mem)*1024*1024 {
		panic(fmt.Errorf("memory readback mismatch"))
	}
	return j
}

func (Executor) Close(job uintptr) {
	if job == 0 {
		return
	}
	// Stop the entire job and confirm no descendants remain before returning reservations.
	kernel.NewProc("TerminateJobObject").Call(job, 77)
	type account struct {
		User, Kernel, PU, PK              int64
		Faults, Total, Active, Terminated uint32
	}
	deadline := time.Now().Add(3 * time.Second)
	for {
		var x account
		r, _, _ := kernel.NewProc("QueryInformationJobObject").Call(job, 1, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x), 0)
		if r != 0 && x.Active == 0 {
			break
		}
		if time.Now().After(deadline) {
			panic("job termination unconfirmed; reservation retained")
		}
		time.Sleep(10 * time.Millisecond)
	}
	kernel.NewProc("CloseHandle").Call(job)
}

// RootJob must stay open until process exit; closing it terminates all descendants.
var RootJob uintptr

func AttachRoot(memoryMiB int, rate uint32) map[string]any {
	return attachRootNamed(memoryMiB, rate, "")
}

func attachRootNamed(memoryMiB int, rate uint32, name string) map[string]any {
	if RootJob != 0 {
		panic("root already attached")
	}
	var namePointer *uint16
	if name != "" {
		var err error
		namePointer, err = syscall.UTF16PtrFromString(name)
		must(err)
	}
	j, _, e := kernel.NewProc("CreateJobObjectW").Call(0, uintptr(unsafe.Pointer(namePointer)))
	runtime.KeepAlive(namePointer)
	if j == 0 {
		panic(e)
	}
	type basic struct {
		A, B            int64
		Flags           uint32
		Min, Max        uintptr
		Active          uint32
		Affinity        uintptr
		Priority, Sched uint32
	}
	type ext struct {
		Basic          basic
		IO             [6]uint64
		PM, JM, PP, PJ uintptr
	}
	x := ext{}
	x.Basic.Flags = 0x200 | 0x2000
	x.JM = uintptr(memoryMiB) * 1024 * 1024
	r, _, e := kernel.NewProc("SetInformationJobObject").Call(j, 9, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x))
	if r == 0 {
		panic(e)
	}
	cp := struct{ Flags, Rate uint32 }{5, rate}
	r, _, e = kernel.NewProc("SetInformationJobObject").Call(j, 15, uintptr(unsafe.Pointer(&cp)), unsafe.Sizeof(cp))
	if r == 0 {
		panic(e)
	}
	self, _, e := kernel.NewProc("GetCurrentProcess").Call()
	r, _, e = kernel.NewProc("AssignProcessToJobObject").Call(j, self)
	if r == 0 {
		panic(e)
	}
	var got ext
	r, _, e = kernel.NewProc("QueryInformationJobObject").Call(j, 9, uintptr(unsafe.Pointer(&got)), unsafe.Sizeof(got), 0)
	if r == 0 || got.JM != x.JM {
		panic("root memory readback failed")
	}
	var gc struct{ Flags, Rate uint32 }
	r, _, e = kernel.NewProc("QueryInformationJobObject").Call(j, 15, uintptr(unsafe.Pointer(&gc)), unsafe.Sizeof(gc), 0)
	if r == 0 || gc != cp {
		panic("root CPU readback failed")
	}
	RootJob = j
	return map[string]any{"memory_mib": memoryMiB, "cpu_rate": gc.Rate, "cpu_flags": gc.Flags, "job": j, "owner": "Go Local Executor"}
}

func (Executor) RootLimits() map[string]any { return AttachRoot(1024, 1000) }

// Hold a process handle, not a recycled PID, for native pause/resume.
// This Windows-only pause mechanism is a prototype capability, not a portable checkpoint.
type Engine struct{ handle uintptr }

func OpenEngine(pid int) (*Engine, error) {
	h, _, e := kernel.NewProc("OpenProcess").Call(0x800, 0, uintptr(pid))
	if h == 0 {
		return nil, e
	}
	return &Engine{h}, nil
}
func (e *Engine) SetPaused(paused bool) error {
	op := "NtResumeProcess"
	if paused {
		op = "NtSuspendProcess"
	}
	r, _, _ := ntdll.NewProc(op).Call(e.handle)
	if r != 0 {
		return fmt.Errorf("%s status %x", op, r)
	}
	return nil
}
func (e *Engine) Close() {
	if e.handle != 0 {
		kernel.NewProc("CloseHandle").Call(e.handle)
		e.handle = 0
	}
}

// PeakJobMemoryMiB reads the Job's peak committed memory (JOBOBJECT_EXTENDED_LIMIT_INFORMATION.PeakJobMemoryUsed).
func PeakJobMemoryMiB(job uintptr) float64 {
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
	var x ext
	if r, _, _ := kernel.NewProc("QueryInformationJobObject").Call(job, 9, uintptr(unsafe.Pointer(&x)), unsafe.Sizeof(x), 0); r == 0 {
		return -1
	}
	return float64(x.pj) / (1 << 20)
}
