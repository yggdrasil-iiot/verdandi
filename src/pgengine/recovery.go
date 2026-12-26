package main

import (
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

func bgCheckpoint(point string) {
	if os.Getenv("VERDANDI_TEST_FAULTS") == "1" && os.Getenv("VERDANDI_COMBO_CHECKPOINT") == point {
		emit(map[string]any{"type": "recovery_checkpoint", "point": point, "pid": os.Getpid()})
		for {
			time.Sleep(time.Second)
		}
	}
}
func durableJSON(path string, v any) {
	b, e := json.Marshal(v)
	must(e)
	f, e := os.Create(path + ".part")
	must(e)
	_, e = f.Write(b)
	must(e)
	must(f.Sync())
	must(f.Close())
	must(os.Rename(path+".part", path))
}
func spoolPath(t Task) string { return filepath.Join(out, "spool", t.ID+".json") }
func validCommit(c Commit) bool {
	t := c.Task
	if c.SHA != hash(c.Payload) || c.Rows <= 0 || c.Rows > t.Limit || c.After <= t.Pos || c.After > t.Stream.End || t.ID != fmt.Sprintf("s%d-p%d", t.Stream.ID, t.Pos) {
		return false
	}
	var actual *Stream
	for i := range streams {
		if streams[i].ID == t.Stream.ID {
			actual = &streams[i]
		}
	}
	if (nproc > 0 && (actual == nil || *actual != t.Stream)) || t.Pos < t.Stream.Start {
		return false
	}
	last := t.Pos
	count := 0
	for _, line := range bytes.Split(bytes.TrimSuffix(c.Payload, []byte("\n")), []byte("\n")) {
		fields := strings.Split(string(line), ",")
		if len(fields) != 3 {
			return false
		}
		id, e := strconv.ParseInt(fields[0], 10, 64)
		if e != nil || id != last+1 {
			return false
		}
		for _, v := range fields[1:] {
			if _, e := strconv.ParseInt(v, 10, 64); e != nil {
				return false
			}
		}
		last = id
		count++
	}
	return count == c.Rows && last == c.After
}

// Caller owns dbmu. Raw bytes and cursor move in one FULL-synchronous transaction.
func applyCapture(c Commit) {
	if !validCommit(c) {
		panic("invalid sealed capture batch")
	}
	t := c.Task
	pos := db.scalar(fmt.Sprintf("SELECT position FROM cursors WHERE id=%d", t.Stream.ID))
	old := db.textRows("SELECT sha,position,n FROM raw WHERE id='"+t.ID+"'", 3)
	if len(old) > 0 {
		if old[0][0] != c.SHA || old[0][1] != strconv.FormatInt(c.After, 10) || old[0][2] != strconv.Itoa(c.Rows) || pos < c.After {
			panic("capture identity conflict")
		}
		return
	}
	if pos != t.Pos {
		panic("capture cursor gap")
	}
	db.exec("BEGIN IMMEDIATE")
	db.exec("INSERT INTO raw VALUES(?,?,?,?,?,?)", t.ID, t.Stream.ID, c.After, c.Rows, c.Payload, c.SHA)
	db.exec("UPDATE cursors SET position=? WHERE id=?", c.After, t.Stream.ID)
	db.exec("COMMIT")
}
func recoverCaptures() {
	must(os.MkdirAll(filepath.Join(out, "spool"), 0755))
	if rows := db.textRows("PRAGMA integrity_check", 1); len(rows) != 1 || rows[0][0] != "ok" {
		panic("background integrity failure")
	}
	// The database itself is authoritative. Validate every contiguous stream before replaying spools.
	for _, s := range streams {
		pos := s.Start
		for _, r := range db.textRows(fmt.Sprintf("SELECT id,position,n,payload,sha FROM raw WHERE stream=%d ORDER BY position", s.ID), 5) {
			after, e := strconv.ParseInt(r[1], 10, 64)
			must(e)
			n, e := strconv.Atoi(r[2])
			must(e)
			c := Commit{Task: Task{ID: r[0], Stream: s, Pos: pos, Limit: n}, Payload: []byte(r[3]), SHA: r[4], After: after, Rows: n}
			if !validCommit(c) {
				panic("persisted capture corrupt")
			}
			pos = after
		}
		if pos != db.scalar(fmt.Sprintf("SELECT position FROM cursors WHERE id=%d", s.ID)) {
			panic("raw/cursor mismatch")
		}
	}
	files, e := filepath.Glob(filepath.Join(out, "spool", "*.json"))
	must(e)
	for _, path := range files {
		data, e := os.ReadFile(path)
		must(e)
		var c Commit
		must(json.Unmarshal(data, &c))
		applyCapture(c)
		emit(map[string]any{"type": "capture_reconciled", "id": c.Task.ID, "after": c.After, "kind": c.Task.Stream.Kind})
		must(os.Remove(path))
	}
}

// File collection is byte-cursor based and retains chunks in the same durable raw store.
// Rebuilding the sealed snapshot reads only local captured bytes, never a committed source prefix.
func collectFile() {
	db.exec("CREATE TABLE IF NOT EXISTS file_cursor(id INTEGER PRIMARY KEY CHECK(id=1),position INTEGER NOT NULL)")
	db.exec("INSERT OR IGNORE INTO file_cursor VALUES(1,0)")
	db.exec("CREATE TABLE IF NOT EXISTS file_chunks(position INTEGER PRIMARY KEY,after INTEGER UNIQUE NOT NULL,payload BLOB NOT NULL,sha TEXT NOT NULL)")
	total, e := strconv.ParseInt(os.Getenv("VERDANDI_INPUT_BYTES"), 10, 64)
	must(e)
	pos := int64(0)
	for _, r := range db.textRows("SELECT position,after,payload,sha FROM file_chunks ORDER BY position", 4) {
		start, e := strconv.ParseInt(r[0], 10, 64)
		must(e)
		after, e := strconv.ParseInt(r[1], 10, 64)
		must(e)
		if start != pos || after-start != int64(len(r[2])) || hash([]byte(r[2])) != r[3] {
			panic("file raw chain corrupt")
		}
		pos = after
	}
	if pos != db.scalar("SELECT position FROM file_cursor WHERE id=1") || pos > total {
		panic("file cursor mismatch")
	}
	for pos < total {
		// Source is a sealed immutable file. No read/hash of its already captured prefix on restart.
		f, e := os.Open(os.Getenv("VERDANDI_INPUT"))
		must(e)
		_, e = f.Seek(pos, io.SeekStart)
		must(e)
		b := make([]byte, min(int64(64*1024), total-pos))
		_, e = io.ReadFull(f, b)
		f.Close()
		must(e)
		emit(map[string]any{"type": "file_source_read", "start": pos, "after": pos + int64(len(b))})
		db.exec("BEGIN IMMEDIATE")
		db.exec("INSERT INTO file_chunks VALUES(?,?,?,?)", pos, pos+int64(len(b)), b, hash(b))
		pos += int64(len(b))
		db.exec("UPDATE file_cursor SET position=? WHERE id=1", pos)
		db.exec("COMMIT")
		emit(map[string]any{"type": "file_durable", "after": pos})
		bgCheckpoint("after_file_commit")
	}
	path := filepath.Join(out, "sealed-file.csv")
	if f, e := os.Open(path); e == nil {
		h := sha256.New()
		n, e := io.Copy(h, f)
		f.Close()
		must(e)
		if n != total || hex.EncodeToString(h.Sum(nil)) != os.Getenv("VERDANDI_INPUT_SHA") {
			panic("committed sealed file corrupt")
		}
		must(os.Setenv("VERDANDI_INPUT", path))
		emit(map[string]any{"type": "file_sealed", "bytes": total, "reused": true})
		return
	} else if !os.IsNotExist(e) {
		must(e)
	}
	f, e := os.Create(path + ".part")
	must(e)
	h := sha256.New()
	for _, r := range db.textRows("SELECT payload FROM file_chunks ORDER BY position", 1) {
		_, e = io.WriteString(io.MultiWriter(f, h), r[0])
		must(e)
	}
	must(f.Sync())
	must(f.Close())
	if hex.EncodeToString(h.Sum(nil)) != os.Getenv("VERDANDI_INPUT_SHA") {
		panic("file source changed or captured snapshot corrupt")
	}
	must(os.Rename(path+".part", path))
	must(os.Setenv("VERDANDI_INPUT", path))
	emit(map[string]any{"type": "file_sealed", "bytes": total})
}

type generationIntent struct {
	Task  Task
	Path  string
	Bytes int64
}

func validateGeneration(v generationIntent) string {
	expected := fmt.Sprintf("gen-%d-%d-%d.gz", v.Task.Index, v.Task.Attempt, v.Task.Epoch)
	if filepath.Clean(v.Path) != filepath.Join(out, expected) {
		panic("generation path escaped ownership")
	}
	f, e := os.Open(v.Path)
	must(e)
	defer f.Close()
	gz, e := gzip.NewReader(f)
	must(e)
	defer gz.Close()
	h := sha256.New()
	n, e := io.Copy(h, gz)
	must(e)
	actual := hex.EncodeToString(h.Sum(nil))
	if actual != os.Getenv("VERDANDI_INPUT_SHA") || n != v.Bytes {
		panic("generation snapshot mismatch")
	}
	return actual
}
func publishGeneration(v generationIntent) {
	sha := validateGeneration(v)
	rows := db.textRows(fmt.Sprintf("SELECT sha,path FROM gens WHERE id=%d", v.Task.Index), 2)
	if len(rows) > 0 {
		if rows[0][0] != sha || rows[0][1] != v.Path {
			panic("generation identity conflict")
		}
		return
	}
	db.exec("INSERT INTO gens VALUES(?,?,?)", v.Task.Index, sha, v.Path)
	emit(map[string]any{"type": "generation", "index": v.Task.Index, "bytes": v.Bytes, "sha": sha})
	bgCheckpoint("after_generation_commit")
}
func recoverGenerations() {
	files, e := filepath.Glob(filepath.Join(out, "generation-*.json"))
	must(e)
	for _, path := range files {
		data, e := os.ReadFile(path)
		must(e)
		var v generationIntent
		must(json.Unmarshal(data, &v))
		if _, e := os.Stat(v.Path); os.IsNotExist(e) {
			if _, e := os.Stat(v.Path + ".part"); e == nil {
				must(os.Rename(v.Path+".part", v.Path))
			} else {
				panic("sealed generation intent missing data")
			}
		}
		publishGeneration(v)
		must(os.Remove(path))
		emit(map[string]any{"type": "generation_reconciled", "index": v.Task.Index})
	}
	for _, row := range db.textRows("SELECT id,sha,path FROM gens", 3) {
		// Committed publications are checked, never silently replaced.
		f, e := os.Open(row[2])
		must(e)
		gz, e := gzip.NewReader(f)
		must(e)
		h := sha256.New()
		_, e = io.Copy(h, gz)
		must(e)
		gz.Close()
		f.Close()
		if hex.EncodeToString(h.Sum(nil)) != row[1] {
			panic("committed generation corrupt")
		}
	}
	// No intent refers to these partial outputs. Old actors have been fenced by controller startup.
	leftovers, _ := filepath.Glob(filepath.Join(out, "gen-*.gz.part"))
	for _, path := range leftovers {
		must(os.Remove(path))
	}
}

// A failed actor may already have sealed its batch before losing the HTTP acknowledgment.
// Dispatch has fenced the old actor before this adoption, so its source range is not queried again.
func adoptSpool(t Task) bool {
	data, e := os.ReadFile(spoolPath(t))
	if os.IsNotExist(e) {
		return false
	}
	must(e)
	var c Commit
	must(json.Unmarshal(data, &c))
	if c.Task.ID != t.ID {
		panic("spool identity mismatch")
	}
	dbmu.Lock()
	defer dbmu.Unlock()
	applyCapture(c)
	must(os.Remove(spoolPath(t)))
	emit(map[string]any{"type": "capture_reconciled", "id": t.ID, "after": c.After, "kind": t.Stream.Kind})
	return true
}
