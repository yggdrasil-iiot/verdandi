package main

import (
	"fmt"
	"os"
	"os/exec"
	"time"

	"verdandifanout/internal/local"
)

// collectorSupervise runs the collector as collectorJob does, with the configuration of the catalog's latest
// approval version, and applies each newer version (docs/SOURCE-CHANGE-VISUALIZATION-DESIGN-20261028.md §4.5): it
// writes the configuration from base again (intakeConfig), stops the Job and starts the collector anew, which reads
// the tables whose approved columns changed again with a blocking snapshot and records the version in the sink.
// A hard stop is safe under the collector's sink contract (only committed work is acknowledged). The catalog is read
// every poll; a read that fails is retried at the next poll. When the collector ends by itself, collectorSupervise
// exits with its code (collectorOutOfMemory named in collector_supervise_stopped), except collectorRestart and
// collectorPermitLost, which start it again: a permit loss after
// permitLostDelay, a restart request after restartDelay of the restart requests that came in a row from short runs,
// so that a request the collector cannot finish (a stalled snapshot, a lost signal) does not spin.
//
//	collector-supervise <memory-mib> <catalog.sqlite> <base.properties> <config-out> <poll-seconds> <program> [args...]
func collectorSupervise(mem int, catalog, base, out string, poll time.Duration, args []string) {
	raw, e := os.ReadFile(base)
	must(e)
	restarts := 0 // collectorRestart exits in a row from runs shorter than restartQuietRun
start:
	for {
		db := schemaCatalog(catalog)
		a := latestApproval(db)
		db.close()
		if a == nil {
			panic("collector-supervise: no approval recorded")
		}
		b, n, e := intakeConfig(raw, a)
		must(e)
		must(os.WriteFile(out+".tmp", b, 0644))
		must(os.Rename(out+".tmp", out))
		event("schema_intake_config", map[string]any{"version": a.Version, "columns": n, "out": out})

		cmd := exec.Command(args[0], args[1:]...)
		cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
		cmd.Env = append(os.Environ(), "VERDANDI_INTAKE_CONFIG="+out)
		job := (local.Executor{}).Start(cmd, mem, false)
		started := time.Now()
		event("collector_job_started", map[string]any{"pid": cmd.Process.Pid, "memory_mib": mem, "approval_version": a.Version})
		done := make(chan error, 1)
		go func() { done <- cmd.Wait() }()
		newer := 0
		for newer == 0 {
			select {
			case err := <-done:
				peak := local.PeakJobMemoryMiB(job)
				(local.Executor{}).Close(job)
				code := 0
				if x, ok := err.(*exec.ExitError); ok {
					code = x.ExitCode()
				} else if err != nil {
					panic(fmt.Errorf("collector job: %w", err))
				}
				event("collector_job_exit", map[string]any{"exit": code, "peak_job_mib": peak, "memory_mib": mem})
				switch code {
				case collectorPermitLost: // the snapshot permit was refused too long; not a request, not counted
					event("collector_permit_lost", map[string]any{"delay_s": permitLostDelay.Seconds()})
					time.Sleep(permitLostDelay)
					continue start
				case collectorRestart:
					if time.Since(started) < restartQuietRun {
						restarts++
					} else {
						restarts = 0
					}
					d := restartDelay(restarts)
					event("collector_restart_backoff", map[string]any{"in_a_row": restarts, "delay_s": d.Seconds()})
					if restarts == restartLoopEvent {
						event("collector_restart_loop", map[string]any{"in_a_row": restarts})
					}
					time.Sleep(d)
					continue start
				}
				if reason, remedy := collectorStopReason(code); reason != "" {
					event("collector_supervise_stopped", map[string]any{"exit": code, "reason": reason, "remedy": remedy,
						"peak_job_mib": peak, "memory_mib": mem})
				}
				os.Exit(code)
			case <-time.After(poll):
				if v := approvalVersion(catalog); v > a.Version {
					newer = v
				}
			}
		}
		event("approval_changed", map[string]any{"from": a.Version, "to": newer})
		peak := local.PeakJobMemoryMiB(job)
		(local.Executor{}).Close(job)
		<-done
		event("collector_job_stopped", map[string]any{"reason": "approval_changed", "peak_job_mib": peak, "memory_mib": mem})
	}
}

// approvalVersion is the catalog's latest approval version, or 0 when the catalog cannot be read now.
func approvalVersion(catalog string) (v int) {
	defer func() {
		if r := recover(); r != nil {
			event("approval_poll_error", map[string]any{"error": fmt.Sprint(r)})
			v = 0
		}
	}()
	db := schemaCatalog(catalog)
	defer db.close()
	if a := latestApproval(db); a != nil {
		v = a.Version
	}
	return v
}

// collectorRestart: the collector found an operator re-collection request (sink_resync_request) and asks to be
// started again, which reads the requested tables with a blocking snapshot.
const collectorRestart = 75

// collectorPermitLost: the controller refused the source-read permit for longer than the collector holds a snapshot
// transaction open (SourceBudget.PERMIT_LOST); the next start waits for the permit with no transaction open.
const collectorPermitLost = 76

// collectorOutOfMemory: the collector ran out of Java heap (Main.OUT_OF_MEMORY). Debezium holds a source transaction
// in the heap until its commit, so a start with the same heap meets the same transaction again: not started again.
const collectorOutOfMemory = 78

// collectorStopReason names the exits collector-supervise stops on that have a known cause, with what the operator
// can do; "" for the others (their collector_job_exit and the collector's own events tell).
func collectorStopReason(code int) (reason, remedy string) {
	if code == collectorOutOfMemory {
		return "out_of_memory", "raise the collector's Java heap (-Xmx) within its memory limit, or split the source transaction"
	}
	return "", ""
}

const (
	permitLostDelay  = 5 * time.Second
	restartQuietRun  = 15 * time.Minute // longer than the collector's default snapshot stall limit (600 s)
	restartLoopEvent = 5
	restartFirst     = 30 * time.Second
	restartMax       = 10 * time.Minute
)

// restartDelay is the wait before the next start after the k-th collectorRestart in a row from short runs: none after
// a long run (k 0), then 30 s doubling up to 10 min.
func restartDelay(k int) time.Duration {
	if k <= 0 {
		return 0
	}
	if k > 6 {
		return restartMax
	}
	d := restartFirst << (k - 1)
	if d > restartMax {
		return restartMax
	}
	return d
}
