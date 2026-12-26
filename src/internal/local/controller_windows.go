package local

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

var controllerLock *os.File

// The exclusive file handle outlives startup and is released only by process exit.
// The stable named Job lets the next owner fence the entire previous execution tree.
func (Executor) RootForRun(root string) map[string]any {
	must(os.MkdirAll(root, 0700))
	canonical, e := filepath.EvalSymlinks(root)
	must(e)
	canonical, e = filepath.Abs(canonical)
	must(e)
	lockName, e := syscall.UTF16PtrFromString(filepath.Join(canonical, "controller.lock"))
	must(e)
	handle, e := syscall.CreateFile(lockName, syscall.GENERIC_READ|syscall.GENERIC_WRITE, 0, nil, syscall.OPEN_ALWAYS, syscall.FILE_ATTRIBUTE_NORMAL, 0)
	if e != nil {
		panic(fmt.Errorf("controller run already owned or inaccessible: %w", e))
	}
	controllerLock = os.NewFile(uintptr(handle), "controller.lock")
	sum := sha256.Sum256([]byte(strings.ToLower(filepath.Clean(canonical))))
	name := `Local\Verdandi-Controller-` + hex.EncodeToString(sum[:])
	marker := filepath.Join(canonical, "controller-owner.json")
	if b, err := os.ReadFile(marker); err == nil {
		var previous struct {
			Name string `json:"job_name"`
		}
		must(json.Unmarshal(b, &previous))
		if previous.Name != name {
			panic("controller owner canonical path mismatch; refuse fencing another run")
		}
	} else if !os.IsNotExist(err) {
		panic(err)
	} else if stat, err := os.Stat(filepath.Join(canonical, "admission.jsonl")); err == nil && stat.Size() > 0 {
		panic("legacy run has no fenced controller owner; offline migration required")
	}
	p, e := syscall.UTF16PtrFromString(name)
	must(e)
	old, _, openErr := kernel.NewProc("OpenJobObjectW").Call(0xC, 0, uintptr(unsafe.Pointer(p))) // QUERY | TERMINATE
	fenced := false
	if old != 0 {
		(Executor{}).Close(old) // confirmed ActiveProcesses == 0 before new ownership
		fenced = true
	} else if openErr != syscall.ERROR_FILE_NOT_FOUND {
		panic(fmt.Errorf("open previous controller Job: %v", openErr))
	}
	limits := attachRootNamed(1024, 1000, name)
	b, e := json.Marshal(map[string]any{"version": 1, "job_name": name, "root": canonical})
	must(e)
	file, e := os.Create(marker + ".part")
	must(e)
	_, e = file.Write(b)
	must(e)
	must(file.Sync())
	must(file.Close())
	must(os.Rename(marker+".part", marker))
	limits["job_name"] = name
	limits["previous_tree_fenced"] = true
	limits["previous_job_found"] = fenced
	limits["exclusive_owner"] = true
	return limits
}
