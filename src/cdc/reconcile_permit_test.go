package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestGateRequiresBudget(t *testing.T) {
	t.Setenv("VERDANDI_CONTROL_URL", "")
	t.Setenv("VERDANDI_ALLOW_UNBUDGETED", "")
	if _, e := newSourceGate(reconcileConfig{}, paced(&countingSource{}, 0), "r"); e == nil {
		t.Fatal("reconciler started without any budget")
	}
	t.Setenv("VERDANDI_ALLOW_UNBUDGETED", "1")
	if _, e := newSourceGate(reconcileConfig{}, paced(&countingSource{}, 0), "r"); e != nil {
		t.Fatal("explicit unbudgeted run refused", e)
	}
	t.Setenv("VERDANDI_ALLOW_UNBUDGETED", "")
	g, e := newSourceGate(reconcileConfig{rate: 3000}, paced(&countingSource{}, 0), "r")
	if e != nil {
		t.Fatal(e)
	}
	g.wait()
	if g.pace.rate != 3000 {
		t.Fatal("local budget not set", g.pace.rate)
	}
}

// The controller's answer decides; the local rate only caps it; refusals wait without reading.
func TestGateWaitsAndTakesGrantedRate(t *testing.T) {
	answers := []permitAnswer{{Reason: "SOURCE_READ_BUSY"}, {Reason: "SOURCE_READ_BUSY"}, {Reason: "CAPTURE_GAP"},
		{Allowed: true, Reason: "GRANTED", Rate: 5000}}
	asked := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var q map[string]string
		json.NewDecoder(r.Body).Decode(&q)
		if r.URL.Path != "/source-permit" || q["holder"] != "reconciler-s" {
			t.Errorf("unexpected request %s %v", r.URL.Path, q)
		}
		json.NewEncoder(w).Encode(answers[asked])
		asked++
	}))
	defer srv.Close()
	t.Setenv("VERDANDI_CONTROL_URL", srv.URL)
	pace := paced(&countingSource{}, 0)
	g, e := newSourceGate(reconcileConfig{rate: 3000}, pace, "reconciler-s")
	if e != nil {
		t.Fatal(e)
	}
	var slept []time.Duration
	g.sleep = func(d time.Duration) { slept = append(slept, d) }
	g.wait()
	if asked != 4 || len(slept) != 3 || pace.rate != 3000 {
		t.Fatalf("asked %d slept %v rate %v", asked, slept, pace.rate)
	}
	answers = append(answers, permitAnswer{Allowed: true, Rate: 1000})
	g.wait()
	if pace.rate != 1000 {
		t.Fatal("lower granted rate not taken", pace.rate)
	}
}

func TestGateTreatsUnreachableControllerAsRefusal(t *testing.T) {
	t.Setenv("VERDANDI_CONTROL_URL", "http://127.0.0.1:1")
	g, e := newSourceGate(reconcileConfig{}, paced(&countingSource{}, 0), "r")
	if e != nil {
		t.Fatal(e)
	}
	if a := g.ask(); a.Allowed || a.Reason != "CONTROLLER_UNREACHABLE" {
		t.Fatal(a)
	}
}
