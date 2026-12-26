package main

import "testing"

func TestControlListenAddr(t *testing.T) {
	for in, want := range map[string]string{"": "127.0.0.1:58102", "127.0.0.1:58202": "127.0.0.1:58202", "[::1]:58202": "[::1]:58202", "127.0.0.2:1": "127.0.0.2:1"} {
		if got, e := controlListenAddr(in); e != nil || got != want {
			t.Fatalf("%q: %q %v", in, got, e)
		}
	}
	for _, in := range []string{"0.0.0.0:58102", "localhost:58102", "10.0.0.1:58102", ":58102", "127.0.0.1", "127.0.0.1:0", "127.0.0.1:70000", "127.0.0.1:x"} {
		if _, e := controlListenAddr(in); e == nil {
			t.Fatalf("%q accepted", in)
		}
	}
}
