# MySQL 대사기 R1–R9 (2026-11-14)

## 0. 문서 성격
- 목적: Oracle 대사기 실행(`docs/ORACLE-RECONCILER-R1-R8-20261113.md`)의 MySQL 대응 점검이며, PostgreSQL 및 Oracle과 대등한 상세 수준으로 MySQL R1–R8(및 MySQL 전용 R9) 점검 결과를 기록한다.
- 분류: 등록 외 (단기 확인)
- 일자: `2026-11-14`
- 환경:
  - 원천 노드 컨테이너: `verdandi-cdc-mysql` (MySQL 8.4.11, GTID 모드, binlog row 포맷)
  - 복제 노드: `verdandi-cdc-mysql-replica` (원천 노드의 비동기 복제)
  - 데이터베이스: `verdandimes`
  - 보존 테이블: `lot`, `inspection`, `defect`
  - 감사 테이블: `mes_audit`
  - 수집기: `verdandi.intake.MySqlMain` (Debezium MySQL 커넥터 3.7.0.Final, 트랜잭션 메타데이터 활성화), 전 컬럼 승인(`approval_version 1`)
  - 대사기: `verdandi_reconcile` 계정으로 실행하는 `verdandi-cdc reconcile`, `--node source|replica`로 대상 노드 지정(수집기와 대사기는 동일 노드를 읽음), 청크 5,000행, 제어기 원천 읽기 예산 20,000행/초(`VERDANDI_SOURCE_BUDGET`), PostgreSQL 및 Oracle 하네스와 동일하게 수집 지표 없이 제어기가 동작한다.
  - 하네스: `experiments/vslice/v1_reconcile_mysql.py` (`v1_reconcile_oracle.py`의 신규 포팅본), 노드의 일반 질의 로그(`mysql.general_log`, `verdandi_reconcile` 계정 행만 대상)에서 대사기 실행 문을 읽으며, 수집기 종료 코드 75 발생 시 하네스가 수집기를 재시작한다.
- 실행 명령:
  - `python experiments/vslice/v1_reconcile_mysql.py <out> <bin-dir> --node source`
  - `python experiments/vslice/v1_reconcile_mysql.py <out> <bin-dir> --node replica`
  - 단계 순서는 R1, R4, R8, R9, R5, R6, R2, R3, R7 순서이며, R7은 `--node replica`에서만 실행한다.
- 원시 데이터:
  - 기록된 실행본: `D:/Eidos-Reference-Archive/working/runtime/vslice/mysql-reconcile-source-4/`, `D:/Eidos-Reference-Archive/working/runtime/vslice/mysql-reconcile-replica-2/`
  - 이전 중단 실행본: `mysql-reconcile-source-1` ~ `-3`, `mysql-reconcile-replica-1`
- 요약 파일: `experiments/vslice/results/v1-reconcile-mysql-source.json`, `experiments/vslice/results/v1-reconcile-mysql-replica.json`
- 잠금 및 바이너리: 모든 실행은 공유 잠금 `D:/vs/measure.lock`을 보유하며, 바이너리는 `D:/vs/obin`에서 참조한다.

## 1. 요약
- 원천 노드(`--node source`) 22개 확인 항목과 복제 노드(`--node replica`) 23개 확인 항목이 모두 참으로 통과(`passed true`)한다.
- 초기 동기화 시간은 원천 노드 72.0초, 복제 노드 78.0초이며 초기 보존 행 수는 원천 노드 실행 기준 `lot` 108,515행, `inspection` 737,754행, `defect` 87,398행, `mes_audit` 191,805행이다.
- R1 정상 부하(초당 50 tx 및 hot key 변경) 1회 완주 시간은 원천 220.9초(193개 청크 모두 커서 경유), 복제 노드 208.8초(197개 청크 모두 커서 경유)이며 불일치(`reconcile_diverged` 0) 및 일시 오류(`reconcile_transient` 0) 없이 완료된다.
- R8 및 R9를 통해 Debezium MySQL 커넥터가 수집 대상 외 트랜잭션의 커서를 정상 추적하지만, 후행 DDL의 gno는 다음 트랜잭션 수신 시점까지 오프셋에 반영하지 못하는 한계를 규명하고 대사기가 대기 만료 후 후속 DML 1건으로 정상 해제됨을 확인한다.
- R2 결함 주입 및 R3 복구 시 blocking 스냅샷을 통한 재동기화(원천 957,383행, 복제 노드 979,791행)와 순차적 해제(`reconcile_released`)를 거쳐 싱크-원천 일치 및 cut 제공(종료 코드 0)을 완료한다.
- 실행 중 발견된 제어기 스냅샷 허가의 계속 밀림 현상(`SOURCE_READ_BUSY`로 인한 3,600초 지체)을 `SnapshotPriorityWindow` 도입으로 해결하여 공통 제어기에 반영한다.
- 복제 노드 전용 R7(청크 조회 범위에 걸친 긴 트랜잭션 유지)에서도 불일치나 미결정 없이 7개 청크가 정상 완료된다.
- 전체 실행 동안 원천 노드 6,046개, 복제 노드 6,310개의 대사기 질의가 일반 로그에 기록되었으며, 쓰기 질의는 0건이고 수집 누락(`GAP 0`)은 발생하지 않는다.

## 2. 하네스
- R1 normal: writer 50 tx/s 및 hot key 부하를 인가하면서 1회 전체 순회를 완료한다. hot key 반복당 5건의 `inspection` 값 단일 문 갱신, 5건의 `lot` 행과 1건의 `inspection` 행을 묶은 다중 문 트랜잭션 1건 커밋, `defect` 갱신 후 롤백 1건, 두 번째 `defect` 행 삭제(커밋) 및 재삽입(커밋)을 수행한다. 모든 갱신은 값을 변경한다(MySQL은 값이 바뀌지 않은 행에 대해 행 이벤트를 기록하지 않는다).
- R4 idle: writer가 없는 유휴 상태에서 청크 완료를 확인한다.
- R8 uncaptured commits: 수집 대상 외 테이블인 `verdandimes.r8_scratch`에만 커밋을 수행한다. `DROP TABLE r8_scratch` 후 수집 대상 외 테이블인 `r8_tail`에 INSERT 1건을 수행하여 원천의 최종 트랜잭션이 DML이 되도록 종료한다. PostgreSQL 및 Oracle과 달리 MySQL에서는 트랜잭션 메타데이터 수집 활성화 시 Debezium이 수집 변경이 없는 트랜잭션에 대해서도 BEGIN/END를 발행하므로 커서가 해당 GTID까지 전진한다.
- R9 trailing DDL: MySQL 전용 신규 단계로, writer가 없는 상태에서 원천의 최종 트랜잭션으로 DDL(`CREATE TABLE r9_ddl`)을 수행한다. 대사기의 대기 위치가 해당 DDL의 gno에 도달하며 150초 동안 유지된 후 `r8_tail`에 INSERT 1건을 실행하여 해제한다.
- R5 controller metrics stopped: 제어기 지표 수신을 20초 동안 중단(`PAUSED by metric age`)한다. 중단 동안 일반 로그에 대사기 문이 실행되지 않음을 확인한다.
- R6 reconciler killed: 순회 도중 대사기를 강제 종료하고 재시작한다. `sink_reconcile_progress`에 저장된 지점부터 정상 재개함을 확인한다.
- R2 inject: (1) 싱크 `state_rows`의 `inspection` 3개 키 값을 변조한다. DIVERGED 상태가 되면 `lot`과 `defect`의 partial cut은 제공되고 `inspection`을 포함한 cut은 거부된다. (2) 싱크 `lot`의 3개 행을 삭제한다. (3) 읽기 대상 노드에서 `sql_log_bin = 0` 세션으로 `defect`에 3개 행을 삽입한다(binlog 이벤트가 발생하지 않아 수집기가 이를 인지하지 못하며, 이는 Oracle의 NOLOGGING direct-path insert에 대응하는 행위이다).
- R3 repair: 3개 테이블에 대해 `verdandi-cdc reconcile-resync`를 요청한다. 수집기가 종료 코드 75로 종료 및 재시작된 후 Debezium blocking 스냅샷으로 테이블을 읽어 들인다. 이후 순회에서 대상 테이블들을 해제하고 싱크와 원천이 일치하면 cut이 제공된다.
- R7 open transaction (replica 전용): 청크 읽기 범위에 걸쳐 원천 트랜잭션을 열어두고(`DO SLEEP(20)`), 청크 완료 후 커밋하여 이상 유무를 점검한다.

## 3. 단계별 결과

### 원천 노드 (`--node source`)

| 단계 | 내용 | 결과 | 근거 수치 |
| :--- | :--- | :--- | :--- |
| R1 | 정상 부하 (50 tx/s 및 hot key 부하) | 통과 | 220.9초, 193개 청크 모두 커서 경유, 청크 읽기 중앙값 26 ms (최대 40), 대기 중앙값 201 ms (최대 404), 판정 중앙값 168 ms (최대 10,027), reconcile_diverged 0, reconcile_transient 0, 청크 재시도 0, wait timeouts 0, 미결정 키 10 (다음 순회로 이관), hot key 54회 반복 (2,160 커밋, 540 롤백, 0 오류), R1 종료 후 catch-up 37.4초 |
| R4 | 유휴 상태 (writer 없음) | 통과 | 4.2초 동안 5개 청크 완료, 커서 경유, wait timeouts 0 |
| R8 | 수집 대상 외 커밋 | 통과 | 6.0초 동안 5개 청크 완료, scratch 커밋 4건, 커서 `0000000000070f1d` -> `0000000000070f23`, quiet_pos `''` -> `0000000000070f1f`, reconcile_quiet 1, wait timeouts 0 |
| R9 | 후행 DDL 대기 및 해제 | 통과 | DDL gno 462630, 대사기 대기 위치 도달 후 151.4초간 청크 진행 없음, reconcile_wait_timeout 2, INSERT 1건 인가 1.2초 후 다음 청크 진행, 이상 소견 없음 |
| R5 | 제어기 지표 수신 중단 | 통과 | 20초 중단 동안 실행 문 0건, 재개 후 72건 실행 및 2개 청크 진행 |
| R6 | 대사기 중간 종료 후 재개 | 통과 | `pass 2`, `verdandimes.inspection` 키 300000 이후 지점 저장 및 동일 지점에서 재개 |
| R2 | 결함 주입 및 cut 거부 확인 | 통과 | 196.2초, `inspection` 제외 partial cut 제공(exit 0), `inspection` 포함 cut 거부(`reconcile_diverged`), 테이블별 결함(defect missing 3, inspection sink_state 3, lot sink_state 3), 전체 cut 거부(`reconcile_diverged`), coverage는 `INITIAL_SNAPSHOT` 유지(GAP 0), sql_log_bin=0 삽입 중 수집기 오류 없음 |
| R3 | 복구 및 blocking 스냅샷 재동기화 | 통과 | 요청부터 해제까지 491.4초, 종료 코드 75 발생 1회(`resync_restart`), 요청부터 스냅샷 신호까지 11.1초, 신호부터 `approval_applied`까지 83초(957,383행), coverage `APPROVAL_RESYNCED` (tombstoned 0), `reconcile_released` (lot pass 4, defect pass 5, inspection pass 5), 대기 요청 0, 344개 청크 커서 경유, 싱크-원천 일치(957,383 활성 행, differ 0, missing 0, extra 0, catch-up 48.3초), 최종 cut 제공(exit 0) |
| R7 | 긴 트랜잭션 개방 | 해당 없음 | 해당 없음(--node source) |

### 복제 노드 (`--node replica`)

| 단계 | 내용 | 결과 | 근거 수치 |
| :--- | :--- | :--- | :--- |
| R1 | 정상 부하 (50 tx/s 및 hot key 부하) | 통과 | 208.8초, 197개 청크 모두 커서 경유, 읽기 중앙값 28 ms (최대 101), 대기 중앙값 201 ms (최대 404), diverged 0, transient 0, undecided 10, hot key 51회 반복 (2,040 커밋, 510 롤백, 0 오류) |
| R4 | 유휴 상태 (writer 없음) | 통과 | 4.7초 동안 5개 청크 완료 |
| R8 | 수집 대상 외 커밋 | 통과 | 5.4초 동안 5개 청크 완료, scratch 커밋 4건, 커서 전진, quiet 이벤트 1건 |
| R9 | 후행 DDL 대기 및 해제 | 통과 | DDL gno 474308, 150.8초간 진행 정지, wait timeouts 2, INSERT 1건 인가 1.2초 후 해제 |
| R5 | 제어기 지표 수신 중단 | 통과 | 중단 중 실행 문 0건, 재개 후 66건 실행 |
| R6 | 대사기 중간 종료 후 재개 | 통과 | `pass 2`, `inspection` 키 285000 이후 지점에서 정상 재개 |
| R2 | 결함 주입 및 cut 거부 확인 | 통과 | 198.6초, 동일 결함 검출(defect missing 3, inspection sink_state 3, lot sink_state 3), sql_log_bin=0 행은 복제 노드에만 삽입 |
| R3 | 복구 및 blocking 스냅샷 재동기화 | 통과 | 456.1초, 979,791행 스냅샷 수집, 해제(lot pass 4, defect 5, inspection 5), 싱크-원천 일치(979,791행, differ 0), cut 제공 완료 |
| R7 | 긴 트랜잭션 개방 (청크 조회 중 유지) | 통과 | 트랜잭션 유지 상태에서 7개 청크 완료, diverged 0, transient 0, undecided 0 |

## 4. R21 확인
- R21 연구 항목은 삽입만 시험했던 O1 규칙이 UPDATE, DELETE, 다중 문 트랜잭션, ROLLBACK 조건에서도 성립하는지 확인하는 작업이다.
- MySQL 환경에서 양쪽 노드의 R1 hot key 실행(원천 2,160건 커밋 및 540건 롤백, 복제 노드 2,040건 커밋 및 510건 롤백) 결과 불일치 보고가 0건으로 기록되었다.
- 노드당 발생한 10건의 미결정(undecided) 키는 오류가 아니며 정상적으로 다음 순회로 이관되었다.
- 이는 O1 규칙에 대한 부분적 확인이며, 단독 경계 점검은 후속 계획 항목으로 진행한다.

## 5. 실행 중 발견하여 고친 것
1. 수집기 유휴 증명의 후행 DDL 미반영 (코드 변경이 아닌 제약 한계로 규정)
   - `mysql-reconcile-source-1` 실행 시 R8이 `DROP TABLE r8_scratch`로 끝난 후 R5에서 `chunks_advance`가 900초 동안 대기하며 정지되었다.
   - 원인: 디버그 하트비트 프로브 및 Debezium 3.7.0 바이트코드 분석 결과, `BinlogStreamingChangeEventSource.handleQueryEvent`의 DDL 처리 경로에서는 `commitTransaction`을 호출하지 않는다. 따라서 하트비트 오프셋의 GTID 세트(Debezium 재시작 세트)는 다음 트랜잭션의 GTID 이벤트가 도착하기 전까지 DDL의 gno를 포함하지 못한다. 수집기 유휴 증명(`Handler.idle`, `quiet_pos`)이 해당 세트를 읽기 때문에 원천의 마지막 트랜잭션이 DDL인 경우 해당 gno를 증명할 수 없었으며, 약 60초 주기의 프로브 하트비트는 대기가 428992인 동안 read-through가 428991에 머물렀다.
   - 영향: 잘못된 결과가 아니라 진행(liveness)만의 문제이다. 대사기는 다음 원천 트랜잭션이 올 때까지 60초 대기 및 재시도를 반복한다.
   - 조치: `SHOW BINLOG EVENTS`를 파싱하여 DDL gno를 증명하는 방안은 정확성 경계 내에 제2의 binlog 해석기를 두는 위험(STATEMENT 포맷 DML이 Query 이벤트로 도착, 수집 테이블 대상 TRUNCATE/DROP/CREATE ... SELECT 시 행 이벤트 없이 데이터 변경, binlog 교체 및 삭제 처리 등)이 있어 채택하지 않고 문서화된 한계로 유지하기로 검토자 B와 검토자 A가 권고하였다. 하네스에서는 R8의 마지막을 수집 대상 외 DML 1건으로 종료하도록 조정하고, 신규 단계 R9를 신설하여 후행 DDL에 대한 대기와 후속 쓰기 1건에 의한 정상 해제를 기록하도록 하였다.
2. 스냅샷 허가의 계속 밀림 현상 (제어기 코드 수정)
   - `mysql-reconcile-source-2` 실행 시 R3에서 실패하였다. 재동기화 요청 후 수집기가 재시작되어 스냅샷 허가를 요청하였으나, 대사기가 6,467개 청크를 연속 실행하는 3,600초 동안 `SOURCE_READ_BUSY`를 수신하며 대기하였다. 대사기가 매 청크 전 허가를 요청하고 순회를 연속 수행함에 따라 대사기 리스(TTL 10초)가 만료되지 않아 스냅샷 허가가 계속 밀리는 문제가 있었다(동일 리스 구조에서 PostgreSQL과 Oracle이 R3를 통과한 원인은 규명되지 않았다).
   - 수정: `src/internal/control/source_permit.go`에 스냅샷 우선순위 로직을 구현하였다. 오직 대사기 리스 보유로 인해 스냅샷이 거부된 경우를 기록하고, `SnapshotPriorityWindow`(3초, 대기 중인 스냅샷은 1초마다 재요청) 내에 진입한 대사기의 허가 요청을 `SNAPSHOT_WAITING`으로 거부하며 요청한 대사기 자신의 리스를 즉시 종료한다(대사기는 단일 원천 연결에서 읽기 작업 사이에 요청하므로 실제 읽기 도중이 아니다). 스냅샷은 다음 요청 시 리스를 획득하여 해제 또는 만료 시까지 유지한다. 다른 스냅샷 뒤에서 대기하거나 다른 이유로 거부된 스냅샷은 대사기를 저지하지 않는다.
   - 단위 점검: `TestSourcePermitSnapshotBeforeReconciler`, `TestSourcePermitSnapshotPriorityScope`를 작성하여 확인하였다. 검토자 A는 대사기 리스로 거부된 유효한 스냅샷만 대기를 기록하고 거부 시 요청 대사기의 리스만 회수하는 조건에 동의하였다. 수정 후 실행 3(`mysql-reconcile-source-3`)과 기록된 실행 4(`mysql-reconcile-source-4`)에서 R3가 통과하였다. 이 제어기 수정은 단일 공통 제어기이므로 전 엔진에 공통 적용된다.
3. R8 기대 조건 `R8_cursor_still` 실패 (MySQL 동작 차이 반영)
   - 실행 3(`mysql-reconcile-source-3`)에서 PostgreSQL/Oracle 기준의 `R8_cursor_still` 확인 항목이 실패하였다.
   - 원인: MySQL에서는 트랜잭션 메타데이터 수집 설정 시 Debezium이 수집 대상 외 트랜잭션에 대해서도 BEGIN/END를 발행하므로 커서가 트랜잭션을 따라 전진한다.
   - 수정: 확인 항목을 커서가 전진함을 확인하는 `R8_cursor_follows`로 교체하였다.
4. 복제 노드 Errant GTID 발생 (하네스 및 보조 도구 수정)
   - `mysql-reconcile-replica-1` 실행 초기, 수집기가 복제 노드의 `gtid_executed`에 복제 노드 고유의 UUID가 포함된 것을 감지하고 거부(`unsupported GTID set ... expected one source uuid:1-N`)하였다.
   - 원인: 하네스가 대사기 문 로그를 제어하기 위해 실행한 `TRUNCATE TABLE mysql.general_log`가 복제 노드 자체 UUID로 복제 노드 binlog에 기록(2건)되었기 때문이다.
   - 수정: `v1_reconcile_mysql.py` 및 `vslice.MySqlSourceLog`에서 truncation 실행 전 `SET SESSION sql_log_bin = 0`을 지정하여 binlog 기록을 차단하였다. 컨테이너를 유지한 상태에서 `RESET BINARY LOGS AND GTIDS` 및 `gtid_purged`를 원천 세트로 재설정하여 복제를 정상화하였다.

## 6. 관측
- MySQL 환경에서는 수집 대상 외 트랜잭션에 대해서도 Debezium이 BEGIN/END 이벤트를 발행하므로, 유휴 청크 대기가 `quiet_pos`가 아닌 커서를 통해 즉시 해제된다(R4 대기 중앙값 0 ms).
- `quiet_pos`는 END 이벤트가 전달되지 않는 DDL 상황에서만 실질적으로 요구되며, 해당 상황에서는 후속 트랜잭션이 도착할 때까지 대기가 유지된다.

## 7. 변경 파일
- `src/internal/control/source_permit.go`, `src/internal/control/control.go`: 대사기 리스 대비 스냅샷 허가 우선권 처리(`SNAPSHOT_WAITING`, `SnapshotPriorityWindow`).
- `src/internal/control/source_permit_test.go`: 단위 점검 2건(`TestSourcePermitSnapshotBeforeReconciler`, `TestSourcePermitSnapshotPriorityScope`).
- `experiments/vslice/v1_reconcile_mysql.py`: 신규 MySQL 하네스 R1–R9.
- `experiments/vslice/vslice.py`: binlog 기록 없는 `MySqlSourceLog` 테이블 초기화.
- `experiments/vslice/results/v1-reconcile-mysql-source.json`, `experiments/vslice/results/v1-reconcile-mysql-replica.json`: 원천 및 복제 노드 실행 요약 결과.
- `docs/MYSQL-RECONCILER-R1-R9-20261114.md`: 본 실행 결과 문서.
- `docs/ENGINE-ENVIRONMENT-NOTES.md`: 엔진별 환경 주의사항 갱신.

## 8. 한계와 후속 항목
- 후행 DDL 한계: 대사기의 대기 위치가 원천의 마지막 트랜잭션인 DDL에 도달한 청크는 다음 원천 트랜잭션이 발생할 때까지 대기를 유지한다(다음 트랜잭션이 없으면 대기에 상한이 없다. 쓰기가 이어지는 원천에서는 다음 트랜잭션이 곧 도착해 대기가 풀리며, R9에서는 쓰기 1건 후 1.2초 만에 풀렸다). `SHOW BINLOG EVENTS`로 DDL gno를 증명하는 방안은 정확성 경계 안에 binlog 해석기를 하나 더 두는 위험이 있어 구현하지 않고, §5의 주의점과 함께 선택지로 기록해 둔다.
- 단일 로컬 복제 쌍: 단일 원천-단일 복제 노드 환경에서 노드당 1회씩 기록 실행을 완료하였으며, 장애 조치나 다중 원천 GTID 세트(수집기는 단일 원천 UUID만 수용)는 다루지 않는다.
- 프로세스 관리: 이번 실행에서 종료 코드 75에 따른 재시작은 하네스가 수행하였다. `collector-supervise` 아래 MySQL 수집기의 종료 코드 75 재시작은 `docs/MYSQL-RESYNC-APPROVAL-20261114.md`에서 확인하였다.
- R21 단독 경계 점검: R1 hot key를 통한 부분적 확인 외에, 단독 경계 점검은 다음 계획 항목으로 수행할 예정이다.
- 제어기 확인 범위: 변경 적용 후 PostgreSQL 및 Oracle R3를 재실행하여 전 항목 통과를 확인하였으나, SNAPSHOT_WAITING 분기는 MySQL R3 및 단위 점검에서만 동작하였으며 상세 분석은 `docs/R3-RERUN-PG-ORACLE-20261114.md` 참조 [관측]
