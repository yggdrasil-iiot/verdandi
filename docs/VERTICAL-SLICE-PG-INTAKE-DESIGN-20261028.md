# 수직 기능 설계: PostgreSQL LOT 자료 요청 수용 흐름 (2026-10-28)

## 0. 문서 성격
- 2026-10-27에 결정된 첫 번째 수직 기능 설계 문서이다. 소유자는 범위를 확장하기 전에 하나의 좁은 종단 간 워크플로를 먼저 끝내라는 검토자 A 권고를 채택했다.
- 소유자가 2026-10-28에 이 설계와 §7의 제안값을 확정했다. 구현은 S1부터 시작한다. 작업 브랜치는 `vertical-slice-pg-intake`이다.
- 소유자 결정 사항:
  - 수집 경로는 Debezium Engine을 채택한다 (`docs/DECISION-CDC-PG-ADAPTER-20261028.md`).
  - 보존 데이터는 PostgreSQL 싱크에 유지한다.
  - 시나리오는 합성 데이터를 사용한 MES 스타일의 LOT 및 검사 스키마이다.
  - `fast-protection-test-design` 브랜치를 병합한 후 `main`에서 브랜치를 분기한다.

## 1. 목표와 완료 기준
- 하나의 흐름을 구현한다: 승인된 원천 → 보존 데이터 → 여러 소비자 변환 → 장애 복구 → 원천 오프라인 계산.
- 완료 기준 (모두 측정되어 결과 보고서에 기록된다):
  1. 소비자를 추가(1 → 3 → 6)해도 원천 읽기 동작이 변경되지 않는다. 원천 SQL 문 수와 원천 연결 수가 동일하게 유지되며, 오직 1개의 복제 연결만이 원천을 읽는다.
  2. 원천 컨테이너가 중지된 상태에서 보존 데이터에 대한 신규 소비자 요청이 성공한다. 마지막 보존 위치보다 최신 데이터를 요구하는 요청은 명시적인 사유와 함께 거부된다.
  3. 수집기, 컨트롤러, 워커를 강제 종료한 후 누락 행 0건, 중복 행 0건이어야 하며, 복제 슬롯으로부터의 WAL 스트리밍 외에는 원천 재읽기가 발생하지 않는다.
  4. Governor가 수집 지표를 수신하여 수집을 보호한다. 소비자가 먼저 지연되거나 거부된다.

## 2. 현재 자산과 빈틈
| 영역 | 지금 있는 것 | 빈틈 |
| :--- | :--- | :--- |
| 수집 | `experiments/cdc/dbz` (Debezium Engine 3.7.0.Final 연결 코드, 2026-10-28에 24회 장애 매트릭스 통과) | 시험 테이블 `cdc_src(id,val,note,ver)` 및 싱크 `sink_rows`에 하드코딩되어 있다. |
| 보존 | PostgreSQL 싱크 테이블 `sink_rows`, `sink_txns`, `sink_cursor`, `sink_coverage` (`src/cdc/sink.go`) | 원천 테이블별 일반화된 스키마가 없다. 변경 이력이 보존되지 않는다 (현재 상태 및 감사 정보만 유지). |
| 변환 | DuckDB SQL 단계의 combo DAG, 불변 입력 `Obj{Path, SHA, Bytes, Rows}` 및 매니페스트 (`src/main.go`, `src/combo_recovery.go`) | 입력이 보존된 CDC 데이터가 아니라 직접 SELECT 추출(`src/pgseed.go`) 또는 CSV에서 유입된다. |
| 작업 서비스 | `src/task_service.go` (`/submit`, 고정 spec SHA, 3회 시도, `publication_intents`를 통한 게시, `src/controller_recovery.go`의 복구) | 있는 그대로 재사용 가능하다. |
| Admission·Governor | `src/internal/control/control.go` (연산(`compute`), 수집(`capture`), 압축(`compact`)을 위한 NORMAL/DEGRADED/PAUSED 모드, `Admit`, `Credit("source")`, 127.0.0.1:58102의 HTTP 컨트롤러) | 입력이 원천 프로브 지연시간과 호스트 지표뿐이다. 복제 슬롯 지연, 보존 WAL, 복제 슬롯 상태가 입력되지 않는다. Go에서 `/metrics`로 공급하는 지표가 없다 (Python 하네스가 수행함). 현재는 원천이 비정상이면 수집도 일시 중지하므로, 로그 기반 수집의 경우 WAL 보존 위험이 발생한다. |
| 계측 | `source_read` 이벤트, `application_name`별 `pg_stat_activity` 집계, 서버 SQL 로그에 대한 Python 감사 (`experiments/control/audit_*.py`) | CDC 경로에 대한 소비자별 원천 읽기 카운터가 없다. |

## 3. 구조
```text
원천 PostgreSQL 16 (MES 스키마)
   │ WAL (복제 슬롯 1개, 연결 1개)
   ▼
수집기: Debezium Engine + Eidos 연결 코드 (Java, -Xmx256m)
   │ 원천 트랜잭션 1건 = 싱크 트랜잭션 1건, 싱크 커밋 후 ACK
   ▼
보존 싱크 PostgreSQL: 변경 이력 + 현재 상태 + 커서·커버리지
   │ 시점 고정 사본 (싱크에서만 읽음)
   ▼
불변 세그먼트 + 매니페스트 (SHA) → 카탈로그
   │
   ▼
Admission → 작업 서비스 → DuckDB 변환 → 게시
        ▲
     Governor ← 수집 지표 (복제 슬롯 지연, 보존 WAL, 복제 슬롯 상태, 싱크 커밋 지연)
```

### 3.1 원천과 시나리오
- PostgreSQL 16 환경을 사용하며, `eidos-cdc-primary`, `eidos-cdc-standby`, `eidos-cdc-sink` 컨테이너를 재사용한다 (`experiments/cdc/cdc_env.py`).
- 스키마 (합성 MES):
```sql
lot(lot_id text PRIMARY KEY, product text, line text, started_at timestamptz, state text)
inspection(insp_id bigint PRIMARY KEY, lot_id text, station text, measured_at timestamptz, value double precision, result text)
defect(defect_id bigint PRIMARY KEY, lot_id text, station text, code text, qty int)
```
- seeder가 초기 이력을 채운다.
- writer 프로그램이 고정 속도로 실시간 스트림(신규 LOT, 검사, 결함 기록, LOT 상태 변경, 드문 삭제)을 생성한다.
- 모든 테이블은 프라이머리 키를 가진다.
- 수집 도중 DDL 변경은 범위 밖이다.

### 3.2 수집기 일반화
- 수집 대상 테이블은 코드가 아니라 설정(`table.include.list`)에서 지정한다.
- 보존 싱크의 일반화된 싱크 스키마:
```sql
raw_changes(seq bigserial PRIMARY KEY, tbl text, pk jsonb, row jsonb, deleted boolean, src_pos bytea, src_seq int, txn_key text)
state_rows(tbl text, pk jsonb, row jsonb, deleted boolean, src_pos bytea, src_seq int, PRIMARY KEY (tbl, pk))
sink_txns, sink_cursor, sink_coverage  -- 현재 계약에서 유지
```
- `raw_changes`는 추가만 하는 변경 이력이다.
- `state_rows`는 (src_pos, src_seq) 기준의 기존 보호된 upsert를 그대로 쓰는 현재 상태 테이블이다.
- 툼스톤을 사용하는 재동기화는 테이블별로 동작한다.
- 2026-10-28에 검증된 계약을 변경 없이 유지한다: 원천 트랜잭션 1건 = 싱크 트랜잭션 1건(행, `sink_txns` 키 및 커서), 싱크 커밋 후에만 ACK 전달, GAP 기록 및 재동기화로 해소, 미완료 재동기화 재시작.
- 코드는 테스트와 함께 `experiments/cdc/dbz`에서 `src/intake-pg/`(Maven)로 이동한다.
- `src/cdc`는 검증 도구로 유지되며, `eidos-cdc verify` 명령을 MES 테이블 대상으로 확장한다.
- 장애 매트릭스(6종 장애 × 프라이머리 및 스탠바이)를 본 단계의 정확성 관문으로서 MES 스키마에서 재실행한다.

### 3.3 시점 고정 사본
- 시점 고정 사본은 커밋된 단일 싱크 위치 P(`sink_cursor`)에서 선택된 테이블들의 상태이며, 싱크에 대해서만 단일 REPEATABLE READ 트랜잭션으로 읽는다.
- 각 테이블은 `Obj{Path, SHA, Bytes, Rows}` 메타데이터를 갖는 불변 CSV 세그먼트로 변환된다.
- 시점 고정 사본 매니페스트는 P, 원천 LSN, 대상 테이블, 객체, 커버리지 상태를 기록한다.
- 카탈로그(`catalog.sqlite`)에 시점 고정 사본을 등록한다.
- 최신 커버리지 기록이 GAP(열린 GAP)인 동안에는 시점 고정 사본 생성이 거부된다.
- 메인 모듈에 pgx로 싱크에 접속하는 신규 Go 서브커맨드 `cut`을 추가한다.

### 3.4 소비자 변환
- 시점 고정 사본을 대상으로 실행되는 초기 DuckDB SQL 기반 소비자 변환 3종:
  - (a) 라인 및 제품별 수율 (합격 검사 수 / 전체 검사 수)
  - (b) 스테이션 및 코드별 결함 파레토
  - (c) LOT 추적: 검사 및 결함 기록을 포함한 단일 LOT 추적
- 추가 소비자는 새로운 SQL 사양으로 추가한다.
- 각 소비자 요청은 Admission 및 기존 작업 서비스(`/submit`, 고정 spec SHA, 3회 시도, `publication_intents`를 통한 게시)를 거친다.
- 소비자는 시점 고정 사본 파일만 읽으며, 원천에 절대 연결하지 않는다.

### 3.5 Governor 통합
- Python이 아닌 Go에서 새로운 수집 지표를 공급한다: 바이트 단위 복제 슬롯 지연, 보존 WAL, 복제 슬롯 상태(`wal_status`, `conflicting`), 싱크 커밋 지연시간, 마지막으로 영속된 위치.
- 정책 변경: 원천 지연시간으로 인해 스트리밍 수집이 일시 중지되지 않는다 (로그 기반 수집의 일시 중지는 보존 WAL만 증가시킨다).
- 소비자는 원천을 건드리지 않으므로, 싱크 또는 호스트 부하 발생 시 소비자가 먼저 지연되거나 거부된다.
- 과도한 원천 읽기(초기 동기화 및 재동기화 스냅샷)는 `Credit("source")` 및 NORMAL 모드를 요구한다.
- 보존 WAL이 경고 수준을 초과하면 적색 상태로 표시하고 감사 기록을 남긴다.
- 수집기 프로세스는 JVM 힙에 `-Xmx256m`을 적용하여 안정 상태 메모리(RSS) 약 300MB의 메모리 예산을 갖는 Local Executor Job에서 구동된다.

### 3.6 장애 복구
- 수집기, 컨트롤러, 워커를 고정된 장애 지점 및 무작위 지점에서 강제 종료한다.
- 각 컴포넌트는 복제 슬롯으로부터의 WAL 스트리밍 외에는 원천을 다시 읽지 않고 영속 상태(싱크 커서, 카탈로그, 작업 저널)로부터 작업을 재개한다.

### 3.7 원천 오프라인 계산
- 원천 컨테이너를 중지한다.
- 기존 시점 고정 사본에 대해 신규 소비자 요청을 제출하며, 이는 반드시 성공해야 한다.
- 마지막 보존 위치보다 최신의 데이터를 요구하는 요청은 명시적인 사유(신규 Admission 사유, 구체적 명칭은 구현 시 확정)와 함께 거부된다.

## 4. 측정과 증거
- 원천 읽기: 1, 3, 6개 소비자에 대해 원천의 PostgreSQL 서버 문장 로그(`log_statement=all`) 및 `application_name`별로 그룹화된 `pg_stat_activity`를 계측한다. 예상 결과: 소비자나 시점 고정 사본으로부터의 원천 SQL 실행이 없어야 하며, 오직 복제 연결 1개만 존재해야 한다.
- 정확성: MES 테이블로 확장된 `eidos-cdc verify`를 수행하고, 원천 중지 전에 동일한 LSN에서 원천과 모든 시점 고정 사본 간 대사를 수행한다.
- 결과는 `docs/VERTICAL-SLICE-PG-INTAKE-RESULT-<date>.md`에 기록한다.
- 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 아래에 보관한다.

## 5. 단계
| 단계 | 산출물 | 판정 기준 |
| :--- | :--- | :--- |
| S1 원천·수집기 일반화 | MES 스키마, seeder 및 writer, 일반화된 연결 코드 및 싱크, 확장된 verify | MES 스키마 대상 장애 매트릭스 통과 (누락/초과/불일치 0건, ACK 위반 0건, GAP 표출) |
| S2 시점 고정 사본 | `cut` 서브커맨드, 매니페스트, 카탈로그 | 시점 고정 사본이 동일 LSN에서의 원천 상태와 일치함, 열린 GAP 상태에서는 거부됨 |
| S3 소비자 | Admission 및 작업 서비스를 거치는 3개 소비자 SQL 사양 | 출력이 1회 게시됨, 재제출 시 멱등성 유지 |
| S4 Governor 통합 | Go에서 공급하는 수집 지표, 정책 변경, Job 내 수집기 | 원천 지연시간 하에서도 수집이 지속됨, 부하 시 소비자가 먼저 거부됨 |
| S5 복구·오프라인·증거 | kill 시나리오, 원천 오프라인 계산, 원천 읽기 계측, 결과 보고서 | §1 완료 기준 1~4 충족 |

## 6. 범위 밖
- 수집 도중 DDL 변경, 프라이머리 키가 없는 테이블, 대용량 값(`REPLICA IDENTITY FULL` 설정이 없으면 변경되지 않은 TOAST 컬럼은 Debezium Engine에서 플레이스홀더로 전송됨; MES 스키마는 대용량 텍스트를 배제함).
- MySQL, SQL Server, Oracle 지원.
- Kubernetes Executor.
- 보존 데이터의 compaction 및 가비지 컬렉션.
- 읽기 전용 최소 권한 계정 (별도 추적).
- Debezium Engine의 원천 보호 측정 (비교 계획 §6에서 별도 계획됨).

## 7. 소유자 확정 사항 (2026-10-28)
- 소비자 집합은 §3.4의 3종이고, 시나리오의 writer 속도는 50 tx/s이다.
- `raw_changes`는 수직 기능 안에서 전체 이력을 보존한다(보존 기한 없음).
- Governor의 보존 WAL 경고 수준은 `max_slot_wal_keep_size`의 50%이다(시험 컨테이너에서는 256MB의 50%).
