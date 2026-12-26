# MySQL 보존 싱크 수집기와 확인 (2026-11-13)

## 0. 문서 성격
- `docs/DIRECTION-CORE-CLAIMS-20261112.md`의 7단계(타 엔진 수집기) 중 MySQL 대상 작업 기록이다.
- 선행 변경(병합 완료)은 M1 확인 시험, 대사기의 MySQL 원천 어댑터 및 원천 전용 모드, 원천 전용 용량-반응 측정(`docs/DOSE-RESPONSE-MYSQL-20261113.md`)이다.
- 본 문서는 MySQL용 보존 싱크 수집기의 구현과 이에 대한 동작 확인 결과를 기록한다.
- 확인 결과 분류: 등록 외 (실행 5).

## 1. 요약
- Debezium MySQL 커넥터(3.7.0.Final, 내장 엔진)를 사용하여 MySQL 노드의 binlog를 읽는 보존 싱크 수집기(`src/intake-pg/src/main/java/verdandi/intake/MySqlMain.java`)를 구현했다.
- 원천 트랜잭션 1건을 싱크 트랜잭션 1건으로 보존하는 싱크 규약을 준수하며, 싱크 커밋 완료 후에만 레코드 처리를 확정한다.
- MySQL 특성상 binlog 정리로 커서 위치가 유실될 수 있으므로, 재개 집합과 노드의 `gtid_purged`를 비교하여 공백(GAP)을 감지하고 스냅샷 기반 재동기화 및 툼스톤 처리를 수행하도록 구성했다.
- 초기 동기화 시 락을 사용하지 않으며, 원천 읽기 예산(20,000 rows/s)을 준수하도록 속도를 제한했다.
- 4단계 확인(initial, kill, purge, idle)을 모두 통과했으며, 감사 트랜잭션 유실 없이 최종 상태 동등성(`state_equal true`)을 확인했다.

## 2. 수집기 설계
- 구조 및 구동:
  - `verdandi.intake.MySqlMain`에서 Debezium 내장 엔진을 구동하여 MySQL 노드의 binlog를 직접 읽는다.
  - 실행 명령 형식: `java -cp "target/classes;target/lib/*" verdandi.intake.MySqlMain SOURCE_DSN SINK_DSN SLOT SECONDS` (여기서 `SOURCE_DSN`은 `mysql://user:password@host:port/db` 형식이다).
- 보존 싱크 규약:
  - 원천 트랜잭션 1건의 변경 사항을 싱크 트랜잭션 1건에 원자적으로 기록한다.
  - 싱크 키 형식은 `mysql:<uuid>:<gno>`, 위치는 gno의 8바이트 빅엔디언 값이며, 재개 집합 텍스트는 `uuid:1-gno` 형식을 사용한다.
  - 레코드는 싱크 트랜잭션 커밋이 완료된 이후에만 처리 완료로 표시된다.
- 공백(GAP) 감지 및 재동기화:
  - MySQL은 복제 슬롯을 지원하지 않으므로 커서가 필요로 하는 binlog가 정리될 수 있다.
  - 커서의 재개 집합에 노드의 `gtid_purged`가 포함되지 않거나, Debezium 오프셋 또는 스키마 이력이 누락된 경우 상태를 공백(GAP)으로 기록한다.
  - 새로운 스냅샷을 생성하여 재동기화를 진행하며, 원천에 더 이상 존재하지 않는 행은 툼스톤으로 처리한다.
- 스냅샷 설정:
  - 수집 계정(`verdandi_capture`)에 RELOAD 권한이 없으므로 `snapshot.locking.mode none`으로 동작한다.
  - `src/intake-pg/mes-mysql.properties`에 정의된 원천 읽기 예산(`source_read_rate` 20000 rows/s)에 따라 스냅샷 진행 속도를 제어한다.
  - 스냅샷이 필요한 시점에는 `snapshot.mode initial`을 사용하고, 그 외에는 `no_data`를 적용하며 트랜잭션 메타데이터를 활성화한다.
- 시간 값 처리:
  - Debezium의 Timestamp, MicroTimestamp, NanoTimestamp는 RFC3339 UTC 텍스트로, Date는 `yyyy-MM-dd` 텍스트로 싱크에 기록한다.
  - 이는 대사기의 MySQL 원천 어댑터가 `DATE_FORMAT` 함수로 읽어 들이는 텍스트 형식과 일치한다.
- 유휴 증명 및 대기 위치:
  - 하트비트 오프셋은 읽어 들인 GTID 세트를 전달하며, 진행 중인 트랜잭션이 없을 때 대사기의 대기 위치(`quiet_pos`)에 도달했음을 증명한다.
  - 실제 관측 결과 Debezium은 수집 대상 외부 데이터베이스를 포함하여 변경 내역이 없는 트랜잭션에 대해서도 BEGIN/END를 발행하므로 커서 자체가 대기 위치에 직접 도달한다. 하트비트 유휴 증명은 보조 경로로 유지된다.
- 계정 및 환경:
  - 계정: `verdandi_capture` (REPLICATION SLAVE, REPLICATION CLIENT 권한 및 `lot`, `inspection`, `defect`, `mes_audit` 테이블 대상 SELECT 권한 보유, `MAX_USER_CONNECTIONS 4`).
  - 원천 데이터베이스: `verdandi-cdc-mysql` 컨테이너(MySQL 8.4.11, 1 CPU, 768 MB)의 `verdandimes`.
  - 싱크 데이터베이스: `verdandi-cdc-sink` 컨테이너의 `verdandivs_mysql`.
- 현 버전에 포함하지 않은 기능:
  - 기록된 컬럼과 다른 승인 버전이 감지되면 시작을 거부한다.
  - 운영자의 재수집 요청(`sink_resync_request`)은 지원하지 않으며 로그에 `resync_request_unsupported`를 남긴다.

## 3. 확인에서 찾아 고친 결함
- 1. 첫 감사 테이블 이벤트 수신 시 스트림 중단 ("schema isn't known"):
  - 원인: `snapshot.include.collection.list`를 3개 데이터 테이블로 제한하면서 내부 스키마 이력 저장 대상도 해당 테이블로만 한정되어 감사 토큰을 포함한 감사 테이블 이벤트를 파싱하지 못했다.
  - 조치: `schema.history.internal.store.only.captured.tables.ddl=false`로 변경했다. 수집 계정은 접근 권한이 부여된 테이블만 볼 수 있으므로 안전하다.
- 2. 강제 종료 후 재시작 시 실패 발생 ("transaction id is not a GTID: null"):
  - 원인: Debezium이 마지막 커밋 오프셋의 트랜잭션 내부에서 재개될 때, 이미 처리된 이벤트를 건너뛰고 해당 트랜잭션의 END만 단독으로 발행했다.
  - 조치: BEGIN 및 변경 사항 없이 도달한 END 이벤트는 건너뛰도록 수정했다(`resume_end_skipped` 이벤트 기록). 싱크 커밋 이후에만 처리가 확정되므로 안전하며, 매 END 이벤트 처리 후 트랜잭션 id를 초기화하도록 변경했다.
- 3. 유휴 단계 전제 오류:
  - 원인: 커서가 헤드보다 이전 위치에 머무를 것이라는 유휴 단계의 가정이 잘못되었다. Debezium이 수집 대상 외 트랜잭션에 대해서도 BEGIN/END를 발행하여 커서가 직접 전진했다.
  - 조치: 확인 하네스가 커서 위치와 `quiet_pos` 중 어느 쪽이든 대기 위치 도달을 인정하고 도달 방식을 기록하도록 수정했다.

## 4. 확인 방법
- 확인 하네스:
  - `experiments/vslice/m2_mysql_collector.py`: initial, kill, purge, idle 단계를 순차 검증하는 스크립트.
  - `experiments/cdc/engine_mysqlmes.py`: MySQL MES 원천용 엔진 어댑터.
  - `experiments/vslice/vslice.py`: 엔진 어댑터, 수집기 클래스, 수집 설정을 연동하도록 Slice 인터페이스 확장.
- 원천 시작 데이터: `lot` 82,472행, `inspection` 586,873행, `defect` 67,610행 (총 736,955행).
- 단계별 절차:
  - initial 단계: 스냅샷을 통한 초기 동기화 완료 후 30초간 MES 부하를 인가한다. `verdandi-cdc verify mysqlmes`를 실행하여 싱크 상태 일치 여부와 감사 트랜잭션 수집 여부를 확인한다.
  - kill 단계: 40초간 부하를 인가하며 15초 시점에 수집기 프로세스를 강제 종료하고, 5초 대기 후 재시작하여 정상 복구 및 따라잡기를 확인한다.
  - purge 단계: 수집기를 정지한 상태에서 15초간 부하를 인가하고 `FLUSH BINARY LOGS` 및 현재 파일 대상 `PURGE BINARY LOGS TO`를 실행하여 binlog를 정리한다(`gtid_purged` 발생). 이후 수집기를 재시작하여 공백(GAP) 감지와 스냅샷 재동기화 동작을 확인한다.
  - idle 단계: 수집 대상 데이터베이스 외부(`verdandicdc.cdc_audit`)에 단일 감사 트랜잭션을 반영한 후, 유휴 증명 메커니즘을 통해 대기 위치 도달 여부를 확인한다.

## 5. 결과
- 실행 식별: 실행 5 (run 5), 등록 외. 결과 요약은 `experiments/vslice/results/m2-mysql-collector.json`, 원시 로그는 `D:/Eidos-Reference-Archive/working/runtime/vslice/m2-mysql-5/`에 보존했다.

| 단계 | 확인 내용 | 결과 | 따라잡기 s |
| --- | --- | --- | --- |
| initial | 초기 동기화(스냅샷 736,955행) 및 30초 MES 부하 수집 | 통과 (state_equal true, 불일치 0, 감사 트랜잭션 901건 전수 수집) | 18.3 |
| kill | 40초 부하 중 15초 시점 강제 종료 후 5초 뒤 재시작 | 통과 (state_equal true, 감사 트랜잭션 2,102건 전수 수집, resume_end_skipped 1건) | 17.4 |
| purge | 수집기 정지 중 binlog 정리 후 재시작(공백 감지 및 재동기화) | 통과 (state_equal true, 스냅샷 742,837행, 툼스톤 39건) | 20.3 |
| idle | 외부 감사 트랜잭션 투입 후 대기 위치(head 361,711) 도달 확인 | 통과 (커서 직접 도달 0.2초) | - |

- 단계별 세부 결과:
  - initial: 초기 동기화에 60.1초가 소요되었으며 736,955행 스냅샷을 완료했다. 스냅샷 진행 속도는 최대 20,002 rows/s로 원천 읽기 예산(20,000 rows/s)을 안정적으로 유지했다. 이후 30초 부하에 대한 따라잡기 시간은 18.3초였으며, `verdandi-cdc verify mysqlmes` 검증 결과 missing/differ/extra 모두 0으로 `state_equal true`를 기록했고 901건의 감사 트랜잭션이 모두 스트림에 포함되었다.
  - kill: 40초 부하 인가 중 15초 시점에 강제 종료를 실행하고 5초 후 재시작했다. `resume_end_skipped` 1건이 기록되며 예외 없이 재개되었고, 2,102건의 감사 트랜잭션을 전수 수집하며 17.4초 만에 따라잡기를 완료하여 `state_equal true`를 달성했다.
  - purge: 수집기 정지 후 binlog 정리로 `gtid_purged` 1-361710이 형성된 상태에서 재시작 시 공백(GAP)을 정상 감지했다. 새 스냅샷을 통해 742,837행을 재동기화하고 원천에서 삭제된 39행에 대해 툼스톤 처리를 수행했다. 커버리지 상태 천이는 `INITIAL_SNAPSHOT`, `GAP`, `GAP_RESYNCED` 순으로 올바르게 기록되었으며, 20.3초의 따라잡기를 거쳐 `state_equal true`를 기록했다.
  - idle: 외부 데이터베이스 `verdandicdc.cdc_audit`에 트랜잭션 1건을 투입하고 대기 위치(head 361,711) 도달을 확인했다. 커서가 0.2초 만에 해당 위치에 도달했다.
  - 네 단계의 확인 항목을 모두 통과했다.

## 6. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/MySqlMain.java`: Debezium 내장 엔진 기반 MySQL 보존 싱크 수집기 신규 구현.
- `src/intake-pg/src/main/java/verdandi/intake/Main.java`: 값 변환기를 지원하는 json 오버로드 추가.
- `src/intake-pg/mes-mysql.properties`: MySQL 수집 파라미터 및 원천 읽기 예산(20000 rows/s) 설정 파일 추가.
- `src/intake-pg/pom.xml`: `debezium-connector-mysql` 및 `debezium-storage-file` 의존성 추가.
- `experiments/vslice/m2_mysql_collector.py`: initial, kill, purge, idle 단계별 검증 하네스 신규 작성.
- `experiments/cdc/engine_mysqlmes.py`: MySQL MES 원천 엔진 어댑터 신규 작성.
- `experiments/vslice/vslice.py`: 엔진, 수집기 클래스, 수집 설정을 수용하도록 Slice 인터페이스 확장.

## 7. 한계와 후속 항목
- 본 확인을 통해 MySQL 원천 대상 보존 싱크 수집기가 초기 동기화, 비정상 강제 종료 후 재시작 복구, binlog 정리로 인한 공백(GAP) 재동기화, 유휴 대기 위치 도달을 처리함을 이번 실행에서 확인했다.
- 메모리 제약: 실행 5에서 원천 컨테이너 메모리는 768 MiB 중 639 MiB까지 사용되었다. 앞선 실행 3에서는 purge 단계의 재동기화 직후 idle 단계에서 원천 컨테이너가 OOM으로 강제 종료(exit 137)되어 설정을 변경하지 않고 `docker start`로 재시작한 바 있다. 장기 운영 조건에서 768 MB 메모리 한도가 충분한지는 추가 확인이 필요하다 [근거 필요].
- 미구현 기능: 컬럼 구성이 기존 기록과 다른 승인 버전에 대한 시작 거부 동작과 운영자 재수집 요청(`sink_resync_request`) 처리는 현 버전에 포함되지 않았다.
- 검증 묶음 확장: 예산, cut(`verify-cut`), 복구, 인벤토리 등 검증 묶음의 후속 항목을 MySQL에서 수행하기 위해서는 원천 문장 로그(statement log), 활성 뷰(activity view), binlog 전송자 수 확인을 위한 MySQL 전용 수단이 마련되어야 한다.
- 후속 개발: 레플리카 노드에서의 수집기 동작 확인(미확인), MySQL 원천에 대한 전체 대사기와 R1~R8 확인, 이후 SQL Server 및 Oracle 엔진 수집기 확장을 순차적으로 진행한다.
