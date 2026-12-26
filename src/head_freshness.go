package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Head freshness: whether a Bifrost stream head may be believed when it says which release is in force. Bifrost
// signs each head under the TUF rules (theupdateframework.io, spec 1.0.x) as an in-toto Statement v1 in a DSSE
// envelope at mappings/head-attestations/<stream>.dsse.json: a version that only goes up and an expiry, signed
// by a publisher and an approver of the stream. Verdandi re-checks that envelope from the published bytes alone,
// with no Bifrost code, and against keys and signers the Verdandi operator chose (a head trust file), not keys
// read from the registry being checked: whoever can rewrite a registry can rewrite its key list too.
//
// A head that fails these checks does not make a pin invalid. The pinned release is immutable and its digests
// still hold; only the claim that it is the stream's current release becomes unknown. A head that was never
// signed is judged as before and reported unsigned, unless Verdandi has already seen that stream signed or the
// trust file names the stream.
//
// Verdandi keeps its own floor per stream, the highest head version it has trusted: <run-root>/trusted-heads.json,
// advanced by result-meanings (and by verify-pins --advance), plus the head versions a cut manifest observed.
// A lower version is a rollback; the same version with another statement is equivocation.

const (
	headStatementType = "https://in-toto.io/Statement/v1"
	headPredicateType = "https://github.com/yggdrasil-iiot/bifrost/attestation/mapping-head/v1"
	dssePayloadType   = "application/vnd.in-toto+json"
	headClockSkew     = 24 * time.Hour
	trustedHeadsFile  = "trusted-heads.json"
)

var (
	headNow       = time.Now // the verifier clock; tests set it
	headTimeShape = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$`)
	headFields    = []string{"approvalId", "approvedBy", "cause", "expires", "headVersion", "previous", "publishedBy", "release", "signedAt", "streamId"}
	headCauses    = map[string]bool{"publish": true, "renew": true, "migrate": true}
)

// headTrust is the operator's head trust file: the Bifrost-format key list it accepts (relative paths are read
// from the trust file's directory) and, per stream, who may sign as publisher and as approver.
type headTrust struct {
	AuthorizedKeys string                   `json:"authorized_keys"`
	Streams        map[string]headAuthority `json:"streams"`
	keys           map[string][]ed25519.PublicKey
}

type headAuthority struct {
	Publishers []string `json:"publishers"`
	Approvers  []string `json:"approvers"`
}

// headRef is the content of heads/<stream>.json.
type headRef struct {
	ID      string `json:"id"`
	Version string `json:"version"`
	SHA256  string `json:"sha256"`
}

// headObservation is what a cut manifest records of a signed head it verified.
type headObservation struct {
	HeadVersion  int64  `json:"head_version"`
	StatementSHA string `json:"statement_sha256"`
}

// trustedHead is one stream of trusted-heads.json.
type trustedHead struct {
	headObservation
	HeadSHA  string  `json:"head_sha256"`
	Release  headRef `json:"release"`
	SignedAt string  `json:"signed_at"`
	Expires  string  `json:"expires"`
}

type trustedHeads struct {
	Version int                    `json:"version"`
	Streams map[string]trustedHead `json:"streams"`
}

// headStatus is the outcome for one stream. Reason is empty when the head may be believed; otherwise it is the
// first rule that failed, named as Bifrost names it without the "mapping." prefix.
type headStatus struct {
	Head         headRef
	Signed       bool // an envelope exists for the head
	Reason       string
	HeadSHA      string
	Version      int64
	StatementSHA string
	SignedAt     string
	Expires      string
	Cause        string
	PublishedBy  string
	ApprovedBy   string
}

// headVerifier checks heads against one trust file and the floors known so far, and remembers every signed
// head that passed so the caller can advance its state.
type headVerifier struct {
	trust  *headTrust
	floors map[string][]headObservation
	seen   map[string]headStatus
}

func newHeadVerifier(trust *headTrust) *headVerifier {
	return &headVerifier{trust: trust, floors: map[string][]headObservation{}, seen: map[string]headStatus{}}
}

// withObservations is the same verifier with a cut manifest's observations added as floors.
func (v *headVerifier) withObservations(obs map[string]headObservation) *headVerifier {
	w := &headVerifier{trust: v.trust, floors: map[string][]headObservation{}, seen: v.seen}
	for s, f := range v.floors {
		w.floors[s] = append([]headObservation{}, f...)
	}
	for s, o := range obs {
		w.floors[s] = append(w.floors[s], o)
	}
	return w
}

// names reports whether the trust file lists the stream, which declares its heads signed.
func (t *headTrust) names(stream string) bool {
	if t == nil {
		return false
	}
	_, ok := t.Streams[stream]
	return ok
}

func loadHeadTrust(path string) (*headTrust, error) {
	var t headTrust
	b, e := os.ReadFile(path)
	if e != nil {
		return nil, fmt.Errorf("head trust: %w", e)
	}
	if e = json.Unmarshal(b, &t); e != nil {
		return nil, fmt.Errorf("head trust %s: %w", path, e)
	}
	if t.AuthorizedKeys == "" || len(t.Streams) == 0 {
		return nil, fmt.Errorf("head trust %s: needs authorized_keys and streams", path)
	}
	keys := t.AuthorizedKeys
	if !filepath.IsAbs(keys) {
		keys = filepath.Join(filepath.Dir(path), keys)
	}
	if t.keys, e = loadAuthorizedKeys(keys); e != nil {
		return nil, e
	}
	return &t, nil
}

// loadAuthorizedKeys reads Bifrost's authorized-keys.jsonl: one {principal, publicKey} per line, the key an
// X.509 SubjectPublicKeyInfo of Ed25519 in standard Base64. A line that does not decode refuses the whole file.
// notBefore/notAfter restrict when a key may sign, not what it signed, and signedAt is the signer's own claim,
// so verification does not read them, as in Bifrost. This list is the operator's copy: a retired key is
// removed from it, and every head that key signed stops being believed.
func loadAuthorizedKeys(path string) (map[string][]ed25519.PublicKey, error) {
	b, e := os.ReadFile(path)
	if e != nil {
		return nil, fmt.Errorf("authorized keys: %w", e)
	}
	keys := map[string][]ed25519.PublicKey{}
	for i, line := range strings.Split(string(b), "\n") {
		if strings.TrimSpace(line) == "" {
			continue
		}
		var k struct {
			Principal string `json:"principal"`
			PublicKey string `json:"publicKey"`
		}
		if e = json.Unmarshal([]byte(line), &k); e != nil || k.Principal == "" {
			return nil, fmt.Errorf("authorized keys %s line %d: not a key entry", path, i+1)
		}
		der, e := base64.StdEncoding.DecodeString(k.PublicKey)
		if e != nil {
			return nil, fmt.Errorf("authorized keys %s line %d: %w", path, i+1, e)
		}
		pub, e := x509.ParsePKIXPublicKey(der)
		ed, ok := pub.(ed25519.PublicKey)
		if e != nil || !ok {
			return nil, fmt.Errorf("authorized keys %s line %d: not an Ed25519 public key", path, i+1)
		}
		known := false
		for _, have := range keys[k.Principal] {
			known = known || have.Equal(ed)
		}
		if !known {
			keys[k.Principal] = append(keys[k.Principal], ed)
		}
	}
	return keys, nil
}

func readTrustedHeads(path string) (trustedHeads, error) {
	s := trustedHeads{Version: 1, Streams: map[string]trustedHead{}}
	b, e := os.ReadFile(path)
	if errors.Is(e, os.ErrNotExist) {
		return s, nil
	}
	if e == nil {
		e = json.Unmarshal(b, &s)
	}
	if e == nil && (s.Version != 1 || s.Streams == nil) {
		e = errors.New("not a version 1 state")
	}
	if e != nil {
		return s, fmt.Errorf("trusted heads %s: %w", path, e)
	}
	return s, nil
}

// addState adds every stream of a trusted-heads file as a floor.
func (v *headVerifier) addState(s trustedHeads) {
	for stream, h := range s.Streams {
		v.floors[stream] = append(v.floors[stream], h.headObservation)
	}
}

// advanceTrustedHeads raises the state to every signed head that passed, never lowering a stream.
func advanceTrustedHeads(path string, seen map[string]headStatus) error {
	s, e := readTrustedHeads(path)
	if e != nil {
		return e
	}
	changed := false
	for stream, h := range seen {
		if cur, ok := s.Streams[stream]; ok && cur.HeadVersion >= h.Version {
			continue
		}
		s.Streams[stream] = trustedHead{headObservation: headObservation{h.Version, h.StatementSHA}, HeadSHA: h.HeadSHA,
			Release: h.Head, SignedAt: h.SignedAt, Expires: h.Expires}
		changed = true
	}
	if changed {
		js(path, s)
	}
	return nil
}

// check reads heads/<stream>.json under root (a Bifrost mappings directory) and judges its envelope. An error
// means the head file itself cannot be read; every other failure is a Reason.
func (v *headVerifier) check(root, stream string) (headStatus, error) {
	var s headStatus
	headBytes, e := os.ReadFile(filepath.Join(root, "heads", stream+".json"))
	if e == nil {
		e = json.Unmarshal(headBytes, &s.Head)
	}
	if e != nil {
		return s, fmt.Errorf("head %s: %w", stream, e)
	}
	s.HeadSHA = rawSHA(headBytes)
	envelope, e := os.ReadFile(filepath.Join(root, "head-attestations", stream+".dsse.json"))
	if errors.Is(e, os.ErrNotExist) {
		switch {
		case len(v.floors[stream]) > 0:
			s.Reason = "head-rollback" // a stream Verdandi has seen signed lost its envelope
		case v.trust.names(stream):
			s.Reason = "head-attestation-missing" // the trust file declares the stream signed
		}
		return s, nil
	}
	s.Signed = true
	switch {
	case e != nil:
		s.Reason = "head-attestation-missing"
	case v.trust == nil:
		s.Reason = "head-trust-missing"
	default:
		s.Reason = v.verifyEnvelope(&s, envelope, root, stream, headBytes)
	}
	if s.Reason == "" {
		v.seen[stream] = s
	}
	return s, nil
}

// verifyEnvelope applies, in Bifrost's order, signatures, statement, subject, the floors and the clock.
func (v *headVerifier) verifyEnvelope(s *headStatus, envelope []byte, root, stream string, headBytes []byte) string {
	var env struct {
		Payload     string `json:"payload"`
		PayloadType string `json:"payloadType"`
		Signatures  []struct {
			Sig string `json:"sig"`
		} `json:"signatures"`
	}
	if json.Unmarshal(envelope, &env) != nil || env.PayloadType != dssePayloadType {
		return "head-attestation-signature"
	}
	body, ok := dsseBase64(env.Payload)
	if !ok {
		return "head-attestation-signature"
	}
	statement, ok := decodeObject(body)
	if !ok {
		return "head-attestation-statement"
	}
	p, _ := statement["predicate"].(map[string]any)
	by, _ := p["publishedBy"].(string)
	approved, _ := p["approvedBy"].(string)
	if by == "" || approved == "" || by == approved {
		return "head-attestation-statement"
	}
	a, ok := v.trust.Streams[stream]
	if !ok || !contains(a.Publishers, by) || !contains(a.Approvers, approved) {
		return "head-authority"
	}
	// keyid is an unauthenticated hint: every signature is tried against every key of each principal, and the
	// two principals must be satisfied by two different keys.
	pae := dssePAE(dssePayloadType, body)
	var used []ed25519.PublicKey
	for _, principal := range []string{by, approved} {
		var found ed25519.PublicKey
		for _, sig := range env.Signatures {
			raw, ok := dsseBase64(sig.Sig)
			if !ok || len(raw) != ed25519.SignatureSize {
				continue
			}
			for _, k := range v.trust.keys[principal] {
				if found == nil && ed25519.Verify(k, pae, raw) {
					found = k
				}
			}
		}
		if found == nil {
			return "head-attestation-signature"
		}
		for _, u := range used {
			if u.Equal(found) {
				return "head-attestation-signature"
			}
		}
		used = append(used, found)
	}
	if r := checkHeadStatement(statement, s, root, stream, headBytes); r != "" {
		return r
	}
	s.StatementSHA = rawSHA(body)
	for _, f := range v.floors[stream] {
		if s.Version < f.HeadVersion {
			return "head-rollback"
		}
		if s.Version == f.HeadVersion && f.StatementSHA != "" && f.StatementSHA != s.StatementSHA {
			return "head-equivocation"
		}
	}
	now := headNow().UTC()
	signed, _ := time.Parse(time.RFC3339, s.SignedAt)
	expires, _ := time.Parse(time.RFC3339, s.Expires)
	if signed.After(now.Add(headClockSkew)) {
		return "head-clock-behind" // a verifier clock this far behind the signer cannot judge expiry
	}
	if !now.Before(expires) {
		return "head-expired"
	}
	return ""
}

// checkHeadStatement checks that a signed statement describes exactly this head and its release, and fills s.
func checkHeadStatement(st map[string]any, s *headStatus, root, stream string, headBytes []byte) string {
	if len(st) != 4 || st["_type"] != headStatementType || st["predicateType"] != headPredicateType {
		return "head-attestation-statement"
	}
	p, _ := st["predicate"].(map[string]any)
	if !reflect.DeepEqual(sortedKeys(p), headFields) || p["streamId"] != stream {
		return "head-attestation-statement"
	}
	version, ok := wholeNumber(p["headVersion"])
	cause, _ := p["cause"].(string)
	signedAt, _ := p["signedAt"].(string)
	expires, _ := p["expires"].(string)
	if !ok || version < 1 || !headCauses[cause] || !headTimeShape.MatchString(signedAt) || !headTimeShape.MatchString(expires) {
		return "head-attestation-statement"
	}
	signed, e1 := time.Parse(time.RFC3339, signedAt)
	until, e2 := time.Parse(time.RFC3339, expires)
	if e1 != nil || e2 != nil || !signed.Before(until) {
		return "head-attestation-statement"
	}
	// Version 1 starts the chain; every later version names the one it replaced.
	previous, isObject := p["previous"].(map[string]any)
	if (p["previous"] == nil) != (version == 1) {
		return "head-attestation-statement"
	}
	if version > 1 {
		pv, ok := wholeNumber(previous["headVersion"])
		if _, isRelease := previous["release"].(map[string]any); !isObject || len(previous) != 2 || !ok || pv != version-1 || !isRelease {
			return "head-attestation-statement"
		}
	}
	releaseBytes, e := os.ReadFile(filepath.Join(root, "releases", s.Head.ID, s.Head.Version, "release.json"))
	if e != nil || rawSHA(releaseBytes) != s.Head.SHA256 {
		return "head-attestation-subject"
	}
	var release struct {
		Approval struct {
			Payload struct {
				ApprovalID string `json:"approvalId"`
			} `json:"payload"`
		} `json:"approval"`
	}
	if json.Unmarshal(releaseBytes, &release) != nil || p["approvalId"] != release.Approval.Payload.ApprovalID {
		return "head-attestation-statement"
	}
	head, ok := decodeObject(headBytes)
	if !ok || !reflect.DeepEqual(p["release"], any(head)) {
		return "head-attestation-subject"
	}
	subject, _ := st["subject"].([]any)
	want := [][2]string{{"heads/" + stream + ".json", rawSHA(headBytes)},
		{"releases/" + s.Head.ID + "/" + s.Head.Version + "/release.json", s.Head.SHA256}}
	if len(subject) != 2 {
		return "head-attestation-subject"
	}
	for i, w := range want {
		sub, _ := subject[i].(map[string]any)
		digest, _ := sub["digest"].(map[string]any)
		if len(sub) != 2 || len(digest) != 1 || sub["name"] != w[0] || digest["sha256"] != w[1] {
			return "head-attestation-subject"
		}
	}
	s.Version, s.Cause, s.SignedAt, s.Expires = version, cause, signedAt, expires
	s.PublishedBy, s.ApprovedBy = p["publishedBy"].(string), p["approvedBy"].(string)
	return ""
}

// dssePAE is DSSE v1's pre-authentication encoding: "DSSEv1" SP LEN(type) SP type SP LEN(body) SP body.
func dssePAE(payloadType string, body []byte) []byte {
	var b bytes.Buffer
	fmt.Fprintf(&b, "DSSEv1 %d %s %d ", len(payloadType), payloadType, len(body))
	b.Write(body)
	return b.Bytes()
}

// dsseBase64 accepts the standard and URL-safe alphabets, padded or not, as the DSSE envelope spec allows.
func dsseBase64(s string) ([]byte, bool) {
	for _, enc := range []*base64.Encoding{base64.StdEncoding, base64.RawStdEncoding, base64.URLEncoding, base64.RawURLEncoding} {
		if b, e := enc.DecodeString(s); e == nil {
			return b, true
		}
	}
	return nil, false
}

// decodeObject parses a JSON object keeping numbers as written.
func decodeObject(b []byte) (map[string]any, bool) {
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	var m map[string]any
	if d.Decode(&m) != nil || m == nil || d.More() {
		return nil, false
	}
	return m, true
}

// wholeNumber is a JSON integer literal; 2.0 or 2e0 is not one, as in Bifrost.
func wholeNumber(v any) (int64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	i, e := strconv.ParseInt(string(n), 10, 64)
	return i, e == nil
}

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

func contains(list []string, v string) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

// headDetail adds a head's outcome to an event.
func headDetail(detail map[string]any, s headStatus) {
	if !s.Signed {
		detail["head"] = "unsigned"
	} else {
		detail["head"] = "signed"
	}
	if s.Reason != "" {
		detail["head_reason"] = s.Reason
		return
	}
	if s.Signed {
		detail["head_version"], detail["head_signed_at"], detail["head_expires"] = s.Version, s.SignedAt, s.Expires
		detail["head_published_by"], detail["head_approved_by"] = s.PublishedBy, s.ApprovedBy
	}
}

// splitFlags separates "--name value" options, and the bare switches named, from positional arguments.
func splitFlags(args []string, switches ...string) ([]string, map[string]string) {
	var pos []string
	flags := map[string]string{}
	for i := 0; i < len(args); i++ {
		switch {
		case contains(switches, args[i]):
			flags[args[i]] = "true"
		case strings.HasPrefix(args[i], "--") && i+1 < len(args):
			flags[args[i]] = args[i+1]
			i++
		case strings.HasPrefix(args[i], "--"):
			panic("missing value for " + args[i])
		default:
			pos = append(pos, args[i])
		}
	}
	return pos, flags
}

// headVerifierFor loads the trust file when one is named; without it, a signed head is reported unknown.
func headVerifierFor(trustPath string) *headVerifier {
	if trustPath == "" {
		return newHeadVerifier(nil)
	}
	t, e := loadHeadTrust(trustPath)
	must(e)
	return newHeadVerifier(t)
}
