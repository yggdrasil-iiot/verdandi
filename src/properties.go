package main

import (
	"fmt"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// propLine is one logical line of a properties text as java.util.Properties.load reads it: the physical lines it
// spans (text[start:end], line ends included) and its key and value, unescaped.
type propLine struct {
	start, end int
	key, value string
}

// javaProperties reads text as java.util.Properties.load reads the collector's configuration (Main.java:
// Files.newBufferedReader, strict UTF-8, then Properties.load): comment lines (# or ! first, also right after a
// continuation that added nothing), continuation lines (an odd number of trailing backslashes; the next line's leading
// spaces, tabs and form feeds dropped), lines ending only at CR, LF or CRLF, the key ending at the first unescaped '=',
// ':', space, tab or form feed, escapes (\t \n \r \f \uXXXX, a backslash before any other character), an escaped UTF-16
// surrogate pair as one character, and the last value of a key winning. A text that ends right after a continuation
// (an odd trailing backslash, or one followed only by LF or a lone CR, not CRLF) gives the logical line read so far,
// even an empty one (an empty key), as Properties.load does. It is the parser of experiments/vslice/preflight.py
// (java_properties), compared with Java there on 22,030 texts.
//
// Not UTF-8, a malformed \uXXXX (Properties.load throws IllegalArgumentException) and an escaped surrogate that is not
// part of a pair (a Java string keeps it, a Go string cannot) are errors: a reader that would not see what the
// collector sees refuses the text instead.
func javaProperties(text []byte) (map[string]string, []propLine, error) {
	if !utf8.Valid(text) {
		return nil, nil, fmt.Errorf("not UTF-8")
	}
	s := string(text)
	type piece struct {
		raw        string
		start, end int // end after the line end
		term       string
	}
	var ps []piece
	for i := 0; ; {
		j := strings.IndexAny(s[i:], "\r\n")
		if j < 0 {
			ps = append(ps, piece{s[i:], i, len(s), ""})
			break
		}
		j += i
		t := 1
		if s[j] == '\r' && j+1 < len(s) && s[j+1] == '\n' {
			t = 2
		}
		ps = append(ps, piece{s[i:j], i, j + t, s[j : j+t]})
		i = j + t
	}
	type logical struct {
		start, end int
		text       string
	}
	var lines []logical
	var cur *string
	curStart := 0
	for k, p := range ps {
		if k == len(ps)-1 && p.raw == "" && k > 0 && cur != nil && *cur == "" {
			if ps[k-1].term != "\r\n" { // the text ended right after a continuation line end
				lines = append(lines, logical{curStart, len(s), ""})
			}
			cur = nil
			break
		}
		line := strings.TrimLeft(p.raw, " \t\f")
		if (cur == nil || *cur == "") && (line == "" || line[0] == '#' || line[0] == '!') {
			cur = nil
			continue
		}
		trail := len(line) - len(strings.TrimRight(line, `\`))
		cont := trail%2 == 1
		if cont {
			line = line[:len(line)-1]
		}
		if cur == nil {
			v := line
			cur, curStart = &v, p.start
		} else {
			*cur += line
		}
		if !cont {
			lines = append(lines, logical{curStart, p.end, *cur})
			cur = nil
		}
	}
	if cur != nil {
		lines = append(lines, logical{curStart, len(s), *cur})
	}
	props, out := map[string]string{}, make([]propLine, 0, len(lines))
	for _, l := range lines {
		i := 0
		for i < len(l.text) {
			c := l.text[i]
			if c == '\\' {
				i += 2
				continue
			}
			if strings.IndexByte("=: \t\f", c) >= 0 {
				break
			}
			i++
		}
		if i > len(l.text) {
			i = len(l.text)
		}
		rest := strings.TrimLeft(l.text[i:], " \t\f")
		if rest != "" && (rest[0] == '=' || rest[0] == ':') {
			rest = strings.TrimLeft(rest[1:], " \t\f")
		}
		key, e := javaUnescape(l.text[:i])
		if e != nil {
			return nil, nil, e
		}
		value, e := javaUnescape(rest)
		if e != nil {
			return nil, nil, e
		}
		props[key] = value
		out = append(out, propLine{l.start, l.end, key, value})
	}
	return props, out, nil
}

func javaUnescape(x string) (string, error) {
	var u []uint16
	for i := 0; i < len(x); {
		if x[i] == '\\' && i+1 < len(x) {
			switch n := x[i+1]; n {
			case 'u':
				var v uint16
				if i+6 > len(x) {
					return "", fmt.Errorf("malformed \\uxxxx encoding %q", x[i:])
				}
				for _, h := range []byte(x[i+2 : i+6]) {
					d := strings.IndexByte("0123456789abcdefABCDEF", h)
					if d < 0 {
						return "", fmt.Errorf("malformed \\uxxxx encoding %q", x[i:i+6])
					}
					if d > 15 {
						d -= 6
					}
					v = v<<4 | uint16(d)
				}
				u = append(u, v)
				i += 6
			case 't', 'n', 'r', 'f':
				u = append(u, uint16(map[byte]byte{'t': '\t', 'n': '\n', 'r': '\r', 'f': '\f'}[n]))
				i += 2
			default:
				r, w := utf8.DecodeRuneInString(x[i+1:])
				u = utf16.AppendRune(u, r)
				i += 1 + w
			}
			continue
		}
		r, w := utf8.DecodeRuneInString(x[i:])
		u = utf16.AppendRune(u, r)
		i += w
	}
	for k := 0; k < len(u); k++ {
		switch {
		case utf16.IsSurrogate(rune(u[k])) && u[k] < 0xdc00 && k+1 < len(u) && u[k+1] >= 0xdc00 && u[k+1] <= 0xdfff:
			k++
		case utf16.IsSurrogate(rune(u[k])):
			return "", fmt.Errorf("an escaped UTF-16 surrogate that is not part of a pair")
		}
	}
	return string(utf16.Decode(u)), nil
}

// javaSplitComma is String.split("\\s*,\\s*") of Java (\s: space, \t, \n, \x0B, \f, \r): trailing empty strings
// dropped, a leading empty string kept, the whole string when there is no comma.
func javaSplitComma(v string) []string {
	ws := " \t\n\x0b\f\r"
	var parts []string
	last := 0
	for i := 0; i < len(v); i++ {
		if v[i] != ',' {
			continue
		}
		a := i
		for a > last && strings.IndexByte(ws, v[a-1]) >= 0 {
			a--
		}
		b := i + 1
		for b < len(v) && strings.IndexByte(ws, v[b]) >= 0 {
			b++
		}
		parts = append(parts, v[last:a])
		last, i = b, b-1
	}
	parts = append(parts, v[last:])
	for len(parts) > 1 && parts[len(parts)-1] == "" {
		parts = parts[:len(parts)-1]
	}
	if len(parts) == 1 && parts[0] == "" && strings.Contains(v, ",") {
		return nil
	}
	return parts
}
