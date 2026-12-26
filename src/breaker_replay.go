package main

import (
	"encoding/json"
	"fmt"
	"os"
	"sort"

	"verdandifanout/internal/control"
)

// breakerReplay runs the source-read breaker (internal/control/breaker.go) offline over p99 series:
//
//	verdandi-fanout breaker-replay SERIES.json OUT.json CALIBRATION_GROUP [TARGET]
//
// SERIES.json is {"series": [control.Series...]}. For each threshold quantile (0.95, 0.99) the breaker is
// calibrated on the series of CALIBRATION_GROUP to a baseline intervention of at most TARGET (default 0.03), then
// replayed on every group. Descriptive: the calibration group is replayed in-sample.
func breakerReplay(in, out, calib string, target float64) {
	raw, e := os.ReadFile(in)
	must(e)
	var f struct {
		Series []control.Series `json:"series"`
	}
	must(json.Unmarshal(raw, &f))
	groups := map[string][]control.Series{}
	for _, s := range f.Series {
		groups[s.Group] = append(groups[s.Group], s)
	}
	names := make([]string, 0, len(groups))
	for g := range groups {
		names = append(names, g)
	}
	sort.Strings(names)
	type row struct {
		Blocks int                  `json:"blocks"`
		Replay control.ReplayResult `json:"replay"`
		Share  map[string]float64   `json:"window_share"`
	}
	type cal struct {
		Config control.BreakerConfig `json:"config"`
		Groups map[string]row        `json:"groups"`
	}
	rep := map[string]any{"mode": "offline replay, descriptive, no verdict", "calibration_group": calib, "target": target}
	for _, tq := range []float64{.95, .99} {
		cfg := control.Calibrate(control.DefaultBreaker(), groups[calib], tq, target)
		c := cal{Config: cfg, Groups: map[string]row{}}
		for _, g := range names {
			sh := control.WindowShares(cfg, groups[g])
			sort.Float64s(sh)
			qs := map[string]float64{}
			for _, p := range []float64{.5, .9, .99} {
				if len(sh) > 0 {
					qs[fmt.Sprintf("q%g", p)] = sh[int(float64(len(sh)-1)*p)]
				}
			}
			c.Groups[g] = row{len(groups[g]), control.Replay(cfg, groups[g]), qs}
		}
		rep[fmt.Sprintf("T_q%g", tq)] = c
	}
	b, e := json.MarshalIndent(rep, "", " ")
	must(e)
	must(os.WriteFile(out, append(b, '\n'), 0o644))
	os.Stdout.Write(append(b, '\n'))
}
