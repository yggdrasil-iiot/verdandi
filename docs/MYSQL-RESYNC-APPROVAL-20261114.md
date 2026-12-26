# MySQL 수집기의 운영자 재수집과 변경 컬럼 승인 (2026-11-14)

## 0. 문서 성격
- 성격: PR1 `#44` (`docs/RESYNC-LIFECYCLE-20261113.md`), PR2 `#45` (`docs/ENGINE-SCHEMA-APPROVE-20261113.md`), PR3 `#46` (`docs/ORACLE-APPROVAL-APPLY-20261113.md`)에 이은 계획의 PR4 기술 기록으로, MySQL 수집기의 운영자 재수집 요청 수용 및 변경 컬럼 승인 적용 구현과 검증 결과 정리
- 분류: `등록 외 (unregistered short check)`
- 일자: `2026-11-14`
- 환경: MySQL 8.4 MES 원천 `verdandi-cdc-mysql` (노드 원천, GTID), 데이터베이스 `verdandimes`, 실제 `collector-supervise` 하의 `MySqlMain` (실행 폴더 카탈로그, 폴링 `5 s`, Job `768 MiB`, JVM 힙 `-Xmx256m`), `schema-approve` 실행 계정 `verdandi_capture`, 제어기 예산 `20,000` rows/s
- 실행 명령: `python experiments/vslice/v1_resync_approval_mysql.py <out> <bin-dir>`
- 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/mysql-resync-approval-1/`
- 요약 파일: `experiments/vslice/results/v1-resync-approval-mysql.json`
- 잠금 및 바이너리: 공유 잠금 `D:/vs/measure.lock`, 바이너리 `D:/vs/obin` (해당 브랜치에서 빌드됨)

## 1. 요약
- MySQL 수집기 `MySqlMain`에 in-process 신호 채널 기반의 Debezium `blocking 스냅샷`을 통한 운영자 재수집(`sink_resync_request`) 경로와 원천 빈 테이블 툼스톤 처리(`Sink.resyncEmpty`) 경로를 추가함.
- 시작 시 승인 컬럼과 기록된 컬럼을 비교하여 변경 테이블에 `blocking 스냅샷`을 적용하고 무변경 승인을 처리(`Sink.approvalUnchanged`)함으로써, 기존의 기동 거부(`exit 2`)를 제거함.
- 스트리밍 중 재수집 요청 감지 시 `resync_restart`를 방출하고 `75`(`Main.RESTART`)로 종료하여 `collector-supervise` 재시작을 유도하며, 감시 스레드(`Main.snapshotWatchdog`, `600 s`)을 연계함.
- `schema-approve`의 `collectorAppliesColumnChange` 목록에 `mysql`을 추가하고 단위 시험(`go test ./...`) 통과 및 자바 수집기 빌드(`mvn package`)를 완료함.
- 신규 확인 스크립트(`experiments/vslice/v1_resync_approval_mysql.py`) 실행 결과 `23`개 점검 항목 모두 `true`, `passed true`를 첫 번째 실행에서 달성함 (소요 시간 약 `9`분, `removed` 단계 `t=552.0 s` 완료).
- 전체 점검 범위에서 싱크 커버리지 결함(`GAP` 없음), 의도된 종료(`75`, `77`) 외 비정상 종료 없음, `OutOfMemoryError` 0건, `snapshot_stalled` 미발생을 확인하여 안정성을 확인함.

## 2. 변경 전
Debezium MySQL 커넥터 `3.7.0.Final`(binlog, GTID 위치 추적) 기반의 MySQL 수집기 `MySqlMain`은 `verdandi-cdc reconcile-resync`로부터 전달되는 운영자 재수집 요청(`sink_resync_request`)을 수용하지 못했다. 수집기 시작 시 오직 `resync_request_unsupported` 이벤트만을 방출하고 요청은 계속 보류(`pending`) 상태로 유지되었다. 또한 싱크에 기록된 승인 컬럼(`sink_approval`)과 다른 컬럼 구성을 가진 새 승인 버전이 인입되면 기동을 거부(`exit 2`)하였다. 이에 따라 `schema-approve` 역시 MySQL에 대한 변경 컬럼 승인을 거부하였으며(`collectorAppliesColumnChange`에 `postgres`와 `oracle`만 등재), 반면 PostgreSQL 수집기 `Main` 및 PR3에서 개선된 Oracle 수집기 `OracleMain`은 두 기능을 모두 지원하고 있었다.

## 3. 운영자 재수집
`MySqlMain`은 `OracleMain`과 동일한 방식으로 운영자 재수집 요청을 처리한다.

### 시작 시점 처리
- 승인 컬럼이 설정된 시작 시점에 행이 존재하는 요청 대상 테이블은 원천 신호 테이블 없이 in-process 채널(`signal.enabled.channels=in-process`)로 전달되는 Debezium `blocking 스냅샷`으로 읽힌다.
- 스냅샷 읽기 중에도 스트림 오프셋은 유지된다.
- 스냅샷의 마지막 레코드에서 싱크는 이를 적용(`Sink.approvalResync`)하며 스냅샷에 없는 싱크 행을 툼스톤 처리한다. 이때 `consistent_pos`는 그 시점에 읽은 노드의 `gtid_executed` 중 가장 높은 GTID 번호로 설정된다.
- 원천에서 비어 있는 요청 대상 테이블은 비어 있음을 확인하기 직전에 읽은 GTID 번호를 기준으로 시작 시점에 즉시 툼스톤 처리된다(`Sink.resyncEmpty`).

### 스트리밍 중 요청 감지 및 종료 75
- 스트리밍 중 유입된 요청은 최대 `5 s` 주기로 실행되는 하트비트 점검에서 감지된다.
- 수집기는 `resync_restart`를 방출하고 `75`(`Main.RESTART`)로 종료하여 다음 기동 시 해당 요청을 처리하도록 넘긴다.
- 감시 프로세스인 `collector-supervise`가 자체 백오프에 따라 수집기를 재시작한다.
- 스트리밍 중 수신된 스냅샷 레코드는 처리 완료로 마킹되지 않으므로, 싱크 커밋 전 충돌이 발생해도 마지막으로 적용된 트랜잭션에서 스트림이 재개되어 요청을 다시 수용한다.
- `blocking 스냅샷`이 열린 싱크 트랜잭션을 채우는 동안에는 하트비트가 유휴 증명을 실행하지 않는다.

### 감시 스레드와 보조 메서드
- 재수집 스냅샷 중 `VERDANDI_SNAPSHOT_STALL_S`(기본값 `600 s`) 동안 레코드가 전송되지 않으면 `Main.snapshotWatchdog`(PR1)에 의해 `75`로 종료된다.
- 신규 헬퍼 메서드로 `requestSnapshot` (데이터 컬렉션 `db.table`), `currentGno` (`SELECT @@GLOBAL.gtid_executed`), `hasRows` (`SELECT 1 FROM db.table LIMIT 1`)가 추가되었다.
- 수집 계정 `verdandi_capture`에는 신규 권한이 요구되지 않으며, 기존 권한(`REPLICATION SLAVE`, `REPLICATION CLIENT`, 4개 테이블에 대한 `SELECT`)을 그대로 사용한다.

## 4. 변경 컬럼 승인 적용
`MySqlMain`은 `Main` 및 `OracleMain`과 동일한 흐름으로 변경 컬럼 승인 버전을 적용한다.
- 시작 시 수집 대상 테이블별로 승인된 컬럼과 기록된 컬럼을 비교한다.
- 행이 있는 변경 테이블은 동일한 `blocking 스냅샷`에 참여하며 해당 승인 버전이 함께 기록된다.
- 원천에서 비어 있는 변경 테이블은 스냅샷을 수행하지 않으며 스트림을 통해 새 컬럼이 전달된다.
- 컬럼 변경이 없는 버전은 스냅샷 없이 즉시 기록된다(`Sink.approvalUnchanged`). 이때 변경 테이블이 비어 있는 것으로 확인된 경우 비어 있음을 확인한 직후 읽은 GTID 번호를 일관된 위치(`consistent position`)로 기록한다.
- 오프셋과 스키마 히스토리는 `OracleMain`과 마찬가지로 보존된다.
- 기존의 기동 거부(`exit 2`) 로직과 `resync_request_unsupported` 이벤트 방출 코드는 제거되었다.

## 5. 단위 시험
- `schema-approve`: `collectorAppliesColumnChange` 목록에 `postgres`, `oracle`, `mysql`이 포함되어 MySQL에 대한 변경 컬럼 승인이 정상 기록된다.
- 적용 경로가 없는 수집기 엔진은 여전히 승인이 거부된다(`mssql` 엔진 대상 `columns changed, collector without the apply path` 시험 케이스로 확인).
- `mysql columns changed` 시험 케이스는 승인이 정상 진행되도록 기댓값이 갱신되었다.
- `go test ./...` 실행 결과 모든 시험을 통과하였다.
- 자바 수집기 빌드(`mvn package`)가 정상 완료되었다.

## 6. MySQL 확인
신규 작성된 확인 도구 `experiments/vslice/v1_resync_approval_mysql.py`를 사용하여 `등록 외 (unregistered short check)` 분류로 검증을 진행하였다.
- 환경: MySQL 8.4 MES 원천 `verdandi-cdc-mysql` (노드 원천, GTID), 데이터베이스 `verdandimes`, 실제 `collector-supervise` (실행 폴더 내 카탈로그, 폴링 `5 s`, Job `768 MiB`, JVM 힙 `-Xmx256m`), `verdandi_capture` 계정의 `schema-approve`, 제어기 예산 `20,000` rows/s, 공유 잠금 `D:/vs/measure.lock`, 브랜치 빌드 바이너리 `D:/vs/obin`.
- 트래픽 부하: 별도 스레드가 `60 s` 블록당 `1`개 클라이언트 세션에서 `root` 권한으로 `inspection` (값 `+ 0.001`)과 `lot` (`started_at + 1` 마이크로초) 컬럼에 대해 `DO SLEEP(0.5)` 문장을 포함한 `UPDATE`를 수행함 (`4`개 블록 실행 완료, 오류 없음). 컬럼 목록 없이 `lot` 행을 삽입하는 MES 작성기(writer)는 제외함.
- 실행 결과: `23`개 점검 항목 모두 `true`, `passed true` 기록. 첫 번째 실행에서 약 `9`분 소요 (`removed` 단계 `t=552.0 s` 완료).

| 단계 | 내용 | 결과 |
| :--- | :--- | :--- |
| `baseline` | `verdandimes.lot`, `inspection`, `defect` 승인 버전 1 설정 (엔진 `mysql`, 원천 `127.0.0.1:58120/verdandimes`). `collector-supervise`가 수집기 기동. | 초기 동기화 `70.0 s`, 싱크 버전 1 반영, cut 제공 (`exit 0`). |
| `resync` | 트래픽 구동 중 `verdandimes.lot` 재수집(`reconcile-resync`, 요청 `seq 1`) 요청. | 수집기가 `resync_restart` 방출 후 `75`로 종료 (최대 Job 메모리 `455.2 MiB`). `collector-supervise`가 `collector_restart_backoff` (`30 s`, 연속 1회) 기록 후 재시작. `resync_requested`, `resync_snapshot_signaled` 후 `lot` `blocking 스냅샷` (`100,922` 행) 적용 (`approval_applied`, 버전 1). 보류 요청 `0`. 요청 후 `47.5 s` 소요. 트래픽 정지 및 `24.1 s` 따라잡기 후 싱크와 원천 일치 (`876,157` 행, 차이 `0`, 누락 `0`, 초과 `0`). |
| `idle_resync` | 트래픽 중지 상태(원천 `20 s` 유휴)에서 `verdandimes.defect` 재수집(`reconcile-resync`, 요청 `seq 2`) 요청. | 요청 `7.1 s` 후 `resync_restart`, `collector-supervise` 백오프 `60 s` (연속 2회) 대기. `resync_snapshot_signaled` 후 `7.1 s` 만에 `defect` 스냅샷 (`81,568` 행) 적용. 트래픽 정지 상태에서도 `blocking 스냅샷` 정상 완료. 보류 요청 `0`. 요청 후 `82.5 s` 소요. `22.6 s` 따라잡기 후 싱크와 원천 일치. |
| `added` | 트래픽 구동 중 `ALTER TABLE lot ADD COLUMN v1new varchar(16)` 수행 후 `10,000` 행 트랜잭션 단위로 `v1new` 채움 (전체 `100,922` 행 완료). | `30 s` 후 싱크 `lot` 행 중 `v1new`를 보유한 행 없음 (`100,922`개 중 `0`개: 미승인 컬럼 필터링 확인). `collector-supervise` 정상 구동 유지, 수집기 비정상 종료 없음. |
| `approved` | `collector-supervise` 중지 후 `schema-approve` 버전 2 (`v1new` 포함) 기록. 적용 전 cut 시도 후 결함 주입(`during_approval_resync:1`) 기동 및 재기동. | 적용 전 cut 거부 (`exit 3`, 이유 `approval_not_applied`, 싱크 버전 1, 승인 버전 2). 결함 주입 시 `approval_resync_requested` (버전 2, 이전 1, 대상 `verdandimes.lot`) 후 스냅샷 싱크 트랜잭션 중 `77`로 종료되며 싱크 버전 1 유지. 재기동 시 `approval_resync_requested` 재발생 후 `lot` 스냅샷 (`100,922` 행) 적용 및 요청 `15.3 s` 후 `approval_applied` 버전 2 기록. 싱크의 모든 `lot` 행이 `v1new` 보유 (`100,922`개 중 `100,922`개). 트래픽 정지 및 `21.9 s` 따라잡기 후 싱크와 원천 일치, cut 제공 (`exit 0`). |
| `removed` | 트래픽 구동 중 원천에서 `v1new` 컬럼 삭제. `collector-supervise` 구동 중 `schema-approve` 버전 3 (`v1new` 제외) 기록. | `approval_changed 2 -> 3` 감지 후 수집기가 새 설정으로 재기동. `lot` 스냅샷 적용 후 `approval_changed` 시점부터 `16.8 s` 만에 `approval_applied` 버전 3 기록. 싱크의 `lot` 행 중 `v1new` 보유 행 없음 (`100,922`개 중 `0`개). 트래픽 정지 및 `22.7 s` 따라잡기 후 싱크와 원천 일치, cut 제공 (`exit 0`). |

전체 확인 내용: 전 단계에 걸쳐 싱크 범위 커버리지에 `GAP`이 없었으며, 수집기 종료는 재수집 요청에 따른 `75`, `75` 및 주입 결함에 따른 `77`만 발생했다. `OutOfMemoryError` 0건, `snapshot_stalled` 미발생을 확인하였다.

## 7. 한계와 다음 단계
- 본 PR을 통해 PostgreSQL, Oracle, MySQL 수집기가 모두 `collector-supervise` 감독 하에서 재수집 요청과 변경 컬럼 승인을 지원하게 되었다. 계획의 다음 단계는 현재 PostgreSQL만 감시하고 있는 Oracle 및 MySQL 대상의 주기적 스키마 점검(승인과의 비교와 fence)을 구현하는 PR5이다.
- 이번 확인은 원천 노드를 대상으로 진행되었으며, 복제 노드(`log_replica_updates`) 환경에서의 재수집 동작은 확인 범위에 포함되지 않았다.
- 원천에서 비어 있는 변경 테이블 및 빈 테이블과 비어 있지 않은 테이블이 혼합된 재수집 요청은 `OracleMain`과 공유하는 코드 경로로 처리되나(`docs/RESYNC-LIFECYCLE-20261113.md` 참조), 이번 MySQL 확인에서는 직접 실행되지 않았다.
- 각 재수집 요청은 수집기를 재기동(`exit 75`)시키고 `collector-supervise`의 백오프(`30 s`, 연속 빠른 재기동 시 `60 s`)를 대기하므로, 요청이 일시에 유입될 경우 한 번의 기동에 하나씩 순차적으로 처리된다.
- PR5 완료 이후의 후속 작업 항목은 MySQL R1–R8(대사기 사례)이다.

## 8. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/MySqlMain.java`: 재수집 요청 처리, 변경 컬럼 승인 적용, 클래스 주석 갱신
- `src/schema_observe_engines.go`: `collectorAppliesColumnChange` 목록에 `mysql` 추가
- `src/schema_observe_engines_test.go`: MySQL 컬럼 변경 확인 케이스 반영 및 수집기 적용 경로가 없는 엔진 대상 시험 케이스 추가
- `experiments/vslice/v1_resync_approval_mysql.py`: MySQL 재수집 및 변경 컬럼 승인 검증 스크립트 (신규)
- `experiments/vslice/results/v1-resync-approval-mysql.json`: 검증 결과 요약 파일 (신규)
- `docs/MYSQL-RESYNC-APPROVAL-20261114.md`: 본 문서 (신규)
- `docs/ENGINE-ENVIRONMENT-NOTES.md`: MySQL 항목에 관찰 사항 1건 추가
