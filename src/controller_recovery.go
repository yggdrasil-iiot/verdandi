package main

import (
	"crypto/sha256"
	"verdandifanout/internal/control"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type publicationIntent struct {
	TaskID  string
	SpecSHA string
	Attempt int
	Epoch   int64
	Stage   string
	Final   string
	Output  Obj
}

func (s *taskService) attemptBase(t *managedTask) string {
	token := sha256.Sum256([]byte(t.ID))
	return filepath.Join(s.root, "executions", hex.EncodeToString(token[:]))
}
func (s *taskService) attemptDir(t *managedTask) string {
	if t.Epoch == 0 {
		return filepath.Join(s.attemptBase(t), fmt.Sprintf("attempt-%d", t.Attempt))
	}
	return filepath.Join(s.attemptBase(t), fmt.Sprintf("attempt-%d-epoch-%d", t.Attempt, t.Epoch))
}
func parseInteger(value string) int64 { n, e := strconv.ParseInt(value, 10, 64); must(e); return n }
func equalObject(actual, expected Obj) bool {
	return actual.SHA == expected.SHA && actual.Bytes == expected.Bytes && actual.Rows == expected.Rows
}

// Call only under task mutex or during exclusive startup before HTTP is exposed.
func (s *taskService) finishIntent(t *managedTask, intent publicationIntent) error {
	if intent.TaskID != t.ID || intent.SpecSHA != t.SpecSHA || intent.Final != t.Work.Output || intent.Attempt != t.Attempt || !under(s.root, intent.Stage) || !under(s.root, intent.Final) {
		return errors.New("invalid publication intent ownership")
	}
	if e := os.MkdirAll(filepath.Dir(intent.Final), 0755); e != nil {
		return e
	}
	if _, e := os.Stat(intent.Final); os.IsNotExist(e) {
		actual, err := inspectCSV(intent.Stage)
		if err != nil || !equalObject(actual, intent.Output) {
			return errors.New("publication staging unavailable or corrupt")
		}
		if e = os.Link(intent.Stage, intent.Final); e != nil {
			return e
		}
	} else if e != nil {
		return e
	}
	actual, e := inspectCSV(intent.Final)
	if e != nil || !equalObject(actual, intent.Output) {
		return errors.New("uncommitted final output conflicts with intent")
	}
	s.checkpoint("after_file_link", t.ID)
	actual.Path = intent.Final
	t.Output = &actual
	t.State = "SUCCEEDED"
	t.Error = ""
	s.db.exec("BEGIN IMMEDIATE")
	s.db.exec("INSERT INTO task_publications VALUES(?,?,?,?,?,?)", t.ID, actual.Path, actual.SHA, actual.Bytes, actual.Rows, t.Attempt)
	s.save(t)
	s.db.exec("DELETE FROM publication_intents WHERE task_id=?", t.ID)
	s.checkpoint("before_publish_commit", t.ID)
	s.db.exec("COMMIT")
	s.checkpoint("after_publish_commit", t.ID)
	os.Remove(intent.Stage)
	return nil
}
func (s *taskService) completion(t *managedTask) (Obj, bool) {
	stage := filepath.Join(s.attemptDir(t), "output.part.csv")
	b, e := os.ReadFile(filepath.Join(s.attemptDir(t), "completion.json"))
	if e != nil {
		return Obj{}, false
	}
	var marker Obj
	if json.Unmarshal(b, &marker) != nil || marker.Path != stage {
		return Obj{}, false
	}
	actual, e := inspectCSV(stage)
	return actual, e == nil && actual.SHA == marker.SHA && actual.Bytes == marker.Bytes
}
func (s *taskService) cleanRecoveredAttempts(t *managedTask) {
	dirs, e := filepath.Glob(filepath.Join(s.attemptBase(t), "attempt-*"))
	must(e)
	for _, dir := range dirs {
		resolved, e := filepath.EvalSymlinks(dir)
		must(e)
		if !under(s.root, resolved) {
			panic("recovered attempt escaped run directory")
		}
		must(cleanAttemptSpill(resolved))
	}
}
func (s *taskService) discardStages(t *managedTask) {
	stages, e := filepath.Glob(filepath.Join(s.attemptBase(t), "attempt-*", "output.part.csv"))
	must(e)
	for _, stage := range stages {
		parent, e := filepath.EvalSymlinks(filepath.Dir(stage))
		must(e)
		if !under(s.root, parent) {
			panic("staging cleanup escaped run directory")
		}
		if e = os.Remove(stage); e != nil && !os.IsNotExist(e) {
			panic(e)
		}
	}
}
func (s *taskService) quarantineFinal(t *managedTask, reason string) {
	dir := filepath.Join(s.root, "recovery-orphans")
	must(os.MkdirAll(dir, 0700))
	dest := filepath.Join(dir, fmt.Sprintf("%s-%d-%d.csv", t.SpecSHA, s.epoch, time.Now().UnixNano()))
	if !under(s.root, t.Work.Output) || !under(s.root, dest) {
		panic("unsafe orphan move")
	}
	must(os.Rename(t.Work.Output, dest))
	js(dest+".json", map[string]any{"task": t.ID, "original": t.Work.Output, "reason": reason})
}

func (s *taskService) reconcile() {
	// RootForRun has already fenced the previous Job and holds the exclusive run lock.
	for _, row := range s.db.textRows("SELECT id,spec_sha,state,attempt,spec_json FROM task_runs ORDER BY id", 5) {
		var t managedTask
		must(json.Unmarshal([]byte(row[4]), &t))
		if t.ID != row[0] || t.SpecSHA != row[1] || t.State != row[2] || int64(t.Attempt) != parseInteger(row[3]) || specFingerprint(t.Request, t.Work) != t.SpecSHA {
			panic("durable task metadata mismatch")
		}
		if t.Request.ID != t.ID || t.Work.Mode != "ref" || !under(s.root, t.Work.Output) || t.Attempt < 0 || t.Attempt > maxTaskAttempts {
			panic("invalid recovered task")
		}
		key := strings.ToLower(filepath.Clean(t.Work.Output))
		if _, exists := s.outputs[key]; exists {
			panic("duplicate recovered output owner")
		}
		s.tasks[t.ID] = &t
		s.outputs[key] = t.ID
	}
	publications := map[string]Obj{}
	for _, row := range s.db.textRows("SELECT task_id,path,sha,bytes,rows,attempt FROM task_publications", 6) {
		t, ok := s.tasks[row[0]]
		if !ok || t.Work.Output != row[1] || int64(t.Attempt) != parseInteger(row[5]) {
			panic("publication has no matching durable task")
		}
		expected := Obj{Path: row[1], SHA: row[2], Bytes: parseInteger(row[3]), Rows: parseInteger(row[4])}
		actual, e := inspectCSV(expected.Path)
		if e != nil || !equalObject(actual, expected) {
			panic("committed output unavailable or corrupt; refuse automatic overwrite")
		}
		publications[t.ID] = actual
	}
	intents := map[string]publicationIntent{}
	for _, row := range s.db.textRows("SELECT task_id,final_path,intent_json FROM publication_intents", 3) {
		var intent publicationIntent
		must(json.Unmarshal([]byte(row[2]), &intent))
		t, ok := s.tasks[row[0]]
		if !ok || intent.TaskID != t.ID || intent.Final != row[1] || intent.Final != t.Work.Output || intent.SpecSHA != t.SpecSHA || intent.Attempt != t.Attempt || intent.Stage != filepath.Join(s.attemptDir(t), "output.part.csv") {
			panic("publication intent metadata mismatch")
		}
		intents[t.ID] = intent
	}
	var desired []control.Request
	for _, t := range s.tasks {
		s.cleanRecoveredAttempts(t)
		if output, ok := publications[t.ID]; ok {
			t.State = "SUCCEEDED"
			t.Error = ""
			t.Output = &output
			s.save(t)
			s.db.exec("DELETE FROM publication_intents WHERE task_id=?", t.ID)
			s.discardStages(t)
			event("task_committed_reconciled", map[string]any{"id": t.ID, "epoch": s.epoch, "attempt": t.Attempt})
			continue
		}
		if t.State == "SUCCEEDED" {
			panic("successful task missing committed publication")
		}
		if intent, ok := intents[t.ID]; ok {
			if _, e := os.Stat(intent.Final); e == nil {
				actual, err := inspectCSV(intent.Final)
				if err != nil || !equalObject(actual, intent.Output) {
					s.quarantineFinal(t, "uncommitted output does not match durable intent")
				}
			} else if !os.IsNotExist(e) {
				panic(e)
			}
			if e := s.finishIntent(t, intent); e == nil {
				s.discardStages(t)
				event("task_publication_recovered", map[string]any{"id": t.ID, "epoch": s.epoch, "attempt": t.Attempt})
				continue
			}
			// Missing staging and absent final cannot be adopted; keep the frozen input spec.
			s.db.exec("DELETE FROM publication_intents WHERE task_id=?", t.ID)
			t.State = "RETRY_WAIT"
			t.Output = nil
			t.Error = "interrupted publication has no intact output"
			s.save(t)
		} else if t.State != "FAILED" {
			if _, e := os.Stat(t.Work.Output); e == nil {
				panic("final output exists without durable publication intent")
			} else if !os.IsNotExist(e) {
				panic(e)
			}
			if output, ok := s.completion(t); ok {
				if e := s.checkMetric(t, s.attemptDir(t), output); e != nil {
					t.State = "FAILED"
					t.Error = "metric check: " + e.Error()
					s.save(t)
					s.discardStages(t)
					continue
				}
				must(s.publish(t, output))
				s.discardStages(t)
				event("task_completion_recovered", map[string]any{"id": t.ID, "epoch": s.epoch, "attempt": t.Attempt})
				continue
			}
		}
		s.discardStages(t)
		if t.State == "FAILED" {
			continue
		}
		if t.DeadlineUTC == 0 || time.Now().UnixNano() >= t.DeadlineUTC || t.Attempt >= maxTaskAttempts {
			t.State = "FAILED"
			t.Error = "persistent attempt/deadline limit exhausted"
			s.save(t)
			continue
		}
		if e := inputIntegrity(t.Work.Inputs); e != nil {
			t.State = "FAILED"
			t.Error = e.Error()
			s.save(t)
			continue
		}
		t.State = "RETRY_WAIT"
		t.Error = "controller restart; old execution fenced"
		t.resumed = true
		s.save(t)
		s.resume = append(s.resume, t)
		desired = append(desired, t.Request)
	}
	must(s.c.Reconcile(desired))
	event("controller_reconciled", map[string]any{"epoch": s.epoch, "tasks": len(s.tasks), "pending": len(desired), "previous_tree_fenced": true})
}
func (s *taskService) resumeAll() {
	for _, t := range s.resume {
		go s.execute(t)
	}
}

// Disabled in normal deployments. The harness kills the real controller at each
// checkpoint; the controller never simulates success or edits a test outcome.
func (s *taskService) checkpoint(point, id string) {
	if os.Getenv("VERDANDI_TEST_FAULTS") != "1" {
		return
	}
	s.faultMu.Lock()
	hit := s.faultPoint == point && s.faultTask == id
	s.faultMu.Unlock()
	if hit {
		event("controller_checkpoint", map[string]any{"point": point, "id": id, "epoch": s.epoch})
		for {
			time.Sleep(time.Second)
		}
	}
}
func (s *taskService) armCheckpoint(w http.ResponseWriter, r *http.Request) {
	if os.Getenv("VERDANDI_TEST_FAULTS") != "1" {
		http.NotFound(w, r)
		return
	}
	var q struct {
		Point string `json:"point"`
		ID    string `json:"id"`
	}
	if r.Method != "POST" || json.NewDecoder(r.Body).Decode(&q) != nil {
		http.Error(w, "invalid test checkpoint", 400)
		return
	}
	s.faultMu.Lock()
	s.faultPoint = q.Point
	s.faultTask = q.ID
	s.faultMu.Unlock()
	json.NewEncoder(w).Encode(map[string]bool{"armed": true})
}
