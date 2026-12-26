package main

import (
	"crypto/sha256"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
	"time"
)

func idleWorker() {
	t := time.Now()
	exe, _ := os.Executable()
	cmd := exec.Command(filepath.Join(filepath.Dir(exe), "duckdb.exe"), "-batch", ":memory:", "SELECT 1;")
	must(cmd.Run())
	event("idle_ready", map[string]any{"seconds": time.Since(t).Seconds()})
}
func startup() {
	exe, _ := os.Executable()
	var wg sync.WaitGroup
	slots := make(chan struct{}, 2)
	for i := 0; i < 15; i++ {
		wg.Add(1)
		slots <- struct{}{}
		go func() {
			defer wg.Done()
			defer func() { <-slots }()
			c := exec.Command(exe, "idle-worker")
			c.Stdout = os.Stdout
			c.Stderr = os.Stderr
			j := startJob(c, 192)
			must(c.Wait())
			closeJob(j)
		}()
	}
	wg.Wait()
	event("done", map[string]any{"startup_only": true})
}
func surrogate(kind, root string) {
	must(os.MkdirAll(root, 0755))
	deadline := time.Now().Add(93 * time.Second)
	var bytes int64
	if kind == "cpu" {
		b := make([]byte, 1024*1024)
		for time.Now().Before(deadline) {
			sha256.Sum256(b)
			bytes += int64(len(b))
		}
	}
	if kind == "disk" {
		input := os.Getenv("VERDANDI_INPUT")
		for i := 0; time.Now().Before(deadline); i++ {
			f, e := os.Open(input)
			must(e)
			p := filepath.Join(root, fmt.Sprintf("control-%d.part", i))
			g, e := os.Create(p)
			must(e)
			buf := make([]byte, 64*1024)
			for {
				t := time.Now()
				n, er := f.Read(buf)
				if n > 0 {
					_, e = g.Write(buf[:n])
					must(e)
					bytes += int64(n)
					due := time.Duration(float64(n) / float64(16*1024*1024) * float64(time.Second))
					if w := due - time.Since(t); w > 0 {
						time.Sleep(w)
					}
				}
				if er == io.EOF {
					break
				}
				must(er)
			}
			must(g.Sync())
			must(g.Close())
			must(f.Close())
			must(os.Remove(p))
		}
	}
	event("done", map[string]any{"kind": kind, "bytes": bytes})
}
