package main

import (
	"context"
	"encoding/json"
	mrand "math/rand"
	"os"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

// MES load with a time profile and latency measurement (docs/DIRECTION-CORE-CLAIMS-20261112.md §5 step 4, the
// representative scenario). Open loop: a scheduler emits transactions at the phase's rate, a pool of connections
// executes them, and each latency is measured from the scheduled time, so a stalled source shows as latency (and
// as dropped requests once the queue is full), not as a lower rate.
//
//	mes-load <profile.json>
//
// Kinds: "write" is the MES transaction of mesWriter (with its mes_audit token), "read" an operator lookup by
// primary key (a lot and one of its inspections), "report" a periodic aggregate on its own connection.
// Output in the profile's out folder: latency.jsonl (one line per phase and kind per second) and summary.json
// (per phase and kind: count, dropped, failures, p50/p95/p99/p999/max in ms). Phase changes are printed as events.

type mesPhase struct {
	Name     string  `json:"name"`
	Seconds  float64 `json:"seconds"`
	Rate     float64 `json:"rate"`      // transactions per second (write + read)
	ReadFrac float64 `json:"read_frac"` // share of them that are lookups
}

type mesProfile struct {
	DSN       string     `json:"dsn"`
	Conns     int        `json:"conns"`
	MaxOps    int        `json:"max_ops"`
	Seed      int64      `json:"seed"`
	QueueCap  int        `json:"queue_cap"`
	TimeoutMS int        `json:"timeout_ms"`
	Phases    []mesPhase `json:"phases"`
	Repeat    int        `json:"repeat"` // the phase list is run this many times (0 or 1: once)
	Report    struct {
		EveryS float64 `json:"every_s"` // 0: no report
		SQL    string  `json:"sql"`
	} `json:"report"`
	Out string `json:"out"`
}

type mesReq struct {
	at    time.Time
	kind  string
	phase string
}

type mesStat struct {
	lat               []float64 // ms
	dropped, failures int
}

type mesKey struct {
	sec         int64 // 0 in the run's totals
	phase, kind string
}

type mesRecorder struct {
	mu   sync.Mutex
	all  map[mesKey]*mesStat // per phase and kind
	sec  map[mesKey]*mesStat // per second, phase and kind; flushed every second
	file *os.File
}

func (r *mesRecorder) add(phase, kind string, at time.Time, ms float64, failed, dropped bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, x := range []struct {
		m map[mesKey]*mesStat
		k mesKey
	}{{r.all, mesKey{0, phase, kind}}, {r.sec, mesKey{at.Unix(), phase, kind}}} {
		s := x.m[x.k]
		if s == nil {
			s = &mesStat{}
			x.m[x.k] = s
		}
		switch {
		case dropped:
			s.dropped++
		case failed:
			s.failures++
		default:
			s.lat = append(s.lat, ms)
		}
	}
}

func quantiles(xs []float64) map[string]any {
	if len(xs) == 0 {
		return map[string]any{"n": 0}
	}
	s := append([]float64(nil), xs...)
	sort.Float64s(s)
	q := func(p float64) float64 {
		i := int(p * float64(len(s)-1))
		return float64(int(s[i]*100)) / 100
	}
	return map[string]any{"n": len(s), "p50": q(.5), "p95": q(.95), "p99": q(.99), "p999": q(.999), "max": s[len(s)-1]}
}

// flush writes the seconds older than before to latency.jsonl.
func (r *mesRecorder) flush(before int64) {
	r.mu.Lock()
	defer r.mu.Unlock()
	keys := make([]mesKey, 0, len(r.sec))
	for k := range r.sec {
		if k.sec < before {
			keys = append(keys, k)
		}
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i].sec != keys[j].sec {
			return keys[i].sec < keys[j].sec
		}
		return keys[i].phase+keys[i].kind < keys[j].phase+keys[j].kind
	})
	for _, k := range keys {
		s := r.sec[k]
		line := quantiles(s.lat)
		line["t"], line["phase"], line["kind"], line["dropped"], line["failures"] = k.sec, k.phase, k.kind, s.dropped, s.failures
		b, _ := json.Marshal(line)
		r.file.Write(append(b, '\n'))
		delete(r.sec, k)
	}
}

func mesLoad(path string) {
	raw, e := os.ReadFile(path)
	must(e)
	var p mesProfile
	must(json.Unmarshal(raw, &p))
	if p.Conns <= 0 {
		p.Conns = 4
	}
	if p.MaxOps <= 0 {
		p.MaxOps = 5
	}
	if p.QueueCap <= 0 {
		p.QueueCap = 2000
	}
	if p.TimeoutMS <= 0 {
		p.TimeoutMS = 5000
	}
	if p.Repeat <= 0 {
		p.Repeat = 1
	}
	must(os.MkdirAll(p.Out, 0o755))
	f, e := os.Create(p.Out + "/latency.jsonl")
	must(e)
	defer f.Close()
	rec := &mesRecorder{all: map[mesKey]*mesStat{}, sec: map[mesKey]*mesStat{}, file: f}
	ctx := context.Background()

	db, e := openMesDB(ctx, p.DSN, p.Conns+1)
	must(e)
	defer db.close()
	var lots, insp, def atomic.Int64
	n, e := db.count(ctx, `SELECT count(*) FROM lot`)
	must(e)
	lots.Store(n)
	n, e = db.count(ctx, `SELECT COALESCE(MAX(insp_id),0) FROM inspection`)
	must(e)
	insp.Store(n)
	n, e = db.count(ctx, `SELECT COALESCE(MAX(defect_id),0) FROM defect`)
	must(e)
	def.Store(n)

	queue := make(chan mesReq, p.QueueCap)
	var wg sync.WaitGroup
	timeout := time.Duration(p.TimeoutMS) * time.Millisecond
	for w := 0; w < p.Conns; w++ {
		c, e := db.conn(ctx)
		must(e)
		rng := mrand.New(mrand.NewSource(p.Seed + int64(w)))
		wg.Add(1)
		go func() {
			defer wg.Done()
			defer func() { c.close() }()
			for q := range queue {
				tctx, cancel := context.WithDeadline(ctx, q.at.Add(timeout))
				var err error
				if q.kind == "read" {
					err = mesLookup(tctx, c, rng, lots.Load(), insp.Load())
				} else {
					err = mesTxn(tctx, c, rng, p.MaxOps, &lots, &insp, &def)
				}
				cancel()
				rec.add(q.phase, q.kind, q.at, float64(time.Since(q.at).Microseconds())/1000, err != nil, false)
				if err != nil && c.broken() {
					if nc, e := db.conn(ctx); e == nil {
						c = nc
					}
				}
			}
		}()
	}

	stop := make(chan struct{})
	var phaseName atomic.Value
	phaseName.Store("")
	if p.Report.EveryS > 0 && p.Report.SQL != "" {
		rc, e := db.conn(ctx)
		must(e)
		wg.Add(1)
		go func() {
			defer wg.Done()
			defer rc.close()
			every := time.Duration(p.Report.EveryS * float64(time.Second))
			next := time.Now().Add(every)
			for {
				select {
				case <-stop:
					return
				case <-time.After(time.Until(next)):
				}
				at := next
				next = next.Add(every)
				err := rc.report(ctx, p.Report.SQL)
				rec.add(phaseName.Load().(string), "report", at, float64(time.Since(at).Microseconds())/1000, err != nil, false)
			}
		}()
	}
	flushDone := make(chan struct{})
	go func() {
		t := time.NewTicker(time.Second)
		defer t.Stop()
		for {
			select {
			case <-flushDone:
				return
			case now := <-t.C:
				rec.flush(now.Unix() - 1)
			}
		}
	}()

	rng := mrand.New(mrand.NewSource(p.Seed - 1))
	for r := 0; r < p.Repeat; r++ {
		for _, ph := range p.Phases {
			phaseName.Store(ph.Name)
			event("mes_load_phase", map[string]any{"phase": ph.Name, "rate": ph.Rate, "seconds": ph.Seconds, "repeat": r})
			end := time.Now().Add(time.Duration(ph.Seconds * float64(time.Second)))
			interval := time.Duration(float64(time.Second) / ph.Rate)
			at := time.Now()
			for at.Before(end) {
				time.Sleep(time.Until(at))
				kind := "write"
				if rng.Float64() < ph.ReadFrac {
					kind = "read"
				}
				select {
				case queue <- mesReq{at: at, kind: kind, phase: ph.Name}:
				default:
					rec.add(ph.Name, kind, at, 0, false, true)
				}
				at = at.Add(interval)
			}
		}
	}
	close(stop)
	close(queue)
	wg.Wait()
	close(flushDone)
	rec.flush(time.Now().Unix() + 2)

	sum := map[string]any{}
	for k, s := range rec.all {
		q := quantiles(s.lat)
		q["dropped"], q["failures"] = s.dropped, s.failures
		sum[k.phase+"|"+k.kind] = q
	}
	b, _ := json.MarshalIndent(sum, "", " ")
	must(os.WriteFile(p.Out+"/summary.json", b, 0o644))
	event("mes_load_done", map[string]any{"summary": sum})
}

// mesTxn is one MES transaction of mesWriter's mix, with its mes_audit token.
func mesTxn(ctx context.Context, c mesConn, rng *mrand.Rand, maxOps int, lots, insp, def *atomic.Int64) error {
	q := c.statements()
	return c.txn(ctx, func(exec func(string, ...any) (int64, error)) error {
		changed := int64(0)
		for i, n := 0, 1+rng.Intn(maxOps); i < n; i++ {
			var sql string
			var args []any
			lot := lotID(1 + rng.Int63n(lots.Load()))
			switch x := rng.Intn(100); {
			case x < 10:
				sql, args = q.insLot, []any{lotID(lots.Add(1)), pick(rng, mesProducts), pick(rng, mesLines)}
			case x < 70:
				v, r := measure(rng)
				sql, args = q.insInsp, []any{insp.Add(1), lot, pick(rng, mesStations), v, r}
			case x < 80:
				sql, args = q.insDef, []any{def.Add(1), lot, pick(rng, mesStations), pick(rng, mesCodes), 1 + rng.Intn(5)}
			case x < 92:
				sql, args = q.updLot, []any{pick(rng, mesStates), lot}
			case x < 97:
				v, r := measure(rng)
				sql, args = q.updInsp, []any{v, r, 1 + rng.Int63n(insp.Load())}
			default:
				sql, args = q.delDef, []any{1 + rng.Int63n(def.Load())}
			}
			n, e := exec(sql, args...)
			if e != nil {
				return e
			}
			changed += n
		}
		_, e := exec(q.audit, token(), changed)
		return e
	})
}

// mesLookup is an operator's lookup at a station: one lot and one inspection by primary key.
func mesLookup(ctx context.Context, c mesConn, rng *mrand.Rand, lots, insp int64) error {
	q := c.statements()
	if e := c.lookup(ctx, q.selLot, lotID(1+rng.Int63n(lots))); e != nil {
		return e
	}
	return c.lookup(ctx, q.selInsp, 1+rng.Int63n(insp))
}
