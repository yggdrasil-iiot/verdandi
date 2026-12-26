# 수집기 대사 구현 계획 (2026-10-30)

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `docs/RECONCILIATION-DESIGN-20261030.md`의 청크 대사(원천 스냅샷 가시성 기반)를 수직 기능 범위에서 구현하고 하네스 R1~R8로 실측한다.

**Architecture:** 판정 규칙(가시성, 기대 상태, 비교)은 순수 함수로 `src/cdc/reconcile_rules.go`에 두고 단위 시험으로 고정한다. 대사기 프로세스 `eidos-cdc reconcile`(`src/cdc/reconcile.go`)이 원천 읽기, 커서 대기, 기록, Governor 확인을 맡는다. 수집기(Java)는 대사기가 요청한 대기 위치의 유휴 판정과 운영자 재수집 요청만 추가로 처리하고, `cut`은 `DIVERGED` 테이블을 거부한다.

**Tech Stack:** Go 1.26 (`eidoscdc` 모듈, pgx v5), Java 21 + Debezium 3.7.0.Final (`src/intake-pg`), Go (`eidosfanout` 모듈: `cut`, `collector-supervise`), Python 하네스(`experiments/vslice`), PostgreSQL 16.15 시험 클러스터.

**작업 규칙:** 커밋은 작업 단위로 하되, 커밋 메시지는 도구 초안을 사실 점검해 쓰고 사용자가 요청할 때만 커밋한다. 문서 문장은 `docs/GLOSSARY.md`를 따른다.

---

## 설계 대비 확정 사항 (계획 작성 중 확인)

- [관측] 싱크 `raw_changes.txn_key` 실제 값은 `pg:3/CBA1BF38:1285905:16301276584` 형태다. Debezium `id`는 `xid:lsn`이고, 스트림 변경의 `src_pos`는 `txn_key`의 커밋 LSN과 같다(8바이트 big-endian). 그래서 가시성 판정의 커밋 LSN은 `src_pos`에서 읽는다.
- **`DIVERGED` 기록 위치:** 설계 §4는 `sink_coverage`에 `DIVERGED` 행을 추가한다고 했다. 그런데 수집기(`Sink.openGap`), `capture_metrics.go`, `cut`이 모두 `sink_coverage`의 마지막 행을 현재 상태로 읽는다. `DIVERGED` 행이 열린 `GAP` 뒤에 붙으면 GAP 재수집이 건너뛰어진다. 따라서 별도 테이블 `sink_reconcile_tables`에 기록하고, 설계 문서 §4를 같이 고친다(Task 10).
- **운영자 재수집 경로:** 설계 §4의 "기존 blocking 스냅샷 재수집 경로"는 승인 컬럼이 바뀐 테이블에만 있다. 같은 컬럼 그대로 특정 테이블을 다시 읽는 경로는 없다. 그래서 싱크 테이블 `sink_resync_request`와 `eidos-cdc reconcile-resync` 명령을 추가한다(Task 5, 6, 8).
  - 수집기는 시작할 때 미처리 요청을 승인 반영과 같은 blocking 스냅샷으로 처리한다.
  - 실행 중에 새 요청을 보면 종료 코드 75로 끝나고, `collector-supervise`가 재기동한다.
- **스탠바이 경계 규칙:** 커밋 LSN이 레코드 시작인지 끝인지와 상관없이 안전하도록 다음과 같이 둔다(설계 문서 X4의 `>= L1`을 `> L1`로 고침).
  - 가시: 커밋 LSN `< L0`
  - 비가시: 커밋 LSN `> L1`
  - 그 사이: 판정 불가
- **v1 범위:** 기본 키가 컬럼 하나인 테이블만 대사한다(MES 세 테이블 모두 해당). 복합 기본 키 테이블은 `reconcile_unsupported_key`를 남기고 건너뛴다.
  - 키 정렬은 원천 컬럼의 타입과 collation을 싱크에서 그대로 써서 맞춘다.
  - 싱크에 같은 이름의 collation이 없으면 그 테이블을 건너뛴다. 시험 환경은 원천 `datcollate`가 `en_US.utf8`이고, 싱크에도 `en_US.utf8`이 있다.
- **싱크 상태 검사:** `cut`이 내보내는 것은 `state_rows`다. 그래서 기대 상태를 `raw_changes`로 계산해 원천과 비교하는 것에 더해, 다음 검사를 함께 한다(`verifyMES`의 "최신 이력 = 상태" 검사와 같은 규칙).
  - 원천 스냅샷에 보이는 마지막 변경이 그 키 이력의 마지막 변경이면, `state_rows`도 그 상태와 같아야 한다.
  - 어긋나면 종류 `sink_state`로 기록한다.
- **재수집과 tombstone:** 승인 반영 blocking 스냅샷은 tombstone을 남기지 않는다. 스트림이 따라오는 싱크라면 스냅샷에 없는 행의 delete가 뒤따르기 때문이다. 하지만 운영자 재수집은 싱크가 이미 어긋난 테이블에 쓰는 것이라, 싱크에만 있는 행이 남는다. 그래서 운영자 요청 테이블은 다음과 같이 처리한다.
  - 스냅샷에 없는 싱크 행을 같은 위치 `(P, APPROVAL_SEQ)`에 tombstone한다. 뒤따르는 delete가 있어도 해가 없다.
  - 원천에서 빈 테이블은 시작할 때 모두 tombstone한다.
- **범위:** 설계 §3은 `collector-supervise`가 대사기를 구동한다고 했다. v1은 하네스가 대사기를 직접 띄운다. `collector-supervise` 구동은 운영 등록(서비스 등록) 항목과 함께 후속으로 둔다(Task 10에서 설계 §8에 적는다).
- **DDL 이중 관리:** `sink_cursor.quiet_pos`, `sink_reconcile_progress`, `sink_resync_request`는 수집기(Java `SCHEMA`)와 대사기(Go `reconcileSchema`)가 같은 `IF NOT EXISTS` 문장으로 만든다. 한쪽을 고치면 다른 쪽도 고쳐야 한다. 두 정의 옆에 서로를 가리키는 주석을 둔다.

## 실행 중 변경 (실측에서 확인)
- 싱크 변경 이력(`raw_changes`)과 현재 행(`state_rows`)을 단일 `REPEATABLE READ READ ONLY` 싱크 트랜잭션에서 함께 읽도록 수정했다.
- 대사기 전용 계정 `eidos_reconcile`을 도입하고 연결 거부 시 재시도(2초 간격 10회)를 적용했으며, `mes_env.py`가 해당 계정을 생성하도록 했다.
- 수집기가 첫 blocking 스냅샷 기록 시점에 유휴 판정용 프로브 연결을 닫도록 수정했다.
- 하네스의 R2 주입 값에 현재 시간을 포함하도록 변경했다.

위 코드 블록들은 이에 맞추어 갱신되었다.
상세 결과는 `docs/RECONCILIATION-RESULT-PG-20261030.md`를 참고한다.

## 파일 구조

| 파일 | 책임 |
|---|---|
| `src/cdc/reconcile_rules.go` (신규) | `pg_current_snapshot()` 해석, `txn_key` 해석, 32→64비트 xid 펼침, 노드별 가시성, 키별 기대 상태, 행 비교 결과 분류. 입출력 없음 |
| `src/cdc/reconcile_rules_test.go` (신규) | 위 규칙의 단위 시험 |
| `src/cdc/reconcile.go` (신규) | `reconcile` 명령: 싱크 테이블 생성, 진행 상태, 청크 읽기, 커서 대기, 재대사, 기록, 해제, Governor 확인. `reconcile-resync` 명령 |
| `src/cdc/main.go` | 두 명령 연결 |
| `src/intake-pg/src/main/java/eidos/intake/Main.java` | 싱크 스키마 추가, 대기 위치 유휴 판정(`quiet_pos`), 재수집 요청 처리 |
| `src/collector_supervise.go` | 종료 코드 75면 재기동 |
| `src/cut.go` | `reconcile_diverged` 거부 |
| `experiments/vslice/vslice.py` | `reset()`의 싱크 테이블 삭제 목록에 새 테이블 추가 |
| `experiments/vslice/v1_reconcile.py` (신규) | 하네스 R1~R8 |
| `docs/RECONCILIATION-DESIGN-20261030.md` | 위 확정 사항 반영 |

---

## Chunk 1: 판정 규칙 (순수 함수)

### Task 1: 원천 스냅샷과 `txn_key` 해석

**Files:**
- Create: `src/cdc/reconcile_rules.go`
- Test: `src/cdc/reconcile_rules_test.go`

- [ ] **Step 1: 실패하는 시험 작성**

```go
package main

import "testing"

func TestParseSnapshot(t *testing.T) {
	s, e := parseSnapshot("1285908:1285910:1285908")
	if e != nil || s.xmin != 1285908 || s.xmax != 1285910 || !s.xip[1285908] || len(s.xip) != 1 {
		t.Fatalf("got %+v %v", s, e)
	}
	s, e = parseSnapshot("1285908:1285910:")
	if e != nil || len(s.xip) != 0 {
		t.Fatalf("empty in-progress list: %+v %v", s, e)
	}
	if _, e = parseSnapshot("1:2"); e == nil {
		t.Fatal("malformed snapshot accepted")
	}
}

func TestParseTxnKey(t *testing.T) {
	if x, ok := txnXid("pg:3/CBA1BF38:1285905:16301276584"); !ok || x != 1285905 {
		t.Fatalf("stream key: %d %v", x, ok)
	}
	if x, ok := txnXid("pg:3/CBA1BF38:1285905"); !ok || x != 1285905 {
		t.Fatalf("id without lsn: %d %v", x, ok)
	}
	if !snapshotKey("snapshot:00000003cba1bf38") || snapshotKey("pg:3/0:1:2") {
		t.Fatal("snapshot key")
	}
	if _, ok := txnXid("snapshot:00000003cba1bf38"); ok {
		t.Fatal("snapshot key has no xid")
	}
}
```

- [ ] **Step 2: 시험이 실패하는지 확인**

Run: `cd src/cdc && go test -run 'TestParseSnapshot|TestParseTxnKey' .`
Expected: FAIL (`undefined: parseSnapshot`)

- [ ] **Step 3: 최소 구현**

```go
package main

import (
	"fmt"
	"strconv"
	"strings"
)

// Rules of the chunk reconciliation (docs/RECONCILIATION-DESIGN-20261030.md §3, §6): which sink changes a source
// snapshot sees, and the state the sink must hold for a key there. Pure functions; reconcile.go does the I/O.

// pgSnapshot is pg_current_snapshot() as text: xmin:xmax:xip,xip,...
type pgSnapshot struct {
	xmin, xmax uint64
	xip        map[uint64]bool
}

func parseSnapshot(s string) (pgSnapshot, error) {
	parts := strings.Split(s, ":")
	if len(parts) != 3 {
		return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
	}
	min, e1 := strconv.ParseUint(parts[0], 10, 64)
	max, e2 := strconv.ParseUint(parts[1], 10, 64)
	if e1 != nil || e2 != nil {
		return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
	}
	out := pgSnapshot{min, max, map[uint64]bool{}}
	if parts[2] != "" {
		for _, x := range strings.Split(parts[2], ",") {
			v, e := strconv.ParseUint(x, 10, 64)
			if e != nil {
				return pgSnapshot{}, fmt.Errorf("snapshot %q", s)
			}
			out.xip[v] = true
		}
	}
	return out, nil
}

// snapshotKey: history written by an initial or blocking snapshot (txn_key snapshot:<position>).
func snapshotKey(k string) bool { return strings.HasPrefix(k, "snapshot:") }

// txnXid reads the xid of a streamed transaction from txn_key pg:<commit lsn>:<id>, where Debezium's id is xid:lsn.
func txnXid(k string) (uint32, bool) {
	rest, ok := strings.CutPrefix(k, "pg:")
	if !ok {
		return 0, false
	}
	_, id, ok := strings.Cut(rest, ":")
	if !ok {
		return 0, false
	}
	x, _, _ := strings.Cut(id, ":")
	v, e := strconv.ParseUint(x, 10, 32)
	return uint32(v), e == nil
}
```

- [ ] **Step 4: 시험 통과 확인**

Run: `cd src/cdc && go test -run 'TestParseSnapshot|TestParseTxnKey' .`
Expected: PASS

### Task 2: xid 펼침과 노드별 가시성

**Files:**
- Modify: `src/cdc/reconcile_rules.go`
- Test: `src/cdc/reconcile_rules_test.go`

- [ ] **Step 1: 실패하는 시험 작성**

```go
func TestWidenXid(t *testing.T) {
	const epoch1 = uint64(1) << 32
	cases := []struct {
		x    uint32
		xmax uint64
		want uint64
	}{
		{100, 200, 100},                        // same epoch, before xmax
		{205, 200, 205},                        // just after xmax (committed after the snapshot)
		{0xFFFFFFF0, epoch1 + 10, 0xFFFFFFF0},  // previous epoch, across the wrap
		{5, epoch1 - 10, epoch1 + 5},           // next epoch, across the wrap
	}
	for _, c := range cases {
		if got := widenXid(c.x, c.xmax); got != c.want {
			t.Errorf("widenXid(%d, %d) = %d, want %d", c.x, c.xmax, got, c.want)
		}
	}
}

func TestVisibilityPrimary(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:1003,1007")
	v := visibility{node: "primary", snap: s, l0: 0x500, l1: 0x900}
	key := func(x uint32) string { return fmt.Sprintf("pg:0/0:%d:1", x) }
	var base uint32 = 1007
	old := base - 1<<31 - 5 // more than 2^31 before xmax, committed long ago
	cases := []struct {
		pos  uint64
		key  string
		want vis
	}{
		{0x600, key(999), visible},   // committed before xmin
		{0x600, key(1005), visible},  // between xmin and xmax, not in progress
		{0x600, key(1003), hidden},   // in progress at the snapshot
		{0x600, key(1010), hidden},   // xmax and later
		{0x400, key(1007), hidden},   // before L0 but still in progress
		{0x400, key(old), visible},   // before L0, older than 2^31: not widened
		{0x600, "snapshot:0000000000000400", visible},
		{0x600, "other", undecided},
	}
	for _, c := range cases {
		if got := v.of(c.pos, c.key); got != c.want {
			t.Errorf("primary %x %s = %v, want %v", c.pos, c.key, got, c.want)
		}
	}
}

func TestVisibilityStandby(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:") // a standby lists no in-progress xid
	v := visibility{node: "standby", snap: s, l0: 0x500, l1: 0x900}
	for _, c := range []struct {
		pos  uint64
		want vis
	}{{0x4ff, visible}, {0x500, undecided}, {0x900, undecided}, {0x901, hidden}} {
		if got := v.of(c.pos, "pg:0/0:1003:1"); got != c.want {
			t.Errorf("standby %x = %v, want %v", c.pos, got, c.want)
		}
	}
}
```

시험 파일 import에 `"fmt"`를 추가한다.

- [ ] **Step 2: 시험이 실패하는지 확인**

Run: `cd src/cdc && go test -run 'TestWidenXid|TestVisibility' .`
Expected: FAIL (`undefined: widenXid`)

- [ ] **Step 3: 구현**

```go
// widenXid returns the 64-bit xid of a 32-bit one that lies within 2^31 of xmax (either side).
func widenXid(x uint32, xmax uint64) uint64 {
	d := int32(uint32(xmax) - x)
	return uint64(int64(xmax) - int64(d))
}

type vis int

const (
	visible vis = iota
	hidden
	undecided
)

func (v vis) String() string { return [...]string{"visible", "hidden", "undecided"}[v] }

// visibility tells whether a sink change (its commit LSN src_pos and txn_key) is seen by a source snapshot.
// l0 is read before the chunk transaction, l1 in its first statement (§3 step 1).
type visibility struct {
	node   string // primary | standby
	snap   pgSnapshot
	l0, l1 uint64
}

func (v visibility) of(pos uint64, key string) vis {
	if snapshotKey(key) {
		return visible // only history present before the chunk began is used (reconcile.go checks the entries)
	}
	if v.node == "standby" {
		// A standby snapshot lists no in-progress xid: commit LSN against the replay bounds.
		switch {
		case pos < v.l0:
			return visible
		case pos > v.l1:
			return hidden
		default:
			return undecided
		}
	}
	x, ok := txnXid(key)
	if !ok {
		return undecided
	}
	if pos < v.l0 {
		// Possibly older than 2^31 before xmax: only an in-progress transaction is hidden.
		for p := range v.snap.xip {
			if uint32(p) == x {
				return hidden
			}
		}
		return visible
	}
	w := widenXid(x, v.snap.xmax)
	if w < v.snap.xmin || (w < v.snap.xmax && !v.snap.xip[w]) {
		return visible
	}
	return hidden
}
```

- [ ] **Step 4: 시험 통과 확인**

Run: `cd src/cdc && go test -run 'TestWidenXid|TestVisibility' .`
Expected: PASS

### Task 3: 키별 기대 상태와 비교 분류

**Files:**
- Modify: `src/cdc/reconcile_rules.go`
- Test: `src/cdc/reconcile_rules_test.go`

- [ ] **Step 1: 실패하는 시험 작성**

```go
func TestExpectedState(t *testing.T) {
	s, _ := parseSnapshot("1000:1010:1005")
	v := visibility{node: "primary", snap: s, l0: 0x100, l1: 0x900}
	row := func(q int) map[string]any { return decodeRow([]byte(fmt.Sprintf(`{"id": 1, "qty": %d}`, q))) }
	h := []change{ // ascending (src_pos, src_seq, seq)
		{0x050, "snapshot:0000000000000050", row(1), false},
		{0x200, "pg:0/0:1001:1", row(2), false},
		{0x300, "pg:0/0:1005:1", row(3), false}, // in progress at the snapshot
	}
	st, last, ok := expectedState(v, h)
	if !ok || last || st.absent || !sameRow(st.row, row(2)) {
		t.Fatalf("latest visible change, a hidden one after it: %+v %v %v", st, last, ok)
	}
	h = append(h, change{0x400, "pg:0/0:1002:1", nil, true})
	if st, _, ok = expectedState(v, h); !ok || !st.absent {
		t.Fatalf("visible delete: %+v %v", st, ok)
	}
	if st, last, ok = expectedState(v, h[:2]); !ok || !last {
		t.Fatal("the visible change is the last one")
	}
	if st, last, ok = expectedState(v, nil); !ok || !st.absent || !last {
		t.Fatal("no history: no row, nothing after it")
	}
	sv := visibility{node: "standby", snap: s, l0: 0x250, l1: 0x350}
	if _, _, ok = expectedState(sv, h[:3]); ok {
		t.Fatal("latest candidate in the undecided band")
	}
}

func TestNextChunkSize(t *testing.T) {
	if n, ok := nextChunkSize(2000, 50); !ok || n != 1000 {
		t.Fatalf("halved: %d %v", n, ok)
	}
	if n, ok := nextChunkSize(60, 50); !ok || n != 50 {
		t.Fatalf("not below the minimum: %d %v", n, ok)
	}
	if _, ok := nextChunkSize(50, 50); ok {
		t.Fatal("failing at the minimum stalls")
	}
}

func TestClassify(t *testing.T) {
	cols := []string{"id", "qty"}
	src := decodeRow([]byte(`{"id": 1, "qty": 2, "note": "x"}`))
	if k := classify(src, state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}, cols); k != "" {
		t.Fatalf("equal on approved columns: %q", k)
	}
	if k := classify(src, state{row: decodeRow([]byte(`{"id": 1, "qty": 3}`))}, cols); k != "differ" {
		t.Fatalf("differ: %q", k)
	}
	if k := classify(src, state{absent: true}, cols); k != "missing" {
		t.Fatalf("missing: %q", k)
	}
	if k := classify(nil, state{row: decodeRow([]byte(`{"id": 1, "qty": 3}`))}, cols); k != "extra" {
		t.Fatalf("extra: %q", k)
	}
	if k := classify(nil, state{absent: true}, cols); k != "" {
		t.Fatalf("absent on both sides: %q", k)
	}
	// The sink's current row (state_rows, what cut exports) against the expected state.
	want := state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}
	if !sinkStateHolds(state{row: decodeRow([]byte(`{"id": 1, "qty": 2}`))}, want, cols) ||
		sinkStateHolds(state{row: decodeRow([]byte(`{"id": 1, "qty": 9}`))}, want, cols) ||
		sinkStateHolds(state{absent: true}, want, cols) || !sinkStateHolds(state{absent: true}, state{absent: true}, cols) {
		t.Fatal("sink state check")
	}
}
```

- [ ] **Step 2: 시험이 실패하는지 확인**

Run: `cd src/cdc && go test -run 'TestExpectedState|TestClassify|TestNextChunkSize' .`
Expected: FAIL (`undefined: change`)

- [ ] **Step 3: 구현**

```go
// change is one raw_changes entry of a key.
type change struct {
	pos     uint64
	txnKey  string
	row     map[string]any
	deleted bool
}

// state is what the sink must hold for a key at the source snapshot.
type state struct {
	row    map[string]any
	absent bool
}

// expectedState: the last change (history ascending) the snapshot sees, and whether it is the key's last change
// (then state_rows must hold it too); ok false when the latest candidate is undecided.
func expectedState(v visibility, history []change) (st state, last, ok bool) {
	for i := len(history) - 1; i >= 0; i-- {
		switch v.of(history[i].pos, history[i].txnKey) {
		case hidden:
			continue
		case undecided:
			return state{}, false, false
		}
		if history[i].deleted {
			return state{absent: true}, i == len(history)-1, true
		}
		return state{row: history[i].row}, i == len(history)-1, true
	}
	return state{absent: true}, len(history) == 0, true
}

// sinkStateHolds: the sink's current row (absent: none or deleted) equals the expected state on the approved columns.
func sinkStateHolds(have, want state, cols []string) bool {
	if have.absent || want.absent {
		return have.absent == want.absent
	}
	return sameRow(project(have.row, cols), project(want.row, cols))
}

// nextChunkSize after a timed-out chunk: halved down to min; false when it failed at min already (reconcile_stalled).
func nextChunkSize(n, min int) (int, bool) {
	if n <= min {
		return n, false
	}
	if n/2 < min {
		return min, true
	}
	return n / 2, true
}

func project(r map[string]any, cols []string) map[string]any {
	out := make(map[string]any, len(cols))
	for _, c := range cols {
		if v, ok := r[c]; ok {
			out[c] = v
		}
	}
	return out
}

// classify compares a source row (nil: no row) with the expected sink state on the approved columns.
func classify(source map[string]any, want state, cols []string) string {
	switch {
	case source == nil && want.absent:
		return ""
	case source == nil:
		return "extra"
	case want.absent:
		return "missing"
	case !sameRow(project(source, cols), project(want.row, cols)):
		return "differ"
	}
	return ""
}
```

- [ ] **Step 4: 전체 단위 시험 통과 확인**

Run: `cd src/cdc && go test .`
Expected: PASS. 기존 `mes_test.go` 포함.

- [ ] **Step 5: 커밋** — `src/cdc/reconcile_rules.go`, `src/cdc/reconcile_rules_test.go`

---

## Chunk 2: 싱크 스키마, 수집기, `cut`

### Task 4: 수집기 싱크 스키마 추가

**Files:**
- Modify: `src/intake-pg/src/main/java/eidos/intake/Main.java:69-82` (`SCHEMA`)

- [ ] **Step 1: `SCHEMA` 끝(`sink_approval` 생성문 뒤, 닫는 `"""` 앞)에 추가**

```sql
        ALTER TABLE sink_cursor ADD COLUMN IF NOT EXISTS quiet_pos bytea;
        CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL,
          tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS sink_resync_request(seq bigserial PRIMARY KEY, slot text NOT NULL, tables text NOT NULL,
          requested_utc timestamptz NOT NULL DEFAULT now(), done_utc timestamptz);
```

- [ ] **Step 2: 빌드 확인**

Run: `cd src/intake-pg && mvn -q -DskipTests package`
Expected: 오류 없이 종료

### Task 5: 대기 위치 유휴 판정(`quiet_pos`)

**Files:**
- Modify: `src/intake-pg/src/main/java/eidos/intake/Main.java` (`Sink`, `Handler.quiet`, 레코드 처리 루프의 heartbeat 분기)

- [ ] **Step 1: `Sink`에 두 메서드 추가** (`approvalQuiet` 아래)

```java
        /** The reconciler's wait position (sink_reconcile_progress.wait_pos) while neither the cursor nor quiet_pos
         *  has reached it, or null. */
        byte[] reconcileWait() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    SELECT r.wait_pos FROM sink_reconcile_progress r JOIN sink_cursor c USING (slot)
                    WHERE r.slot=? AND r.wait_pos > c.src_pos AND (c.quiet_pos IS NULL OR r.wait_pos > c.quiet_pos)""")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    byte[] out = r.next() ? r.getBytes(1) : null;
                    conn.commit();
                    return out;
                }
            }
        }

        /** Every captured transaction committed up to pos is applied (Handler.quiet); never moves back. */
        void reconcileQuiet(byte[] pos) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement(
                    "UPDATE sink_cursor SET quiet_pos=? WHERE slot=? AND (quiet_pos IS NULL OR quiet_pos < ?)")) {
                p.setBytes(1, pos); p.setString(2, slot); p.setBytes(3, pos);
                p.executeUpdate();
                conn.commit();
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }
```

- [ ] **Step 2: `Handler.quiet`에서 walsender 조회를 분리**

`quiet(long heartbeatMs)`의 `reply` 조회 부분을 `long[] reply(String errorEvent)`로 옮긴다. 조회 실패 시 `event(errorEvent, ...)`, `closeProbe()`, `null` 반환이다. 그 뒤 `quiet`는 `long[] reply = reply("approval_quiet_error"); if (reply == null) return;`로 시작한다. 판정 조건(`reply[0] < target || reply[1] >= heartbeatMs * 1000`)과 나머지는 그대로 둔다.

- [ ] **Step 3: 대기 위치 판정 추가** (`quiet` 아래)

```java
        /** On a heartbeat with no approval catch-up: the reconciler's wait position W
         *  (docs/RECONCILIATION-DESIGN-20261030.md §3) is proven applied the way quiet proves catchUp, and stored as
         *  sink_cursor.quiet_pos. The probe stays open only while a wait position is pending. */
        void reconcileQuiet(long heartbeatMs) throws SQLException {
            byte[] w = sink.reconcileWait();
            if (w == null) {
                closeProbe();
                return;
            }
            long[] reply = reply("reconcile_quiet_error");
            if (reply == null || reply[0] < ByteBuffer.wrap(w).getLong() || reply[1] >= heartbeatMs * 1000) return;
            sink.reconcileQuiet(w);
            event("reconcile_quiet", kv("wait_pos", hex(w), "write_lsn", lsnString(reply[0]), "reply_us", reply[1],
                    "heartbeat_ms", heartbeatMs));
        }
```

- [ ] **Step 4: heartbeat 분기 변경** (현재 `if (catchUp != null && txRecords.isEmpty()) quiet(v.getInt64("ts_ms"));`)

```java
                        if (txRecords.isEmpty()) {
                            if (catchUp != null) quiet(v.getInt64("ts_ms"));
                            // Not while a snapshot fills the open sink transaction (snap is dropped at its commit).
                            else if (!snapshotting && sink.snapInsert == null) reconcileQuiet(v.getInt64("ts_ms"));
                        }
```

`reconcileWait()`와 `reconcileQuiet()`는 `conn.commit()`을 부른다. blocking 스냅샷이 진행 중이면 같은 연결의 열린 트랜잭션에 `snap` 임시 테이블(`ON COMMIT DROP`)이 있다. 승인 placeholder 상태에서는 `catchUp`이 null일 수 있으므로, 위 조건으로 그 구간을 피한다.

- [ ] **Step 5: 빌드 확인**

Run: `cd src/intake-pg && mvn -q -DskipTests package`
Expected: 오류 없이 종료

### Task 6: 운영자 재수집 요청 처리

**Files:**
- Modify: `src/intake-pg/src/main/java/eidos/intake/Main.java` (시작 시 승인 블록, `Sink.approvalResync`, heartbeat 분기)

- [ ] **Step 1: `Sink`에 요청 조회와 완료 처리 추가**

```java
        long resyncSeq;  // the last sink_resync_request taken into this start's blocking snapshot, 0: none

        /** Pending operator re-collection requests (eidos-cdc reconcile-resync) as {max seq, tables}, or null. */
        Object[] resyncRequests() throws SQLException {
            try (PreparedStatement p = conn.prepareStatement("""
                    SELECT max(seq), string_agg(tables, ',') FROM sink_resync_request WHERE slot=? AND done_utc IS NULL""")) {
                p.setString(1, slot);
                try (ResultSet r = p.executeQuery()) {
                    r.next();
                    long seq = r.getLong(1);
                    Object[] out = r.wasNull() ? null : new Object[]{seq, r.getString(2)};
                    conn.commit();
                    return out;
                }
            }
        }

        void resyncDone(long upTo) throws SQLException {
            try (PreparedStatement p = conn.prepareStatement(
                    "UPDATE sink_resync_request SET done_utc=now() WHERE slot=? AND done_utc IS NULL AND seq<=?")) {
                p.setString(1, slot); p.setLong(2, upTo); p.executeUpdate();
            }
        }
```

- [ ] **Step 2: `approvalResync`에서 요청 테이블 tombstone, 기록 문구, 완료 처리**

`Sink`에 필드 `List<String> resyncTables = List.of();`(운영자가 요청한 테이블)를 추가한다. `approvalResync`의 스냅샷 행 upsert 바로 뒤, coverage 행 앞에 넣는다. 승인 반영과 달리 싱크가 이미 원천과 어긋난 테이블이라, 스냅샷에 없는 싱크 행을 같은 위치에 tombstone한다. 뒤따르는 delete가 있어도 위치 가드로 해가 없다.

```java
                long tomb = 0;
                if (!resyncTables.isEmpty()) {
                    try (PreparedStatement p = conn.prepareStatement("""
                            WITH t AS (
                              UPDATE state_rows s SET deleted=true,row=NULL,src_pos=?,src_seq=?
                              WHERE s.tbl = ANY(?) AND NOT s.deleted AND (s.src_pos,s.src_seq)<(?,?)
                              AND NOT EXISTS (SELECT 1 FROM snap WHERE snap.tbl=s.tbl AND snap.pk=s.pk)
                              RETURNING tbl,pk)
                            INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,NULL,true,?,?,? FROM t""")) {
                        p.setBytes(1, pos); p.setInt(2, APPROVAL_SEQ); p.setArray(3, conn.createArrayOf("text", resyncTables.toArray()));
                        p.setBytes(4, pos); p.setInt(5, APPROVAL_SEQ); p.setBytes(6, pos); p.setInt(7, APPROVAL_SEQ); p.setString(8, key);
                        tomb = p.executeUpdate();
                    }
                }
```

coverage `detail`은 사유를 구분한다.

```java
                    p.setString(4, (resyncTables.isEmpty() ? "approval version " + approvalVersion
                            : "operator resync " + String.join(",", resyncTables) + "; approval version " + approvalVersion)
                            + "; tables=" + snapshotTables + "; snapshot rows=" + rows + "; tombstoned=" + tomb);
```

coverage 행 뒤, 같은 트랜잭션의 `conn.commit()` 앞에 넣는다.

```java
                if (resyncSeq > 0) resyncDone(resyncSeq);
```

빈 요청 테이블을 위한 메서드도 추가한다. 원천에서 빈 테이블은 blocking 스냅샷이 레코드를 내지 않으므로, 시작할 때 싱크 행을 모두 tombstone한다. 위치는 지금 원천 위치 `head`이고, `consistent_pos`도 `head`로 둔다.

```java
        /** Operator re-collection of tables that are empty at the source: every live sink row is tombstoned at head
         *  (the source position read now), and the sink is consistent once the cursor reaches head. */
        void resyncEmpty(List<String> empty, byte[] head) throws SQLException {
            try {
                String key = "snapshot:" + hex(head);
                long tomb;
                try (PreparedStatement p = conn.prepareStatement("""
                        WITH t AS (
                          UPDATE state_rows s SET deleted=true,row=NULL,src_pos=?,src_seq=?
                          WHERE s.tbl = ANY(?) AND NOT s.deleted AND (s.src_pos,s.src_seq)<(?,?) RETURNING tbl,pk)
                        INSERT INTO raw_changes(tbl,pk,row,deleted,src_pos,src_seq,txn_key) SELECT tbl,pk,NULL,true,?,?,? FROM t""")) {
                    p.setBytes(1, head); p.setInt(2, APPROVAL_SEQ); p.setArray(3, conn.createArrayOf("text", empty.toArray()));
                    p.setBytes(4, head); p.setInt(5, APPROVAL_SEQ); p.setBytes(6, head); p.setInt(7, APPROVAL_SEQ); p.setString(8, key);
                    tomb = p.executeUpdate();
                }
                try (PreparedStatement p = conn.prepareStatement(
                        "INSERT INTO sink_coverage(slot,state,from_pos,to_pos,detail) VALUES(?,'APPROVAL_RESYNCED',?,?,?)")) {
                    p.setString(1, slot); p.setBytes(2, cursorPos()); p.setBytes(3, head);
                    p.setString(4, "operator resync " + String.join(",", empty) + " (empty at the source); tombstoned=" + tomb);
                    p.executeUpdate();
                }
                // Only consistent_pos moves: version and columns stay for approvalResync (a pending column snapshot).
                try (PreparedStatement p = conn.prepareStatement("""
                        UPDATE sink_approval SET consistent_pos=CASE WHEN consistent_pos > ? THEN consistent_pos ELSE ? END,
                          utc=now() WHERE slot=?""")) {
                    p.setBytes(1, head); p.setBytes(2, head); p.setString(3, slot); p.executeUpdate();
                }
                if (resyncSeq > 0) resyncDone(resyncSeq);
                conn.commit();
                event("resync_empty", kv("tables", String.join(",", empty), "tombstoned", tomb, "head", hex(head)));
            } catch (SQLException e) {
                conn.rollback();
                throw e;
            }
        }
```

`recordApproval`을 부르지 않는 이유: 같은 시작에 새 승인 버전의 컬럼 스냅샷이 남아 있으면, 여기서 버전과 컬럼을 먼저 기록할 경우 그 스냅샷 전에 수집기가 멈췄을 때 다음 시작이 바뀐 컬럼을 보지 못한다. 그래서 `consistent_pos`만 같은 `CASE`로 올린다. 이번 시작에 blocking 스냅샷도 있으면 `approvalResync`가 그 L(≥ `head`)로 다시 올린다.

- [ ] **Step 3: 시작 시 승인 블록에서 요청 테이블을 snapshot 대상에 합침**

`for (String t : tables) { ... }` 반복 뒤, `if (!changed.isEmpty())` 앞에 넣는다.

```java
            Object[] rq = sink.resyncRequests();
            if (rq != null) {
                List<String> asked = List.of(((String) rq[1]).split(",")), read = new ArrayList<>(), none = new ArrayList<>();
                byte[] head = sourceHead(repl);  // before the emptiness check: a row inserted later is after head
                for (String t : tables) {
                    if (!asked.contains(t)) continue;
                    if (!hasRows(repl, t)) { none.add(t); continue; }
                    read.add(t);
                    if (!changed.contains(t)) changed.add(t);
                }
                sink.resyncSeq = (long) rq[0];
                sink.resyncTables = read;
                event("resync_requested", kv("seq", rq[0], "tables", rq[1]));
                if (!none.isEmpty()) {
                    sink.resyncEmpty(none, head);  // marks the request done
                } else if (read.isEmpty()) {  // only tables not approved now: nothing to read, the request is done
                    event("resync_ignored", kv("seq", rq[0], "tables", rq[1]));
                    sink.resyncDone(sink.resyncSeq);
                    sink.conn.commit();
                }
                if (read.isEmpty()) sink.resyncSeq = 0;
            }
```

`sink.conn`은 package-private `final` 필드라 바로 쓸 수 있다. `resyncEmpty`가 요청을 완료 처리하는데, 같은 시작에 읽을 테이블(`read`)이 남아 있으면 그 요청은 `approvalResync`가 다시 완료 처리한다. `seq <= ?` 조건이라 두 번 처리해도 결과는 같다. `head`는 비어 있는지 확인하기 전에 읽는다. 그 뒤에 들어온 행은 커밋 위치가 `head`보다 뒤라 tombstone의 위치 가드에 막히지 않는다. 요청에 있지만 지금 승인 목록에 없는 테이블은 무시한다.

- [ ] **Step 4: 실행 중 새 요청을 보면 종료 코드 75로 종료**

`Handler`에 필드 `long nextResyncCheck;`를 추가한다. heartbeat 분기(`if (txRecords.isEmpty()) {...}`) 안 맨 앞에 넣는다.

```java
                            // Only with approved columns: a columns=* start does not take requests (no restart loop).
                            if (catchUp == null && sink.approvalVersion > 0 && !snapshotting && sink.snapInsert == null
                                    && System.currentTimeMillis() >= nextResyncCheck) {
                                nextResyncCheck = System.currentTimeMillis() + 5000;
                                Object[] rq = sink.resyncRequests();
                                if (rq != null && (long) rq[0] > sink.resyncSeq) {
                                    event("resync_restart", kv("seq", rq[0], "tables", rq[1]));
                                    Runtime.getRuntime().halt(75);  // collector-supervise starts the collector again
                                }
                            }
```

- [ ] **Step 5: 빌드 확인**

Run: `cd src/intake-pg && mvn -q -DskipTests package`
Expected: 오류 없이 종료

### Task 7: `collector-supervise` 재기동과 `cut` 거부

**Files:**
- Modify: `src/collector_supervise.go:43-55`
- Modify: `src/cut.go:166-176` (schema fence 검사 뒤)
- 시험: 단위 시험은 없다. 재기동은 하네스 R3, 거부는 R2에서 실측한다.

- [ ] **Step 1: 종료 코드 75면 재기동**

바깥 `for`에 라벨 `start:`를 붙인다. `case err := <-done:` 안의 `event("collector_job_exit", ...)` 뒤를 다음으로 바꾼다. 이 경우 `done`은 이미 비었고 Job도 닫혔으므로, 아래쪽 `approval_changed`/`Close`/`<-done` 블록을 거치지 않고 바로 다음 시작으로 간다.

```go
				event("collector_job_exit", map[string]any{"exit": code, "peak_job_mib": peak, "memory_mib": mem})
				if code == collectorRestart {
					if time.Since(started) < 30*time.Second { // a collector that asks again at once: do not spin
						time.Sleep(30 * time.Second)
					}
					continue start
				}
				os.Exit(code)
```

`job := ...Start(...)` 바로 뒤에 `started := time.Now()`를 둔다. 파일 끝에 다음을 추가한다.

```go
// collectorRestart: the collector found an operator re-collection request (sink_resync_request) and asks to be
// started again, which reads the requested tables with a blocking snapshot.
const collectorRestart = 75
```

함수 주석의 "When the collector ends by itself, collectorSupervise exits with its code"를 "When the collector ends by itself, collectorSupervise exits with its code, except collectorRestart, which starts it again"로 고친다.

- [ ] **Step 2: `cut`에 `reconcile_diverged` 거부 추가** (schema fence 검사 바로 뒤)

```go
	// The reconciler judged these tables DIVERGED (docs/RECONCILIATION-DESIGN-20261030.md §4) until an operator
	// re-collection and an equal pass; registered copies stay usable.
	var reconciled bool
	must(tx.QueryRow(ctx, `SELECT to_regclass('sink_reconcile_tables') IS NOT NULL`).Scan(&reconciled))
	if reconciled {
		var diverged []string
		for _, t := range spec.Tables {
			var n int
			must(tx.QueryRow(ctx, `SELECT count(*) FROM sink_reconcile_tables WHERE slot=$1 AND tbl=$2 AND state='DIVERGED'`,
				slot, t.Name).Scan(&n))
			if n > 0 {
				diverged = append(diverged, t.Name)
			}
		}
		if len(diverged) > 0 {
			refuse("reconcile_diverged", map[string]any{"tables": diverged})
		}
	}
```

- [ ] **Step 3: 빌드와 기존 단위 시험**

Run: `cd src && go vet . && go test .`
Expected: PASS

- [ ] **Step 4: 커밋** — Task 4~7의 파일

---

## Chunk 3: 대사기 프로세스

### Task 8: 싱크 테이블, 진행 상태, `reconcile-resync`

**Files:**
- Create: `src/cdc/reconcile.go`
- Modify: `src/cdc/main.go`

- [ ] **Step 1: 스키마와 요청 명령 작성**

```go
package main

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// Chunk reconciliation of the retained sink against the source (docs/RECONCILIATION-DESIGN-20261030.md).
// The source is only read, in REPEATABLE READ READ ONLY transactions of one chunk each.

// reconcileSchema: quiet_pos, sink_reconcile_progress and sink_resync_request are also created by the collector
// (Main.SCHEMA in src/intake-pg); change both together.
const reconcileSchema = `
ALTER TABLE sink_cursor ADD COLUMN IF NOT EXISTS quiet_pos bytea;
CREATE TABLE IF NOT EXISTS sink_reconcile_progress(slot text PRIMARY KEY, version int NOT NULL, pass int NOT NULL,
  tbl text NOT NULL, last_key text, wait_pos bytea, utc timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sink_resync_request(seq bigserial PRIMARY KEY, slot text NOT NULL, tables text NOT NULL,
  requested_utc timestamptz NOT NULL DEFAULT now(), done_utc timestamptz);
CREATE TABLE IF NOT EXISTS sink_reconcile(seq bigserial PRIMARY KEY, slot text NOT NULL, pass int NOT NULL, tbl text NOT NULL,
  pk jsonb NOT NULL, kind text NOT NULL, source_row jsonb, sink_row jsonb, snapshot text NOT NULL, l1 bytea NOT NULL,
  utc timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS sink_reconcile_tables(slot text NOT NULL, tbl text NOT NULL, state text NOT NULL,
  keys int NOT NULL DEFAULT 0, pass int NOT NULL, utc timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (slot, tbl));`

// reconcileResync records an operator re-collection request; the collector reads the tables again with a blocking
// snapshot (it restarts itself through collector-supervise).
//
//	reconcile-resync <sink-dsn> <slot> <schema.table>[,...]
func reconcileResync(sinkDSN, slot, tables string) {
	ctx := context.Background()
	c, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer c.Close(ctx)
	var seq int64
	must(c.QueryRow(ctx, `INSERT INTO sink_resync_request(slot,tables) VALUES($1,$2) RETURNING seq`, slot, tables).Scan(&seq))
	event("resync_request", map[string]any{"seq": seq, "slot": slot, "tables": tables})
}
```

- [ ] **Step 2: `main.go`에 연결**

```go
	case "reconcile": // reconcile <source-dsn> <sink-dsn> <slot> <primary|standby>
		reconcile(os.Args[2], os.Args[3], os.Args[4], os.Args[5])
	case "reconcile-resync": // reconcile-resync <sink-dsn> <slot> <schema.table>[,...]
		reconcileResync(os.Args[2], os.Args[3], os.Args[4])
```

### Task 9: 청크 대사 루프

**Files:**
- Modify: `src/cdc/reconcile.go`

- [ ] **Step 1: 설정, Governor 확인, LSN 변환**

```go
type reconcileConfig struct {
	chunk, minChunk int
	gap, wait       time.Duration
	timeoutMS       int
	passes          int // 0: run until stopped
}

func reconcileSettings() reconcileConfig {
	n := func(k string, d int) int {
		if v, e := strconv.Atoi(os.Getenv(k)); e == nil && v > 0 {
			return v
		}
		return d
	}
	return reconcileConfig{chunk: n("EIDOS_RECONCILE_CHUNK", 2000), minChunk: 50,
		gap: time.Duration(n("EIDOS_RECONCILE_GAP_MS", 1000)) * time.Millisecond,
		wait: time.Duration(n("EIDOS_RECONCILE_WAIT_S", 60)) * time.Second,
		timeoutMS: n("EIDOS_RECONCILE_TIMEOUT_MS", 2000), passes: n("EIDOS_RECONCILE_PASSES", 0)}
}

// governorMode reads the controller's /status as eidos-fanout's currentHealth does: without EIDOS_CONTROL_URL
// NORMAL, and PAUSED on any error or stale metrics.
func governorMode() string {
	base := os.Getenv("EIDOS_CONTROL_URL")
	if base == "" {
		return "NORMAL"
	}
	r, e := (&http.Client{Timeout: 200 * time.Millisecond}).Get(base + "/status")
	if e != nil {
		return "PAUSED"
	}
	defer r.Body.Close()
	var v struct {
		Mode      string
		MetricAge float64 `json:"metric_age_ms"`
	}
	if r.StatusCode != 200 || json.NewDecoder(r.Body).Decode(&v) != nil || v.MetricAge > 2000 {
		return "PAUSED"
	}
	return v.Mode
}

func lsnOf(s string) uint64 { // X/Y text
	hi, lo, _ := strings.Cut(s, "/")
	a, e1 := strconv.ParseUint(hi, 16, 32)
	b, e2 := strconv.ParseUint(lo, 16, 32)
	must(e1)
	must(e2)
	return a<<32 | b
}

func posBytes(v uint64) []byte { b := make([]byte, 8); binary.BigEndian.PutUint64(b, v); return b }
```

- [ ] **Step 2: 테이블 정보(승인 컬럼, 키 타입, collation)**

```go
type reconTable struct {
	name, key, keyType, collate string // collate "" for a non-collatable key
	cols                            []string
}

// reconTables: the approved tables and columns (sink_approval.columns, schema.table.column) with their single-column
// primary key; tables the reconciler cannot order like the source are reported and left out.
func reconTables(ctx context.Context, src, sink *pgx.Conn, columns string) []reconTable {
	by := map[string][]string{}
	for _, c := range strings.Split(columns, ",") {
		if i := strings.LastIndex(c, "."); i > 0 {
			by[c[:i]] = append(by[c[:i]], c[i+1:])
		}
	}
	var out []reconTable
	for name, cols := range by {
		rows, e := src.Query(ctx, `SELECT a.attname, format_type(a.atttypid, NULL),
			CASE WHEN a.attcollation = 0 THEN '' WHEN co.collname = 'default'
			  THEN (SELECT datcollate FROM pg_database WHERE datname = current_database()) ELSE co.collname END
			FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
			LEFT JOIN pg_collation co ON co.oid = a.attcollation
			WHERE i.indrelid = $1::regclass AND i.indisprimary`, name)
		must(e)
		var keys [][3]string
		for rows.Next() {
			var k [3]string
			must(rows.Scan(&k[0], &k[1], &k[2]))
			keys = append(keys, k)
		}
		must(rows.Err())
		if len(keys) != 1 {
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_columns": len(keys)})
			continue
		}
		switch keys[0][1] { // key text must equal the sink's pk->>key rendering
		case "bigint", "integer", "smallint", "text", "character varying":
		default:
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_type": keys[0][1]})
			continue
		}
		if !slices.Contains(cols, keys[0][0]) { // the chunk query orders and reports by the key
			event("reconcile_unsupported_key", map[string]any{"table": name, "key_not_approved": keys[0][0]})
			continue
		}
		t := reconTable{name: name, key: keys[0][0], keyType: keys[0][1], collate: keys[0][2], cols: cols}
		if t.collate == "POSIX" {
			t.collate = "C"
		}
		if t.collate != "" {
			var n int
			must(sink.QueryRow(ctx, `SELECT count(*) FROM pg_collation WHERE collname=$1`, t.collate).Scan(&n))
			if n == 0 {
				event("reconcile_unsupported_key", map[string]any{"table": name, "collation": t.collate})
				continue
			}
		}
		out = append(out, t)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].name < out[j].name })
	return out
}

// sinkKey is the sink's key expression ordered like the source's key (for comparisons only); sinkKeyText is the
// key as text, equal to the source's key::text for the supported key types.
func (t reconTable) sinkKey() string {
	e := fmt.Sprintf("((pk->>'%s')::%s", t.key, t.keyType)
	if t.collate != "" {
		e += " COLLATE " + pgx.Identifier{t.collate}.Sanitize()
	}
	return e + ")"
}

func (t reconTable) sinkKeyText() string { return fmt.Sprintf("(pk->>'%s')", t.key) }
```

키 이름은 `sink_approval.columns`의 승인 컬럼이다. 승인 단계에서 plain identifier로 검사된 값이므로(`schema_check.go`의 `plainIdent`) SQL에 그대로 넣는다.

- [ ] **Step 3: 청크 하나 읽기 (원천)**

```go
type chunkRead struct {
	snap      string
	l0, l1    uint64
	rows      map[string]map[string]any // key text -> approved columns
	lastKey   string                    // "" when the chunk is empty
	full      bool                      // n rows read: more may follow
}

func l0Expr(node string) string {
	if node == "standby" {
		return "pg_last_wal_replay_lsn()::text"
	}
	return "pg_current_wal_insert_lsn()::text"
}

// readChunk reads keys after `after` ("" = from the start) or, with keys, exactly those keys.
func readChunk(ctx context.Context, src *pgx.Conn, node string, t reconTable, after string, keys []string, n, timeoutMS int) (chunkRead, error) {
	var r chunkRead
	var l0 string
	if e := src.QueryRow(ctx, "SELECT "+l0Expr(node)).Scan(&l0); e != nil {
		return r, e
	}
	r.l0 = lsnOf(l0)
	tx, e := src.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if e != nil {
		return r, e
	}
	defer tx.Rollback(ctx)
	if _, e = tx.Exec(ctx, fmt.Sprintf("SET LOCAL statement_timeout = %d", timeoutMS)); e != nil { // takes no snapshot
		return r, e
	}
	l1Expr := "pg_current_wal_insert_lsn()::text"
	if node == "standby" {
		l1Expr = "coalesce(pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn())::text" // NULL when not streaming
	}
	var l1 string
	if e = tx.QueryRow(ctx, "SELECT pg_current_snapshot()::text, "+l1Expr).Scan(&r.snap, &l1); e != nil {
		return r, e
	}
	r.l1 = lsnOf(l1)
	cols := strings.Join(t.cols, ", ")
	// Keys travel as text and are cast on the server (pgx does not encode a Go string as bigint).
	q := fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s WHERE %s > $1::text::%s ORDER BY %s LIMIT %d) x`,
		t.key, cols, t.name, t.key, t.keyType, t.key, n)
	args := []any{after}
	if keys != nil {
		q = fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s WHERE %s = ANY($1::text[]::%s[])) x`,
			t.key, cols, t.name, t.key, t.keyType)
		args = []any{keys}
	} else if after == "" {
		q = fmt.Sprintf(`SELECT %s::text, to_jsonb(x)::text FROM (SELECT %s FROM %s ORDER BY %s LIMIT %d) x`,
			t.key, cols, t.name, t.key, n)
		args = nil
	}
	rows, e := tx.Query(ctx, q, args...)
	if e != nil {
		return r, e
	}
	r.rows = map[string]map[string]any{}
	count := 0
	for rows.Next() {
		var k string
		var raw []byte
		if e = rows.Scan(&k, &raw); e != nil {
			return r, e
		}
		r.rows[k] = decodeRow(raw)
		r.lastKey = k
		count++
	}
	if e = rows.Err(); e != nil {
		return r, e
	}
	r.full = keys == nil && count == n
	return r, tx.Commit(ctx)
}
```

원천의 `key::text`와 싱크의 `pk->>key`는 지원 타입(정수, 문자)에서 같은 문자열이다. 그래서 두 쪽 키를 문자열로 합쳐 쓴다.

- [ ] **Step 4: 대기, 스냅샷 항목 확인, 싱크 쪽 키와 이력**

```go
type sinkSide struct{ c *pgx.Conn; slot string }

// waitApplied: until the cursor or quiet_pos reaches w (the collector proves an idle source, Handler.reconcileQuiet).
func (s sinkSide) waitApplied(ctx context.Context, w uint64, limit time.Duration) bool {
	_, e := s.c.Exec(ctx, `UPDATE sink_reconcile_progress SET wait_pos=$2, utc=now() WHERE slot=$1`, s.slot, posBytes(w))
	must(e)
	defer s.c.Exec(ctx, `UPDATE sink_reconcile_progress SET wait_pos=NULL WHERE slot=$1`, s.slot)
	end := time.Now().Add(limit)
	for time.Now().Before(end) {
		var ok bool
		must(s.c.QueryRow(ctx, `SELECT greatest(src_pos, coalesce(quiet_pos, src_pos)) >= $2 FROM sink_cursor WHERE slot=$1`,
			s.slot, posBytes(w)).Scan(&ok))
		if ok {
			return true
		}
		time.Sleep(200 * time.Millisecond)
	}
	return false
}

// snapshotEntry: the latest coverage record written by a snapshot (§6: history from a snapshot taken after the
// chunk's source snapshot must not be used).
func (s sinkSide) snapshotEntry(ctx context.Context) int64 {
	var seq int64
	must(s.c.QueryRow(ctx, `SELECT coalesce(max(seq), 0) FROM sink_coverage WHERE slot=$1
		AND state IN ('INITIAL_SNAPSHOT','GAP_RESYNCED','APPROVAL_RESYNCED')`, s.slot).Scan(&seq))
	return seq
}

// skipReason: the sink is not the state of one source position now (open GAP, approval catch-up).
func (s sinkSide) skipReason(ctx context.Context) string {
	var state string
	var catching bool
	must(s.c.QueryRow(ctx, `SELECT coalesce((SELECT state FROM sink_coverage WHERE slot=$1 ORDER BY seq DESC LIMIT 1), ''),
		coalesce((SELECT a.consistent_pos > c.src_pos FROM sink_approval a JOIN sink_cursor c USING (slot) WHERE a.slot=$1), false)`,
		s.slot).Scan(&state, &catching))
	switch {
	case state == "GAP":
		return "open_gap"
	case catching:
		return "approval_catching_up"
	}
	return ""
}

// sinkKeys: the sink's keys of t ordered like the source within (after, upTo]; upTo "" = no upper bound.
func (s sinkSide) sinkKeys(ctx context.Context, t reconTable, after, upTo string) []string {
	q := fmt.Sprintf(`SELECT %s FROM state_rows WHERE tbl=$1`, t.sinkKeyText())
	args := []any{t.name}
	if after != "" {
		args = append(args, after)
		q += fmt.Sprintf(` AND %s > $%d::text::%s`, t.sinkKey(), len(args), t.keyType)
	}
	if upTo != "" {
		args = append(args, upTo)
		q += fmt.Sprintf(` AND %s <= $%d::text::%s`, t.sinkKey(), len(args), t.keyType)
	}
	rows, e := s.c.Query(ctx, q, args...)
	must(e)
	var out []string
	for rows.Next() {
		var k string
		must(rows.Scan(&k))
		out = append(out, k)
	}
	must(rows.Err())
	return out
}

// pks: the sink's pk values of keys ({"<key>": value}); jsonb equality lets the (tbl, pk) indexes serve the lookup.
func (t reconTable) pks(keys []string) []string {
	out := make([]string, len(keys))
	for i, k := range keys {
		b, _ := json.Marshal(map[string]any{t.key: keyValue(k, t.keyType)})
		out[i] = string(b)
	}
	return out
}

// history of the given keys, ascending per key as the collector applied it.
// sinkReader is a connection or a transaction of the sink.
type sinkReader interface {
	Query(ctx context.Context, sql string, args ...any) (pgx.Rows, error)
}

func (s sinkSide) history(ctx context.Context, q sinkReader, t reconTable, keys []string) map[string][]change {
	rows, e := q.Query(ctx, fmt.Sprintf(`SELECT %s, row::text, deleted, src_pos, txn_key FROM raw_changes
		WHERE tbl=$1 AND pk = ANY($2::text[]::jsonb[]) ORDER BY 1, src_pos, src_seq, seq`, t.sinkKeyText()), t.name, t.pks(keys))
	must(e)
	out := map[string][]change{}
	for rows.Next() {
		var k string
		var row []byte
		var del bool
		var pos []byte
		var key string
		must(rows.Scan(&k, &row, &del, &pos, &key))
		var r map[string]any
		if row != nil {
			r = decodeRow(row)
		}
		out[k] = append(out[k], change{binary.BigEndian.Uint64(pos), key, r, del})
	}
	must(rows.Err())
	return out
}

// current: the sink's current rows of keys (state_rows, what cut exports); a missing or deleted row is absent.
func (s sinkSide) current(ctx context.Context, q sinkReader, t reconTable, keys []string) map[string]state {
	rows, e := q.Query(ctx, fmt.Sprintf(`SELECT %s, row::text, deleted FROM state_rows
		WHERE tbl=$1 AND pk = ANY($2::text[]::jsonb[])`, t.sinkKeyText()), t.name, t.pks(keys))
	must(e)
	out := map[string]state{}
	for rows.Next() {
		var k string
		var row []byte
		var del bool
		must(rows.Scan(&k, &row, &del))
		if !del && row != nil {
			out[k] = state{row: decodeRow(row)}
		}
	}
	must(rows.Err())
	for _, k := range keys {
		if _, ok := out[k]; !ok {
			out[k] = state{absent: true}
		}
	}
	return out
}
```

- [ ] **Step 5: 청크 판정과 재대사, 기록, 해제**

```go
type finding struct {
	key, kind string
	source    map[string]any
	sink      state
}

// judge compares one chunk read with the sink; keys whose latest candidate is undecided are returned apart.
func (s sinkSide) judge(ctx context.Context, node string, t reconTable, r chunkRead, keys []string) ([]finding, []string) {
	snap, e := parseSnapshot(r.snap)
	must(e)
	v := visibility{node: node, snap: snap, l0: r.l0, l1: r.l1}
	// History and current rows from one sink snapshot: the collector applies both in one transaction.
	tx, e := s.c.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	must(e)
	h, cur := s.history(ctx, tx, t, keys), s.current(ctx, tx, t, keys)
	must(tx.Rollback(ctx))
	var found []finding
	var undecidedKeys []string
	for _, k := range keys {
		want, last, ok := expectedState(v, h[k])
		if !ok {
			undecidedKeys = append(undecidedKeys, k)
			continue
		}
		if kind := classify(r.rows[k], want, t.cols); kind != "" {
			found = append(found, finding{k, kind, r.rows[k], want})
		} else if last && !sinkStateHolds(cur[k], want, t.cols) {
			// The history agrees with the source, but the current row does not hold its last entry.
			found = append(found, finding{k, "sink_state", r.rows[k], cur[k]})
		}
	}
	return found, undecidedKeys
}

func union(a map[string]map[string]any, b []string) []string {
	seen := map[string]bool{}
	var out []string
	for k := range a {
		seen[k] = true
		out = append(out, k)
	}
	for _, k := range b {
		if !seen[k] {
			out = append(out, k)
		}
	}
	sort.Strings(out)
	return out
}

func (s sinkSide) record(ctx context.Context, pass int, t reconTable, r chunkRead, found []finding) {
	tx, e := s.c.Begin(ctx)
	must(e)
	defer tx.Rollback(ctx)
	for _, f := range found {
		pk, _ := json.Marshal(map[string]any{t.key: keyValue(f.key, t.keyType)})
		src, _ := json.Marshal(f.source)
		var snk []byte
		if !f.sink.absent {
			snk, _ = json.Marshal(project(f.sink.row, t.cols))
		}
		_, e = tx.Exec(ctx, `INSERT INTO sink_reconcile(slot,pass,tbl,pk,kind,source_row,sink_row,snapshot,l1)
			VALUES($1,$2,$3,$4,$5,$6::jsonb,$7::jsonb,$8,$9)`, s.slot, pass, t.name, pk, f.kind, nullJSON(src), nullJSON(snk), r.snap, posBytes(r.l1))
		must(e)
	}
	_, e = tx.Exec(ctx, `INSERT INTO sink_reconcile_tables(slot,tbl,state,keys,pass) VALUES($1,$2,'DIVERGED',$3,$4)
		ON CONFLICT (slot,tbl) DO UPDATE SET state='DIVERGED', keys=EXCLUDED.keys, pass=EXCLUDED.pass, utc=now()`,
		s.slot, t.name, len(found), pass)
	must(e)
	must(tx.Commit(ctx))
	sample := []string{}
	for i, f := range found {
		if i == 5 {
			break
		}
		sample = append(sample, f.kind+":"+f.key)
	}
	event("reconcile_diverged", map[string]any{"table": t.name, "keys": len(found), "sample": sample, "pass": pass,
		"snapshot": r.snap, "l1": fmt.Sprintf("%X/%X", r.l1>>32, uint32(r.l1))})
}

func keyValue(k, typ string) any {
	if strings.Contains(typ, "int") {
		v, e := strconv.ParseInt(k, 10, 64)
		must(e)
		return v
	}
	return k
}

func nullJSON(b []byte) any {
	if b == nil || string(b) == "null" {
		return nil
	}
	return string(b)
}

// release: a DIVERGED table whose pass after the divergence ended with no finding is EQUAL again.
func (s sinkSide) release(ctx context.Context, t reconTable, pass int) {
	tag, e := s.c.Exec(ctx, `UPDATE sink_reconcile_tables SET state='EQUAL', utc=now()
		WHERE slot=$1 AND tbl=$2 AND state='DIVERGED' AND pass < $3`, s.slot, t.name, pass)
	must(e)
	if tag.RowsAffected() == 1 {
		event("reconcile_released", map[string]any{"table": t.name, "pass": pass})
	}
}
```

- [ ] **Step 6: 주 루프**

```go
// reconcile <source-dsn> <sink-dsn> <slot> <primary|standby>: one ordinary connection to the collection node
// under its own account (eidos_reconcile), chunks in key order over every approved table, one pass after another.
func reconcile(sourceDSN, sinkDSN, slot, node string) {
	cfg := reconcileSettings()
	ctx := context.Background()
	// Its own account of one session (docs/SOURCE-DBA-CHECKLIST-PG.md §4): a session of a stopped reconciler can
	// still count against the limit for a moment, so a refused connection is tried again.
	var src *pgx.Conn
	var e error
	for i := 0; ; i++ {
		if src, e = pgx.Connect(ctx, sourceDSN); e == nil || i == 10 {
			break
		}
		event("reconcile_source_retry", map[string]any{"error": e.Error()})
		time.Sleep(2 * time.Second)
	}
	must(e)
	defer src.Close(ctx)
	c, e := pgx.Connect(ctx, sinkDSN)
	must(e)
	defer c.Close(ctx)
	for { // the collector creates sink_cursor at its first start; the schema below alters it
		var ready bool
		must(c.QueryRow(ctx, `SELECT to_regclass('sink_cursor') IS NOT NULL`).Scan(&ready))
		if ready {
			break
		}
		time.Sleep(5 * time.Second)
	}
	_, e = c.Exec(ctx, reconcileSchema)
	must(e)
	s := sinkSide{c, slot}
	pass := 0
	for {
		var version int
		var columns string
		if c.QueryRow(ctx, `SELECT version, columns FROM sink_approval WHERE slot=$1`, slot).Scan(&version, &columns) != nil || version == 0 {
			event("reconcile_no_approval", map[string]any{"slot": slot})
			time.Sleep(5 * time.Second)
			continue
		}
		tables := reconTables(ctx, src, c, columns)
		if len(tables) == 0 {
			event("reconcile_no_tables", map[string]any{"slot": slot, "version": version})
			time.Sleep(30 * time.Second)
			continue
		}
		// Passes only grow, also across approval versions: release compares a DIVERGED table's pass with later ones.
		start, after := "", ""
		var pv, pp int
		var ptbl string
		var plast *string
		if c.QueryRow(ctx, `SELECT version, pass, tbl, last_key FROM sink_reconcile_progress WHERE slot=$1`, slot).
			Scan(&pv, &pp, &ptbl, &plast) == nil {
			if pv == version && pp >= pass {
				pass, start = pp, ptbl
				if plast != nil {
					after = *plast
				}
				event("reconcile_resumed", map[string]any{"pass": pass, "table": ptbl, "after": after})
			} else if pp >= pass {
				pass = pp + 1
			}
		}
		if pass == 0 {
			pass = 1
		}
		changed := false
		for !changed {
			for _, t := range tables {
				if start != "" && t.name < start {
					continue
				}
				if t.name != start {
					after = ""
				}
				start = ""
				var ok bool
				if after, ok = s.table(ctx, cfg, src, node, t, version, pass, after); !ok {
					changed = true // the approval version changed: start a new pass with its columns
					break
				}
				after = ""
			}
			if changed {
				break
			}
			event("reconcile_pass", map[string]any{"pass": pass, "tables": len(tables), "version": version})
			if cfg.passes > 0 && pass >= cfg.passes {
				return
			}
			pass++
		}
	}
}

// table reconciles t from after to its end; false when the approval version changed meanwhile.
func (s sinkSide) table(ctx context.Context, cfg reconcileConfig, src *pgx.Conn, node string, t reconTable, version, pass int, after string) (string, bool) {
	// unsettled: keys left without a verdict in this pass (undecided band, failed recheck); the table is released
	// only by a pass that judged every key and found nothing. A resumed pass did not see its earlier chunks.
	n, findings, unsettled := cfg.chunk, 0, 0
	if after != "" {
		unsettled++
	}
	for {
		save := func(last string) {
			_, e := s.c.Exec(ctx, `INSERT INTO sink_reconcile_progress(slot,version,pass,tbl,last_key) VALUES($1,$2,$3,$4,$5)
				ON CONFLICT (slot) DO UPDATE SET version=$2, pass=$3, tbl=$4, last_key=$5, utc=now()`, s.slot, version, pass, t.name, last)
			must(e)
		}
		for governorMode() != "NORMAL" {
			time.Sleep(time.Second)
		}
		var v int
		must(s.c.QueryRow(ctx, `SELECT version FROM sink_approval WHERE slot=$1`, s.slot).Scan(&v))
		if v != version {
			event("reconcile_version_changed", map[string]any{"from": version, "to": v})
			return "", false
		}
		if why := s.skipReason(ctx); why != "" {
			event("reconcile_wait_sink", map[string]any{"table": t.name, "reason": why})
			time.Sleep(5 * time.Second)
			continue
		}
		save(after)
		entry := s.snapshotEntry(ctx)
		r, e := readChunk(ctx, src, node, t, after, nil, n, cfg.timeoutMS)
		if e != nil {
			var ok bool
			if n, ok = nextChunkSize(n, cfg.minChunk); ok {
				event("reconcile_chunk_retry", map[string]any{"table": t.name, "rows": n, "error": e.Error()})
				continue
			}
			event("reconcile_stalled", map[string]any{"table": t.name, "error": e.Error()})
			return "", true
		}
		if !s.waitApplied(ctx, r.l1, cfg.wait) {
			event("reconcile_wait_timeout", map[string]any{"table": t.name, "l1": fmt.Sprintf("%X/%X", r.l1>>32, uint32(r.l1))})
			continue
		}
		if s.snapshotEntry(ctx) != entry {
			event("reconcile_chunk_dropped", map[string]any{"table": t.name, "reason": "snapshot_entry"})
			continue
		}
		upTo := r.lastKey
		if !r.full {
			upTo = ""
		}
		keys := union(r.rows, s.sinkKeys(ctx, t, after, upTo))
		found, und := s.judge(ctx, node, t, r, keys)
		if len(und) > 0 {
			unsettled += len(und)
			event("reconcile_undecided", map[string]any{"table": t.name, "keys": len(und)})
		}
		if len(found) > 0 {
			ks := make([]string, len(found))
			for i, f := range found {
				ks[i] = f.key
			}
			rr, e := readChunk(ctx, src, node, t, "", ks, 0, cfg.timeoutMS)
			if e == nil && s.waitApplied(ctx, rr.l1, cfg.wait) && s.snapshotEntry(ctx) == entry {
				again, und2 := s.judge(ctx, node, t, rr, ks)
				unsettled += len(und2)
				if len(again) > 0 {
					s.record(ctx, pass, t, rr, again)
					findings += len(again)
				} else if len(und2) == 0 {
					event("reconcile_transient", map[string]any{"table": t.name, "keys": len(found)})
				}
			} else {
				unsettled += len(found)
				event("reconcile_recheck_skipped", map[string]any{"table": t.name, "keys": len(found)})
			}
		}
		if !r.full {
			if findings == 0 && unsettled == 0 {
				s.release(ctx, t, pass)
			}
			return "", true
		}
		after = r.lastKey
		time.Sleep(cfg.gap)
	}
}
```

- [ ] **Step 7: 빌드와 단위 시험**

Run: `cd src/cdc && go vet . && go test . && go build -o ../../experiments/cdc/eidos-cdc.exe .`
Expected: PASS, 바이너리 생성. 출력 경로는 하네스가 쓰는 기본 `EIDOS_CDC_BIN`(`experiments/vslice/vslice.py:13`)이다.

- [ ] **Step 8: 커밋** — `src/cdc/reconcile.go`, `src/cdc/main.go`

---

## Chunk 4: 하네스와 문서

### Task 10: 설계 문서 반영

**Files:**
- Modify: `docs/RECONCILIATION-DESIGN-20261030.md`

- [ ] **Step 1: 고칠 곳**
  - §4: `DIVERGED`를 `sink_coverage`가 아니라 `sink_reconcile_tables`(테이블별 `DIVERGED`/`EQUAL`, 키 개수, 바퀴)에 기록한다. 이유(`sink_coverage`의 마지막 행을 현재 상태로 읽는 곳들)를 함께 적는다.
  - §4 해제: 운영자 재수집은 `eidos-cdc reconcile-resync`로 요청하고, 수집기가 같은 blocking 스냅샷 경로로 처리한다(새 경로).
  - §3 X4 스탠바이: `>= L1` → `> L1`, `L1` 동일 값은 판정 불가.
  - §6 xid: `xid:lsn` 형식 [관측](`txn_key` 실제 값)으로 바꾼다.
  - §8: v1은 단일 컬럼 기본 키와 정수·문자 키 타입만 대사하고, 그 밖은 `reconcile_unsupported_key`로 건너뛴다는 한계와 후속 항목을 추가한다.
  - §3: 판정에 싱크 현재 상태(`state_rows`) 확인을 더한다. 기대 변경이 그 키의 마지막 이력이면 `state_rows`도 그 값이어야 하고, 아니면 종류 `sink_state`로 기록한다.
  - §4 해제: 운영자 재수집은 스냅샷에 없는 싱크 행을 tombstone하고, 원천에서 빈 테이블은 시작 시 싱크 행을 모두 tombstone한다. 해제는 판정 불가나 2차 확인 실패가 없는 바퀴에서만 한다.
  - §3 구성 요소: v1에서는 하네스가 대사기를 띄운다. `collector-supervise`가 띄우는 방식은 후속 항목으로 옮긴다.
- [ ] **Step 2: 도구 초안으로 문장을 받아 사실 점검 후 반영하고 용어 검사**

### Task 11: 하네스 `v1_reconcile.py`

**Files:**
- Modify: `experiments/vslice/vslice.py:55` (`reset()`의 `DROP TABLE` 목록에 `sink_reconcile, sink_reconcile_progress, sink_reconcile_tables, sink_resync_request` 추가)
- Create: `experiments/vslice/v1_reconcile.py`

- [ ] **Step 1: 하네스 작성**

`spike_quiet.py`의 구조를 따른다: `Slice` + `collector-supervise`, `approve()`, `events()`, `SourceLog`, `summary.json`.

```python
"""Test: chunk reconciliation (docs/RECONCILIATION-DESIGN-20261030.md) next to the collector under collector-supervise.

  R1 normal     50 tx/s writer with a few hot keys, two full passes: no finding, no reconcile_transient
  R2 inject     (1) sink state_rows values changed, (2) sink rows deleted, (3) public.defect out of the publication
                while it is updated: each table DIVERGED with those keys only; a cut with it refused (reconcile_diverged)
  R3 repair     eidos-cdc reconcile-resync per table: the collector restarts (75), reads it again; the next pass
                releases it; the sink equals the source
  R4 idle       no writer: waits end through quiet_pos, chunks complete
  R5 governor   the controller's mode PAUSED for 20 s: no reconciler statement in the source log meanwhile
  R6 restart    reconciler killed mid-pass and started again: it resumes from sink_reconcile_progress
  R7 standby    (--node standby) a transaction open on the primary across chunk reads, committed after: no finding
  R8 unapproved a writer on an unapproved table only: waits end through quiet_pos

  python v1_reconcile.py <out> <bin-dir> [--node primary|standby]
"""
```

준비와 도우미:

```python
import argparse, json, os, re, subprocess, threading, time
from pathlib import Path

import vslice
import cdc_matrix as cm
from vslice import Slice, SourceLog, Controller
from s6_least_privilege import JOB_MIB
from v1_schema import PUB, sql

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('bin_dir')
ap.add_argument('--node', choices=('primary', 'standby'), default='primary')
a = ap.parse_args()
os.environ['EIDOS_VS_BIN'] = a.bin_dir
SLOT, TABLES = 'vs_reconcile', 'public.defect,public.inspection,public.lot'
s = Slice(Path(a.out), a.bin_dir, SLOT, node=a.node, job_mib=JOB_MIB)
catalog = s.store / 'catalog.sqlite'
s.store.mkdir(parents=True, exist_ok=True)
s.supervise = (catalog, 5)
s.reset()
SRC = f'postgres://eidos_reconcile:{cm.PW}@127.0.0.1:{s.engine.nodes[a.node]}/eidosmes?application_name=eidos-reconcile'
APP = 'app=eidos-reconcile user=eidos_reconcile '  # SourceLog line prefix of the reconciler's statements
RLOG = s.out / 'reconcile.jsonl'
res = {'node': a.node}


def sink(q):
    return cm.psql('eidos-cdc-sink', s.engine.sink_db, q)


def approve(note):  # as spike_quiet.py
    r = subprocess.run([str(s.fanout), 'schema-approve', str(catalog), s.engine.verify_dsn, PUB, 'reconcile', TABLES],
                       capture_output=True, text=True)
    s.note('approved', note=note, out=r.stdout[-300:])


def revents(kind, since=0):
    lines = RLOG.read_text().splitlines() if RLOG.exists() else []
    return [e for e in (json.loads(l) for l in lines[since:] if l.startswith('{')) if e.get('type') == kind]


def mark():
    return len(RLOG.read_text().splitlines()) if RLOG.exists() else 0


def wait_event(kind, since, n=1, timeout=900, pred=lambda e: True):
    t = time.time()
    while time.time() - t < timeout:
        got = [e for e in revents(kind, since) if pred(e)]
        if len(got) >= n:
            return got
        time.sleep(1)
    raise RuntimeError(f'{kind} x{n} not seen in {timeout} s')


class Reconciler:
    def __init__(self):
        env = dict(os.environ, EIDOS_RECONCILE_CHUNK='500', EIDOS_RECONCILE_GAP_MS='200', EIDOS_CONTROL_URL=vslice.CONTROL)
        self.p = subprocess.Popen([str(cm.BIN), 'reconcile', SRC, s.sink, SLOT, a.node],
                                  stdout=RLOG.open('a'), stderr=(s.out / 'reconcile.err').open('a'), env=env)

    def kill(self):
        self.p.kill()
        self.p.wait()
```

단계(위에서 아래 순서로 한 실행 안에서 돈다). 각 단계 결과는 `res[<R>]`에 넣고 `s.note()`로 남긴다.

- 시작: `log = SourceLog(); log.enable()`(실행 끝에 `disable()`), `approve('initial')`, `s.start()`, `s.wait_started()`. `ctl = Controller(s.out / 'control', a.bin_dir, vslice.healthy_metrics())`, `ctl.wait_mode('NORMAL')`. 그 뒤 `rec = Reconciler()`.
- R1: `m = mark()`, `w = s.writer(120)`. 기다린 뒤 `s.writer_result(w)`, `wait_event('reconcile_pass', m, n=2)`. 검사: `revents('reconcile_diverged', m) == []`, `revents('reconcile_transient', m) == []`.
- R4: writer 없이 `m = mark()`, `wait_event('reconcile_pass', m)`. 검사: `revents('reconcile_wait_timeout', m) == []`, `sink("SELECT quiet_pos IS NOT NULL FROM sink_cursor WHERE slot='vs_reconcile'") == 't'`.
- R8: postgres로 발행 밖 테이블 `public.r8_scratch(id bigserial PRIMARY KEY, t timestamptz)`를 만든다. `mes_audit`는 수집기가 스트림하므로 쓰지 않는다. 시작 전에 `sink_cursor.src_pos`와 `quiet_pos`를 적는다. 스레드로 60초 동안 1초마다 `sql("INSERT INTO public.r8_scratch(t) VALUES (now())")`를 실행하고, 그동안 `wait_event('reconcile_pass', m)`. 검사: `src_pos`는 그대로이고, `quiet_pos`는 시작 전 값보다 커졌고, `reconcile_wait_timeout`이 0건이다. 끝나면 테이블을 지운다.
- R5: `log` 구간을 잰다. `ctl.feeding.clear()` 후 3초 기다려 지표 나이가 2초를 넘게 하고, `t0 = time.time()`. 20초 뒤 `t1 = time.time()`, `ctl.feeding.set()`. 검사: `log.lines(t0, t1)` 중 `APP`을 포함하는 문장 줄이 0건이다. 재개 후 `wait_event('reconcile_pass', mark())`.
- R6: `sink("SELECT last_key FROM sink_reconcile_progress WHERE slot='vs_reconcile'")`가 빈 값이 아니게 될 때까지 0.2초마다 확인한다. 그러면 `rec.kill()`을 먼저 하고, 그 뒤에 `pass, tbl, last_key`를 읽어 적는다(죽기 전에 읽으면 다음 청크로 넘어갈 수 있다). 이어서 `m = mark()`, `rec = Reconciler()`. 검사: `wait_event('reconcile_resumed', m)[0]`의 `pass`와 `table`이 적은 값과 같다.
- R2: writer는 멈춘 상태다.
  ```python
  first = lambda tbl: f"SELECT pk FROM state_rows WHERE tbl='{tbl}' AND NOT deleted ORDER BY pk LIMIT 3"
  sink(f"UPDATE state_rows SET row = row || '{{\"station\": \"R2-INJ\"}}' WHERE tbl='public.inspection' AND pk IN ({first('public.inspection')})")  # ①
  sink(f"DELETE FROM state_rows WHERE tbl='public.lot' AND pk IN ({first('public.lot')})")  # ②
  sql(f'ALTER PUBLICATION {PUB} DROP TABLE public.defect')  # ③
  sql("UPDATE public.defect SET station = 'R2-' || defect_id WHERE defect_id IN (SELECT defect_id FROM public.defect ORDER BY 1 LIMIT 3)")
  sql(f'ALTER PUBLICATION {PUB} ADD TABLE public.defect')
  ```
  `m = mark()` 후 세 테이블 모두 `wait_event('reconcile_diverged', m, n=3)`. 검사: inspection과 lot은 `keys == 3`이고 기록 종류가 `sink_state`, defect는 `keys == 3`이고 `differ`다(`sink("SELECT tbl, kind, count(*) FROM sink_reconcile WHERE slot='vs_reconcile' GROUP BY 1,2")`). `s.cut()`의 결과가 `type == 'cut_refused'`, `reason == 'reconcile_diverged'`다. 단, `cut`은 열린 `GAP`과 schema fence를 먼저 검사하므로, ③에서 발행 변경이 그것들을 낳았으면(`s.coverage() == 'GAP'` 또는 다른 `reason`) 이 검사는 하지 않고 그 결과를 기록한다. 그때는 ①②만으로 다시 확인하도록 ③을 빼고 한 번 더 돌린다.
- R3: 세 테이블을 한 요청으로 `subprocess.run([str(cm.BIN), 'reconcile-resync', s.sink, SLOT, TABLES])`. 수집기 로그(`collector.jsonl`)에서 `resync_restart`와 그 뒤 `approval_applied`를 기다린다. 이어서 `wait_event('reconcile_released', m, n=3)`. 검사: `s.verify()`의 `state_equal`, `s.cut()`의 `exit == 0`, `sink_resync_request`의 `done_utc`가 모두 채워짐.
- R7(`--node standby`만): 청크 안 키 하나를 골라 백그라운드 스레드에서 `sql("BEGIN; UPDATE public.lot SET line = line WHERE lot_id = (SELECT min(lot_id) FROM public.lot); SELECT pg_sleep(20); COMMIT")`를 실행하고, 그동안 `wait_event('reconcile_pass', mark())`. 검사: 그 구간에 `reconcile_diverged`와 `reconcile_transient` 0건. 같은 키가 `reconcile_undecided`로 나오는 것은 허용한다.
- 공통 검사(끝): `log.lines(s.t0, time.time())` 중 `APP`을 포함하고 `statement:`나 `execute `가 `INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|TRUNCATE`로 시작하는 줄 0건(대사기 전용 계정 `eidos_reconcile`과 `application_name`으로 거른다), R2-③ 외 `GAP` 0건, `rec.kill()`, `ctl.close()`, `s.stop()`, `summary.json` 기록.

- [ ] **Step 2: 실행과 보관**

```bash
export EIDOS_VS_BIN=$D/bin-reconcile
python experiments/vslice/v1_reconcile.py <out>/v1-reconcile-20261031 "$EIDOS_VS_BIN"
python experiments/vslice/v1_reconcile.py <out>/v1-reconcile-20261031-standby "$EIDOS_VS_BIN" --node standby
```

실행마다 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/<run>/`에 base-commit.txt, uncommitted.diff, untracked.tar, binary-hashes.txt, NOTE.txt를 둔다.

- [ ] **Step 3: 회귀 실측** — `spike_quiet.py`(유휴 판정 경로가 `reconcileQuiet` 분기로 바뀌었으므로)와 `v1_approval_apply.py`를 다시 돌린다.

- [ ] **Step 4: 결과 보고서와 환경 노트 반영(도구 초안), 커밋**
