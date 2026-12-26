# SQL Server·Oracle 세부 계획과 Tibero 경유 지원 (2026-11-13)

## 0. 문서 성격
- docs/DIRECTION-CORE-CLAIMS-20261112.md 7단계 계획의 일환으로 MySQL에 이어 SQL Server, Oracle을 PostgreSQL 및 MySQL과 동일한 수준으로 지원하기 위한 계획이다 [결정: 소유자, 2026-11-13, "반드시 수행되어야 함", Verdandi가 내세울 수 있는 점].
- 엔진별 완료 기준은 검증 묶음 experiments/vslice/core_check.py(unit, budget, cut, recovery, inventory, 7가지 약속) 통과와 단기 용량-반응 측정, 그리고 하네스 단계 R1–R8을 통과하는 전체 대사기 완성이다.
- docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md(가시성 확인 실험 S1, O1 설계 및 src/intake-pg에 Debezium 커넥터 추가 결정 [결정: 소유자, 2026-11-11]) 및 MySQL 실행 기록 docs/CORE-CHECK-MYSQL-20261113.md를 계승한다.
- Tibero는 2026-11-13 소유자 결정에 따라 독립 실행 환경 없이 ProSync를 거쳐 PostgreSQL로 복제되는 경로를 조건부로 지원한다(5절 참조) [결정].

## 1. 요약
- 진행 순서는 MySQL(PR #28–#32)과 동일하다: 가시성 확인 실험, 원천 어댑터 및 용량-반응 측정, 공백(GAP) 확인을 갖춘 보존 싱크 수집기, TLS 강제, cut 및 원천 읽기 예산, 복구 및 인벤토리, 대사기 R1–R8.
- Debezium 3.7 공식 문서 및 원본 코드에서 확인한 핵심 설계 사항:
  - SQL Server 커넥터의 내장 공백(GAP) 확인은 시작 시점에만 모든 CDC 변경 테이블의 최소 위치를 대상으로 동작하므로, Verdandi는 테이블별 자체 검사를 추가한다 [문서 확인, 제안값].
  - Oracle 커넥터는 기본 설정에서 LOG_MINING_FLUSH 테이블에 쓰기 작업을 수행하므로, Verdandi는 log.mining.read.only=true로 설정하고 쓰기 권한 허가를 제외한다 [문서 확인, 제안값].
  - 두 커넥터 모두 증분 스냅샷에서만 쓰기 가능한 시그널 테이블을 요구하며, Verdandi는 증분 스냅샷을 사용하지 않는다 [문서 확인].
  - 하트비트 쓰기 옵션인 heartbeat.action.query는 미설정 상태를 유지한다 [제안값].
- SQL Server와 관련하여 소유자 결정 사항 2건이 개방되어 있다(7절 참조).

## 2. 공통 진행 순서
| 단계 | 내용 | 완료 기준 |
| :--- | :--- | :--- |
| 1 | 가시성 확인 실험 (S1 / O1): 단일 읽기 문장이 관측한 범위를 어떤 원천 위치가 한정하는지 확인 | 판정 규칙 확인 또는 대체 규칙 확정, docs/M1-MYSQL-GTID-SNAPSHOT-20261113.md 형식으로 기록 |
| 2 | 원천 어댑터 및 원천 전용 대사기 모드, MES 환경(experiments/vslice/mes_env_<engine>.py: lot, inspection, defect, mes_audit), 단기 용량-반응 측정 | docs/DOSE-RESPONSE-MYSQL-20261113.md와 같은 용량-반응 측정 기록 완료 |
| 3 | 보존 싱크 수집기(src/intake-pg의 MySqlMain과 동일한 <Engine>Main 구조), raw_changes/state_rows 기록, 공백(GAP) 판정 및 tombstone 재동기화 | 정리(cleanup) 실행 후 공백(GAP)이 기록되고 재동기화 후 싱크가 원천과 일치함을 확인(docs/MYSQL-COLLECTOR-20261113.md 형식) |
| 4 | 수집기의 원천 연결 TLS 적용 및 보안 기본값 강제 | 비-TLS 기본 접속 거부 확인 |
| 5 | 해당 엔진 대상 검증 묶음 중 cut 및 budget 부문 수행 | 두 항목 모두 정상 통과 |
| 6 | 복구 및 인벤토리/철수 항목 수행, 엔진용 제어기 감시 지표 구현, 원천 DBA 체크리스트 docs/SOURCE-DBA-CHECKLIST-<ENGINE>.md 작성, docs/CORE-CHECK-<ENGINE>-<date>.md 기록 | 7가지 약속 항목 모두 통과 및 PostgreSQL 검증 묶음 회귀 통과 |
| 7 | 해당 엔진 대상 전체 대사기 가동 및 하네스 단계 R1–R8 수행 | 하네스 단계 R1–R8 모두 정상 통과 |

## 3. SQL Server
### 3.1 실험 환경
- 기존 환경: experiments/cdc/engine_mssql.py, 컨테이너 verdandi-cdc-mssql, 이미지 mcr.microsoft.com/mssql/server 2022 Developer edition (실험을 위한 EULA 동의), CPU 2개, 메모리 2,560 MB, max server memory 1,536 MB, SIMPLE 복구 모델, SQL Server Agent 활성화, 데이터베이스 및 테이블 CDC 활성화, 수집 작업 폴링 1초, 과거 실행 기록상 CDC retention 60분, cleanup 15분 설정 [관측: docs/ENGINE-ENVIRONMENT-NOTES.md §4]. 컨테이너 내 읽기 전용 보조 복제본 없음(primary 전용).
- 신규 환경: MES 스키마 및 계정 구성(mes_env_mssql.py), MES 테이블군 및 mes_audit 대상 CDC 활성화, 컨테이너 및 monitor_dsn을 포함하는 engine_mssqlmes.py.
- Debezium 3.7은 SQL Server 2017, 2019, 2022 버전을 검증 대상으로 명시하며, debezium-connector-sqlserver 의존성으로 mssql-jdbc 12.4.2.jre8을 포함한다 [문서 확인].

### 3.2 가시성 확인 실험 S1
- 핵심 질문: READ COMMITTED 단일 문장 전후로 읽은 어떤 로그 위치가 해당 읽기 문장이 관측한 모든 변경 내역의 커밋 LSN(__$start_lsn) 범위를 한정하는가 [근거 필요]. M1 실험과 동일한 마커 방식으로 후보 함수들의 경계를 측정한다.
- 결과(2026-11-13): S1은 6회 실행을 수행했다. 기본 규칙은 `sys.fn_cdc_get_max_lsn()`을 이용한 하한 전용이며, DBA 제공 함수를 통한 `log_end_lsn`은 명시적인 선택 사항으로 제공된다(상세 내용은 docs/S1-MSSQL-LSN-VISIBILITY-20261113.md에 기술되어 있다) [관측]

### 3.3 수집기 설계
- src/intake-pg 내 debezium-connector-sqlserver를 사용하며 MySqlMain과 동일한 구조의 SqlServerMain을 구현한다: 내장 엔진, FileSchemaHistory, 원천 읽기 예산이 적용된 스냅샷, 동일한 보존 싱크 작성기를 사용한다 [제안값].
- Debezium은 SQL Server Agent의 CDC 수집 작업이 채워 넣은 변경 테이블을 조회하므로, Agent의 정상 실행이 선행되어야 한다 [문서 확인].
- data.query.mode는 direct(기본값) 또는 function을 지원하며, poll.interval.ms 기본값은 500ms이고 5,000ms 초과 대기는 제한된다 [문서 확인].
- 오프셋 필드는 commit_lsn, change_lsn, event_serial_no로 구성되며, LSN은 00000027:00000758:0005와 같이 3개 16진수 부분 문자열로 표현된다 [문서 확인].
- Verdandi의 SQL Server 위치 계열은 commit LSN을 기준으로 삼으며, 소비자 최신성 확인(src/task_service.go의 sourcePosition)에 10바이트 LSN 계열을 추가한다 [제안값].
- 스냅샷 격리 모드: snapshot.isolation.mode 기본값은 repeatable_read이며 read_uncommitted, read_committed, repeatable_read, snapshot, exclusive를 지원한다. exclusive와 repeatable_read는 동시 갱신을 차단한다 [문서 확인]. Verdandi는 기본값을 배제하고 7절 결정에 따라 read_committed를 적용한다 [제안값].
- 증분 스냅샷은 신호 테이블 쓰기 권한 허가를 요구하므로 사용하지 않는다 [문서 확인]. signal.enabled.channels에서 source를 제외한다 [제안값]. 하트비트 쓰기인 heartbeat.action.query는 미설정 상태를 유지하며(공식 예시는 INSERT), heartbeat.interval.ms는 필요 시에만 설정한다 [제안값].
- TLS 설정: driver.encrypt=true, driver.trustServerCertificate=false, driver.trustStore를 사용한다. Debezium은 운영 환경에서 서버 인증서를 자동 신뢰하지 말 것을 경고한다 [문서 확인]. MySQL과 마찬가지로 보안 기본값 연결을 의무화한다 [제안값].
- Debezium 3.7.1.Final(2026-11-06)에서 저장된 오프셋의 change_lsn이 NULL일 때 스키마 이력 복구 중 변경 사항을 건너뛰는 결함이 수정되었다 [문서 확인]. 현재 저장소의 3.7.0.Final 버전을 src/intake-pg/pom.xml에서 3.7.1.Final로 올리고 PostgreSQL 및 MySQL 회귀 검증을 수행할 것을 제안한다 [제안값].

### 3.4 공백(GAP) 판정
- Debezium은 작업 시작 시 저장된 commit_lsn을 `select min(start_lsn) from #db.cdc.change_tables`와 비교하여, 저장된 값이 더 오래된 경우 재스냅샷(snapshot.mode=when_needed)을 수행하거나 "The connector is trying to read change stream starting at …, but this is no longer available on the server" 오류를 내며 중단된다 [문서 확인: Debezium 3.7.0 원본 코드]. 3.7.0에서는 저장된 LSN이 NULL이면 통과한다 [문서 확인].
- 해당 검사는 시작 시점에만 수행되고 모든 테이블의 최소 LSN을 기준으로 삼는다. 스트리밍 중에는 커넥터가 max(change table start LSN, from LSN)부터 읽으므로, 실행 중 CDC 정리가 발생하면 오류 없이 변경 사항을 누락할 수 있다 [근거 필요: 소스 코드 분석에 따른 추론, 3단계에서 재현 확인].
- Verdandi의 자체 공백 판정: 시작 시점 및 폴링 주기마다 수집 대상 테이블별 sys.fn_cdc_get_min_lsn(capture_instance)과 싱크 위치를 비교한다. 싱크 위치보다 최신인 테이블이 하나라도 존재하면 공백(GAP)을 기록하고 MySqlMain이 gtid_purged에 대응하는 방식과 동일하게 재동기화를 수행한다 [제안값].
- SQL Server CDC cleanup 작업은 수집기의 읽기 여부와 무관하게 보존 기간(sys.sp_cdc_add_job 기본값 4,320분, 72시간)이 지난 변경 행을 삭제한다 [문서 확인: Microsoft sys.sp_cdc_add_job 문서].

### 3.5 제어기 감시 지표
- capture_metrics_mssql.go를 구현하여 초당 sys.fn_cdc_get_max_lsn()(최신 위치) 및 테이블별 sys.fn_cdc_get_min_lsn()을 수집한다 [제안값].
- wal_status를 reserved 또는 lost로 분류하고, LSN 거리 또는 트랜잭션 단위 지연을 산출한다 [제안값]. 감시 계정이 해당 함수들을 실행하는 데 필요한 최소 권한 허가 요건을 확인해야 한다 [근거 필요: 6단계].
- 6단계 결과: 제어기의 capture 지표 수집 루프(src/capture_metrics_mssql.go)는 verdandi_monitor 계정으로 cdc.change_tables에 대한 컬럼 단위 SELECT(초당 1회)만 수행하며 0건의 테이블 본문 읽기와 0건의 쓰기로 wal_status(reserved/lost)를 안정적으로 판별하였고, Extended Events 상에서 물리 신규 연결 0건(sp_reset_connection 재설정만 발생)으로 원천 간섭이 없음을 확인하였다. [관측: docs/CORE-CHECK-MSSQL-20261116.md]

### 3.6 원천 작업 기록과 철수
- PostgreSQL의 log_statement 및 MySQL의 general_log에 대응하는 원천 문장 로그로 Verdandi 계정만을 필터링하는 Extended Events 세션 또는 SQL Server Audit을 구성한다 [근거 필요: 계정별 문장을 적정 비용으로 기록하는 방식 확인, 6단계].
- 철수 절차: DROP USER, DROP LOGIN 및 잔여 세션에 대한 KILL을 수행한다 [제안값]. 로그인 삭제 시 기존 연결 세션이 즉시 종료되는지 확인이 필요하다 [근거 필요: 6단계]. CDC 기능 및 Agent 작업의 비활성화 여부는 원천 DBA의 결정에 맡긴다.
- 6단계 결과: Extended Events(verdandi_vs, verdandi_vs_err)를 통한 실행문 로그와 세션 감시에서 수집기·대사기·감시자 모두 인가된 테이블 외 쓰기나 영구 객체 생성을 유발하지 않았으며, 철수 점검(experiments/vslice/v2_inventory_withdraw_mssql.py)에서 접속 중인 로그인의 DROP LOGIN은 Msg 15434로 거부되었고, 점유 세션 KILL(반환 0.22초 뒤 첫 확인에서 세션 없음) 후 계정·함수·인증서 제거 13단계가 모두 성공하여 잔여 객체가 없었으며 CDC는 원천 DBA 판단으로 남겨두었다. [관측: docs/CORE-CHECK-MSSQL-20261116.md]

### 3.7 원천 DBA 작업과 권한
- CDC 활성화는 db_owner 권한을 요구하므로 원천 DBA의 구성 작업에 해당한다 [문서 확인].
- 수집 계정 권한: sp_cdc_enable_table의 @role_name으로 지정된 역할을 통해 수집 대상 열에 대한 SELECT 권한을 허가받는다 [문서 확인].
- Debezium의 기본 Agent 상태 확인은 인스턴스 범위 권한인 VIEW SERVER STATE를 요구하거나, DBA가 별도 생성한 함수를 가리키는 database.sqlserver.agent.status.query 설정을 필요로 한다 [문서 확인](7절 소유자 결정 2 참조).
- 대사 계정 권한: 승인된 대상 테이블에 대해서만 SELECT를 허가한다. 감시 계정: 테이블 데이터 조회 권한을 일절 부여하지 않는다.

## 4. Oracle
### 4.1 실험 환경
- 기존 환경: experiments/cdc/engine_oracle.py, 컨테이너 verdandi-cdc-oracle, Oracle AI Database 26ai Free (23.26.3), RMAN이 포함된 비-slim 이미지 gvenzl/oracle-free:23, 메모리 3 GB, ARCHIVELOG 모드, 200 MB 크기의 redo 그룹 4개, FRA 8 GB, 데이터베이스 최소 supplemental logging 및 테이블 단위 ALL COLUMNS supplemental logging 설정, CDB 루트의 공통 사용자 C##CDC, FREEPDB1 내 스키마 구성 [관측: docs/ENGINE-ENVIRONMENT-NOTES.md §5]. Free 에디션 특성상 standby 복제본 없이 primary 전용으로 동작한다.
- Oracle Free 에디션은 CPU, 메모리, 사용자 데이터 크기 제한을 갖는다 [문서 확인: docs/ENGINE-ENVIRONMENT-NOTES.md R14].
- Debezium 3.7은 Oracle 19c, 21c, 23ai, 26ai를 공식 지원하며 드라이버 23.26.x를 검증 대상으로 명시하고, debezium-connector-oracle 의존성으로 com.oracle.database.jdbc:ojdbc11 23.26.1.0.0을 포함한다 [문서 확인]. 단, Oracle Free 에디션 명칭은 문서에 직접 언급되지 않는다 [근거 필요: 3단계].
- 신규 환경: mes_env_oracle.py 및 engine_oraclemes.py 구성.

### 4.2 가시성 확인 실험 O1
- 핵심 질문: 단일 AS OF SCN s 문장이 LogMiner 커밋 SCN <= s 조건을 만족하는 커밋만을 정확히 관측하고 미결정 범위가 발생하지 않는지 확인한다 [근거 필요]. s 시점 전후로 커밋된 마커들을 통하여 경계를 측정한다.
- 결과(2026-11-13): Go 프로그램 experiments/sec8/o1/main.go를 사용하여 컨테이너 verdandi-prot-oracle(Oracle AI Database 26ai Free 23.26.3)에서 쓰기 연결 8개 2번, 16개 2번(각 60초, 결과 파일 experiments/sec8/results/o1-w8-1.json, o1-w8-2.json, o1-w16-1.json, o1-w16-2.json)으로 O1 시험을 수행함. 문장 직전 V$DATABASE.CURRENT_SCN s 기준 단일 `AS OF SCN s` 문장(asof 및 back 모드)은 총 217,036건 마커 중 4번 모두 누락 0건, s 초과 가시 0건, 커밋 SCN = s 마커 3,796건 모두 가시를 기록함. 일반 문장(plain)은 직전 L0·직후 L1 사이 판정 불가 마커가 문장당 평균 22.8~84.0건 발생함. 이에 따라 대사기 Oracle 규칙은 커밋 SCN ≤ s 가시, > s 은닉, 판정 불가 없음(정확 규칙)으로 확정하고, 대기 목표는 s, 수집기 위치는 8바이트 빅엔디안 커밋 SCN으로 결정함(docs/O1-ORACLE-SCN-VISIBILITY-20261113.md) [관측].

### 4.3 수집기 설계
- src/intake-pg 내 debezium-connector-oracle을 사용하며 OracleMain을 구현한다 [제안값]. 어댑터는 버퍼를 사용하는 logminer(기본값)를 채택하며, 원천 데이터베이스에 더 많은 연산과 메모리 부하를 유발하는 logminer_unbuffered는 배제한다 [문서 확인].
- log.mining.strategy는 online_catalog(기본값)를 사용한다. 이는 데이터 딕셔너리를 별도 플러시하지 않는다. 반면 지원 중단 예정인 redo_log_catalog는 로그 스위치마다 DBMS_LOGMNR_D.BUILD로 데이터 딕셔너리를 redo 로그에 기록하여 원천 부하와 redo 발생량을 증가시키므로 사용하지 않는다 [문서 확인]. hybrid 전략은 lob.enabled=true와 병행할 수 없다 [문서 확인].
- Debezium은 기본 설정에서 LOG_MINING_FLUSH 테이블(CREATE TABLE … (LAST_SCN NUMBER(19,0)))을 생성하고 매 플러시마다 UPDATE 및 COMMIT을 수행한다 [문서 확인: 3.7.0 원본 코드]. log.mining.read.only=true를 지정하면 이 테이블의 생성과 수정을 방지할 수 있다 [문서 확인]. 공식 문서는 read-only 모드를 인큐베이팅 단계이자 대기(standby) 데이터베이스용으로 설명하고 있으므로, primary 데이터베이스에서 안전하게 작동하는지 확인이 필요하다 [근거 필요: 3단계].
- 3단계 결과: 주(primary) 데이터베이스에서 읽기 전용 모드는 수 분간의 `initial`, `kill`, `redo`, `idle` 확인 동안 아무것도 쓰지 않았으며(수집 계정 소유 객체 0개), 수집기 위치는 커밋 `SCN`, 재개 텍스트는 재시작 `SCN`이다. 장기 운영 과제는 미결(R26)로 남는다. [관측: docs/ORACLE-COLLECTOR-20261113.md]
- 4단계 결과: 2026-11-13 등록 외 분류로 진행된 '수집기의 원천 연결 TLS 적용 및 보안 기본값 강제' 작업에서 완료 기준인 '비-TLS 기본 접속 거부 확인'을 달성하였다. `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`의 두 원천 연결에 TCPS를 적용하고 기본값 `verify_identity`를 포함한 `ssl_mode`를 도입하여, 신뢰 저장소 누락, 일반 TCP 포트 접속, 호스트명 불일치, 서명 불일치 상황에서 세션 수립 없이 프로세스 시작이 거부됨을 확인하였다. TCPS 적용 상태의 수집기 확인 실행(`experiments/vslice/m2_oracle_collector.py`)에서 초기 스냅샷, 프로세스 강제 종료, redo, 유휴 상태 전 단계의 `state_equal` 일치와 최대 20,066행/초의 스냅샷 처리 속도를 나타냈으며 수집 계정 소유 객체는 0개였다. 로컬 컨테이너용 자체 서명 인증서(SAN 부재, CN 확인)를 사용하여 상호 TLS는 적용하지 않았으며, 대사기와 감시기의 Go 연결(`go-ora`)은 평문 리스너를 유지하고 TLS 연결 설정 비용은 측정하지 않았다. [관측: docs/ORACLE-COLLECTOR-TLS-20261113.md]
- 5단계 결과: 2026-11-13 등록 외 분류의 Oracle(`verdandi-prot-oracle`, Oracle Database Free 23.26.3) 원천과 수집기(`verdandi.intake.OracleMain`) 대상 검증 묶음 중 cut 및 budget 부문 시험을 수행하여 두 항목 모두 정상 통과했다. 단일 실행 확인에서 7개 cut과 budget 4개 조건(U·N·L·C)의 피크 순위(U > L > C) 기준을 모두 충족했다. 다만 스냅샷 문장 한정 예산 특성상 저예산 대형 테이블의 `UNDO_RETENTION`(ORA-01555) 점검이 요구되며, 이후 단계에서 복구 및 대사기 확인으로 연계된다 [관측: docs/ORACLE-CUT-BUDGET-20261113.md]
- 7단계 결과: `OracleMain`에 인프로세스 신호 채널 블로킹 스냅샷 기반의 운영자 재수집 기능을 추가하고 스트리밍 중 신규 요청이 오면 종료 코드 75로 끝나 다음 시작에서 요청을 받도록 구현하였다. Oracle 단일 인스턴스에서 Data Guard 미지원으로 해당 없는 R7을 제외한 하네스 단계 R1–R8의 모든 검사가 정상 통과하였다. [관측: docs/ORACLE-RECONCILER-R1-R8-20261113.md]
- 스냅샷은 Flashback Query(SELECT … AS OF SCN)로 수행된다. snapshot.locking.mode 기본값은 shared(ROW SHARE 잠금, LOCK ANY TABLE 권한 필요)이며, extended(SHARE 잠금으로 스냅샷 완료 시까지 쓰기 전면 차단, 배제), none(잠금 없음, 스냅샷 중 DDL 금지)을 지원한다 [문서 확인].
- 스냅샷 수행 시간이 UNDO_RETENTION(기본 15분)을 초과하면 ORA-01555 오류가 발생할 수 있다 [문서 확인]. 원천 읽기 예산 적용으로 스냅샷 시간이 연장되므로, 테이블 크기 대비 예산 설정이 UNDO_RETENTION 시간보다 충분히 짧게 유지되거나 DBA가 보존 시간을 연장해야 한다 [제안값].
- 오프셋 필드는 scn(하한선), commit_scn으로 구성되며, Verdandi 위치 계열은 SCN을 사용한다 [제안값].
- log.mining.query.filter.mode는 in 또는 regex로 데이터베이스 수준 필터링을 수행한다. 마이닝 로그 범위는 log.mining.log.count.min(기본 2) 및 log.mining.log.count.growth.max(기본 4)로 조절된다. 커넥터 자체에는 명시적인 속도 조절 옵션이 없으므로, 원천 읽기 예산은 MySQL과 마찬가지로 스냅샷 단계에 적용된다 [문서 확인, 제안값].
- CDB 환경에서는 루트의 공통 사용자 C## 계정을 사용하며, PDB 지정에는 database.pdb.name을 설정한다 [문서 확인].

### 4.4 공백(GAP) 판정
- Debezium은 필요한 로그가 삭제되었을 때 "The archive log containing offset SCN: %s has been deleted. A re-snapshot is required." 또는 "Online REDO LOG files or archive log files do not contain the offset scn … Please perform a new snapshot." 오류를 발생시킨다 [문서 확인: 3.7.0 원본 코드]. 시작 시 아카이브 로그의 최소 SCN을 확인하여 when_needed 모드에서 재스냅샷하거나 오류로 중단된다 [문서 확인].
- Verdandi 자체 판정: 수집기 시작 전 싱크에 저장된 SCN을 V$ARCHIVED_LOG에 존재하는 가장 오래된 아카이브 로그의 SCN과 비교하여, 싱크가 뒤처진 경우 즉시 공백(GAP)을 기록하고 재동기화를 수행한다 [제안값]. 또한 위에서 언급한 Debezium 오류 메시지를 감지하여 공백(GAP) 상태로 전환한다 [제안값]. RMAN 또는 DBA 정리 작업에 의해 제거된 아카이브 로그가 공백의 원인이 되며, 실험 환경에는 RMAN 기반 로그 정리 작업이 구성되어 있다 [관측].

### 4.5 제어기 감시 지표
- capture_metrics_oracle.go를 구현하여 초당 현재 SCN 및 조회 가능한 가장 오래된 아카이브 로그 SCN을 수집한다 [제안값].
- 필요한 V$ 뷰에만 SELECT 권한이 부여된 감시 계정을 통해 지표를 조회하며, 정확한 최소 뷰 목록을 확인해야 한다 [근거 필요: 6단계].
- 6단계 결과: §4.5의 감시 계정 `verdandi_monitor`에 최소 뷰인 `SYS.V_$DATABASE`, `SYS.V_$LOG`, `SYS.V_$ARCHIVED_LOG`에 대한 조회 권한만 부여하였고 테이블은 읽지 못한다(`ORA-00942`). 제어기는 이 계정을 통해 매초 `current_scn`과 redo의 가장 오래된 SCN을 조회하여 `wal_status`를 판정하고 신규 수집 지표인 `sink_lag_scn`(`sink_lag_bytes`는 -1)을 산출한다 [관측: docs/CORE-CHECK-ORACLE-20261113.md]

### 4.6 원천 작업 기록과 철수
- 원천 문장 로그 대응 방안으로 Verdandi 계정군을 대상으로 하는 Unified Auditing 정책을 수립한다 [근거 필요: 로깅 부하 비용 및 LogMiner 내부 호출 문장 기록 여부 확인, 6단계].
- 철수 절차: DROP USER … CASCADE 및 남아 있는 활성 세션에 대한 ALTER SYSTEM KILL SESSION을 실행한다 [근거 필요: 6단계]. ARCHIVELOG 및 supplemental logging 설정은 유지하며, 이를 원복할지 여부는 원천 DBA의 결정에 따른다.
- 6단계 결과: §4.6의 통합 감사(Unified Auditing) 기반 문장 로그를 구성하여 수집·대사·감시 계정의 실행 문장을 세션 및 문장 식별자 단위로 추적하였다. Oracle 문서상 `DROP USER`는 연결된 사용자를 거부하므로(`ORA-01940`, 이번 실행에서는 시도하지 않음), 철수 시 `ALTER SYSTEM KILL SESSION`으로 세션을 먼저 종료한 후 사용자와 프로파일을 삭제하였으며 잔여 객체가 남지 않았다 [관측: docs/CORE-CHECK-ORACLE-20261113.md]

### 4.7 원천 DBA 작업과 권한
- Debezium 공식 문서에 명시된 커넥터 기본 권한 목록: CREATE SESSION, SET CONTAINER, SELECT ON V_$DATABASE, FLASHBACK ANY TABLE, SELECT ANY TABLE, SELECT_CATALOG_ROLE, EXECUTE_CATALOG_ROLE, SELECT ANY TRANSACTION, LOGMINING, CREATE TABLE, LOCK ANY TABLE, CREATE SEQUENCE, EXECUTE ON DBMS_LOGMNR, EXECUTE ON DBMS_LOGMNR_D, V_$LOG, V_$LOG_HISTORY, V_$LOGMNR_LOGS, V_$LOGMNR_CONTENTS, V_$LOGMNR_PARAMETERS, V_$LOGFILE, V_$ARCHIVED_LOG, V_$ARCHIVE_DEST_STATUS, V_$TRANSACTION, V_$MYSTAT, V_$STATNAME에 대한 SELECT 권한, QUOTA UNLIMITED 테이블스페이스 권한 (모두 CONTAINER=ALL 조건) [문서 확인].
- 공식 문서는 SELECT ANY TABLE 및 FLASHBACK ANY TABLE을 수집 대상 테이블로 한정할 수 있으며, 스냅샷 잠금을 쓰지 않을 경우 LOCK ANY TABLE을 제거할 수 있다고 명시하면서도 "다른 권한은 수정하지 말 것"을 경고한다 [문서 확인].
- Verdandi의 권한 축소 목표: read-only 모드를 적용하여 CREATE TABLE, CREATE SEQUENCE 및 테이블스페이스 QUOTA 권한을 제거한다. SELECT 및 FLASHBACK 권한을 승인된 테이블과 mes_audit으로 한정한다. online_catalog 전략에서 EXECUTE_CATALOG_ROLE 및 EXECUTE ON DBMS_LOGMNR_D가 실제로 제외 가능한지 개별 실행을 통해 확인한다 [제안값, 근거 필요: 3단계].
- 3단계 결과: `EXECUTE_CATALOG_ROLE`은 제외할 수 있었으나(해당 권한 없이도 4개 단계 모두 통과), `SELECT_CATALOG_ROLE`은 제외할 수 없었다(시작 시 `V$PARAMETER`에서 `ORA-00942` 발생). `EXECUTE ON DBMS_LOGMNR_D`는 전혀 부여되지 않았고, `SELECT`/`FLASHBACK` 권한은 4개 테이블로 제한되며, 최종 계정 내역은 `experiments/vslice/mes_env_oracle.py`에 있다. [관측: docs/ORACLE-COLLECTOR-20261113.md]
- 6단계 결과: §4.7을 위한 원천 DBA 체크리스트에 `ARCHIVELOG` 모드, 데이터베이스 최소 supplemental logging, 테이블별 ALL COLUMNS supplemental logging 설정과 수집·대사·감시 계정의 최소 권한 요구사항을 명시하였다. 쓰기 권한이나 `LOCK ANY TABLE`과 같은 불필요한 특권을 배제하고 세션 종료 후 계정을 삭제하는 철수 절차를 수록하였다 [관측: docs/SOURCE-DBA-CHECKLIST-ORACLE.md]

## 5. Tibero (ProSync 경유)
- 직접적인 로그 기반 수집 경로 부재: Debezium에 공식 Tibero 커넥터가 없으며, Tibero 7 매뉴얼의 패키지 목록에 DBMS_LOGMNR이 제공되지 않고 redo 로그 포맷 역시 외부에 공개되어 있지 않다 [문서 확인: docs.tibero.com 색인, 2026-11-13].
- ProSync(티맥스티베로)는 Extract 프로세스로 redo 및 archive 로그를 읽고, Apply 프로세스로 대상 데이터베이스에 트랜잭션 단위로 변경을 반영하는 별도 설치형 애플리케이션이다(Admin, Agent, Extract, Apply, Llob 프로세스로 구성) [문서 확인].
- ProSync 지원 사양: 원천으로 Tibero 6 이상, Oracle 11g, 12c, 19c, PostgreSQL 15, 16을 지원하고 대상 데이터베이스로 Tibero, Oracle 11g, 12c, 19c, PostgreSQL 15, 16을 지원한다. Kafka나 파일로의 직접 출력은 지원하지 않는다 [문서 확인].
- 연계 경로: ProSync가 Tibero의 변경 사항을 PostgreSQL 16으로 실시간 복제하고, Verdandi는 기확인된 PostgreSQL 수집기 및 검증 묶음을 적용하여 해당 PostgreSQL을 원천으로 취급한다 [결정: 소유자, 2026-11-13]. ProSync가 Tibero의 변경을 PostgreSQL에 올바르게 반영한다는 점을 전제로 삼는다 [결정].
- 보장 범위의 한계: Verdandi의 핵심 약속(원천 읽기 예산 준수, 인벤토리 파악, 안전한 중단 및 철수)은 대상 PostgreSQL 인스턴스에 적용된다. 원천 Tibero에 가해지는 작업은 ProSync의 소관이다. ProSync는 DDL 동기화를 위해 원천 데이터베이스에 트리거와 패키지를 설치하며, Llob 프로세스가 Flashback Query로 LOB 데이터를 재조회한다 [문서 확인]. 대상 PostgreSQL은 docs/SOURCE-DBA-CHECKLIST-PG.md에 명시된 대로 wal_level=logical 및 기본 키 설정을 갖추어야 한다 [제안값].
- 환경 실행 여부: Tibero 데모 라이선스(호스트명에 귀속되는 1개월 라이선스) 및 ProSync 별도 라이선스가 필요하다 [문서 확인]. 저장소에는 Tibero 실행 환경을 구성하지 않는다 [결정]. 따라서 단독 확인 엔진이 아닌 "ProSync 경유 Tibero 지원"이라는 조건부 지원 형태로 명시한다 [결정].

## 6. 공통 변경
- src/task_service.go의 sourcePosition: LSN(SQL Server) 및 SCN(Oracle) 계열을 추가한다. 서로 다른 원천 엔진 간의 위치 값은 비교 불가능한 상태를 유지한다 [제안값].
- src/capture_metrics.go: MySQL의 isMySQLDSN과 동일하게 DSN 기반으로 엔진을 분기 처리하며, capture_metrics_mssql.go 및 capture_metrics_oracle.go를 신규 추가한다 [제안값].
- experiments/vslice: engine_arg 및 slice_for에 mssqlmes, oraclemes 엔진을 등록한다. core_check.py의 ENGINE_SCRIPTS 및 슬롯 명칭 검사(snapshot_granted_before_slot, stop_collector_slot_inactive_30s, inventory_one_slot_by_verdandi)에 대한 ALIASES를 확장한다. MySqlSourceLog와 같은 엔진별 원천 문장 로그 추적 클래스를 구현하고, mes-cut-<engine>.json cut 명세를 추가한다 [제안값].
- Windows 환경 파일 경로 길이 제한 준수: 2026-11-13 PostgreSQL 회귀 확인에서 작업자 스필 경로 길이가 263자에 달하여 260자 경로 한도를 넘어 소비자 작업이 실패한 사례가 확인되었다 [관측: docs/CORE-CHECK-MYSQL-20261113.md §6]. 모든 출력 경로가 짧게 유지되도록 관리한다.

## 7. 소유자 결정 사항
2026-11-13 소유자가 두 항목을 모두 결정했다.
1. SQL Server 스냅샷 및 대사기 읽기 방식: **(a) 소단위 분할 READ COMMITTED 읽기로 결정**. 행 단위 공유 잠금을 사용하며 별도의 데이터베이스 설정 변경이 불필요하다(docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md 8절의 현행 제안). 채택하지 않은 (b) SNAPSHOT 격리 수준은 원천 DBA의 ALLOW_SNAPSHOT_ISOLATION ON 설정과 tempdb 버전 저장소(version store) 부하를 요구한다.
2. SQL Server Agent 상태 확인 권한 모델: **(b) 원천 DBA가 만든 상태 확인 함수로 결정**. 원천 DBA가 전용 함수를 생성하고(원천 측 DDL 작업 수반) 수집기는 database.sqlserver.agent.status.query 설정으로 해당 함수를 조회한다. 수집 계정에는 인스턴스 전역 권한인 VIEW SERVER STATE를 허가하지 않는다 [문서 확인: 두 방식 모두 공식 지원].

## 8. 위험과 근거 필요 항목
| 항목 | 내용 | 확인 단계 |
| :--- | :--- | :--- |
| SQL Server 실행 중 정리(cleanup) 건너뜀 (추론) | 실행 중 CDC 정리 후 커넥터가 오류 없이 변경을 건너뛰는지 재현 확인 | 3단계 |
| Oracle 기본(primary) 데이터베이스에서 read-only 모드 동작 (인큐베이팅) | 기본 데이터베이스 환경에서 log.mining.read.only=true 설정의 안정성 확인 | 3단계 |
| Oracle 권한 축소 | CREATE TABLE, CREATE SEQUENCE 및 테이블스페이스 QUOTA 제거 시 커넥터 정상 동작 여부 확인 | 3단계 |
| 원천 읽기 예산 적용 스냅샷 중 ORA-01555 발생 | 예산 속도 제한으로 스냅샷 시간이 길어질 때 UNDO_RETENTION 초과 위험 | 3단계 및 5단계 |
| 원천 문장 로그 대체 수단 (Extended Events / Audit, Unified Auditing) | 계정별 필터링 문장 로깅의 성능 비용 및 LogMiner 호출 기록 여부 확인 | 6단계 |
| 감시 계정 권한 (fn_cdc_get_min_lsn / V$ 뷰) | 제어기 감시 지표 수집에 필요한 최소 권한 허가 요건 확인 | 6단계 |
| Debezium의 Oracle Free 지원 여부 | 상용 에디션 외에 Oracle Free 환경에서의 커넥터 정상 동작 여부 확인 | 3단계 |
| docs/ENGINE-ENVIRONMENT-NOTES.md §7의 R5–R15 위험 | CDC 작업 부하, 보존 기간, SIMPLE 복구 모델 로그 증가, 에디션별 차이, LogMiner 부하, FRA 가득 참, 아카이브 로그 삭제 | 2–6단계 |

## 9. 근거
| 출처 | 내용 |
| :--- | :--- |
| https://debezium.io/documentation/reference/stable/connectors/sqlserver.html | SQL Server 커넥터 3.7 공식 문서 |
| https://debezium.io/documentation/reference/stable/connectors/oracle.html | Oracle 커넥터 3.7 공식 문서 |
| https://debezium.io/releases/3.7/ | 지원 및 검증된 데이터베이스 버전 목록, 3.7.1.Final 결함 수정 내역 |
| Debezium source tag v3.7.0.Final (SqlServerConnection, BaseSourceTask, LogFileCollector, CommitLogWriterFlushStrategy) | 공백(GAP) 확인 로직 및 LOG_MINING_FLUSH 테이블 생성/플러시 동작 소스 코드 |
| https://learn.microsoft.com/en-us/sql/relational-databases/system-stored-procedures/sys-sp-cdc-add-job-transact-sql | CDC retention 기본값(4,320분, 72시간) 및 정리 작업 동작 |
| https://docs.tibero.com/prosync/ | ProSync 아키텍처 및 지원 원천/대상 데이터베이스 사양 |
| docs/RECONCILIATION-MULTIENGINE-DESIGN-20261111.md | 다중 엔진 가시성 확인 실험 설계 및 Debezium 도입 결정 기록 |
| docs/CORE-CHECK-MYSQL-20261113.md | MySQL 검증 묶음 및 회귀 실행 기록 |
| docs/ENGINE-ENVIRONMENT-NOTES.md | SQL Server 및 Oracle 실험 환경 구성 및 위험 항목 메모 |
