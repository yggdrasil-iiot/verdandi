package main

import (
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// testdata/bifrost-signed-head holds bytes Bifrost itself wrote with `gates mapping publish --by ... --approved-by
// ...` (head version 1, kept as record-line.v1.dsse.json) and then `gates mapping sign-head` (version 2, in
// place), with the same record-mappings bundle as testdata/bifrost-release. trust/ is the operator's side: the
// two public keys Bifrost registered and a head trust file naming them for the stream.
const signedRoot = "testdata/bifrost-signed-head"

const signedRelease = "782135ffd3c1e8d7d629d1e4a1563d1f6f5fd133b846a6fd2fd8e9b625d70953"

func signedPin() semanticPin {
	p := pressurePin()
	p.ReleaseSHA = signedRelease
	return p
}

// atClock sets the verifier clock for one test.
func atClock(t *testing.T, at string) {
	now, e := time.Parse(time.RFC3339, at)
	if e != nil {
		t.Fatal(e)
	}
	headNow = func() time.Time { return now }
	t.Cleanup(func() { headNow = time.Now })
}

func copyTree(t *testing.T, src string) string {
	dst := t.TempDir()
	e := filepath.Walk(src, func(p string, info os.FileInfo, e error) error {
		if e != nil || info.IsDir() {
			return e
		}
		rel, _ := filepath.Rel(src, p)
		b, e := os.ReadFile(p)
		if e != nil {
			return e
		}
		must(os.MkdirAll(filepath.Join(dst, filepath.Dir(rel)), 0755))
		return os.WriteFile(filepath.Join(dst, rel), b, 0644)
	})
	if e != nil {
		t.Fatal(e)
	}
	return dst
}

// signedFixture copies the signed registry and returns its mappings directory and a verifier trusting it.
func signedFixture(t *testing.T) (string, *headVerifier) {
	root := copyTree(t, signedRoot)
	trust, e := loadHeadTrust(filepath.Join(root, "trust/head-trust.json"))
	if e != nil {
		t.Fatal(e)
	}
	return filepath.Join(root, "mappings"), newHeadVerifier(trust)
}

const envelopePath = "head-attestations/record-line.dsse.json"

func TestBifrostSignedHeadsVerify(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, heads := signedFixture(t)
	r, e := verifySemanticPinWith(signedPin(), root, heads)
	if e != nil || r.Current != pinCurrent || !r.Head.Signed || r.Head.Reason != "" || r.Head.Version != 2 || r.Head.Cause != "renew" ||
		r.Head.PublishedBy != "proposer" || r.Head.ApprovedBy != "approver" || r.Field.FieldID != "pressure" {
		t.Fatalf("v2: %+v, %v", r, e)
	}
	copyFile(t, filepath.Join(root, "../record-line.v1.dsse.json"), filepath.Join(root, envelopePath))
	_, heads = signedFixture(t)
	r, e = verifySemanticPinWith(signedPin(), root, heads)
	if e != nil || r.Current != pinCurrent || r.Head.Version != 1 || r.Head.Cause != "publish" {
		t.Fatalf("v1: %+v, %v", r, e)
	}
}

func TestUnsignedHeadIsJudgedAsBefore(t *testing.T) {
	r, e := verifySemanticPinWith(pressurePin(), releaseRoot, newHeadVerifier(nil))
	if e != nil || r.Current != pinCurrent || r.Head.Signed || r.Head.Reason != "" {
		t.Fatalf("got %+v, %v", r, e)
	}
	detail := map[string]any{}
	headDetail(detail, r.Head)
	if detail["head"] != "unsigned" {
		t.Fatalf("detail %v", detail)
	}
}

// A head that cannot be believed leaves the pin valid and its field readable; only currency is unknown.
func TestUnbelievableHeadMakesCurrencyUnknown(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	v2 := headObservation{2, ""}
	for name, c := range map[string]struct {
		change func(root string, heads *headVerifier) *headVerifier
		reason string
	}{
		"no trust file": {func(string, *headVerifier) *headVerifier { return newHeadVerifier(nil) }, "head-trust-missing"},
		"rolled back to v1": {func(root string, h *headVerifier) *headVerifier {
			copyFile(t, filepath.Join(root, "../record-line.v1.dsse.json"), filepath.Join(root, envelopePath))
			return h.withObservations(map[string]headObservation{"record-line": v2})
		}, "head-rollback"},
		"envelope removed after it was seen": {func(root string, h *headVerifier) *headVerifier {
			must(os.Remove(filepath.Join(root, envelopePath)))
			return h.withObservations(map[string]headObservation{"record-line": {1, ""}})
		}, "head-rollback"},
		// A fresh run root has no floor, but the trust file already says the stream is signed.
		"envelope removed, no floor": {func(root string, h *headVerifier) *headVerifier {
			must(os.Remove(filepath.Join(root, envelopePath)))
			return h
		}, "head-attestation-missing"},
		"another statement at the same version": {func(_ string, h *headVerifier) *headVerifier {
			return h.withObservations(map[string]headObservation{"record-line": {2, strings.Repeat("0", 64)}})
		}, "head-equivocation"},
		"publisher not trusted": {func(_ string, h *headVerifier) *headVerifier {
			h.trust.Streams["record-line"] = headAuthority{Publishers: []string{"someone"}, Approvers: []string{"approver"}}
			return h
		}, "head-authority"},
		"approver not trusted": {func(_ string, h *headVerifier) *headVerifier {
			h.trust.Streams["record-line"] = headAuthority{Publishers: []string{"proposer"}, Approvers: []string{"someone"}}
			return h
		}, "head-authority"},
		"roles swapped": {func(_ string, h *headVerifier) *headVerifier {
			h.trust.Streams["record-line"] = headAuthority{Publishers: []string{"approver"}, Approvers: []string{"proposer"}}
			return h
		}, "head-authority"},
		"stream not in the trust file": {func(_ string, h *headVerifier) *headVerifier {
			h.trust.Streams = map[string]headAuthority{"other-line": {[]string{"proposer"}, []string{"approver"}}}
			return h
		}, "head-authority"},
		"signature byte": {func(root string, h *headVerifier) *headVerifier {
			editEnvelope(t, root, func(env map[string]any) {
				s := env["signatures"].([]any)[0].(map[string]any)
				raw, _ := base64.StdEncoding.DecodeString(s["sig"].(string))
				raw[10] ^= 1
				s["sig"] = base64.StdEncoding.EncodeToString(raw)
			})
			return h
		}, "head-attestation-signature"},
		// The same statement re-serialized is not the bytes that were signed.
		"payload re-encoded": {func(root string, h *headVerifier) *headVerifier {
			editEnvelope(t, root, func(env map[string]any) {
				body, _ := base64.StdEncoding.DecodeString(env["payload"].(string))
				st, _ := decodeObject(body)
				again, _ := json.MarshalIndent(st, "", " ")
				env["payload"] = base64.StdEncoding.EncodeToString(again)
			})
			return h
		}, "head-attestation-signature"},
		"approver key not registered": {func(_ string, h *headVerifier) *headVerifier {
			delete(h.trust.keys, "approver")
			return h
		}, "head-attestation-signature"},
		"payload type": {func(root string, h *headVerifier) *headVerifier {
			editEnvelope(t, root, func(env map[string]any) { env["payloadType"] = "application/json" })
			return h
		}, "head-attestation-signature"},
		"expired": {func(_ string, h *headVerifier) *headVerifier {
			atClock(t, "2027-01-29T14:00:48Z")
			return h
		}, "head-expired"},
		"verifier clock a day behind": {func(_ string, h *headVerifier) *headVerifier {
			atClock(t, "2026-10-30T14:00:47Z")
			return h
		}, "head-clock-behind"},
	} {
		t.Run(name, func(t *testing.T) {
			root, heads := signedFixture(t)
			heads = c.change(root, heads)
			r, e := verifySemanticPinWith(signedPin(), root, heads)
			if e != nil || r.Current != pinUnknown || r.Head.Reason != c.reason || r.Field.FieldID != "pressure" {
				t.Fatalf("got %+v, %v", r, e)
			}
			if _, seen := heads.seen["record-line"]; seen {
				t.Fatal("a head that failed was kept for the state")
			}
		})
	}
}

func TestClockBoundaries(t *testing.T) {
	root, heads := signedFixture(t)
	for at, reason := range map[string]string{
		"2026-10-30T14:00:48Z": "",                  // exactly 24 hours before signedAt
		"2027-01-29T14:00:47Z": "",                  // a second before expires
		"2027-01-29T14:00:48Z": "head-expired",      // at expires
		"2026-10-30T14:00:47Z": "head-clock-behind", // more than 24 hours before signedAt
	} {
		atClock(t, at)
		s, e := heads.check(root, "record-line")
		if e != nil || s.Reason != reason {
			t.Fatalf("%s: got %q, %v", at, s.Reason, e)
		}
	}
}

// The release the head names is read from its own bytes, even when the pin names another release.
func TestHeadReleaseMustMatchTheHead(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, heads := signedFixture(t)
	flip(t, filepath.Join(root, "releases/record-release/1.0.0/release.json"))
	if s, e := heads.check(root, "record-line"); e != nil || s.Reason != "head-attestation-subject" {
		t.Fatalf("got %+v, %v", s, e)
	}
}

func TestEnvelopeEncodingsBifrostAllows(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, heads := signedFixture(t)
	editEnvelope(t, root, func(env map[string]any) {
		sigs := env["signatures"].([]any)
		sigs[0], sigs[1] = sigs[1], sigs[0]
		for _, s := range sigs {
			s := s.(map[string]any)
			raw, _ := base64.StdEncoding.DecodeString(s["sig"].(string))
			s["sig"] = base64.RawURLEncoding.EncodeToString(raw)
			s["keyid"] = "not-a-principal" // keyid is a hint, never trusted
		}
	})
	if s, e := heads.check(root, "record-line"); e != nil || s.Reason != "" || s.Version != 2 {
		t.Fatalf("got %+v, %v", s, e)
	}
}

// testSigner signs statements Verdandi must judge, with keys a temporary trust file registers.
type testSigner struct {
	keys  map[string]ed25519.PrivateKey
	trust *headTrust
}

func newTestSigner(t *testing.T, sameKey bool) testSigner {
	s := testSigner{keys: map[string]ed25519.PrivateKey{}}
	var lines []string
	_, shared, _ := ed25519.GenerateKey(rand.Reader)
	for _, p := range []string{"proposer", "approver"} {
		priv := shared
		if !sameKey {
			_, priv, _ = ed25519.GenerateKey(rand.Reader)
		}
		s.keys[p] = priv
		der, e := x509.MarshalPKIXPublicKey(priv.Public())
		must(e)
		line, _ := json.Marshal(map[string]string{"principal": p, "publicKey": base64.StdEncoding.EncodeToString(der)})
		lines = append(lines, string(line))
	}
	dir := t.TempDir()
	must(os.WriteFile(filepath.Join(dir, "keys.jsonl"), []byte(strings.Join(lines, "\n")+"\n"), 0644))
	must(os.WriteFile(filepath.Join(dir, "trust.json"), []byte(`{"authorized_keys":"keys.jsonl","streams":{"record-line":{"publishers":["proposer"],"approvers":["approver"]}}}`), 0644))
	var e error
	if s.trust, e = loadHeadTrust(filepath.Join(dir, "trust.json")); e != nil {
		t.Fatal(e)
	}
	return s
}

// sign writes an envelope over statement into root.
func (s testSigner) sign(t *testing.T, root string, statement []byte) {
	pae := dssePAE(dssePayloadType, statement)
	env := map[string]any{"payload": base64.StdEncoding.EncodeToString(statement), "payloadType": dssePayloadType, "signatures": []any{
		map[string]any{"keyid": "proposer", "sig": base64.StdEncoding.EncodeToString(ed25519.Sign(s.keys["proposer"], pae))},
		map[string]any{"keyid": "approver", "sig": base64.StdEncoding.EncodeToString(ed25519.Sign(s.keys["approver"], pae))}}}
	b, e := json.Marshal(env)
	must(e)
	must(os.WriteFile(filepath.Join(root, envelopePath), b, 0644))
}

// bifrostStatement is the statement Bifrost signed for version 2, as a tree to change.
func bifrostStatement(t *testing.T, root string) map[string]any {
	var env struct{ Payload string }
	readjs(filepath.Join(root, envelopePath), &env)
	body, _ := base64.StdEncoding.DecodeString(env.Payload)
	st, ok := decodeObject(body)
	if !ok {
		t.Fatal("statement does not parse")
	}
	return st
}

func TestStatementMustDescribeThisHead(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	pred := func(st map[string]any) map[string]any { return st["predicate"].(map[string]any) }
	subject := func(st map[string]any, i int) map[string]any { return st["subject"].([]any)[i].(map[string]any) }
	for name, c := range map[string]struct {
		change func(st map[string]any)
		reason string
	}{
		"unchanged":                   {func(map[string]any) {}, ""},
		"statement type":              {func(st map[string]any) { st["_type"] = "https://in-toto.io/Statement/v0.1" }, "head-attestation-statement"},
		"predicate type":              {func(st map[string]any) { st["predicateType"] = "https://slsa.dev/provenance/v1" }, "head-attestation-statement"},
		"extra statement field":       {func(st map[string]any) { st["note"] = "x" }, "head-attestation-statement"},
		"extra predicate field":       {func(st map[string]any) { pred(st)["note"] = "x" }, "head-attestation-statement"},
		"missing predicate field":     {func(st map[string]any) { delete(pred(st), "cause") }, "head-attestation-statement"},
		"other stream":                {func(st map[string]any) { pred(st)["streamId"] = "other-line" }, "head-attestation-statement"},
		"fractional version":          {func(st map[string]any) { pred(st)["headVersion"] = json.Number("2.0") }, "head-attestation-statement"},
		"version zero":                {func(st map[string]any) { pred(st)["headVersion"] = json.Number("0") }, "head-attestation-statement"},
		"version as text":             {func(st map[string]any) { pred(st)["headVersion"] = "2" }, "head-attestation-statement"},
		"cause":                       {func(st map[string]any) { pred(st)["cause"] = "restore" }, "head-attestation-statement"},
		"fractional seconds":          {func(st map[string]any) { pred(st)["signedAt"] = "2026-10-31T14:00:48.5Z" }, "head-attestation-statement"},
		"offset time":                 {func(st map[string]any) { pred(st)["expires"] = "2027-01-29T14:00:48+00:00" }, "head-attestation-statement"},
		"expires before signedAt":     {func(st map[string]any) { pred(st)["expires"] = "2026-10-31T14:00:48Z" }, "head-attestation-statement"},
		"same principal twice":        {func(st map[string]any) { pred(st)["approvedBy"] = "proposer" }, "head-attestation-statement"},
		"no previous at v2":           {func(st map[string]any) { pred(st)["previous"] = nil }, "head-attestation-statement"},
		"previous at v1":              {func(st map[string]any) { pred(st)["headVersion"] = json.Number("1") }, "head-attestation-statement"},
		"previous skips a version":    {func(st map[string]any) { pred(st)["previous"].(map[string]any)["headVersion"] = json.Number("0") }, "head-attestation-statement"},
		"previous with another field": {func(st map[string]any) { pred(st)["previous"].(map[string]any)["cause"] = "publish" }, "head-attestation-statement"},
		"previous release as text":    {func(st map[string]any) { pred(st)["previous"].(map[string]any)["release"] = "record-release" }, "head-attestation-statement"},
		"previous without release":    {func(st map[string]any) { delete(pred(st)["previous"].(map[string]any), "release") }, "head-attestation-statement"},
		"other approval":              {func(st map[string]any) { pred(st)["approvalId"] = "verdandi-seam-approval" }, "head-attestation-statement"},
		"release differs from head": {func(st map[string]any) {
			pred(st)["release"].(map[string]any)["version"] = "1.0.1"
		}, "head-attestation-subject"},
		"head digest": {func(st map[string]any) {
			subject(st, 0)["digest"].(map[string]any)["sha256"] = strings.Repeat("0", 64)
		}, "head-attestation-subject"},
		"release.json digest": {func(st map[string]any) {
			subject(st, 1)["digest"].(map[string]any)["sha256"] = strings.Repeat("0", 64)
		}, "head-attestation-subject"},
		"subject name":   {func(st map[string]any) { subject(st, 0)["name"] = "heads/other-line.json" }, "head-attestation-subject"},
		"subjects order": {func(st map[string]any) { s := st["subject"].([]any); s[0], s[1] = s[1], s[0] }, "head-attestation-subject"},
		"third subject":  {func(st map[string]any) { st["subject"] = append(st["subject"].([]any), subject(st, 0)) }, "head-attestation-subject"},
		"second digest": {func(st map[string]any) {
			subject(st, 0)["digest"].(map[string]any)["sha512"] = strings.Repeat("0", 128)
		}, "head-attestation-subject"},
	} {
		t.Run(name, func(t *testing.T) {
			root, _ := signedFixture(t)
			signer := newTestSigner(t, false)
			st := bifrostStatement(t, root)
			c.change(st)
			b, e := json.Marshal(st)
			must(e)
			signer.sign(t, root, b)
			s, e := newHeadVerifier(signer.trust).check(root, "record-line")
			if e != nil || s.Reason != c.reason {
				t.Fatalf("got %q, %v", s.Reason, e)
			}
		})
	}
}

func TestTwoPrincipalsNeedTwoKeys(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, _ := signedFixture(t)
	signer := newTestSigner(t, true)
	b, e := json.Marshal(bifrostStatement(t, root))
	must(e)
	signer.sign(t, root, b)
	if s, _ := newHeadVerifier(signer.trust).check(root, "record-line"); s.Reason != "head-attestation-signature" {
		t.Fatalf("one key signed for both principals: %q", s.Reason)
	}
}

func TestKeyListRefusesWhatItCannotRead(t *testing.T) {
	for name, line := range map[string]string{
		"not json":      "proposer MCowBQYDK2VwAyEA",
		"no principal":  `{"publicKey":"MCowBQYDK2VwAyEA40zJ0aHaXguH0yMw+ojei7UMuT9ZWiW1SL41D4+K56E="}`,
		"not base64":    `{"principal":"p","publicKey":"%%%"}`,
		"not a key":     `{"principal":"p","publicKey":"AAAA"}`,
		"not ed25519":   `{"principal":"p","publicKey":"` + ecSPKI(t) + `"}`,
		"truncated key": `{"principal":"p","publicKey":"MCowBQYDK2VwAyEA40zJ0aHaXguH0yMw"}`,
	} {
		path := filepath.Join(t.TempDir(), "keys.jsonl")
		must(os.WriteFile(path, []byte(`{"principal":"ok","publicKey":"MCowBQYDK2VwAyEA40zJ0aHaXguH0yMw+ojei7UMuT9ZWiW1SL41D4+K56E="}`+"\n"+line+"\n"), 0644))
		if _, e := loadAuthorizedKeys(path); e == nil {
			t.Fatalf("%s: accepted", name)
		}
	}
	keys, e := loadAuthorizedKeys(filepath.Join(signedRoot, "trust/authorized-keys.jsonl"))
	if e != nil || len(keys["proposer"]) != 1 || len(keys["approver"]) != 1 {
		t.Fatalf("fixture keys: %v, %v", keys, e)
	}
}

// ecSPKI is a valid SubjectPublicKeyInfo that is not Ed25519: an EC P-256 key generated in the test.
func ecSPKI(t *testing.T) string {
	k, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		t.Fatal(e)
	}
	der, e := x509.MarshalPKIXPublicKey(&k.PublicKey)
	if e != nil {
		t.Fatal(e)
	}
	return base64.StdEncoding.EncodeToString(der)
}

func TestTrustedHeadsOnlyRise(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	state := filepath.Join(t.TempDir(), trustedHeadsFile)
	root, heads := signedFixture(t)
	if _, e := heads.check(root, "record-line"); e != nil {
		t.Fatal(e)
	}
	must(advanceTrustedHeads(state, heads.seen))
	got, e := readTrustedHeads(state)
	h := got.Streams["record-line"]
	if e != nil || h.HeadVersion != 2 || h.Release.SHA256 != signedRelease || h.Expires != "2027-01-29T14:00:48Z" || len(h.StatementSHA) != 64 {
		t.Fatalf("state %+v, %v", got, e)
	}
	lower := map[string]headStatus{"record-line": {Version: 1, StatementSHA: strings.Repeat("1", 64)}}
	must(advanceTrustedHeads(state, lower))
	if again, _ := readTrustedHeads(state); again.Streams["record-line"].HeadVersion != 2 {
		t.Fatal("the state went down")
	}
	// The state is a floor for the next verifier: v1 is now a rollback.
	next := newHeadVerifier(heads.trust)
	next.addState(got)
	copyFile(t, filepath.Join(root, "../record-line.v1.dsse.json"), filepath.Join(root, envelopePath))
	if s, _ := next.check(root, "record-line"); s.Reason != "head-rollback" {
		t.Fatalf("v1 after v2: %q", s.Reason)
	}
	must(os.WriteFile(state, []byte(`{"version":2,"streams":{}}`), 0644))
	if _, e := readTrustedHeads(state); e == nil {
		t.Fatal("an unknown state version was read")
	}
	must(os.WriteFile(state, []byte(`{`), 0644))
	if advanceTrustedHeads(state, heads.seen) == nil {
		t.Fatal("a corrupt state was overwritten")
	}
}

func TestMeaningStatusReportsUnknownCurrency(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, heads := signedFixture(t)
	doc := resultMeaning{Pins: []semanticPin{signedPin()}}
	if invalid, stale, unknown := meaningStatus(doc, root, heads); len(invalid)+len(stale)+len(unknown) != 0 {
		t.Fatalf("fresh head: %v %v %v", invalid, stale, unknown)
	}
	floors := heads.withObservations(map[string]headObservation{"record-line": {3, ""}})
	invalid, stale, unknown := meaningStatus(doc, root, floors)
	if len(invalid) != 0 || len(stale) != 0 || len(unknown) != 1 || unknown[0] != "public.inspection.value: head-rollback" {
		t.Fatalf("below a cut's observation: %v %v %v", invalid, stale, unknown)
	}
	if f := verifiedFields(doc, root); f["public.inspection\x00value"].Unit.Code != "Pa" {
		t.Fatalf("units of a valid pin were dropped: %v", f)
	}
}

func TestCutObservesSignedHeadsOnly(t *testing.T) {
	atClock(t, "2026-11-01T00:00:00Z")
	root, heads := signedFixture(t)
	pins := []semanticPin{signedPin(), signedPin()}
	obs := observeHeads(pins, root, heads)
	if len(obs) != 1 || obs["record-line"].HeadVersion != 2 || len(obs["record-line"].StatementSHA) != 64 {
		t.Fatalf("got %v", obs)
	}
	if obs := observeHeads([]semanticPin{pressurePin()}, releaseRoot, newHeadVerifier(nil)); obs != nil {
		t.Fatalf("an unsigned head was observed: %v", obs)
	}
	m := cutManifest{ID: "x"}
	b, e := json.Marshal(m)
	must(e)
	if strings.Contains(string(b), "head_observations") {
		t.Fatal("a manifest without observations gained the key")
	}
}

func TestSplitFlags(t *testing.T) {
	pos, f := splitFlags([]string{"m.json", "--head-trust", "t.json", "reg", "--advance"}, "--advance")
	if strings.Join(pos, ",") != "m.json,reg" || f["--head-trust"] != "t.json" || f["--advance"] != "true" {
		t.Fatalf("got %v %v", pos, f)
	}
}

func copyFile(t *testing.T, src, dst string) {
	b, e := os.ReadFile(src)
	if e != nil {
		t.Fatal(e)
	}
	must(os.WriteFile(dst, b, 0644))
}

func editEnvelope(t *testing.T, root string, change func(map[string]any)) {
	var env map[string]any
	readjs(filepath.Join(root, envelopePath), &env)
	change(env)
	b, e := json.Marshal(env)
	must(e)
	must(os.WriteFile(filepath.Join(root, envelopePath), b, 0644))
}
