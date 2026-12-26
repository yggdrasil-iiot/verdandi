package main

import (
	"testing"
	"time"
)

func TestRestartDelay(t *testing.T) {
	for k, want := range map[int]time.Duration{
		-1: 0, 0: 0,
		1: 30 * time.Second, 2: time.Minute, 3: 2 * time.Minute, 4: 4 * time.Minute, 5: 8 * time.Minute,
		6: 10 * time.Minute, 7: 10 * time.Minute, 100: 10 * time.Minute,
	} {
		if got := restartDelay(k); got != want {
			t.Errorf("restartDelay(%d) = %v, want %v", k, got, want)
		}
	}
	if restartQuietRun <= 600*time.Second {
		t.Errorf("restartQuietRun %v must exceed the collector's default snapshot stall limit", restartQuietRun)
	}
}
