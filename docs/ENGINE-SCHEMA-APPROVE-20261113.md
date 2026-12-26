# 엔진별 스키마 승인과 collector-supervise (2026-11-13)

## 0. 문서 성격
* 성격: `docs/RESYNC-LIFECYCLE-20261113.md` (PR1, #44) 후속 계획의 PR2 기록으로, `collector-supervise`가 Oracle 및 MySQL 수집기를 실행할 수 있도록 엔진 인식형 스키마 승인을 구현하고 동작을 검증한 기록이다.
* 분류: 등록 외 (unregistered short check)
* 일자: 2026-11-13
* 환경: Oracle AI Database 26ai Free, PDB `FREEPDB1`, 스키마 `VERDANDIMES`, MySQL MES 원천 `verdandi-cdc-mysql` (127.0.0.1:58120)
* 실행 명령: `python experiments/vslice/v1_supervise_oracle.py <out> <bin-dir>`
* 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-supervise-1/`
* 요약 파일: `experiments/vslice/results/v1-supervise-oracle.json`
* 잠금 및 바이너리: 공유 잠금 `D:/vs/measure.lock`, 해당 브랜치에서 빌드된 바이너리 `D:/vs/obin`

## 1. 요약
* `schema-approve`가 DSN 형식에 따라 Oracle(`go-ora`), MySQL(`go-sql-driver`), PostgreSQL 엔진을 자동 판별하도록 확장되었으며, 발행물이 없는 Oracle과 MySQL은 발행물 인자로 `"-"`를 사용한다.
* Oracle 관찰기(`observeSchemaOracle`)는 수집 계정의 단일 세션으로 데이터 딕셔너리 뷰만 조회하고, MySQL 관찰기(`observeSchemaMySQL`)는 `information_schema`와 서버 변수를 조회하여 스키마 형상을 구성한다.
* 수집 계정이 접근 가능한 다른 비시스템 기본 테이블 수를 계수하는 `unapproved_readable` 필드를 추가(`omitempty`)하여, 기존 PostgreSQL JSON 지문 호환성을 유지하면서 스냅샷 허용 범위를 식별할 수 있도록 했다.
* `control.Approval`에 엔진과 자격 증명이 제외된 원천 식별자를 저장하며, 동일 카탈로그 내 원천/엔진 불일치 및 Oracle/MySQL의 승인 컬럼 변경을 즉시 거부(exit 2)하도록 보호 규칙을 적용했다.
* `intakeConfig`가 기본 구성의 `tables` 행과 카탈로그의 승인 테이블 집합이 완전히 일치할 때만 수집기 구성을 작성하도록 검증을 강화했다.
* Oracle 26ai Free 환경의 `v1_supervise_oracle.py` 확인(S1~S6) 결과 16개 세부 항목이 모두 통과했으며, 수집기 감독 기동, exit 75 후 자동 재시작 및 blocking 스냅샷 적용, 스키마 버전 갱신, 유효하지 않은 승인 거부가 정상 동작함을 확인했다.

## 2. 변경 전
* 기존 `verdandi-fanout schema-approve <catalog.sqlite> <source-dsn> <publication> <approver> <tables>`는 PostgreSQL 원천(`pg_class`, `pg_attribute`, `pg_publication_tables`)에서만 테이블 형상을 읽어 SQLite 카탈로그의 승인 버전(`control.Approval`)을 작성했다.
* `collector-supervise`는 카탈로그의 최신 승인 정보(`schema-intake-config` / `intakeConfig`: `approval_version` 및 `columns=schema.table.column,...`)를 읽어 수집기 구성을 생성하고, 수집기 exit 75 종료 및 신규 승인 버전 감지 시 수집기를 재시작한다.
* 카탈로그에 Oracle 또는 MySQL 테이블 형상을 기록할 방법이 없어 `collector-supervise` 하에서 이들 수집기를 기동할 수 없었으며, 기존 Oracle 확인 작업에서는 하네스 내에서 수집기 프로세스를 직접 재시작해야 했다.

## 3. 엔진별 관찰
`src/schema_observe_engines.go`를 추가하여 DSN 문자열 형태에 따라 엔진을 판별한다.
* `oracle://user:password@host:port/service`: Oracle (`go-ora` 드라이버 사용)
* `user:password@tcp(host:port)/db`: MySQL (`go-sql-driver` 드라이버 사용)
* 그 외: 기존 PostgreSQL 드라이버 사용
* Oracle 및 MySQL은 PostgreSQL과 같은 발행물 개념이 없으므로 발행물 인자로 `"-"`를 전달해야 한다.

### Oracle
* 관찰 함수: `observeSchemaOracle`. PDB 서비스에 접속하는 수집 계정(`C##VERDANDI_CAPTURE`)으로 실행된다.
* 조회 범위: 데이터 딕셔너리 뷰만 읽으며 추가 권한을 요구하지 않는다(기존 수집 계정 권한인 대상 테이블 `SELECT`, `SELECT_CATALOG_ROLE`, `V$DATABASE` 그대로 사용).
* 세션 제한: 수집 계정에 허용된 최대 세션 수가 4개이므로, 관찰 작업은 단일 세션(1개)만 점유하도록 제한된다.
* 세부 필드 수집:
  * 컬럼 이름, 위치, 데이터 타입(DDL 문자열 형태: 예 `NUMBER(18)`, `VARCHAR2(16 BYTE)`, `TIMESTAMP(6)`), `NOT NULL` 여부: `ALL_TAB_COLUMNS`
  * 기본 키(Primary Key): `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS`
  * 테이블 객체 식별자(`OBJECT_ID`): `ALL_OBJECTS` (동일한 이름으로 테이블이 재생성될 경우 새로운 식별자가 부여되므로 구분이 가능함)
  * 보충 로깅(supplemental logging, `replica_identity` 필드에 기록, 예: `"all column logging"`): `ALL_LOG_GROUPS` (pgoutput의 복제 식별자와 동일하게 LogMiner 수집에 필수적임)
  * 관찰 기준 위치(head): `V$DATABASE`의 `current SCN`

### MySQL
* 관찰 함수: `observeSchemaMySQL`. 수집 계정(`verdandi_capture`)으로 실행된다.
* 세부 필드 수집:
  * 컬럼 이름, 서수 위치, `column_type`, `NOT NULL` 여부: `information_schema.COLUMNS`
  * 기본 키(`PRIMARY`): `information_schema.STATISTICS`
  * 객체 식별자(`OID`): `0`으로 유지 (`PROCESS` 권한 없이 읽을 수 있는 고유 식별자가 없어 동일 이름으로 재생성된 테이블을 구분하지 못함)
  * 복제 식별자(`replica_identity`): 서버 시스템 변수인 `binlog_row_image` 값(예: `binlog_row_image=full`)을 읽어 모든 테이블이 공유
  * 관찰 기준 위치(head): 서버의 `gtid_executed` 값

### 승인 외 테이블 수
* PostgreSQL의 `unapproved_published`(발행물 내 다른 테이블 수)는 Oracle과 MySQL에 적용되지 않으므로 `0`으로 설정된다.
* 신규 필드 `unapproved_readable`: 관찰 계정이 읽을 수 있는 다른 비시스템 기본 테이블 수를 계수한다.
  * Oracle: Oracle 자체 유지 관리(Oracle-maintained) 스키마가 아니고 임시(temporary) 및 중첩(nested) 테이블이 아닌 `ALL_TABLES` 개수
  * MySQL: `mysql`, `information_schema`, `performance_schema`, `sys` 시스템 데이터베이스를 제외한 `information_schema.TABLES` 개수
* 정보 노출을 방지하기 위해 테이블 이름 목록은 일절 저장하지 않고 개수(count)만 기록한다.
* MySQL 복제 계정은 테이블 권한과 무관하게 전체 binlog를 수신하므로, 이 계수 값은 스트림 수신 범위가 아니라 스냅샷 접근 범위를 나타낸다.
* 해당 필드는 `omitempty`로 선언되어 기존 PostgreSQL 관찰 결과, 직렬화된 JSON 구조 및 지문 해시에 영향을 주지 않는다.
* `CompareSchema`는 이 개수의 변화를 `unapproved_readable_count` 변동으로 보고하며 별도의 테이블 격리는 유발하지 않는다.

| 엔진 | 데이터 딕셔너리 / 시스템 뷰 | 관찰 항목 및 대상 필드 |
| --- | --- | --- |
| Oracle | `ALL_TAB_COLUMNS` | 컬럼명, 위치, 데이터 타입(DDL 문자열), `NOT NULL` |
| Oracle | `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS` | 기본 키 (Primary Key) |
| Oracle | `ALL_OBJECTS` | 테이블 식별자 (`OBJECT_ID`) |
| Oracle | `ALL_LOG_GROUPS` | 보충 로깅 (`replica_identity`) |
| Oracle | `V$DATABASE` | 최신 위치 (`current SCN` -> head) |
| Oracle | `ALL_TABLES` (비시스템, 비임시, 비중첩) | 승인 외 읽기 가능 테이블 수 (`unapproved_readable`) |
| MySQL | `information_schema.COLUMNS` | 컬럼명, 서수 위치, `column_type`, `NOT NULL` |
| MySQL | `information_schema.STATISTICS` | 기본 키 (`PRIMARY`) |
| MySQL | 시스템 변수 (`binlog_row_image`) | 복제 식별자 (`replica_identity`) |
| MySQL | 전역 상태 (`gtid_executed`) | 최신 위치 (`gtid_executed` -> head) |
| MySQL | `information_schema.TABLES` (비시스템 DB) | 승인 외 읽기 가능 테이블 수 (`unapproved_readable`) |

## 4. 승인 기록과 거부 조건
* `control.Approval` 구조체 확장:
  * `engine` (`postgres`, `oracle`, `mysql`) 및 `source` (`host:port/database`, 자격 증명 제거; `omitempty`) 필드가 추가되었다.
  * 기존 카탈로그에 저장되어 있던 레코드는 두 필드가 비어 있으며 PostgreSQL 승인으로 처리된다.
* `approvalFollows` 승인 연속성 검증:
  * `schema-approve` 실행 시 이전 승인 버전과 일관성이 없으면 exit 2로 즉시 종료되며 카탈로그에는 아무것도 기록되지 않는다.
  * 동일 카탈로그 내에서 엔진 또는 원천(`source`)이 변경되는 경우 승인이 거부된다 (`"use another catalog"`).
  * Oracle 및 MySQL의 경우 승인 대상 컬럼 구성이 이전 버전과 달라지면(테이블 추가 또는 삭제 포함) 승인이 거부된다. 현재 두 엔진 수집기는 컬럼이 변경된 테이블을 다시 읽는 기능이 없어 기동을 거부하므로, `collector-supervise` 전체가 정지되는 사태를 방지하기 위함이다.
  * PostgreSQL의 경우 수집기가 blocking 스냅샷을 통해 변경된 테이블을 다시 읽을 수 있으므로 컬럼 변경 승인을 허용한다.
* `intakeConfig` 테이블 일치성 검증:
  * `schema-intake-config` 및 `collector-supervise` 실행 시, 기본 구성 파일의 `tables` 행 목록과 승인된 테이블 목록이 정확히 일치하지 않으면 구성을 작성하지 않고 거부한다.
  * 승인된 테이블이 `tables` 행에서 누락되면 해당 테이블의 데이터가 전혀 수집되지 않는 결함(PR1 하네스에서 발생했던 결함: 수집기가 데이터 행 없이 승인 버전만 기록)을 방지한다.
  * 수집 대상 테이블에 승인된 컬럼 목록이 없으면 보존할 컬럼을 정의할 수 없다.
  * 기본 구성 파일에 `tables` 행 자체가 누락된 경우에도 구성 작성을 거부한다.

## 5. 단위 시험
* `src/schema_observe_engines_test.go` 신설:
  * `tables` 목록과 승인 대상 테이블 일치성 비교 검증
  * `approvalFollows`의 8가지 분기 케이스 검증
  * Oracle DDL 형식의 데이터 타입 문자열 생성 검증
  * `c##` 계정을 포함하여 자격 증명이 정상 제거된 원천 식별자 생성 검증
  * `unapproved_readable`이 생략된 PostgreSQL JSON 호환성 검증
  * `unapproved_readable` 개수 변동 감지 검증
* `src/schema_check_test.go` 수정:
  * 기본 구성 데이터에 승인된 두 테이블이 모두 나열되도록 시험 데이터 보완.
* 검증 결과: `go test ./...` 실행 결과 모든 시험 항목 통과 확인.

## 6. Oracle 확인
하네스 `experiments/vslice/v1_supervise_oracle.py`를 통해 실제 `collector-supervise` 감독 하에서 Oracle 수집기 `OracleMain`의 동작을 검증했다. 제어기 예산은 20,000 rows/s이며, `collector-supervise`는 5초 주기로 상태를 폴링하고 Job 메모리 한도는 768 MiB로 설정되었다.

단일 실행(약 3.5분 소요)에서 16개 세부 검사 항목이 모두 true로 확인되었으며 `passed: true`를 기록했다.

| 단계 | 내용 | 결과 |
| --- | --- | --- |
| S1 approve | `C##VERDANDI_CAPTURE` 계정으로 `LOT`, `INSPECTION`, `DEFECT` 테이블 대상 `schema-approve` 실행 | 버전 1 승인 성공. 엔진 `oracle`, 원천 `127.0.0.1:58240/FREEPDB1` (자격 증명 미포함), `unapproved_readable` 1 (`MES_AUDIT`). |
| S2 supervise | `collector-supervise`가 카탈로그 승인(버전 1, 16개 컬럼)을 읽어 구성을 작성하고 수집기 실행 | 초기 동기화 88.0 s 소요. 싱크 승인 버전 1 반영, cut 정상 제공 (exit 0). |
| S3 resync | `LOT` 테이블 대상 `reconcile-resync` 트리거 | 수집기 exit 75 종료 (Job 메모리 피크 423 MiB). `collector-supervise`가 `collector_restart_backoff` (연속 1회, 30 s 대기, 실행 시간 15분 미만 기준) 기록 후 재시작. `LOT` blocking 스냅샷(126,785행) 적용, 대기 요청 0건, 32.7 s 동안 데이터 반영 후 원천과 싱크 일치(1,078,071행). 요청 시점부터 총 85.0 s 소요. |
| S4 version | 컬럼 구성을 동일하게 유지한 상태에서 버전 2 `schema-approve` 실행 | `collector-supervise`가 `approval_changed 1 -> 2` 감지 후 수집기 정지 (`collector_job_stopped` 사유 `approval_changed`). 버전 2 구성을 작성하고 재시작. 수집기는 컬럼 변경이 없으므로 스냅샷 없이 기동 즉시 버전 2 기록 (`approval_changed` 발생 2.2 s 후). cut 정상 제공 (exit 0). |
| S5 refused | `DEFECT` 테이블을 제외하고 `schema-approve` 실행 시도 | 승인 거부 (exit 2: `"the approved columns of VERDANDIMES.DEFECT differ from version 2; the oracle collector does not read changed tables again yet, so it would refuse to start"`). 카탈로그 버전은 2로 유지되었으며 `collector-supervise`는 중단 없이 정상 실행됨. |
| S6 mysql | MySQL 원천(`verdandi-cdc-mysql`, 127.0.0.1:58120)에 대해 `verdandi_capture` 계정으로 `verdandimes.lot`, `inspection`, `defect` 테이블 `schema-approve` 실행 | 엔진 `mysql`, `unapproved_readable` 1 (`mes_audit`)로 승인 성공. 동일하게 `defect` 테이블을 제외한 승인 시도 시 정상 거부됨 확인. |

### 카탈로그 교차 승인 거부 확인
본 확인 전 임시 카탈로그를 사용한 사전 smoke 실행에서, Oracle 승인이 기록된 기존 카탈로그에 MySQL 승인을 시도했을 때 다음과 같이 즉시 거부됨을 확인했다:
`"version 1 was approved on oracle 127.0.0.1:58240/FREEPDB1, not mysql 127.0.0.1:58120/verdandimes: use another catalog"`

## 7. 한계와 다음 단계
* 주기적 스키마 변동 점검: 제어기의 주기적 스키마 비교 및 격리 점검 기능은 현재 PostgreSQL 원천만 관찰하고 있다. 이번 PR에서 구현된 Oracle 및 MySQL 관찰기는 `schema-approve`에서 사용되었으며, 주기적 점검 지원은 계획의 PR5에서 연동할 예정이다.
* 컬럼 변경 승인 허용: Oracle 및 MySQL 수집기가 시작 시 변경된 테이블을 다시 읽는 기능(PR3 Oracle, PR4 MySQL)이 구현될 때까지 컬럼 구성 변경 승인은 거부 상태를 유지한다. 해당 기능 구현 후 `src/schema_observe_engines.go`의 `collectorAppliesColumnChange` 목록에 활성화할 계획이다.
* MySQL 수집기 감독 기동: 이번 확인에서는 MySQL 원천에 대한 승인 기능(S6)만 점검하였으며 `collector-supervise` 하에서 MySQL 수집기 프로세스를 직접 실행하지는 않았다. MySQL 수집기의 재수집 요청 처리 지원은 PR4에서 다룬다.
* MySQL 테이블 식별자 한계: MySQL은 `PROCESS` 권한 없이 딕셔너리에서 고유 객체 식별자를 읽을 수 없어 `OID`를 `0`으로 기록하므로, 동일한 테이블명으로 삭제 후 재생성된 테이블을 승인 수준에서 구분하지 못한다.
* Oracle 세션 수 제한: Oracle 수집 계정은 최대 4개 세션으로 제한되어 있다. `schema-approve` 실행 시 동작 중인 수집기 옆에서 1개 세션을 일시 점유하므로(S4, S5에서 병행 확인 완료), 추가적인 동시 접속 세션 관리에 유의해야 한다.

## 8. 변경 파일
* `src/schema_observe_engines.go` (신규): Oracle 및 MySQL 스키마 관찰기, 원천 식별자 정제, `approvalColumnsChanged`, `collectorAppliesColumnChange`
* `src/schema_observe_engines_test.go` (신규): 엔진별 관찰 및 승인 연속성 검증 단위 시험
* `src/schema_check.go`: `schemaApprove` 내 엔진 분기, `approvalFollows` 검증, `intakeConfig` 내 `tablesMatch` 검증
* `src/schema_check_test.go`: 기본 구성 테이블 목록 보완 반영
* `src/internal/control/schema.go`: `Approval.Engine`, `Approval.Source`, `EngineName`, `ColumnNames`, `SourceSchema.UnapprovedReadable` 필드 추가 및 `unapproved_readable_count` 변동 보고 로직
* `experiments/vslice/v1_supervise_oracle.py` (신규): Oracle 감독 수집기 검증 하네스
* `experiments/vslice/results/v1-supervise-oracle.json` (신규): Oracle 감독 수집기 검증 결과 요약
* `docs/ENGINE-SCHEMA-APPROVE-20261113.md` (신규): 엔진별 스키마 승인 및 감독 실행 기술 문서
* `docs/ENGINE-ENVIRONMENT-NOTES.md`: 관찰기 세션 및 환경 관련 관찰 항목 1건 추가
