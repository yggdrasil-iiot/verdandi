# SQL Server 보존 싱크 수집기와 확인 (2026-11-14)

## 0. 문서 성격
* `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` §4의 3단계(SQL Server 수집기) 기록이다.
* 선행 병합 작업은 S1 LSN 가시성 점검(`docs/S1-MSSQL-LSN-VISIBILITY-20261113.md`, PR #34)과 대사기의 SQL Server 원천 어댑터(PR #38)다.
* 문서 분류는 등록 외다.
* 최종 실행은 "실행 g"(`D:/vs/mm2g`)이며, 실행 a–f에서 발견된 결함은 4절에 기록했다.

## 1. 요약
* `src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java`를 구현했다.
  * 데이터베이스 `verdandimes`(컨테이너 `verdandi-cdc-mssql`, 포트 58130)의 SQL Server 2022 CDC 변경 테이블을 읽어 PostgreSQL 보존 싱크(데이터베이스 `verdandivs_mssql`)에 기록하는 `Debezium` SQL Server 커넥터 3.7.0.Final(임베디드 엔진, `data.query.mode=function`)이다.
* `Main`, `MySqlMain`, `OracleMain`과 동일한 보존 싱크 규약을 준수한다.
  * 원천 트랜잭션 하나가 싱크 트랜잭션 하나와 대응하며, 레코드는 싱크 커밋 완료 후에만 처리 완료로 표시된다.
* 원천 대상 쓰기는 일체 수행하지 않는다.
  * 시그널 테이블, 하트비트 액션 쿼리, 증분 스냅샷을 사용하지 않는다.
  * 운영자 재수집은 프로세스 내 시그널 채널을 활용한다.
* 수집 계정 `verdandi_capture`는 어떠한 객체도 소유하지 않으며 `VIEW SERVER STATE` 권한을 갖지 않는다.
  * 실행 전후 점검 결과 소유 객체 0건, `view_server_state` 0건을 확인했다.
* 최종 실행 g는 7가지 점검 항목을 모두 통과했다(`read_only`, `no_view_server_state`, `initial_equal`, `kill_equal`, `cleanup_gap_resynced`, `stream_gap_resynced`, `idle_wait_reached`).
* 초기 구현 단계부터 컨트롤러 스냅샷 리스(`SourceBudget`, `VERDANDI_CONTROL_URL`), 종료 코드 75로 종료되는 운영자 재동기화 요청, 테이블별 `min_lsn` `GAP` 감지 기능을 포함한다.

## 2. 수집기 설계
* 실행 명령과 설정은 다음과 같이 구성된다.
  * 실행 명령은 `java -cp "target/classes;target/lib/*" verdandi.intake.SqlServerMain SOURCE_DSN SINK_DSN SLOT SECONDS` 형태이며, `SOURCE_DSN` 형식은 `sqlserver://user:password@host:port?database=DB`다.
  * 설정 파일 `src/intake-pg/mes-mssql.properties` 항목은 `tables=dbo.lot,dbo.inspection,dbo.defect`, `audit_table=dbo.mes_audit`, `columns=*`, `source_read_rate=20000 rows/s`, `agent_status_query=SELECT #db.dbo.verdandi_agent_running()`, `ssl_mode=disabled`로 지정했다(TLS 구성은 4단계 예정이며 기본값은 `verify_identity`다).
* 트랜잭션 키와 위치 정보는 다음과 같이 정의된다.
  * `txn_key`는 `"mssql:<commit LSN>"`이다.
  * 위치는 10바이트 커밋 LSN이며, 재개 텍스트는 커밋 LSN을 표현한 `"8:8:4"` 16진수 문자열이다.
* 스냅샷 처리는 다음과 같이 동작한다.
  * 격리 수준은 `snapshot.isolation.mode=read_committed`를 적용했다(계획서 §7의 소유자 결정 1: 행 잠금만 사용하고 테이블 잠금 및 `ALLOW_SNAPSHOT_ISOLATION`은 사용하지 않는다).
  * 스냅샷 기준점은 행을 읽기 전에 조회한 `sys.fn_cdc_get_max_lsn()`이다.
  * `source_read_rate`에 맞춰 읽기 속도를 조절하며, 스냅샷 직전에 컨트롤러 원천 읽기 리스를 요청하고 싱크 커밋 완료 후 반환한다.
* 에이전트 상태 점검은 다음과 같이 우회했다.
  * 기록된 최대 LSN이 없을 때 `Debezium`이 SQL Server Agent 상태를 점검한다.
  * `VIEW SERVER STATE` 권한 대신 원천 DBA가 생성한 함수 `dbo.verdandi_agent_running()`을 호출한다.
  * 이 함수는 인증서로 서명되어 있고, 그 인증서로 만든 `master`의 로그인이 `VIEW SERVER STATE` 권한을 가진다(소유자 결정 2).
  * 계정 구성은 스크립트 `experiments/vslice/mes_env_mssql.py`의 `accounts` 명령으로 처리한다.
* 수집 계정 권한은 다음과 같이 최소한으로 부여했다.
  * CDC 게이팅 역할을 통한 대상 4개 테이블에 대한 `SELECT` 권한을 부여했다.
  * `Debezium` 메타데이터 조회를 위해 `cdc.change_tables` 및 `cdc.captured_columns`에 대한 `SELECT` 권한을 부여했다.
  * 데이터베이스 범위 권한인 `VIEW DATABASE PERFORMANCE STATE`를 부여했다(`sys.dm_cdc_log_scan_sessions` 접근에 필요하며, 이를 통해 `Debezium`이 유휴 구간 진입 전 마지막 트랜잭션의 종료 여부를 확인한다).
  * `dbo.verdandi_agent_running`에 대한 `EXECUTE` 권한을 부여했다.
* 트랜잭션 경계 처리는 다음과 같이 제어한다.
  * `Debezium`은 다음 트랜잭션의 첫 번째 변경분을 읽거나, 유휴 구간 진입 전 마지막 트랜잭션의 경우 `sys.dm_cdc_log_scan_sessions`에서 CDC 수집 작업의 마지막 스캔이 비어 있음을 확인했을 때 트랜잭션 `END`를 전송한다.
  * `END` 레코드는 처리 완료로 표시하지 않는다(다음 트랜잭션의 첫 변경분 오프셋을 포함하고 있기 때문이다).
  * 트랜잭션의 마지막 변경분은 트랜잭션 컨텍스트 없이 저장된다(`RecordCommitter.markProcessed(record, offsets)`를 통해 `transaction_id` 및 테이블별 순서 키가 제거된다).
  * 데이터가 없는 반복(iteration)에서 발생한 오프셋 `change_lsn`이 `"NULL"`인 하트비트만 처리 완료로 표시한다.
* `GAP` 감지 및 대응은 다음과 같이 설계했다.
  * CDC 정리(cleanup) 작업은 수집기와 무관하게 보존 주기를 지난 변경 행을 삭제하며, `Debezium`은 시작 시점에만 모든 변경 테이블의 최소값과 비교한다.
  * 수집기는 각 수집 대상 테이블의 `sys.fn_cdc_get_min_lsn(capture instance)`를 자체 위치와 비교한다. 이 비교는 시작 시점(`GAP` 감지 시 툼스톤을 포함한 재동기화 수행)과 스트리밍 중 5초 주기로 수행된다.
  * 스트리밍 중 비교 대상은 가장 최근에 읽은 위치가 아니라 이전 검사를 통과했던 위치다. `Debezium`은 자체 위치 또는 로우 워터마크 중 더 큰 지점부터 변경 테이블을 읽으므로 정리 작업 후 삭제된 변경분을 무음으로 건너뛰고 다음 하트비트에서 상한선을 읽은 것으로 보고하기 때문이다.
  * 스트리밍 중 `GAP`이 감지되면 수집기는 `GAP`을 기록하고 종료 코드 75로 종료하며, 다음 시작 시 재동기화한다.
* 유휴 증명은 다음과 같이 설계했다.
  * 데이터가 없는 반복의 하트비트는 해당 반복의 상한선(`cdc.lsn_time_mapping`에서 `tran_id <> 0x00`인 행의 `MAX(start_lsn)`, 즉 마지막 트랜잭션 LSN)을 전달한다.
  * 유휴 상태의 데이터베이스에서는 CDC 수집 작업이 트랜잭션 없는 항목(`tran_id 0x00`)을 `cdc.lsn_time_mapping`에 추가하므로(5분 주기로 관찰됨), 스트림이 `sys.fn_cdc_get_max_lsn()`에 도달할 수 없다.
  * 대사기의 대기 위치 또한 마지막 트랜잭션 LSN(`src/cdc/reconcile_mssql.go` `maxTxLSN`)으로 변경했다.
* 대사기 및 검증 연동 변경 사항은 다음과 같다.
  * `src/cdc/reconcile_mssql.go`에서 `datetime2`, `datetime`, `smalldatetime` 컬럼을 `CONVERT(varchar(30), col, 126)+'Z'`로 읽어 수집기의 RFC 3339 텍스트 형식과 일치시켰다.
  * `src/cdc/mes_db_mssql.go`에 SQL Server 검증 로직(`FOR JSON` 행, 감사 토큰)을 추가했다.
  * `verdandi-cdc` 엔진 이름으로 `mssqlmes`를 등록했다(`src/cdc/main.go`, `mes.go`).
  * 테스트 하네스로 `experiments/cdc/engine_mssqlmes.py`, `experiments/vslice/vslice.py`(`--engine mssqlmes`), `experiments/vslice/mes-cut-mssql.json`을 구성했다.

## 3. 확인 실행과 결과
* 실행 환경 정보는 다음과 같다.
  * 실행 g 기준이며 `experiments/vslice/m2_mssql_collector.py`를 수행했다.
  * 실행 결과는 `experiments/vslice/results/m2-mssql-collector.json`에 기록되었다.
* 시작 시점 원천 데이터 건수는 `lot` 112,615건, `inspection` 769,340건, `defect` 89,681건, `audit` 208,508건이며, CDC 테이블은 4개다.
* `initial` 검증 결과는 다음과 같다.
  * 스냅샷 동기화에 72.2초, 부하 인가 후 추적(catch-up)에 53.7초가 소요되었다.
  * 원천 973,714건과 싱크 라이브 행 973,714건이 일치했다.
  * 901건의 감사 트랜잭션이 모두 스트림에 반영되었다(`sink_txns` 901건).
* `kill` 검증 결과는 다음과 같다.
  * 부하 인가 중 수집기를 강제 종료하고 재기동했다(총 2회 기동).
  * 추적에 54.2초가 소요되었다.
  * 원천과 싱크 행 수가 976,505건으로 일치했다.
  * 감사 트랜잭션 2,102건과 싱크 트랜잭션 2,102건이 일치했으며 누락은 0건이다.
* `cleanup` 검증 결과는 다음과 같다.
  * 수집기를 중지하고 15초간 부하를 인가한 뒤 `sp_cdc_cleanup_change_table`을 최대 LSN까지 실행하고 수집기를 기동했다.
  * 시작 시점에 `GAP`이 감지되었다(`"dbo.lot min LSN 000000d0:000123a0:0004 > 000000d0:00010b10:0005"`).
  * `GAP_RESYNCED` 상태로 977,533건을 재동기화했으며 36건을 툼스톤 처리했다.
  * 추적에 28.7초가 소요되었으며 상태는 `INITIAL_SNAPSHOT`, `GAP`, `GAP_RESYNCED` 순으로 전이되었다.
* `stream` 검증 결과는 다음과 같다.
  * 15초간의 부하 인가 및 정리 작업 중 수집기 프로세스를 일시 중지(`suspend`)한 뒤 재개했다.
  * 스트리밍 도중 `GAP`(`gap_while_streaming`)이 감지되었다(`"dbo.lot min LSN 000000d0:00017380:0004 > 000000d0:000123a0:0004"`).
  * 수집기는 의도한 대로 종료 코드 75로 종료되었으며 다음 기동 시 재동기화를 수행했다.
  * `GAP_RESYNCED` 978,560건을 처리하고 37건을 툼스톤 처리했다.
  * 추적에 30.2초가 소요되었으며 원천과 싱크 행 수가 978,560건으로 일치했다.
* `idle` 검증 결과는 다음과 같다.
  * 수집 대상 외 CDC 테이블(`dbo.m2_idle`)을 변경하여 마지막 트랜잭션 LSN을 전진시켰다.
  * 대기 위치(헤드 `000000d0:00018988:0025`)는 `quiet` 경로로 2.7초 만에 도달했다.
  * 재개 텍스트는 3.9초 만에 최대 LSN을 통과했다.
* 전체 실행 중 수집기 이벤트 발생 건수는 `engine_stopped` 0건, `sink_error` 0건, `snapshot_permit_wait` 3건이다.

## 4. 실행 중 발견하여 고친 결함
* 실행 a–f를 거치며 다음 결함들을 발견하여 수정했다.
* 실행 a에서 발견된 결함:
  * 수집 계정에 `cdc.change_tables`에 대한 `SELECT` 권한이 거부되던 문제를 `cdc.change_tables` 및 `cdc.captured_columns`에 `SELECT` 권한을 부여하고 `data.query.mode=function`을 지정하여 해결했다.
  * 더미 엔트리로 인해 스트림이 `sys.fn_cdc_get_max_lsn()`에 도달하지 못하던 문제를 대기 대상과 유휴 증명 기준을 마지막 트랜잭션 LSN으로 변경하여 해결했다.
  * 유휴 직전 마지막 트랜잭션이 종료되지 않던 문제(`END` 미수신 및 `sys.dm_cdc_log_scan_sessions` 권한 거부)를 수정했다. 실행 b에서 하트비트로 트랜잭션을 종료하려던 시도는 이벤트 사이의 하트비트로 인해 트랜잭션이 분할되어 되돌렸으며, 최종적으로 `VIEW DATABASE PERFORMANCE STATE` 권한을 부여하여 해결했다.
* 실행 c 및 d에서 발견된 결함:
  * 강제 종료(`kill`) 테스트에서 단일 행이 누락되는 현상이 발생했다.
  * `END` 레코드가 다음 트랜잭션의 첫 번째 변경분 오프셋을 포함하고 있어 이를 처리 완료로 표시할 경우 재시작 시 해당 변경분을 건너뛰는 문제(`"Skipping change ... order in the transaction"`)가 원인이었다.
  * `END` 레코드를 처리 완료로 표시하지 않도록 수정하여 해결했다.
* 실행 e에서 발견된 결함:
  * 재시작 후 `Debezium`이 오프셋에서 `transaction_id`를 복원했으나 유휴 `END` 처리 시 원천 시각(source time)이 없어 `NullPointerException`이 발생했다.
  * 트랜잭션의 마지막 레코드를 트랜잭션 컨텍스트 없이 저장하도록 수정하여 해결했다.
* 실행 e 및 f에서 발견된 결함:
  * 일시 중지 후 정리 및 재개(`suspend-cleanup-resume`) 상황에서 `GAP`이 감지되지 않는 문제가 발생했다.
  * 건너뛴 변경분 이후로 이미 전진한 위치를 기준으로 `GAP` 점검이 실행되었고, `Debezium`이 누락된 `change_lsn`을 문자열 `"NULL"`로 기록하여 하트비트 필터가 모든 유휴 하트비트를 제거하고 있었다.
  * 이전에 점검을 통과했던 위치와 비교하도록 변경하고, `"NULL"`을 무변경으로 처리하며, 시작 시점 및 스냅샷 완료 시점에 점검 위치를 초기화하도록 수정했다.

## 5. 한계와 남은 일
* TLS 암호화 적용이 남아 있다.
  * 로컬 컨테이너 환경에서는 `ssl_mode=disabled`로 검증을 진행했다.
  * 인증서 구성 및 `verify_identity` 실행 검증은 계획서 4단계에서 수행할 계획이다.
* CDC 수집 작업의 폴링 주기 파악에 한계가 있다.
  * `Debezium`은 dbo 권한 없이는 `sys.sp_cdc_help_jobs`를 실행할 수 없어 폴링 주기를 직접 조회하지 못한다.
  * 이에 따라 기본값인 5초로 폴백하므로 유휴 전 마지막 트랜잭션의 `END` 확인 지연이 10초(주기의 2배)에 달하며, 컨테이너 CDC 수집 작업이 1초 주기로 폴링하더라도 이를 반영하지 못한다.
  * 3.7.0 버전에는 이를 수동 지정할 커넥터 설정 속성이 없다.
  * 본문에서 보고한 추적 시간(28.7–54.2초)과 이 지연의 관계는 측정하지 않았으므로 원인으로 돌리지 않는다.
* `GAP` 발생 후 트랜잭션 적용 시점에 따른 한계가 존재한다.
  * 정리 작업으로 인한 건너뛰기 이후 새 트랜잭션이 적용되면 커서가 건너뛴 지점을 지나 앞으로 이동한다.
  * 다음 `GAP` 점검까지 최대 5초 이내에 프로세스가 비정상 종료되면 해당 유실은 대사기가 찾는다(클래스 주석에 명시했다).
  * 건너뜀 이후 새 트랜잭션이 커서를 이동시켜 다음 GAP 점검까지 최대 `5` s 사이의 비정상 종료 시 유실이 대사기에 남겨지던 한계 틈은 2026-11-16에 재현되어 닫혔으며, 상세 내용은 `docs/MSSQL-GAP-WINDOW-20261116.md`에 기록하였다. [관측]
* 운영자 재수집 후 일관성 위치 범위에 한계가 있다.
  * 재수집 후의 일관성 위치는 스냅샷 후 읽은 마지막 트랜잭션 LSN이다.
  * `log_end_lsn`을 제공하는 DBA 함수가 없으므로 상한선은 정의되지 않는다(S1 문서 §5).
* 이 절에 계획으로 기재되었던 Debezium 업그레이드는 완료되었으며(`2026-11-16`), 현재 `src/intake-pg/pom.xml`은 `3.7.1.Final`을 사용한다.
  * `3.7.0`에서는 `change_lsn`이 `NULL`인 저장 오프셋(수집기는 유휴 하트비트마다 오프셋을 하나씩 저장함)에서 다시 시작할 때 스트리밍 중에 기록된 스키마 이력 레코드를 건너뛰어 새 capture instance 이후의 실제 변경에 대한 열 값이 경고 없이 유실되었으나(`5`번 시도 중 `5`번 재현), `3.7.1`은 이를 유지했다(`5`번 시도 중 `5`번 보존).
  * PG, MySQL, Oracle 및 SQL Server 핵심 점검은 `3.7.1`에서 `7`/`7`로 통과했으며, 세부 사항은 `docs/MSSQL-SCHEMA-HISTORY-20261116.md`에 기술되어 있다.
* 후속 작업으로 본 수집기 대상의 R2/R3 대사기 하네스(`experiments/vslice/v1_reconcile_mssql.py`) 검증을 진행할 예정이다(별도 PR).

## 6. 재현
* 계정 설정을 최초 1회 `sa` 권한으로 실행한다.
  * `python experiments/vslice/mes_env_mssql.py accounts` 명령을 수행한다.
* 수집기 패키지를 빌드한다.
  * `cd src/intake-pg && mvn -o package -DskipTests` 명령을 실행한다.
* 검증 스크립트를 실행한다.
  * `cd experiments/vslice && VERDANDI_CDC_BIN=<verdandi-cdc.exe> python m2_mssql_collector.py <out-dir> --bin-dir <bin-dir>` 명령을 실행한다.
* 전체 재현 절차는 측정 락(`D:/vs/measure.lock`) 환경에서 실행한다.
