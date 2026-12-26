//go:build linux

package main

import "golang.org/x/sys/unix"

// monoNow returns CLOCK_MONOTONIC in nanoseconds. On one kernel it is comparable across
// processes, so the load generator and the collector containers share a time base.
func monoNow() int64 {
	var ts unix.Timespec
	if err := unix.ClockGettime(unix.CLOCK_MONOTONIC, &ts); err != nil {
		panic(err)
	}
	return ts.Nano()
}
