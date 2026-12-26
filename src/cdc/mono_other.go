//go:build !linux

package main

import "time"

// monoNow falls back to wall-clock nanoseconds outside Linux. The protection test runs
// the collector in a Linux container; this keeps the Windows build working.
func monoNow() int64 { return time.Now().UnixNano() }
