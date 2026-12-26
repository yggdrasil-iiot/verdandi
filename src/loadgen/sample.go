package main

import (
	"bufio"
	"compress/gzip"
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

// The sampler records source and host state on a fixed period without touching the
// source containers: database statistics over persistent connections (one session per
// target, so no process is spawned inside the source), and container cgroup v1 files
// read from a read-only mount of the VM's /sys/fs/cgroup.

type sampleTarget struct {
	Name    string            `json:"name"`
	Driver  string            `json:"driver"`
	DSN     string            `json:"dsn"`
	Queries map[string]string `json:"queries"` // label -> SQL, every Period; every row is recorded
	Fast    map[string]string `json:"fast"`    // label -> SQL, every FastPeriod (wait-event snapshots)
}

type sampleConfig struct {
	Period     time.Duration     `json:"period"`
	FastPeriod time.Duration     `json:"fast_period"` // 0 = Period
	Targets    []sampleTarget    `json:"targets"`
	Containers map[string]string `json:"containers"` // name -> full container id
	// ContainersFile, when set, is re-read on every slow tick and merged over Containers, so
	// collector containers started and removed between conditions are followed.
	ContainersFile string        `json:"containers_file"`
	CgroupRoot     string        `json:"cgroup_root"`
	Out            string        `json:"out"`
	Duration       time.Duration `json:"duration"` // 0 = until SIGTERM
}

func queryRows(ctx context.Context, db *sql.DB, q string) ([]map[string]any, error) {
	rs, err := db.QueryContext(ctx, q)
	if err != nil {
		return nil, err
	}
	defer rs.Close()
	cols, err := rs.Columns()
	if err != nil {
		return nil, err
	}
	var out []map[string]any
	for rs.Next() {
		vals := make([]any, len(cols))
		ptrs := make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rs.Scan(ptrs...); err != nil {
			return nil, err
		}
		row := map[string]any{}
		for i, c := range cols {
			if b, ok := vals[i].([]byte); ok {
				row[c] = string(b)
			} else {
				row[c] = vals[i]
			}
		}
		out = append(out, row)
	}
	return out, rs.Err()
}

// readKV parses "key value" lines (memory.stat, cpu.stat, /proc/meminfo).
func readKV(path string) map[string]int64 {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	out := map[string]int64{}
	for _, line := range strings.Split(string(b), "\n") {
		f := strings.Fields(strings.TrimSuffix(line, " kB"))
		if len(f) >= 2 {
			var v int64
			fmt.Sscan(f[len(f)-1], &v)
			out[strings.TrimSuffix(f[0], ":")] = v
		}
	}
	return out
}

func readInt(path string) int64 {
	b, err := os.ReadFile(path)
	if err != nil {
		return -1
	}
	var v int64
	fmt.Sscan(strings.TrimSpace(string(b)), &v)
	return v
}

// readDiskstats returns the VM's whole-disk counters from /proc/diskstats (not namespaced).
// cgroup v1 blkio exposes no per-container I/O here, so device totals stand in (plan v2.1 P8).
func readDiskstats() []map[string]any {
	b, err := os.ReadFile("/proc/diskstats")
	if err != nil {
		return nil
	}
	var out []map[string]any
	for _, line := range strings.Split(string(b), "\n") {
		f := strings.Fields(line)
		if len(f) < 14 || !strings.HasPrefix(f[2], "sd") || strings.IndexAny(f[2][2:], "0123456789") >= 0 {
			continue // whole sd* disks only, no partitions or loop devices
		}
		v := make([]int64, 11)
		for i := range v {
			fmt.Sscan(f[3+i], &v[i])
		}
		out = append(out, map[string]any{"dev": f[2], "reads": v[0], "sectors_read": v[2], "read_ms": v[3],
			"writes": v[4], "sectors_written": v[6], "write_ms": v[7], "in_flight": v[8], "io_ms": v[9], "weighted_ms": v[10]})
	}
	return out
}

func runSampler(path string) {
	raw, err := os.ReadFile(path)
	must(err)
	cfg := sampleConfig{Period: 5 * time.Second, CgroupRoot: "/hostcg"}
	must(json.Unmarshal(raw, &cfg))
	if cfg.FastPeriod <= 0 || cfg.FastPeriod > cfg.Period {
		cfg.FastPeriod = cfg.Period
	}
	every := int(cfg.Period / cfg.FastPeriod)
	must(os.MkdirAll(cfg.Out, 0o755))
	dbs := map[string]*sql.DB{}
	for _, t := range cfg.Targets {
		db, err := sql.Open(t.Driver, t.DSN)
		must(err)
		db.SetMaxOpenConns(1) // one persistent session per target
		db.SetMaxIdleConns(1)
		db.SetConnMaxLifetime(0)
		dbs[t.Name] = db
	}
	f, err := os.Create(cfg.Out + "/samples.jsonl.gz")
	must(err)
	gz, _ := gzip.NewWriterLevel(f, gzip.BestSpeed)
	bw := bufio.NewWriterSize(gz, 1<<16)
	enc := json.NewEncoder(bw)
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, syscall.SIGINT)
	ticker := time.NewTicker(cfg.FastPeriod)
	defer ticker.Stop()
	var deadline <-chan time.Time
	if cfg.Duration > 0 {
		deadline = time.After(cfg.Duration)
	}
	tick := 0
	sample := func() {
		slow := tick%every == 0
		tick++
		rec := map[string]any{"mono_ns": mono(), "realtime_ns": time.Now().UnixNano(), "slow": slow}
		for _, t := range cfg.Targets {
			res := map[string]any{}
			qs := t.Fast
			if slow {
				qs = map[string]string{}
				for k, v := range t.Fast {
					qs[k] = v
				}
				for k, v := range t.Queries {
					qs[k] = v
				}
			}
			for label, q := range qs {
				limit := cfg.Period // slow-tier queries may use the whole slow period
				if _, fast := t.Fast[label]; fast {
					limit = cfg.FastPeriod
				}
				ctx, cancel := context.WithTimeout(context.Background(), limit)
				rows, err := queryRows(ctx, dbs[t.Name], q)
				cancel()
				if err != nil {
					res[label] = map[string]string{"error": err.Error()} // recorded, never zero-filled
				} else {
					res[label] = rows
				}
			}
			rec[t.Name] = res
		}
		if !slow {
			enc.Encode(rec)
			return
		}
		ids := map[string]string{}
		for k, v := range cfg.Containers {
			ids[k] = v
		}
		if cfg.ContainersFile != "" {
			if b, err := os.ReadFile(cfg.ContainersFile); err == nil {
				json.Unmarshal(b, &ids)
			}
		}
		cg := map[string]any{}
		for name, id := range ids {
			cg[name] = map[string]any{
				"memory_stat":      readKV(fmt.Sprintf("%s/memory/docker/%s/memory.stat", cfg.CgroupRoot, id)),
				"memory_usage":     readInt(fmt.Sprintf("%s/memory/docker/%s/memory.usage_in_bytes", cfg.CgroupRoot, id)),
				"memory_failcnt":   readInt(fmt.Sprintf("%s/memory/docker/%s/memory.failcnt", cfg.CgroupRoot, id)),
				"cpu_stat":         readKV(fmt.Sprintf("%s/cpu/docker/%s/cpu.stat", cfg.CgroupRoot, id)),
				"cpuacct_usage_ns": readInt(fmt.Sprintf("%s/cpuacct/docker/%s/cpuacct.usage", cfg.CgroupRoot, id)),
			}
		}
		rec["cgroups"] = cg
		rec["vm_diskstats"] = readDiskstats()
		rec["vm_meminfo"] = readKV("/proc/meminfo") // /proc/meminfo is VM-wide, not namespaced
		rec["vm_stat_cpu"] = strings.Fields(strings.SplitN(func() string { b, _ := os.ReadFile("/proc/stat"); return string(b) }(), "\n", 2)[0])
		enc.Encode(rec)
		bw.Flush()
		gz.Flush()
	}
	sample()
	for {
		select {
		case <-ticker.C:
			sample()
		case <-stop:
			bw.Flush()
			gz.Close()
			f.Close()
			return
		case <-deadline:
			bw.Flush()
			gz.Close()
			f.Close()
			return
		}
	}
}
