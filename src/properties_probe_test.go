package main

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"unicode/utf16"
)

// TestPropsProbe is run by experiments/vslice/evidence/intake-config-properties-20261116/scripts/config-copy-compat.py
// (skipped otherwise): for every file listed in VERDANDI_PROPS_LIST it prints javaProperties in the form of
// scripts/KeysProbe.java of that bundle (keys in Java's String order; = ; \ and UTF-16 units outside U+0020-U+007E as
// \uXXXX, so equal forms mean equal key maps), writes intakeRewrite's text to <file>.intake with version 7 and the column S.T.C, and prints the keys that text must give (the base's with
// approval_version and columns replaced) or why it was refused, so Java can read both.
func TestPropsProbe(t *testing.T) {
	list := os.Getenv("VERDANDI_PROPS_LIST")
	if list == "" {
		t.Skip("VERDANDI_PROPS_LIST not set")
	}
	raw, e := os.ReadFile(list)
	if e != nil {
		t.Fatal(e)
	}
	out, e := os.Create(os.Getenv("VERDANDI_PROPS_OUT"))
	if e != nil {
		t.Fatal(e)
	}
	defer out.Close()
	for _, f := range strings.Fields(string(raw)) { // one path per line (the paths have no spaces)
		text, e := os.ReadFile(f)
		if e != nil {
			t.Fatal(e)
		}
		name := filepath.Base(f)
		props, _, e := javaProperties(text)
		fmt.Fprintf(out, "%s %s\n", name, probeShow(props, e))
		b, e := intakeRewrite(text, 7, []string{"S.T.C"})
		if e != nil {
			fmt.Fprintf(out, "%s.intake REFUSED %s\n", name, strings.ReplaceAll(e.Error(), "\n", " "))
			continue
		}
		if e := os.WriteFile(f+".intake", b, 0644); e != nil {
			t.Fatal(e)
		}
		props["approval_version"], props["columns"] = "7", "S.T.C"
		fmt.Fprintf(out, "%s.intake %s\n", name, probeShow(props, nil))
	}
}

func probeShow(props map[string]string, e error) string {
	if e != nil {
		if strings.HasPrefix(e.Error(), "malformed") {
			return "IllegalArgumentException"
		}
		return "REFUSED " + e.Error()
	}
	keys := make([]string, 0, len(props))
	for k := range props {
		keys = append(keys, k)
	}
	slices.SortFunc(keys, func(a, b string) int { return slices.Compare(utf16.Encode([]rune(a)), utf16.Encode([]rune(b))) })
	var s strings.Builder
	esc := func(v string) {
		for _, u := range utf16.Encode([]rune(v)) {
			if u < 0x20 || u > 0x7e || u == '=' || u == ';' || u == '\\' {
				fmt.Fprintf(&s, "\\u%04x", u)
			} else {
				s.WriteByte(byte(u))
			}
		}
	}
	for _, k := range keys {
		esc(k)
		s.WriteByte('=')
		esc(props[k])
		s.WriteByte(';')
	}
	return s.String()
}
