package main

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

// dsnRef resolves a DSN given by reference (ledger I-30): "@<absolute path>" stands for the trimmed UTF-8 content
// of that file, so that a password need not appear on a command line or in an environment variable. Any other
// value is returned as it is. The reference must name an absolute path; the content is read once, not expanded
// again, and must not be empty. Errors name the path, never the content. The same function is in
// src/dsn_ref.go (verdandi-fanout) and Secrets.resolve in the collector.
func dsnRef(s string) (string, error) {
	if len(s) == 0 || s[0] != '@' {
		return s, nil
	}
	p := s[1:]
	if !filepath.IsAbs(p) {
		return "", fmt.Errorf("DSN reference %q: an absolute path is needed after @", p)
	}
	b, e := os.ReadFile(p)
	if e != nil {
		var pe *os.PathError
		if errors.As(e, &pe) {
			return "", fmt.Errorf("DSN reference %q: %v", p, pe.Err)
		}
		return "", fmt.Errorf("DSN reference %q: cannot read", p)
	}
	b = bytes.TrimPrefix(b, []byte("\xef\xbb\xbf"))
	v := string(bytes.TrimSpace(b))
	if v == "" {
		return "", fmt.Errorf("DSN reference %q: empty file", p)
	}
	return v, nil
}

// mustDSN is dsnRef for the command entry points: a failure stops the program.
func mustDSN(s string) string {
	v, e := dsnRef(s)
	must(e)
	return v
}
