package main

import (
	"bufio"
	"verdandifanout/internal/control"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

type comboPlan struct {
	Version                   int
	Raw                       string
	Inputs                    map[string]Obj
	Rows, Compactions, Rounds int
	Fault                     string
}

func combo(root, raw, fault string) {
	root, _ = filepath.Abs(root)
	must(os.MkdirAll(root, 0755))
	startController(root)
	path := filepath.Join(root, "combo-plan.json")
	var p comboPlan
	if _, e := os.Stat(path); os.IsNotExist(e) {
		p = comboPlan{Version: 1, Raw: raw, Rows: 60000, Compactions: 3, Rounds: 6, Fault: fault}
		readjs(filepath.Join(raw, "capture.json"), &p.Inputs)
		for _, v := range []struct {
			key   string
			value *int
		}{{"VERDANDI_ROWS", &p.Rows}, {"VERDANDI_COMPACTIONS", &p.Compactions}, {"VERDANDI_DAG_ROUNDS", &p.Rounds}} {
			if x := os.Getenv(v.key); x != "" {
				n, e := strconv.Atoi(x)
				must(e)
				if n < 0 {
					panic("negative combo work")
				}
				*v.value = n
			}
		}
		if os.Getenv("VERDANDI_NO_COMPUTE") == "1" {
			p.Rounds = 0
		}
		js(path, p)
	} else {
		readjs(path, &p)
		if p.Version != 1 {
			panic("unsupported combo plan")
		}
	}
	bg := filepath.Join(root, "background")
	must(os.MkdirAll(bg, 0755))
	for k, v := range map[string]string{"VERDANDI_COMBO": "1", "VERDANDI_OUT": bg, "VERDANDI_ROWS": strconv.Itoa(p.Rows), "VERDANDI_COMPACTIONS": strconv.Itoa(p.Compactions), "VERDANDI_INPUT": p.Inputs["B"].Path, "VERDANDI_INPUT_SHA": p.Inputs["B"].SHA, "VERDANDI_INPUT_BYTES": strconv.FormatInt(p.Inputs["B"].Bytes, 10)} {
		must(os.Setenv(k, v))
	}
	cmd := exec.Command(filepath.Join(filepath.Dir(os.Args[0]), "verdandi-bg.exe"), "4")
	pipe, e := cmd.StdoutPipe()
	must(e)
	cmd.Stderr = os.Stderr
	j := startJob(cmd, 384)
	defer func() {
		if j != 0 {
			closeJob(j)
		}
	}()
	ready, complete := make(chan struct{}), make(chan struct{})
	log, e := os.OpenFile(filepath.Join(root, "background-events.jsonl"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0644)
	must(e)
	defer log.Close()
	scanned := make(chan struct{})
	go func() {
		defer close(scanned)
		sc := bufio.NewScanner(pipe)
		sc.Buffer(make([]byte, 65536), 4<<20)
		for sc.Scan() {
			_, e := log.Write(append(append([]byte{}, sc.Bytes()...), '\n'))
			must(e)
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
		if e := sc.Err(); e != nil {
			event("background_pipe_closed", map[string]any{"error": e.Error()})
		}
	}()
	exited := make(chan error, 1)
	go func() { exited <- cmd.Wait() }()
	select {
	case <-ready:
	case e := <-exited:
		panic(fmt.Sprintf("background startup: %v", e))
	}
	for i := 1; i <= p.Rounds; i++ {
		objects := map[string]Obj{}
		for k, v := range p.Inputs {
			objects[k] = v
		}
		objects["B"] = Obj{Path: filepath.Join(bg, "sealed-file.csv"), SHA: p.Inputs["B"].SHA, Bytes: p.Inputs["B"].Bytes, Rows: p.Inputs["B"].Rows}
		var roundMu sync.Mutex
		var roundWG sync.WaitGroup
		execute := func(t Task) {
			defer roundWG.Done()
			id := fmt.Sprintf("round-%02d-%s", i, t.Name)
			dir := filepath.Join(root, id)
			must(os.MkdirAll(dir, 0755))
			w := Work{Mode: "ref", Name: t.Name, SQL: t.Expr, Output: filepath.Join(dir, "output.csv")}
			if i == 1 {
				w.Fault = p.Fault
			}
			roundMu.Lock()
			for _, name := range t.Inputs {
				w.Inputs = append(w.Inputs, objects[name])
			}
			roundMu.Unlock()
			file := filepath.Join(dir, "work.json")
			js(file, w)
			q := externalSubmission{Request: control.Request{ID: id, Role: "compute", Resources: control.Resources{MemoryMiB: 192, CPUMilli: 400, SpillMiB: 2048, Slots: 1}}, WorkFile: file}
			until := time.Now().Add(420 * time.Second)
			for {
				var d control.Decision
				must(controlCall("/submit", q, &d))
				if d.Outcome == "ADMITTED" {
					break
				}
				if time.Now().After(until) {
					panic("combo admission deadline")
				}
				time.Sleep(250 * time.Millisecond)
			}
			for {
				response, e := http.Get(os.Getenv("VERDANDI_CONTROL_URL") + "/tasks?id=" + id)
				must(e)
				var state managedTask
				e = json.NewDecoder(response.Body).Decode(&state)
				response.Body.Close()
				must(e)
				if state.State == "FAILED" {
					panic(state.Error)
				}
				if state.State == "SUCCEEDED" {
					roundMu.Lock()
					objects[t.Name] = *state.Output
					roundMu.Unlock()
					break
				}
				select {
				case e := <-exited:
					panic(fmt.Sprintf("background failed: %v", e))
				default:
				}
				time.Sleep(100 * time.Millisecond)
			}
		}
		for index, t := range plan() {
			if index == 4 {
				roundWG.Wait()
			}
			roundWG.Add(1)
			go execute(t)
		}
		roundWG.Wait()
		js(filepath.Join(root, fmt.Sprintf("round-%02d-outputs.json", i)), objects)
		event("dag_done", map[string]any{"round": i})
	}
	select {
	case <-complete:
	case e := <-exited:
		panic(fmt.Sprintf("background failed: %v", e))
	}
	must(cmd.Process.Kill())
	<-exited
	<-scanned
	closeJob(j)
	j = 0
	var status map[string]any
	for i := 0; i < 50; i++ {
		r, e := http.Get(os.Getenv("VERDANDI_CONTROL_URL") + "/status")
		must(e)
		must(json.NewDecoder(r.Body).Decode(&status))
		r.Body.Close()
		if len(status["active"].(map[string]any)) == 0 {
			break
		}
		time.Sleep(100 * time.Millisecond)
	}
	event("done", map[string]any{"rounds": p.Rounds, "background_done": true, "status": status})
}
