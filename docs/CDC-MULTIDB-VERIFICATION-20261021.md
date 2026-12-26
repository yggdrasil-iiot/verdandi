# 다중 DB 로그 기반 수집 검증 (2026-10-21)

## 1. 목적과 범위

- 2026-10-20 PostgreSQL 검증([CDC-PG-VERIFICATION-20261020.md](CDC-PG-VERIFICATION-20261020.md))에서 수립한 수집 계약이 MySQL, SQL Server, Oracle에서도 성립하는지 동일한 장애 매트릭스로 검증했다.
- 동일한 수집기 코드로 PostgreSQL에 대한 검증도 다시 수행했다.
- 레거시 데이터베이스(SQL Server 2000~2008, Oracle 9i/10g, Access)는 별도 트랙으로 분리하며 본 검증 범위에 포함하지 않는다.

## 2. 공통 수집 계약

- 전송 방식은 at-least-once를 따르며, 데이터 정확성은 원천 위치 비교로 보장한다.
- 원천 트랜잭션 1개를 싱크(PostgreSQL) 트랜잭션 1개로 반영한다.
- 행 변경 데이터, 트랜잭션 키(`sink_txns` 기본 키), 커서 위치를 동일한 싱크 트랜잭션 안에서 커밋한다.
- 원천 확인(ACK) 및 커서 전진은 싱크 트랜잭션 커밋 완료 후에만 실행한다.
- 원천 위치는 엔진별 고유 값을 바이트열로 변환하고 커밋 순서와 일치하도록 big-endian으로 인코딩한다.
- 동일 트랜잭션 내부의 행 순서는 `src_seq`로 구분한다.
- 행 upsert는 (위치, seq) 쌍이 기존 값보다 큰 경우에만 덮어쓴다.
- 재전달된 트랜잭션은 트랜잭션 키 충돌을 통해 반영을 무시한다.
- 원천 로그 단절 시 GAP을 기록하고 스냅샷으로 재동기화한 뒤 GAP_RESYNCED 상태로 닫는다.
- 스냅샷에 존재하지 않는 기존 행은 삭제 표시(tombstone) 처리한다.
- 정답 대조 방식:
  - 원천 쓰기 트랜잭션마다 수집 대상 테이블 `cdc_audit`에 동일 트랜잭션 내에서 고유 토큰 행을 삽입한다.
  - 판정 기준은 (1) 원천 `cdc_src`와 싱크 행의 id·값·버전 일치, (2) 마지막 스냅샷 이후 원천 `cdc_audit` 토큰의 싱크 전원 도착, (3) 예상치 않은 GAP 부재다.

## 3. DB별 수집 방식

| DB 엔진 및 버전 | 수집 방식 및 대상 | 위치 표현 및 재개 토큰 | 스냅샷 방식 | GAP 발생 조건 |
| :--- | :--- | :--- | :--- | :--- |
| PostgreSQL 16 | 논리 디코딩(`pgoutput`), primary 또는 물리 standby | 위치: 커밋 LSN(8바이트)<br>재개 토큰: 트랜잭션 종료 LSN(싱크 커서) | slot 생성 시 export한 스냅샷 사용 | slot 무효화(`max_slot_wal_keep_size` 초과) |
| MySQL 8.4 | binlog 구독(ROW, GTID, `binlog_row_metadata=FULL`), 원본 또는 replica(`log_replica_updates`) | 위치: GTID 순번(8바이트)<br>재개 토큰: GTID 집합 | 전역 잠금(`FLUSH TABLES WITH READ LOCK`) 없이 `gtid_executed` 조회 후 consistent snapshot 트랜잭션 읽기. 사이 트랜잭션은 재적용 후 수렴 | 재개에 필요한 binlog 삭제(오류 1236) |
| SQL Server 2022 (Developer) | CDC 변경 테이블 조회(`cdc.fn_cdc_get_all_changes`) | 위치: `__$start_lsn`(10바이트)<br>행 순서: `__$seqval` | 최대 캡처 LSN 조회 후 READ COMMITTED로 읽기. 이후 LSN 변경은 재적용되므로 `ALLOW_SNAPSHOT_ISOLATION` 불필요. 롤백된 값을 읽을 수 있고 그 값은 재적용되지 않으므로 NOLOCK 미사용 | CDC 정리 작업이 커서 이후 변경 삭제(capture instance의 min LSN이 다음 위치 초과) |
| Oracle 23ai Free | LogMiner(온라인 카탈로그, `COMMITTED_DATA_ONLY`), 아카이브 로그 및 온라인 redo | 위치: 커밋 SCN(8바이트) + XID(12바이트)<br>재개 토큰: 채굴 시작 SCN | `AS OF SCN` flashback 조회(잠금 없음, 시점 보장) | 필요 아카이브 로그 부재 또는 열기 불가(ORA-01291, ORA-01292, ORA-01284, ORA-00308, ORA-27037) |

## 4. 환경

- 전 엔진을 동일한 Windows 호스트 내 Docker 컨테이너로 기동했다.
- 싱크는 단일 PostgreSQL 컨테이너 내에 엔진별 데이터베이스(`eidossink`, `eidossink_mysql`, `eidossink_mssql`, `eidossink_oracle`)를 분리 생성해 사용했다.
- 엔진별 네트워크 포트 및 세부 구성:
  - PostgreSQL: primary 58110, standby 58111.
  - MySQL: 원본 58120, replica 58121.
  - SQL Server: 58130 (SQL Server Agent 구동, CDC 캡처 작업 폴링 주기 1초).
  - Oracle: 58140 (ARCHIVELOG 모드, DB 수준 최소 supplemental logging, 대상 테이블 ALL COLUMNS supplemental logging, CDB 루트 공통 사용자 `C##CDC` 수집, 애플리케이션 스키마 `FREEPDB1`).
- SQL Server 및 Oracle의 보조 복제본(Always On, Data Guard)은 컨테이너 환경 미구성으로 인해 원천 직접 수집만 시험했다.
- 수집기는 Go 모듈 `src/cdc`(`pgx`, `pglogrepl`, `go-mysql`, `go-sql-driver/mysql`, `go-mssqldb`, `go-ora`)로 작성했다.
- 시험 하네스는 `experiments/cdc` 디렉터리의 `cdc_matrix.py`, `engine_mysql.py`, `engine_mssql.py`, `engine_oracle.py`, `cdc_env.py`를 사용했다.
- MySQL 자체 서명 인증서 대응을 위한 수집기 TLS 검증 생략은 loopback 주소 연결에 한해서만 허용하도록 코드에 제한했다.
- 4개 엔진에 대한 시험을 단일 호스트에서 동시에 실행했다.

## 5. 장애 매트릭스와 결과

- 시험 시나리오:
  - `hard_kill`: 임의 시점 강제 종료 10회.
  - `before_sink_commit`: 싱크 커밋 직전 프로세스 종료 10회.
  - `after_sink_commit_before_ack`: 싱크 커밋 완료 후 원천 ACK 전달 전 프로세스 종료 10회.
  - `redeliver`: 기 반영 위치 이전 커서로 강제 재개하여 재전달 유도 후 종료 10회.
  - `stall_gap`: 수집기 중단 후 원천 로그 보존 한계를 초과시켜 GAP 유도.
- 부하 조건: 120초 동안 목표 초당 50 트랜잭션, 트랜잭션당 1~5건의 INSERT/UPDATE/DELETE 수행. 실제 커밋 수는 호스트 부하에 따라 차이를 보였다.
- 검증 결과:
  - 총 30개 시나리오 전원 통과(PostgreSQL primary 5개, standby 5개, MySQL 원본 5개, replica 5개, SQL Server 5개, Oracle 5개).
  - 전 시나리오에서 누락 0건, 초과 0건, 값 불일치 0건, 판정 대상 audit 토큰 전원 도착, 예기치 않은 GAP 0건, 수집기 panic 0건을 기록했다.

| 엔진 및 노드 | 커밋 수 범위 | redeliver 필터링 건수 | stall_gap 유도 방식 | 따라잡기 시간 |
| :--- | :--- | :--- | :--- | :--- |
| PostgreSQL primary | 5,357~6,001 | 10건 | slot 무효화(lost) 유도 | 28~35초 (stall 제외) |
| PostgreSQL standby | 5,998~6,001 | 10건 | slot 무효화(lost) 유도 | 4~7초 |
| MySQL 원본/replica | 2,366~3,856 | 33건 | `PURGE BINARY LOGS TO 현재 파일` (오류 1236 유도) | 3~4초 |
| SQL Server | 2,623~2,803 | 30건 | `sys.sp_cdc_cleanup_change_table`로 최대 LSN까지 정리 | 3~4초 |
| Oracle | 3,752~4,896 | 557건 | 아카이브 로그 파일 삭제(ORA-01284/ORA-00308 유도) | 19~52초 |

- 각 엔진별 `stall_gap` 시나리오에서 GAP 1건 및 GAP_RESYNCED 1건이 정상 기록되었다.
- Oracle은 `redeliver` 외 시나리오에서도 재전달이 다수 발생했다(`hard_kill` 1,998건, `before_sink_commit` 607건, `after_sink_commit_before_ack` 734건). 재시작 시 채굴 시작 SCN부터 로그를 재탐색하여 발생한 현상이며, 전부 트랜잭션 키 충돌 검사로 정상 제외되었다.
- 따라잡기 시간(쓰기 종료 후 최종 검증 완료까지 소요 시간)은 4개 엔진을 동시 기동한 부하 상태의 측정값이며 엔진 간 성능 비교 지표가 아니다.
- 원자료 경로: `D:/Eidos-Reference-Archive/working/runtime/cdc/final-{pg,mysql,mssql,oracle}-20261021/`

## 6. 검증 중 발견해 고친 결함

1. Oracle 공통 사용자의 `V$TRANSACTION` 조회 가시성 결함
   - 현상: CDB 루트의 공통 사용자는 기본적으로 `V$TRANSACTION`에서 `CDB$ROOT` 트랜잭션만 조회한다. 진행 중인 PDB 트랜잭션을 인지하지 못해 채굴 구간 경계가 트랜잭션 중간에서 절단되었다. `COMMITTED_DATA_ONLY` 옵션으로 인해 해당 트랜잭션의 후반부 변경분만 먼저 수집되었고, 트랜잭션 키 선점으로 인해 차후 도착한 완전한 트랜잭션이 중복 처리되어 누락되었다. 시험에서 4개 행 누락 및 1개 행 값 불일치가 발생했다.
   - 조치: 수집 계정에 `ALTER USER c##cdc SET CONTAINER_DATA=ALL CONTAINER=CURRENT`를 적용했다. 조치 후 1,830건 전수 일치를 확인했다.
2. Oracle 채굴 구간 경계 계산 순서 결함
   - 현상: 채굴 구간 종료 SCN을 먼저 확정한 뒤 진행 중 트랜잭션을 조회하면, 두 질의 사이에 커밋된 트랜잭션의 선두 변경분을 유실할 위험이 존재했다.
   - 조치: 현재 SCN을 먼저 읽고 `V$TRANSACTION`을 나중에 조회하여 두 값 중 작은 값을 다음 채굴 시작 SCN으로 채택하도록 변경했다. 스냅샷 조회 시작점에도 동일한 순서를 적용했다.
3. Oracle 부분 트랜잭션 자가 복구 범위 결함
   - 현상: LogMiner가 `START_SCN`을 구간 시작 이전으로 반환하거나 0(시작점 불명)으로 전달하는 트랜잭션은 즉시 반영하지 않고 구간 시작점을 앞당겨 재채굴한다. 시작 불명 시 64 SCN부터 2배씩 탐색 구간을 확장하도록 했다. 초기 구현에서 일괄 20,000 SCN을 앞당기도록 설정했을 때 이미 제거된 아카이브 로그 구간을 침범하여 불필요한 2차 GAP이 발생했다. 트랜잭션의 최초 redo는 `V$TRANSACTION.START_SCN`보다 소폭 앞설 수 있음을 확인했다.
4. 시험 환경 및 드라이버 결함
   - SQL Server: Agent 시작 과정 중 CDC 활성화 시 첫 테이블 등록이 오류 14258로 실패했다. setup 단계에서 Agent의 `Running` 상태 진입을 명시적으로 대기하도록 수정했다.
   - MySQL: `PURGE BINARY LOGS BEFORE NOW()`가 FLUSH 작업과 동일한 초 단위에 실행되어 파일을 삭제하지 못했다(`gtid_purged` 미갱신). 삭제 대상을 `PURGE BINARY LOGS TO 현재 파일`로 변경했다.
   - Oracle 컨테이너: `gvenzl/oracle-free` slim 이미지 내 RMAN 부재로 인해 아카이브 로그 제거 방식을 OS 파일 직접 삭제 명령으로 전환했다.
   - Oracle 드라이버: `time.Time` 바인드 변수가 세션 타임존으로 자동 변환되어 검증 단계의 기준 시각 비교 질의가 0건을 반환했다. 기준 시각을 `YYYY-MM-DD HH:MM:SS.ffffff` 형식 문자열로 전달하고 엔진별 SQL 변환 함수를 거치도록 수정했다.

## 7. DB별 운영상 함의

- PostgreSQL
  - 이전 검증 내용과 동일하다. 복제 슬롯이 WAL을 보존하므로 디스크 고갈 방지를 위한 `max_slot_wal_keep_size` 상한 설정이 필수다. 물리 standby 노드 디코딩이 원본 부하를 최소화하는 구성이다.
- MySQL
  - 소비자를 위해 binlog 보존을 강제하는 서버 측 장치(slot)가 없다.
  - 원천 디스크 풀을 유발하지 않는 반면, binlog 보존 기한(`binlog_expire_logs_seconds`)이 수집기 장애 정지 허용 시간의 상한이 된다.
  - replica 노드에서 수집할 경우 원본 DB에 수집 연결 부하가 발생하지 않는다. 원본에 GTID, ROW 포맷, `binlog_row_metadata=FULL` 설정이 필요하다.
  - 수집 계정 권한으로 `REPLICATION SLAVE`, `REPLICATION CLIENT`, 대상 스키마 `SELECT`가 요구된다.
- SQL Server
  - CDC 활성화 시 캡처 작업, 정리 작업, `cdc` 스키마 변경 테이블이 원천 내에 상주한다(L2).
  - 캡처 작업이 트랜잭션 로그를 읽어 변경 테이블에 복제하므로 원천 I/O 및 저장 공간 사용량이 증가한다. 수집기는 이 변경 테이블을 주기적으로 폴링한다.
  - CDC 보존 기간(시험 환경 기본값 4,320분)이 수집기 다운타임 허용 상한이다.
  - SQL Server Agent가 상시 구동 상태여야 한다. 본 시험은 `db_owner` 권한으로 수행했으며 최소 실행 권한은 검증하지 않았다.
- Oracle
  - ARCHIVELOG 모드 전환을 위해 인스턴스 재기동(MOUNT 상태 진입)이 필요하며, DB 수준 최소 supplemental logging 및 대상 테이블 `ALL COLUMNS` supplemental logging 구성이 필요하다(L2).
  - CDB 공통 수집 계정에 `CONTAINER_DATA=ALL` 설정이 필요하다.
  - 아카이브 로그 보존 및 삭제 주기가 수집기 정지 허용 시간의 상한이다. OS 상에서 아카이브 로그가 삭제되어도 `V$ARCHIVED_LOG`에는 레코드가 잔존할 수 있으며, 수집기는 파일 오픈 실패를 GAP으로 판별한다.
  - 재기동 시 채굴 시작점부터 로그를 재탐색하므로 재전달 트랜잭션이 다량 발생하며, 싱크의 트랜잭션 키 중복 제거 메커니즘에 의존한다.
  - 시험에 사용한 권한은 `CREATE SESSION`, `SET CONTAINER`, `LOGMINING`, `SELECT ANY TRANSACTION`, `SELECT ANY DICTIONARY`, `FLASHBACK ANY TABLE`, `SELECT ANY TABLE`, `EXECUTE_CATALOG_ROLE`, `DBMS_LOGMNR` 실행 권한, `CONTAINER_DATA=ALL`이다.

## 8. 한계(검증하지 않은 것)

- PostgreSQL의 미변경 TOAST 열 처리 미구현 상태가 유지되며, 타 엔진의 대형 LOB 컬럼 수집도 시험하지 않았다.
- 2개 테이블(`cdc_src`, `cdc_audit`) 및 단순 데이터 타입으로만 한정 검증했다. DDL 변경 및 TRUNCATE 처리는 검증하지 않았다.
- SQL Server 및 Oracle의 읽기 전용 보조 복제본 수집, failover 상황, 전원 차단, 네트워크 단절 장애는 시험하지 않았다.
- 재동기화 과정에서 테이블 단위 전체 스캔을 수행하며, 청크 분할 재동기화 기능은 미구현 상태다.
- Oracle 시험은 RAC가 아닌 단일 인스턴스 및 2개 redo 로그 그룹 환경에서만 수행했다.
- 처리량 및 지연 시간은 측정 범위에서 제외했다. 4개 엔진을 단일 호스트에서 동시 구동했다.
- 중간 메시지 브로커(Kafka 등) 경유 파이프라인 구성은 검증하지 않았다.
- MySQL 재개 토큰은 단일 원본 UUID 및 연속 GTID 구조를 전제로 동작한다(시험 환경은 GTID 초기화 상태). 다중 원본 GTID 집합 처리는 지원하지 않는다.

## 9. 재현 방법

```bash
python experiments/cdc/cdc_env.py up
python experiments/cdc/engine_mysql.py up
python experiments/cdc/engine_mssql.py up
python experiments/cdc/engine_oracle.py up
go -C src/cdc build -o <runtime>/eidos-cdc.exe .
python <runtime>/cdc_matrix.py <out-dir> --engine pg|mysql|mssql|oracle
```

- `cdc_matrix.py` 및 `engine_*.py` 스크립트는 `eidos-cdc.exe` 바이너리와 동일한 디렉터리에 배치하고 실행한다. 바이너리 경로는 `EIDOS_CDC_BIN` 환경변수로 재지정할 수 있다.
- SQL Server 컨테이너 이미지는 Developer 에디션 EULA 수락(`ACCEPT_EULA=Y`) 설정이 필수다.
