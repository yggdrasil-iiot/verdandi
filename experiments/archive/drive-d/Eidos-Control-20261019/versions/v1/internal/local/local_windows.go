package local

import (
	"fmt"
	"os/exec"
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
