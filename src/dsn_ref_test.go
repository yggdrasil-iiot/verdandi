package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestDSNRef(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) string {
		p := filepath.Join(dir, name)
		if e := os.WriteFile(p, []byte(body), 0600); e != nil {
			t.Fatal(e)
		}
		return p
	}
	plain := "postgres://u:secret@h:5432/d"
	if v, e := dsnRef(plain); e != nil || v != plain {
		t.Fatalf("plain value changed: %q %v", v, e)
	}
	if v, e := dsnRef("@" + write("a.dsn", "\xef\xbb\xbf  "+plain+"\r\n")); e != nil || v != plain {
		t.Fatalf("file value: %q %v", v, e)
	}
	// No second expansion: a file that holds another reference is returned as written.
	inner := "@" + write("b.dsn", plain)
	if v, e := dsnRef("@" + write("c.dsn", inner)); e != nil || v != inner {
		t.Fatalf("nested: %q %v", v, e)
	}
	for name, ref := range map[string]string{
		"relative": "@a.dsn",
		"missing":  "@" + filepath.Join(dir, "none.dsn"),
		"empty":    "@" + write("e.dsn", " \r\n"),
	} {
		if _, e := dsnRef(ref); e == nil {
			t.Fatalf("%s: no error", name)
		} else if strings.Contains(e.Error(), "secret") {
			t.Fatalf("%s: error shows the content: %v", name, e)
		}
	}
}
