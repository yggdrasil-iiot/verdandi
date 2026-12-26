package main

import (
	"bytes"
	"cmp"
	"crypto/sha256"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"verdandifanout/internal/control"
	"verdandifanout/internal/local"
)

const maxTaskAttempts = 3
const taskDeadline = 180 * time.Second
const attemptDeadline = 90 * time.Second

type externalSubmission struct {
	Request  control.Request `json:"request"`
	WorkFile string          `json:"work_file"`
}
type managedTask struct {
	CreatedUTC  int64 `json:"created_utc"`
	DeadlineUTC int64 `json:"deadline_utc"`
	Epoch       int64 `json:"epoch"`
	resumed     bool
	ID          string          `json:"id"`
	SpecSHA     string          `json:"spec_sha"`
	State       string          `json:"state"`
	Attempt     int             `json:"attempt"`
	Error       string          `json:"error,omitempty"`
	Output      *Obj            `json:"output,omitempty"`
	Request     control.Request `json:"request"`
	Work        Work            `json:"work"`
	// Metric is the check of the work's metric claim against the attempt that is published (metric_pin.go).
	Metric *metricPin `json:"metric,omitempty"`
}
type taskService struct {
	epoch      int64
	resume     []*managedTask
	faultMu    sync.Mutex
	faultPoint string
	faultTask  string
	mu         sync.Mutex
	root       string
	c          *control.Controller
	db         *DB
	tasks      map[string]*managedTask
	outputs    map[string]string
}

func under(root, path string) bool {
	rel, e := filepath.Rel(root, path)
	return e == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(os.PathSeparator)) && !filepath.IsAbs(rel)
}
func taskSpec(root string, q externalSubmission) (Work, string, error) {
	var w Work
	b, e := os.ReadFile(q.WorkFile)
	if e != nil {
		return w, "", e
	}
	if e = json.Unmarshal(b, &w); e != nil {
		return w, "", e
	}
	if q.Request.ID == "" || len(q.Request.ID) > 256 || q.Request.Role != "compute" || q.Request.Resources.Slots != 1 {
		return w, "", errors.New("external submit requires an ID and one compute slot")
	}
	if w.Mode != "ref" || w.Barrier || len(w.Inputs) < 1 || len(w.Inputs) > 2 && len(w.Views) == 0 || len(w.Inputs) > 4 || w.SQL == "" {
		return w, "", errors.New("managed tasks require one or two immutable local ref inputs (up to four with views) and SQL")
	}
	if len(w.Views) > 0 {
		if len(w.Views) != len(w.Inputs) {
			return w, "", errors.New("one view per input required")
		}
		for _, v := range w.Views {
			if !v.valid() {
				return w, "", errors.New("invalid view name or column")
			}
		}
	}
	w.Output, e = filepath.Abs(w.Output)
	if e != nil || !under(root, w.Output) {
		return w, "", errors.New("output must belong to run directory")
	}
	for i := range w.Inputs {
		o := &w.Inputs[i]
		o.Path, e = filepath.Abs(o.Path)
		decoded, err := hex.DecodeString(o.SHA)
		if e != nil || err != nil || len(decoded) != 32 || o.Bytes <= 0 || o.Rows < 0 {
			return w, "", errors.New("invalid immutable object descriptor")
		}
		o.SHA = strings.ToLower(o.SHA)
	}
	if w, e = bindSnapshot(w); e != nil {
		return w, "", e
	}
	if e = checkMetricClaim(w); e != nil {
		return w, "", e
	}
	// Freeze the logical specification. Runtime paths and caller-supplied attempt are not executable state.
	w.Root = ""
	w.URL = ""
	w.Attempt = 0
	w.Managed = true
	return w, specFingerprint(q.Request, w), nil
}
func specFingerprint(request control.Request, work Work) string {
	data, _ := json.Marshal(struct {
		Request control.Request
		Work    Work
	}{request, work})
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}
func newTaskService(root string, c *control.Controller) *taskService {
	loadSQLite()
	d := newDB(filepath.Join(root, "tasks.sqlite"), false)
	d.exec("PRAGMA journal_mode=WAL")
	if rows := d.textRows("PRAGMA integrity_check", 1); len(rows) != 1 || rows[0][0] != "ok" {
		panic("task store integrity check failed")
	}
	d.exec("CREATE TABLE IF NOT EXISTS task_runs(id TEXT PRIMARY KEY,spec_sha TEXT NOT NULL,state TEXT NOT NULL,attempt INTEGER NOT NULL,error TEXT NOT NULL,spec_json TEXT NOT NULL)")
	d.exec("CREATE TABLE IF NOT EXISTS task_publications(task_id TEXT PRIMARY KEY,path TEXT UNIQUE NOT NULL,sha TEXT NOT NULL,bytes INTEGER NOT NULL,rows INTEGER NOT NULL,attempt INTEGER NOT NULL)")
	d.exec("CREATE TABLE IF NOT EXISTS publication_intents(task_id TEXT PRIMARY KEY,final_path TEXT UNIQUE NOT NULL,intent_json TEXT NOT NULL)")
	d.exec("CREATE TABLE IF NOT EXISTS controller_meta(id INTEGER PRIMARY KEY CHECK(id=1),epoch INTEGER NOT NULL)")
	d.exec("BEGIN IMMEDIATE")
	d.exec("INSERT OR IGNORE INTO controller_meta VALUES(1,0)")
	d.exec("UPDATE controller_meta SET epoch=epoch+1 WHERE id=1")
	epoch := d.scalar("SELECT epoch FROM controller_meta WHERE id=1")
	d.exec("COMMIT")
	s := &taskService{root: root, c: c, db: d, epoch: epoch, tasks: map[string]*managedTask{}, outputs: map[string]string{}}
	s.reconcile()
	return s
}

func (s *taskService) save(t *managedTask) {
	b, e := json.Marshal(t)
	must(e)
	// DB.exec's string binder needs a nonempty byte slice.
	message := t.Error
	if message == "" {
		message = "none"
	}
	s.db.exec("INSERT INTO task_runs VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,attempt=excluded.attempt,error=excluded.error,spec_json=excluded.spec_json", t.ID, t.SpecSHA, t.State, t.Attempt, message, string(b))
}
func (s *taskService) state(t *managedTask, state, message string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	t.State = state
	t.Error = message
	s.save(t)
	event("task_state", map[string]any{"id": t.ID, "state": state, "attempt": t.Attempt, "error": message})
}
func (s *taskService) submit(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "POST required", 405)
		return
	}
	var q externalSubmission
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024*1024)).Decode(&q) != nil {
		http.Error(w, "invalid request", 400)
		return
	}
	abs, e := filepath.Abs(q.WorkFile)
	if e != nil || !under(s.root, abs) {
		http.Error(w, "work file must belong to run directory", 400)
		return
	}
	q.WorkFile = abs
	work, fingerprint, e := taskSpec(s.root, q)
	if e != nil {
		http.Error(w, e.Error(), 400)
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if previous, ok := s.tasks[q.Request.ID]; ok {
		if previous.SpecSHA != fingerprint {
			http.Error(w, "ID_CONFLICT", 409)
			return
		}
		json.NewEncoder(w).Encode(control.Decision{ID: q.Request.ID, Outcome: "ADMITTED", Reason: "IDEMPOTENT", Requested: q.Request.Resources})
		return
	}
	if work.MinSourceLSN != "" {
		if d, refused, e := s.freshness(q.Request, work); e != nil {
			http.Error(w, e.Error(), 400)
			return
		} else if refused {
			json.NewEncoder(w).Encode(d)
			return
		}
	}
	key := strings.ToLower(filepath.Clean(work.Output))
	if owner, ok := s.outputs[key]; ok {
		http.Error(w, "OUTPUT_CONFLICT: "+owner, 409)
		return
	}
	if _, e := os.Stat(work.Output); !os.IsNotExist(e) {
		http.Error(w, "output already exists or is inaccessible", 409)
		return
	}
	d := s.c.Admit(q.Request)
	if d.Outcome == "ADMITTED" {
		s.checkpoint("after_admission", q.Request.ID)
		now := time.Now()
		t := &managedTask{ID: q.Request.ID, SpecSHA: fingerprint, State: "ACCEPTED", Request: q.Request, Work: work, CreatedUTC: now.UnixNano(), DeadlineUTC: now.Add(taskDeadline).UnixNano()}
		s.save(t)
		s.tasks[t.ID] = t
		s.outputs[key] = t.ID
		s.checkpoint("after_accept_persisted", t.ID)
		go s.execute(t)
	}
	json.NewEncoder(w).Encode(d)
}
// freshness refuses a request whose required source position is newer than its inputs: SNAPSHOT_OLDER_THAN_REQUIRED
// when the sink already retains that position (a newer cut can serve it), NOT_YET_RETAINED when nothing
// retained reaches it (for example while the source is offline). Positions are PostgreSQL LSNs, MySQL GTID sets
// of one server, Oracle SCNs or SQL Server LSNs (positionCmp). Called with s.mu held.
func (s *taskService) freshness(r control.Request, w Work) (control.Decision, bool, error) {
	if !validPosition(w.MinSourceLSN) || !validPosition(w.SourceLSN) {
		return control.Decision{}, false, errors.New("MinSourceLSN needs the inputs' SourceLSN")
	}
	c, ok := positionCmp(w.MinSourceLSN, w.SourceLSN)
	if !ok {
		return control.Decision{}, false, errors.New("MinSourceLSN and SourceLSN are positions of different sources")
	}
	if c <= 0 {
		return control.Decision{}, false, nil
	}
	retained := s.c.RetainedPosition()
	d := control.Decision{ID: r.ID, Role: r.Role, Requested: r.Resources, Reason: "NOT_YET_RETAINED",
		Detail: fmt.Sprintf("required %s, inputs at %s, retained up to %s", w.MinSourceLSN, w.SourceLSN, retained)}
	if c, ok := positionCmp(w.MinSourceLSN, retained); ok && c <= 0 {
		d.Reason = "SNAPSHOT_OLDER_THAN_REQUIRED"
	}
	return s.c.Refuse(d), true, nil
}

// validPosition: s is a source position of a known family (sourcePosition, or a SQL Server LSN, mssqlLSN).
func validPosition(s string) bool {
	if _, ok := mssqlLSN(s); ok {
		return true
	}
	_, _, ok := sourcePosition(s)
	return ok
}

// positionCmp orders two source positions of one family (-1, 0, 1); ok is false when either is not a position or
// they belong to different families. A SQL Server LSN (10 bytes, mssqlLSN) compares as its bytes: it does not fit
// sourcePosition's int64. The SQL Server form is tried first: its 8:8:4 text would otherwise read as a MySQL GTID
// set's uuid:interval and be refused there.
func positionCmp(a, b string) (int, bool) {
	la, okA := mssqlLSN(a)
	lb, okB := mssqlLSN(b)
	if okA || okB {
		return bytes.Compare(la, lb), okA && okB
	}
	fa, va, ok1 := sourcePosition(a)
	fb, vb, ok2 := sourcePosition(b)
	if !ok1 || !ok2 || fa != fb {
		return 0, false
	}
	return cmp.Compare(va, vb), true
}
func (s *taskService) status(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if id := r.URL.Query().Get("id"); id != "" {
		if t, ok := s.tasks[id]; ok {
			json.NewEncoder(w).Encode(t)
		} else {
			http.NotFound(w, r)
		}
	} else {
		json.NewEncoder(w).Encode(s.tasks)
	}
}
func inputIntegrity(inputs []Obj) error {
	for _, o := range inputs {
		f, e := os.Open(o.Path)
		if e != nil {
			return fmt.Errorf("immutable input unavailable: %w", e)
		}
		h := sha256.New()
		n, e := io.Copy(h, f)
		f.Close()
		if e != nil {
			return e
		}
		if n != o.Bytes || hex.EncodeToString(h.Sum(nil)) != o.SHA {
			return fmt.Errorf("immutable input hash mismatch: %s", o.Path)
		}
	}
	return nil
}
func inspectCSV(path string) (Obj, error) {
	f, e := os.Open(path)
	if e != nil {
		return Obj{}, e
	}
	defer f.Close()
	h := sha256.New()
	reader := csv.NewReader(io.TeeReader(f, h))
	reader.FieldsPerRecord = -1
	reader.ReuseRecord = true
	var rows int64
	for {
		_, e = reader.Read()
		if e == io.EOF {
			break
		}
		if e != nil {
			return Obj{}, e
		}
		rows++
	}
	info, e := f.Stat()
	if e != nil {
		return Obj{}, e
	}
	return Obj{Path: path, SHA: hex.EncodeToString(h.Sum(nil)), Bytes: info.Size(), Rows: rows}, nil
}
func launchManaged(cmd *exec.Cmd, memory int) (job uintptr, err error) {
	defer func() {
		if v := recover(); v != nil {
			if cmd.Process != nil {
				cmd.Wait()
			}
			err = fmt.Errorf("local start failed: %v", v)
		}
	}()
	job = (local.Executor{}).Start(cmd, memory, false)
	return
}
func (s *taskService) waitPermit(first bool, until time.Time) bool {
	for time.Now().Before(until) {
		mode, _, _, _ := s.c.Modes()
		// First launch already consumed its common startup permit at admission.
		if mode == "NORMAL" && (first || s.c.Credit("startup")["allowed"] == true) {
			return true
		}
		first = false
		time.Sleep(100 * time.Millisecond)
	}
	return false
}

// A crashed engine may leave up to its spill quota behind. Remove it before
// permitting the next attempt, so retries cannot multiply the reserved disk budget.
func cleanAttemptSpill(dir string) error {
	root, e := filepath.Abs(dir)
	if e != nil {
		return e
	}
	spill, e := filepath.EvalSymlinks(filepath.Join(root, "spill"))
	if os.IsNotExist(e) {
		return nil
	}
	if e != nil {
		return e
	}
	if !under(root, spill) {
		return errors.New("spill cleanup escaped attempt directory")
	}
	if e = filepath.WalkDir(spill, func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.Type()&os.ModeSymlink != 0 {
			return errors.New("reparse point inside spill directory")
		}
		return nil
	}); e != nil {
		return e
	}
	return os.RemoveAll(spill)
}

func (s *taskService) execute(t *managedTask) {
	// No second attempt may overlap the previous Job, or consume a second reservation.
	releaseSafe := true
	defer func() {
		if !releaseSafe {
			event("task_cleanup_unconfirmed", map[string]any{"id": t.ID, "reservation_retained": true})
			return
		}
		if !s.c.Release(t.ID) {
			event("task_release_failed", map[string]any{"id": t.ID})
		}
		event("external_execution_finished", map[string]any{"id": t.ID})
	}()
	pins, e := pinInputs(t.Work.Inputs)
	if e != nil {
		s.state(t, "FAILED", e.Error())
		return
	}
	defer closePins(pins)
	until := time.Unix(0, t.DeadlineUTC)
	for attempt := t.Attempt + 1; attempt <= maxTaskAttempts; attempt++ {
		if !s.waitPermit(attempt == 1 && !t.resumed, until) {
			s.state(t, "FAILED", "retry deadline or Governor permission exhausted")
			return
		}
		if e := inputIntegrity(t.Work.Inputs); e != nil {
			s.state(t, "FAILED", e.Error())
			return
		}
		s.mu.Lock()
		t.Attempt = attempt
		t.Epoch = s.epoch
		s.mu.Unlock()
		s.state(t, "RUNNING", "")
		dir := s.attemptDir(t)
		must(os.MkdirAll(dir, 0755))
		work := t.Work
		work.Root = dir
		work.Output = filepath.Join(dir, "output.part.csv")
		work.Attempt = attempt
		file := filepath.Join(dir, "work.json")
		js(file, work)
		cmd := exec.Command(os.Args[0], "worker", file)
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		job, err := launchManaged(cmd, t.Request.Resources.MemoryMiB)
		timedOut := false
		if err == nil {
			releaseSafe = false
			event("task_attempt_started", map[string]any{"id": t.ID, "attempt": attempt, "worker_pid": cmd.Process.Pid, "work_file": file, "spec_sha": t.SpecSHA})
			done := make(chan error, 1)
			go func() { done <- cmd.Wait() }()
			duration := attemptDeadline
			if remaining := time.Until(until); remaining < duration {
				duration = remaining
			}
			timer := time.NewTimer(duration)
			select {
			case err = <-done:
				timer.Stop()
			case <-timer.C:
				timedOut = true
				(local.Executor{}).Close(job)
				job = 0
				err = <-done
				if err == nil {
					err = errors.New("attempt deadline exceeded")
				}
			}
			(local.Executor{}).Close(job)
			releaseSafe = true
			event("task_attempt_cleaned", map[string]any{"id": t.ID, "attempt": attempt, "worker_pid": cmd.Process.Pid, "timed_out": timedOut, "error": fmt.Sprint(err)})
		}
		if cleanupErr := cleanAttemptSpill(dir); cleanupErr != nil {
			releaseSafe = false
			s.state(t, "FAILED", "spill cleanup unconfirmed: "+cleanupErr.Error())
			return
		}
		event("task_attempt_storage_cleaned", map[string]any{"id": t.ID, "attempt": attempt})
		if err != nil {
			// Confirmed Job termination precedes discarding uncommitted output.
			os.Remove(work.Output)
			if attempt == maxTaskAttempts || !time.Now().Before(until) {
				s.state(t, "FAILED", fmt.Sprintf("attempt limit/deadline: %v", err))
				return
			}
			s.state(t, "RETRY_WAIT", err.Error())
			event("task_retry_scheduled", map[string]any{"id": t.ID, "attempt": attempt, "next_attempt": attempt + 1})
			time.Sleep(time.Duration(1<<uint(attempt-1)) * 500 * time.Millisecond)
			continue
		}
		// Child exits before publication. Thus a killed child cannot commit a stale result.
		if e := inputIntegrity(t.Work.Inputs); e != nil {
			s.state(t, "FAILED", e.Error())
			return
		}
		var marker Obj
		b, e := os.ReadFile(filepath.Join(dir, "completion.json"))
		if e == nil {
			e = json.Unmarshal(b, &marker)
		}
		if e != nil {
			s.state(t, "FAILED", "missing/invalid completion manifest")
			return
		}
		output, e := inspectCSV(work.Output)
		if e != nil || output.SHA != marker.SHA || output.Bytes != marker.Bytes || marker.Path != work.Output {
			s.state(t, "FAILED", "completion/output integrity mismatch")
			return
		}
		if e = s.checkMetric(t, dir, output); e != nil {
			os.Remove(work.Output)
			s.state(t, "FAILED", "metric check: "+e.Error())
			return
		}
		s.checkpoint("before_publish_intent", t.ID)
		if e = s.publish(t, output); e != nil {
			releaseSafe = false
			s.state(t, "PUBLISHING", "publication requires reconciliation: "+e.Error())
			return
		}
		event("task_published", map[string]any{"id": t.ID, "attempt": attempt, "output": t.Output})
		return
	}
}
// checkMetric checks the work's metric claim against the attempt in dir and keeps the pin with the task record.
func (s *taskService) checkMetric(t *managedTask, dir string, output Obj) error {
	if t.Work.Metric == nil {
		return nil
	}
	pin, e := checkMetricRun(t.Work, dir, output, duckdbPath())
	if e != nil {
		return e
	}
	s.mu.Lock()
	t.Metric = &pin
	s.mu.Unlock()
	return nil
}
func (s *taskService) publish(t *managedTask, output Obj) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if t.Output != nil {
		return nil
	}
	if e := publishable(t, output); e != nil {
		return e
	}
	intent := publicationIntent{TaskID: t.ID, SpecSHA: t.SpecSHA, Attempt: t.Attempt, Epoch: t.Epoch, Stage: output.Path, Final: t.Work.Output, Output: output}
	b, e := json.Marshal(intent)
	if e != nil {
		return e
	}
	t.State = "PUBLISHING"
	t.Error = ""
	s.db.exec("BEGIN IMMEDIATE")
	s.db.exec("INSERT INTO publication_intents VALUES(?,?,?)", t.ID, intent.Final, string(b))
	s.save(t)
	s.db.exec("COMMIT")
	s.checkpoint("after_publish_intent", t.ID)
	return s.finishIntent(t, intent)
}
