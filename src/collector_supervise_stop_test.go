package main

import "testing"

func TestCollectorStopReason(t *testing.T) {
	if r, m := collectorStopReason(collectorOutOfMemory); r != "out_of_memory" || m == "" {
		t.Errorf("out of memory: %q %q", r, m)
	}
	for _, c := range []int{0, 1, 2, collectorRestart, collectorPermitLost, 77} {
		if r, _ := collectorStopReason(c); r != "" {
			t.Errorf("exit %d named %q", c, r)
		}
	}
	if collectorOutOfMemory == collectorRestart || collectorOutOfMemory == collectorPermitLost || collectorOutOfMemory == 77 {
		t.Error("exit codes collide")
	}
}
