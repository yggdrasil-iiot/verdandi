# 핵심 약속 확인 묶음 — MySQL (2026-11-13)

## 0. 문서 성격
* `docs/DIRECTION-CORE-CLAIMS-20261112.md` 7단계(타 엔진 확장) 중 MySQL 대상 작업 기록이다. 엔진별 완료 기준은 검증 묶음(`experiments/vslice/core_check.py`, 부문: unit, budget, cut, recovery, inventory) 실행 및 선행 완료된 단기 용량-반응 확인(`docs/DOSE-RESPONSE-MYSQL-20261113.md`)이다.
* 노트북 클러스터 환경에서 수행된 등록 외 단기 확인이며, MySQL 8.4.11 원천(컨테이너 `verdandi-cdc-mysql`, 1 CPU, 768 MB) 및 레플리카 1대, MES 테이블 lot, inspection, defect 약 83만~87만 행을 대상으로 했다.
* 검증 묶음 1회 실행(총 26.7분 소요)에서 각 부문을 1회씩 수행하였으며, 원천 지연 시간에 대한 별도 판정은 포함하지 않는다(4단계 항목).
* 실행 명령: `python experiments/vslice/core_check.py <out-dir> --bin-dir <dir> --engine mysqlmes`
* 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/core-my-1/`
* 요약 결과: `experiments/vslice/results/core-check-mysql.json`
* 생성된 인벤토리: `experiments/vslice/results/core-check-inventory-mysql.md`

## 1. 요약
* PostgreSQL 검증에 이어 MySQL 환경에서도 7개 핵심 약속이 검증 묶음을 통해 모두 확인되었다(전 항목 판정 `PASS`).
* 소비자가 동작하는 동안 원천에 추가 작업(테이블 읽기 0건, 신규 연결 0건)이 발생하지 않음을 확인했다.
* 원천 읽기 예산 미설정 시 기동이 거부(`BUDGET_NOT_SET`)되고, 로컬 및 제어기 예산에서 10초 원천 최대치가 예산의 1.06배 수준에 머묾을 확인했다.
* 원천 읽기 허가는 연산 모드와 분리된 계약으로 작동하며, 다른 보유자가 허가를 가진 동안 `SOURCE_READ_BUSY`로 거부된 뒤 허가됨을 확인했다.
* 수집기 강제 종료, binlog 제거에 따른 공백(GAP), 원천 컨테이너 정지 상황에서 보존 싱크와 제어기의 실패 가시성을 확인했다.
* 중단과 철수 시 세션과 허가가 정해진 시간 안에 해제되고 잔류 객체 없이 정리됨을 확인했다.
* 공유 하네스 변경 후 PostgreSQL 검증 묶음 회귀 확인을 수행하여 1차 실행(원시 자료 D:/Eidos-Reference-Archive/working/runtime/vslice/core-pg-r/)에서 단위·예산·cut·인벤토리는 통과하고 복구 부문이 약속 1에 실패했으나, 하네스 결함 수정 후 짧은 출력 경로(D:/vs/pg-r)에서 이전 4개 부문 결과를 재사용해 복구 부문을 재실행(원시 자료 core-pg-r2/)하여 7개 약속을 모두 충족하고 복구 부문 13개 작업에 모두 성공했다.

## 2. 묶음 구성과 MySQL 대응
* 검증 묶음은 PostgreSQL과 동일한 부문 구성과 검증 이름을 유지하며, `--engine mysqlmes` 인자를 통해 엔진 설정을 전달한다. 인벤토리 부문은 전용 스크립트(`experiments/vslice/v2_inventory_withdraw_mysql.py`)로 분리하여 실행한다.
* PostgreSQL 복제 슬롯 이름을 포함하는 3개 검증은 `core_check.py`의 `ALIASES` 매핑을 통해 MySQL 대응 검증으로 읽는다.
  * `snapshot_granted_before_slot` -> `snapshot_granted_before_stream`
  * `stop_collector_slot_inactive_30s` -> `stop_collector_sessions_30s`
  * `inventory_one_slot_by_verdandi` -> `inventory_one_dump_thread`
* PostgreSQL 기능 요소에 대한 MySQL 대응 구성은 다음과 같다.
  * 원천 문장 로그(`log_statement=all`): MySQL의 `general_log`를 테이블 형태(`log_output=TABLE`)로 활성화하여 계정별로 집계한다(MySQL 세션은 애플리케이션 이름을 담지 않는다).
  * 활동 현황(`pg_stat_activity`): `information_schema.PROCESSLIST`를 조회한다.
  * 활성 논리 복제 슬롯: Verdandi 계정에 연결된 `Binlog Dump GTID` 스레드로 확인한다. 레플리카 자체 복제 세션은 `repl` 계정으로 원천에 접속하므로 집계에서 제외한다(PostgreSQL에서 대기 노드의 물리 walsender를 제외하는 것과 동일하다).
  * 복제 슬롯 유실: 수집기가 정지된 위치를 지나쳐 binlog가 purge된 상황으로 재현한다.
  * 철수 절차(`DROP OWNED`, `DROP ROLE`, 슬롯 및 발행 삭제): `DROP USER` 및 활성 세션에 대한 `KILL` 명령으로 대체한다.
* 제어기 측면의 대응 변경 사항은 다음과 같다.
  * `src/capture_metrics_mysql.go`: 아무런 권한이 없는 `verdandi_monitor` 감시 계정으로 매초 `@@GLOBAL.gtid_executed`(최신 위치)와 `GTID_SUBSET(@@GLOBAL.gtid_purged, sink 재시작 위치)`를 조회한다. wal_status는 reserved 또는 lost로 판정하며 트랜잭션 단위 지연(`sink_lag_txns`)을 산출한다.
  * 소비자 요청 최신성 확인(`task_service.go`): MySQL GTID 위치(`uuid:1-N`)의 N 값을 비교하며, 서로 다른 원천의 위치는 비교하지 않는다.

## 3. 약속별 결과
| # | 약속 | 판정 | 근거 수치 |
|---|---|---|---|
| 1 | 소비자는 원천에 추가 작업을 유발하지 않는다 | PASS | 단일 cut에 대해 1, 3, 6개 소비자를 실행한 각 40초 관측 동안 Verdandi 테이블 읽기 0건, 신규 연결 0건, Verdandi 소속 Binlog Dump GTID 세션 1개 유지. 해당 시간 동안 발생한 Verdandi 문장은 감시 계정 조회(각 78, 78, 80건)뿐이었으며, 소비자 계산 결과는 Python 기준 계산과 일치함. |
| 2 | 모든 원천 읽기는 강제된 예산 아래에서만 실행된다 | PASS | 예산 없이 기동 시 `BUDGET_NOT_SET`(종료 코드 2) 발생 및 원천 신규 세션 0건. 로컬 예산 10,000행/s 설정 시 10초 원천 최대치 10,600행/s(1.06배), 제어기 예산 8,000행/s 설정 시 최대치 8,504행/s(1.063배). 대사기는 제어기의 20,000행/s 허가 아래 872,680행을 92.8초에 단일 전체 통과 완료(해당 예산에서 최소 43.6초). Go 단위 검증 통과. |
| 3 | 원천 읽기 허가는 연산 모드와 분리된 계약이다 | PASS | 타 점유자가 허가를 보유한 상태에서 수집기는 `SOURCE_READ_BUSY`로 거부된 후 28.8초 뒤 정상 획득. 수집기의 스냅샷 허가는 binlog 스트림 시작 전에 정상 부여됨. |
| 4 | 장애와 예외 상태는 가시적으로 드러나며 은폐되지 않는다 | PASS | cut 부문 통과(7개 cut 중 5개는 쓰기 진행 중 생성, 모두 이력과 일치. binlog purge 후 공백(GAP) cut은 `open_gap` 거부 및 등록되지 않음, 재동기화 후 원천과 일치, 이전 모든 cut 재확인 결과 일치). 원천 및 레플리카 컨테이너 정지 시 제어기가 `source_ok` false 감지, 최종 cut 기준 소비자 실행 성공, 보존 싱크보다 최신 요청은 `NOT_YET_RETAINED` 거부, 이전 cut 요청은 `SNAPSHOT_OLDER_THAN_REQUIRED` 거부. 쓰기 부하 중 수집기 3회 강제 종료 후에도 보존 싱크는 원천과 일치(872,680행, 스트림 내 모든 감사 트랜잭션 수록, 80개 중복 건너뜀), 스냅샷은 1회만 실행. 작업자 및 제어기 강제 종료 시 각 작업 1회만 발행. |
| 5 | 중단과 철수 시 정해진 시간 내에 자원이 해제된다 | PASS | 강제 종료 후 대사기 세션 0.22초 만에 소멸 및 허가 9.75초 만에 반환, 수집기 세션 13.88초 만에 소멸, 제어기 감시 세션 0.20초 만에 소멸. 종료 후 15초 동안 Verdandi 문장 0건. 철수 절차 완료 후 잔류 계정/세션/객체 0건 확인 및 계정 원복 완료. |
| 6 | 원천 영향은 승인된 인벤토리 범위로 제한된다 | PASS | 승인된 3개 계정만 사용, 원천 쓰기 문장 0건, 승인 테이블만 읽음, 감시 계정의 테이블 읽기 0건, Verdandi 계정이 정의한 원천 객체 0개, Verdandi Binlog Dump 스레드 1개. |
| 7 | 원천 읽기 예산을 낮추면 원천 영향이 줄어든다 (부분 확인, 읽기 속도 한정) | PASS | 10초 원천 최대치: 무예산 36,749행/s > 로컬 예산 10,600행/s > 제어기 예산 8,504행/s로 단조 감소 확인. |

## 4. 원천 작업 목록
* 생성된 인벤토리(`experiments/vslice/results/core-check-inventory-mysql.md`) 집계 결과는 다음과 같다.
* `verdandi_capture` (수집 계정):
  * 연결 수: 5개
  * 실행 문장: 총 81건 (읽기 39건, 세션 33건, 기타 8건, 복제 1건: 단일 `Binlog Dump GTID` 세션)
  * 읽은 테이블: lot, inspection, defect (초기 스냅샷)
  * 원천 쓰기 문장: 0건
* `verdandi_reconcile` (대사 계정):
  * 연결 수: 1개
  * 실행 문장: 총 1,437건 (읽기 898건, 세션 359건, 기타 180건)
  * `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY` 트랜잭션 178회 실행
  * 읽은 테이블: lot, inspection, defect
* `verdandi_monitor` (감시 계정):
  * 연결 수: 1개
  * 실행 문장: 총 709건 (매초 prepared `SELECT @@GLOBAL.gtid_executed, GTID_SUBSET(...)` 실행; Prepare, Execute, Close가 분리 집계됨)
  * 테이블 읽기: 0건
* 원천 카탈로그 권한 및 설정 상태:
  * 수집 계정 권한: `REPLICATION SLAVE`, `REPLICATION CLIENT`, 테이블(lot, inspection, defect, mes_audit)에 대한 `SELECT`
  * 대사 계정 권한: 테이블(lot, inspection, defect)에 대한 `SELECT`
  * 감시 계정 권한: `USAGE` (객체 권한 없음)
  * `MAX_USER_CONNECTIONS`: 수집 계정 4, 대사 계정 1, 감시 계정 1
  * 원천 설정: `binlog_format ROW`, `binlog_row_image FULL`, `binlog_row_metadata FULL`, `gtid_mode ON`, `enforce_gtid_consistency ON`, `sync_binlog 1`, `binlog_expire_logs_seconds 2592000`

## 5. 중단과 철수
* `docs/SOURCE-DBA-CHECKLIST-MYSQL.md` §8 절차에 따라 진행했다.
* 각 계정의 활성 세션을 1개씩 열어둔 상태에서 철수 절차를 검증했다.
  * 3개 계정에 대한 `DROP USER` 실행이 성공했다. 기존에 열려 있던 3개 세션은 즉시 닫히지 않고 유지되었다.
  * `KILL` 명령을 통해 해당 세션들을 강제 종료했다.
  * 종료 후 원천에 어떠한 계정, 세션, 또는 생성된 객체도 남지 않음을 확인했다.
* 검증 완료 후 `experiments/vslice/mes_env_mysql.py accounts` 명령으로 계정을 원복했다.
* 단, `DROP USER` 명령이 레플리카 노드까지 전파되었는지는 확인하지 않았다.

## 6. 실행 중 발견하여 고친 것
1. 수집기(`src/intake-pg MySqlMain`):
  * 강제 종료 후 신규 binlog 이벤트가 유입되지 않을 때 원천의 `Binlog Dump GTID` 스레드가 80초 이상 유지되는 현상이 나타났다. 원천 서버는 클라이언트의 비정상 이탈을 쓰기 발생 시점에만 인지하며, Debezium이 요청하는 서버 하트비트가 `connect.keep.alive.interval.ms`(기본값 60초)를 따르기 때문이었다.
  * 연결 유지 간격을 5,000ms(`VERDANDI_DBZ_KEEPALIVE_MS`)로 설정했다. 조치 후 수집기 세션은 단독 확인 시 15.2초, 검증 묶음 내에서 13.88초 만에 원천에서 소멸함을 확인했다.
2. 감시 계정 연결 설정:
  * 복구 검증 초기 실행 시 감시 계정이 기본 데이터베이스로 `verdandimes`를 지정하여 연결을 시도했다. 감시 계정은 아무런 권한이 없으므로 MySQL이 연결을 모두 거부했고, 제어기는 원천이 지속적으로 중단된 것으로 판단했다(이로 인해 오프라인 거부 검증이 `source_ok` 변화 없이 통과되었다).
  * 감시 계정 DSN에서 기본 데이터베이스 지정을 제거하여(`experiments/cdc/engine_mysqlmes.py monitor_dsn`) 정상 연결되도록 수정했다.
3. 원천 문장 로그 파싱:
  * `general_log`의 Connect 행에 사용자 정보가 `[user] @ host` 형태로 기록되어 계정명을 읽지 못하고 연결 수가 `-` 계정 아래로 분류되었다(40초 관측마다 42건). 또한 레플리카의 복제 덤프 스레드(`repl`)가 수집기 전송 스레드로 합산되어 2개로 계산되는 오류가 있었다.
  * `experiments/vslice/vslice.py`의 파싱 정규식과 계정 분류 로직을 수정하여 해결했다.
4. 인벤토리 부문 동작:
  * 수집기 기동 시 `columns=*`로 지정하면 승인 버전 0으로 기록되어 대사기가 대기 상태(`reconcile_no_approval`)에 머무르는 현상이 설계대로 관찰되었다. 이에 따라 MySQL 인벤토리 부문에서는 대상 3개 테이블의 전체 열을 명시적으로 승인(승인 버전 1)한 상태로 수집기를 기동하도록 보완했다(PostgreSQL의 schema-approve 대응).
  * 실험 환경 자체 계정인 `verdandi`(`experiments/cdc/engine_mysql.py`)가 `user LIKE 'verdandi%'` 조건에 포섭되던 필터를 수정하여 대상 계정명을 정확히 일치시켰다.
5. 복구 부문 동작:
  * PostgreSQL cut(inspection 1,368,903행, lot 230,318행)에 대한 소비자 yield 수행 시 작업자의 DuckDB 메모리 한도 32 MB 아래에서 스필이 발생했으나 실행 출력 디렉터리 하위의 스필 파일 경로가 263자로 Windows 경로 제한인 MAX_PATH(260자)를 초과하여 스필 파일을 열지 못하고 3번의 시도 후 작업 실패(종료 상태 2)가 발생했으며, 기존 하네스 결함으로 인해 C1_same_sources_for_1_3_6 확인이 문장 0건인 원천 키까지 비교 집합에 포함하여 6개 소비자 조건에만 나타난 백그라운드 프로세스 원천 문장 로그('-|-|-')로 인해 약속 1 실패가 발생했다.
  * 코드 변경 없이 더 짧은 출력 경로(D:/vs/pg-r)에서 실행하여 DuckDB 스필 파일 경로가 MAX_PATH를 넘지 않도록 조치했고, experiments/vslice/s5_recovery.py를 수정하여 문장을 발행한 원천만 비교하도록 하네스 결함을 바로잡은 뒤 앞선 4개 부문 결과를 재사용하여 복구 부문을 재실행함으로써 C1_consumers_ok를 비롯한 7개 약속을 모두 충족하고 복구 작업 13개를 모두 성공시켰다.

## 7. 변경 파일
* `src/capture_metrics_mysql.go` (신규)
* `src/capture_metrics_mysql_test.go` (신규)
* `src/capture_metrics.go`: MySQL 원천 선택 및 공유 싱크 샘플링 구현
* `src/task_service.go`, `src/task_service_test.go`: GTID 위치 기반 최신성 비교 구현
* `src/internal/control/capture.go`: `SinkLagTxns` 정의
* `src/go.mod`, `src/go.sum`: `go-sql-driver/mysql` 의존성 추가
* `src/intake-pg/src/main/java/verdandi/intake/MySqlMain.java`: 연결 유지 간격 설정 추가
* `experiments/vslice/core_check.py`: `--engine` 옵션 및 `ALIASES` 매핑 추가
* `experiments/vslice/s5_recovery.py`: 엔진 중립적 처리로 전환
* `experiments/vslice/v2_inventory_withdraw_mysql.py` (신규)
* `experiments/vslice/vslice.py`: `MySqlSourceLog`, `source_sessions`, `capture_senders`, `position_after`, `wait_source`, MySQL용 `capture_env`, 소비자를 위한 스키마 없는 테이블 이름 처리
* `experiments/vslice/mes_env_mysql.py`: `verdandi_monitor` 계정 정의 추가
* `experiments/cdc/engine_mysqlmes.py`, `experiments/cdc/engine_pgmes.py`: 컨테이너 제어 및 `monitor_dsn` 설정
* `docs/SOURCE-DBA-CHECKLIST-MYSQL.md` (신규)
* `docs/CORE-CHECK-MYSQL-20261113.md` (본 문서)
* `docs/ENGINE-ENVIRONMENT-NOTES.md`
* `experiments/vslice/results/core-check-mysql.json`
* `experiments/vslice/results/core-check-inventory-mysql.md`

## 8. 한계와 후속 항목
* 단일 호스트에서 각 부문당 1회 실행한 결과이며, 본 문서에 기록된 수치는 해당 환경에서의 관측치다.
* MySQL 원천에서는 제어기가 바이트 단위 지연을 측정하지 않으므로(`sink_lag_bytes -1`), `CAPTURE_BEHIND` 판정이 적용되지 않는다. binlog 보존은 시간 기준 만료 방식을 따르므로 `RETAINED_WAL_WARNING` 역시 적용되지 않는다. 다른 binlog 조회자 목록 점검은 `PROCESS` 권한이 필요하여 이번 확인에서 제외했다. 트랜잭션 단위 지연(`sink_lag_txns`)은 수집되고 있으나 이를 판단하는 임계치 기준은 아직 정의되지 않았다.
* 감시 계정이 연결되지 못하면 제어기는 이를 원천 장애로 판정한다(오류 상세는 `/status` 엔드포인트에 기록된다). 이는 PostgreSQL 환경과 동일한 동작이다.
* 수집기와 대사기는 원천 노드에 대해서만 확인했다. 레플리카 노드에 대한 동작은 점검하지 않았으며, `DROP USER` 명령이 레플리카에 전파되었는지도 확인하지 않았다.
* 원천 컨테이너(768 MB 할당)는 실행 중 약 700 MiB의 메모리를 사용하였으며 OOM에 의한 강제 종료는 발생하지 않았다 [장기 실행 시 메모리 안정성에 대한 근거 필요].
* 원천 문장 로그 분류는 정규식을 활용한 문장 형태 판별에 기반하며, prepared statement는 Prepare, Execute, Close 행으로 각각 계상된다.
* 강제 종료 상황에 대해서만 해제 시간을 측정하였고, 각 구성요소의 정상 종료 절차에 따른 소요 시간은 별도로 측정하지 않았다.
* 작업자의 시도 디렉터리와 스필 경로는 제어기의 루트 아래에 위치하므로 Windows 환경에서 루트 경로가 깊어지면 260자를 초과할 수 있어 루트 하위 시도 경로 길이에 대한 상한 설정이나 확인이 필요하다 [근거 필요: DuckDB의 긴 경로 접두사 지원 여부].
* 후속 항목: SQL Server(S1) 및 Oracle(O1) 확장을 순차적으로 진행하며, 본 검증 묶음을 엔진 간 동일한 회귀 확인 기준으로 활용한다.
