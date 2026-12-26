package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// A semantic pin names, by digest, the approved meaning of one cut column: a Bifrost mapping release and the
// field of a record-mapping inside it. Meaning is written in Tyr and approved by Bifrost; Verdandi keeps the pin
// with the snapshot and re-checks it from the published bytes alone. No Bifrost or Tyr code is used.
//
// The release chain is three raw-byte SHA-256 links: heads/<stream>.json names the release and the digest of
// its release.json; release.json lists every payload file with its digest; the record-mapping payload holds
// resultSchema.fields[]. A pin whose release is no longer the stream's head is kept and reported as not
// current: the head says which release is in force, not whether an older meaning was wrong. Whether the head
// itself may be believed is head freshness (head_freshness.go); when it may not, currency is unknown.
//
//	verify-pins <manifest.json> <bifrost-mappings-dir> [--head-trust <file>] [--trusted-heads <file> [--advance]]

const pinDigestRule = "raw-bytes-sha256"

type semanticPin struct {
	Table      string `json:"table"`
	Column     string `json:"column"`
	StreamID   string `json:"stream_id"`
	ReleaseID  string `json:"release_id"`
	Version    string `json:"version"`
	ReleaseSHA string `json:"release_sha256"`
	File       string `json:"file"`
	FileSHA    string `json:"file_sha256"`
	FieldID    string `json:"field_id"`
	DigestRule string `json:"digest_rule"`
}

// pinField is the approved field as the record-mapping states it; unit and value type are copied, not read.
type pinField struct {
	FieldID    string  `json:"fieldId"`
	Name       string  `json:"name"`
	ValueType  string  `json:"valueType"`
	Unit       pinUnit `json:"unit"`
	InputStage string  `json:"inputStage"`
}

// pinUnit is the record-mapping's unit: known with a code, not-applicable, or unknown.
type pinUnit struct {
	Status string `json:"status"`
	Code   string `json:"code,omitempty"`
}

type pinResult struct {
	Field   pinField
	Current string // current, not_current, or unknown when the head cannot be believed
	Head    headStatus
}

const (
	pinCurrent    = "current"
	pinNotCurrent = "not_current"
	pinUnknown    = "unknown"
)

func rawSHA(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }

// checkPinColumns refuses pins that do not name a table and column of the cut spec, so a pin can only ever
// describe data the snapshot holds.
func checkPinColumns(spec cutSpec) error {
	cols := map[string]map[string]bool{}
	for _, t := range spec.Tables {
		cols[t.Name] = map[string]bool{}
		for _, c := range t.Columns {
			cols[t.Name][c] = true
		}
	}
	seen := map[string]bool{}
	for _, p := range spec.SemanticPins {
		if p.DigestRule != pinDigestRule {
			return fmt.Errorf("pin %s.%s: digest rule %q, want %q", p.Table, p.Column, p.DigestRule, pinDigestRule)
		}
		if !cols[p.Table][p.Column] {
			return fmt.Errorf("pin %s.%s: not a column of the cut spec", p.Table, p.Column)
		}
		if seen[p.Table+"\x00"+p.Column] {
			return fmt.Errorf("pin %s.%s: column pinned twice", p.Table, p.Column)
		}
		seen[p.Table+"\x00"+p.Column] = true
	}
	return nil
}

// verifySemanticPin re-reads the published release under root (a Bifrost registry's mappings directory) and
// checks every link of the pin, with no head trust and no floors. Any mismatch is an error; a moved head is not.
func verifySemanticPin(p semanticPin, root string) (pinResult, error) {
	return verifySemanticPinWith(p, root, newHeadVerifier(nil))
}

// releasedFile follows a release's links down to one payload file: release.json must have releaseSHA and name the
// release and stream, list file with fileSHA, and the file must have that digest. It returns the file's bytes and
// every file release.json lists, with its digest.
func releasedFile(root, streamID, releaseID, version, releaseSHA, file, fileSHA string) ([]byte, map[string]string, error) {
	dir := filepath.Join(root, "releases", releaseID, version)
	rel, e := os.ReadFile(filepath.Join(dir, "release.json"))
	if e != nil {
		return nil, nil, fmt.Errorf("release %s %s: %w", releaseID, version, e)
	}
	if rawSHA(rel) != releaseSHA {
		return nil, nil, fmt.Errorf("release %s %s: release.json digest %s, pin %s", releaseID, version, rawSHA(rel), releaseSHA)
	}
	var release struct {
		Kind     string `json:"kind"`
		ID       string `json:"id"`
		Version  string `json:"version"`
		StreamID string `json:"streamId"`
		Files    []struct {
			Path   string `json:"path"`
			SHA256 string `json:"sha256"`
		} `json:"files"`
	}
	if e = json.Unmarshal(rel, &release); e != nil {
		return nil, nil, fmt.Errorf("release.json: %w", e)
	}
	if release.Kind != "mapping-release" || release.ID != releaseID || release.Version != version || release.StreamID != streamID {
		return nil, nil, fmt.Errorf("release.json names %s %s %s %s, pin names mapping-release %s %s %s",
			release.Kind, release.ID, release.Version, release.StreamID, releaseID, version, streamID)
	}
	files := map[string]string{}
	for _, f := range release.Files {
		files[f.Path] = f.SHA256
	}
	listed, ok := files[file]
	if !ok {
		return nil, nil, fmt.Errorf("%s: not a file of release %s %s", file, releaseID, version)
	}
	if listed != fileSHA {
		return nil, nil, fmt.Errorf("%s: release lists %s, pin %s", file, listed, fileSHA)
	}
	payload, e := os.ReadFile(filepath.Join(dir, filepath.FromSlash(file)))
	if e != nil {
		return nil, nil, fmt.Errorf("%s: %w", file, e)
	}
	if rawSHA(payload) != fileSHA {
		return nil, nil, fmt.Errorf("%s: digest %s, pin %s", file, rawSHA(payload), fileSHA)
	}
	return payload, files, nil
}

// releaseCurrency judges the stream's head with heads and says whether it names this release.
func releaseCurrency(root, streamID, releaseID, version, releaseSHA string, heads *headVerifier) (headStatus, string, error) {
	h, e := heads.check(root, streamID)
	if e != nil {
		return h, "", e
	}
	switch {
	case h.Reason != "":
		return h, pinUnknown, nil
	case h.Head.ID == releaseID && h.Head.Version == version && h.Head.SHA256 == releaseSHA:
		return h, pinCurrent, nil
	}
	return h, pinNotCurrent, nil
}

// verifySemanticPinWith checks the pin's links and judges the stream's head with heads.
func verifySemanticPinWith(p semanticPin, root string, heads *headVerifier) (pinResult, error) {
	var r pinResult
	if p.DigestRule != pinDigestRule {
		return r, fmt.Errorf("digest rule %q, want %q", p.DigestRule, pinDigestRule)
	}
	payload, _, e := releasedFile(root, p.StreamID, p.ReleaseID, p.Version, p.ReleaseSHA, p.File, p.FileSHA)
	if e != nil {
		return r, e
	}
	var mapping struct {
		Kind         string `json:"kind"`
		ResultSchema struct {
			Fields []pinField `json:"fields"`
		} `json:"resultSchema"`
	}
	if e = json.Unmarshal(payload, &mapping); e != nil {
		return r, fmt.Errorf("%s: %w", p.File, e)
	}
	if mapping.Kind != "record-mapping" {
		return r, fmt.Errorf("%s: kind %q, want record-mapping", p.File, mapping.Kind)
	}
	found := false
	for _, f := range mapping.ResultSchema.Fields {
		if f.FieldID == p.FieldID {
			r.Field, found = f, true
		}
	}
	if !found {
		return r, fmt.Errorf("%s: no result field %q", p.File, p.FieldID)
	}
	r.Head, r.Current, e = releaseCurrency(root, p.StreamID, p.ReleaseID, p.Version, p.ReleaseSHA, heads)
	return r, e
}

// verifyPins checks every pin a cut manifest carries against a Bifrost registry and reports each one. It exits
// non-zero when a pin does not hold; a pin that holds but is not current, or whose currency is unknown, is
// reported, not refused. The floors are the manifest's head observations and, when named, a trusted-heads
// file, which --advance raises to the signed heads that passed.
func verifyPins(manifestPath, root, trustPath, statePath string, advance bool) {
	var m cutManifest
	readjs(manifestPath, &m)
	heads := headVerifierFor(trustPath)
	if statePath != "" {
		state, e := readTrustedHeads(statePath)
		must(e)
		heads.addState(state)
	}
	heads = heads.withObservations(m.HeadObservations)
	failed := 0
	for _, p := range m.SemanticPins {
		r, e := verifySemanticPinWith(p, root, heads)
		detail := map[string]any{"snapshot": m.ID, "table": p.Table, "column": p.Column, "release": p.ReleaseID + " " + p.Version, "field": p.FieldID}
		if e != nil {
			failed++
			detail["error"] = e.Error()
			event("pin_invalid", detail)
			continue
		}
		if r.Current != pinUnknown {
			detail["current"] = r.Current == pinCurrent
		}
		detail["head_status"] = r.Current
		headDetail(detail, r.Head)
		detail["value_type"] = r.Field.ValueType
		detail["unit"] = r.Field.Unit
		event("pin_verified", detail)
	}
	if advance {
		if statePath == "" {
			panic("verify-pins: --advance needs --trusted-heads")
		}
		must(advanceTrustedHeads(statePath, heads.seen))
	}
	if failed > 0 {
		os.Exit(cutRefused)
	}
}
