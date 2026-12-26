package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"unsafe"
)

var dll *syscall.DLL
var open, closeDB, errmsg, busy, prepare, step, finalize, bindInt, bindText, bindBlob, colInt, colBlob, colBytes *syscall.Proc

var sqliteOnce sync.Once

func loadSQLite() { sqliteOnce.Do(initSQLite) }
func initSQLite() {
	exe, e := os.Executable()
	must(e)
	dll, e = syscall.LoadDLL(filepath.Join(filepath.Dir(exe), "sqlite3.dll"))
	must(e)
	initProc := dll.MustFindProc("sqlite3_initialize")
	rc, _, _ := initProc.Call()
	if rc != 0 {
		panic("sqlite init")
	}
	open = dll.MustFindProc("sqlite3_open_v2")
	closeDB = dll.MustFindProc("sqlite3_close")
	errmsg = dll.MustFindProc("sqlite3_errmsg")
	busy = dll.MustFindProc("sqlite3_busy_timeout")
	prepare = dll.MustFindProc("sqlite3_prepare_v2")
	step = dll.MustFindProc("sqlite3_step")
	finalize = dll.MustFindProc("sqlite3_finalize")
	bindInt = dll.MustFindProc("sqlite3_bind_int64")
	bindText = dll.MustFindProc("sqlite3_bind_text")
	bindBlob = dll.MustFindProc("sqlite3_bind_blob")
	colInt = dll.MustFindProc("sqlite3_column_int64")
	colBlob = dll.MustFindProc("sqlite3_column_blob")
	colBytes = dll.MustFindProc("sqlite3_column_bytes")
}
func must(e error) {
	if e != nil {
		panic(e)
	}
}
func z(s string) *byte { b, e := syscall.BytePtrFromString(s); must(e); return b }

type DB struct{ p uintptr }

func (d *DB) check(rc uintptr) {
	if rc != 0 {
		p, _, _ := errmsg.Call(d.p)
		b := unsafe.Slice((*byte)(unsafe.Pointer(p)), 4096)
		n := 0
		for n < len(b) && b[n] != 0 {
			n++
		}
		panic(fmt.Sprintf("sqlite %d %s", rc, string(b[:n])))
	}
}
func newDB(path string, init bool) *DB {
	d := &DB{}
	p := z(path)
	rc, _, _ := open.Call(uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(&d.p)), 2|4|65536, 0)
	runtime.KeepAlive(p)
	d.check(rc)
	rc, _, _ = busy.Call(d.p, 10000)
	d.check(rc)
	d.exec("PRAGMA synchronous=FULL")
	d.exec("PRAGMA wal_autocheckpoint=0")
	if init {
		d.exec("PRAGMA journal_mode=WAL")
		d.exec("CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)")
		d.exec("INSERT INTO cursor VALUES(1,0) ON CONFLICT DO NOTHING")
		d.exec("CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,position INTEGER NOT NULL,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,observed_us INTEGER NOT NULL,committed_us INTEGER NOT NULL)")
		d.exec("CREATE TABLE IF NOT EXISTS results(batch_id INTEGER PRIMARY KEY,n INTEGER NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL,done_us INTEGER NOT NULL)")
	}
	return d
}
func (d *DB) close() { closeDB.Call(d.p) }
func (d *DB) stmt(sql string) uintptr {
	var s uintptr
	p := z(sql)
	rc, _, _ := prepare.Call(d.p, uintptr(unsafe.Pointer(p)), ^uintptr(0), uintptr(unsafe.Pointer(&s)), 0)
	runtime.KeepAlive(p)
	d.check(rc)
	return s
}
func (d *DB) exec(sql string, args ...any) {
	s := d.stmt(sql)
	defer finalize.Call(s)
	for i, v := range args {
		var rc uintptr
		switch t := v.(type) {
		case int:
			rc, _, _ = bindInt.Call(s, uintptr(i+1), uintptr(t))
		case int64:
			rc, _, _ = bindInt.Call(s, uintptr(i+1), uintptr(t))
		case string:
			b := []byte(t)
			rc, _, _ = bindText.Call(s, uintptr(i+1), uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)), ^uintptr(0))
			runtime.KeepAlive(b)
		case []byte:
			rc, _, _ = bindBlob.Call(s, uintptr(i+1), uintptr(unsafe.Pointer(&t[0])), uintptr(len(t)), ^uintptr(0))
			runtime.KeepAlive(t)
		default:
			panic("bind type")
		}
		d.check(rc)
	}
	for {
		rc, _, _ := step.Call(s)
		if rc == 100 {
			continue
		}
		if rc != 101 {
			d.check(rc)
		}
		break
	}
}
func (d *DB) scalar(sql string) int64 {
	s := d.stmt(sql)
	defer finalize.Call(s)
	rc, _, _ := step.Call(s)
	if rc != 100 {
		d.check(rc)
	}
	v, _, _ := colInt.Call(s, 0)
	return int64(v)
}

type Batch struct {
	id, n   int64
	payload []byte
}

func (d *DB) next() *Batch {
	s := d.stmt("SELECT b.id,b.n,b.payload FROM batches b LEFT JOIN results r ON r.batch_id=b.id WHERE r.batch_id IS NULL ORDER BY b.id LIMIT 1")
	defer finalize.Call(s)
	rc, _, _ := step.Call(s)
	if rc == 101 {
		return nil
	}
	if rc != 100 {
		d.check(rc)
	}
	id, _, _ := colInt.Call(s, 0)
	n, _, _ := colInt.Call(s, 1)
	length, _, _ := colBytes.Call(s, 2)
	p, _, _ := colBlob.Call(s, 2)
	data := append([]byte(nil), unsafe.Slice((*byte)(unsafe.Pointer(p)), int(length))...)
	return &Batch{int64(id), int64(n), data}
}
func hash(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }

// Startup reconciliation reads typed values as UTF-8 without exposing raw pointers.
func (d *DB) textRows(sql string, columns int) [][]string {
	statement := d.stmt(sql)
	defer finalize.Call(statement)
	var rows [][]string
	for {
		rc, _, _ := step.Call(statement)
		if rc == 101 {
			break
		}
		if rc != 100 {
			d.check(rc)
		}
		row := make([]string, columns)
		for i := range row {
			n, _, _ := colBytes.Call(statement, uintptr(i))
			p, _, _ := colBlob.Call(statement, uintptr(i))
			if n > 0 {
				row[i] = string(unsafe.Slice((*byte)(unsafe.Pointer(p)), int(n)))
			}
		}
		rows = append(rows, row)
	}
	return rows
}
