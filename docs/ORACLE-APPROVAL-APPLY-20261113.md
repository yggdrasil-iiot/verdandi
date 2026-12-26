# Oracle 수집기의 변경 컬럼 승인 적용 (2026-11-13)

## 0. 문서 성격
* 성격: `docs/RESYNC-LIFECYCLE-20261113.md`(PR1, #44) 및 `docs/ENGINE-SCHEMA-APPROVE-20261113.md`(PR2, #45)에 이은 계획 PR3의 구현 및 확인 기록이며, Oracle 수집기가 변경 컬럼 승인을 적용하도록 개선한 내용을 다룬다.
* 분류: 등록 외 (unregistered short check)
* 일자: 2026-11-13
* 환경: Oracle AI Database 26ai Free, PDB `FREEPDB1`, 스키마 `VERDANDIMES`, 실제 `collector-supervise` 하위의 `OracleMain`(실행 폴더 내 카탈로그, 폴링 `5 s`, Job `768 MiB`, JVM 힙 `-Xmx256m`), 수집 계정 `C##VERDANDI_CAPTURE`로 실행된 `schema-approve`, 제어기 예산 `20,000 rows/s`
* 실행 명령: `python experiments/vslice/v1_approval_apply_oracle.py <out> <bin-dir>`
* 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-approval-apply-6/` (이전 실행 `oracle-approval-apply-1` ~ `-5` 동일 폴더에 보관)
* 요약 파일: `experiments/vslice/results/v1-approval-apply-oracle.json`
* 잠금 및 바이너리: 공유 잠금 `D:/vs/measure.lock`, 본 브랜치 빌드 바이너리 `D:/vs/obin`

## 1. 요약
* `OracleMain`이 PostgreSQL 수집기 `Main`과 동일하게 변경 컬럼 승인 버전을 적용하도록 수정하여, `collector-supervise` 실행 중 원천에 추가된 컬럼을 Oracle에서도 승인할 수 있고, 수집기가 다시 시작할 때 변경 테이블을 다시 읽어 적용한다.
* 수집기 시작 시 수집 대상 테이블별로 승인 컬럼과 `sink_approval` 기록을 비교하여, 원천에 행이 있는 변경 테이블은 운영자 재수집 요청과 함께 단일 blocking 스냅샷을 통해 새 컬럼을 읽고 `consistent_pos`를 현재 SCN으로 기록한다.
* 원천에서 비어 있는 변경 테이블은 스냅샷 없이 비어 있음을 확인한 시점의 SCN을 `consistent_pos`로 기록하며, 이후 스트림을 통해 새 컬럼을 수신한다.
* `Main`과 달리 `OracleMain`은 재시작 시 Debezium 오프셋과 스키마 이력을 보존하므로, LogMiner가 저장된 SCN에서 재개되어 다음 마이닝 레코드부터 스냅샷이 시작된다.
* `log.mining.strategy`를 `online_catalog`에서 `hybrid`로 변경하여, 실행 1에서 DDL 뒤에 멈추던 LogMiner의 SQL 재구성 실패가 이후 실행에서 나타나지 않았다.
* `schema-approve`의 `collectorAppliesColumnChange`에 `oracle`을 등록하고 단위 시험 및 전용 확인 하네스(`experiments/vslice/v1_approval_apply_oracle.py`) 16개 검사를 모두 통과(`passed: true`, 약 6.5분)했다.

## 2. 변경 전
* Oracle 수집기 `OracleMain`(Debezium Oracle 커넥터 3.7.0.Final, LogMiner, `log.mining.read.only=true`)은 새 승인 버전의 승인 컬럼이 싱크(`sink_approval`)에 기록된 컬럼과 다를 경우 시작을 거부하고 종료 코드 `2`로 종료되었다.
* 컬럼 변경이 없는 승인 버전만 시작 시 스냅샷 없이 정상 기록되었다.
* 이로 인해 `schema-approve`는 Oracle에 대한 컬럼 변경 승인을 거부하도록 설정되어 있었으며(`collectorAppliesColumnChange` 목록에 `postgres`만 존재), `collector-supervise` 구동 중 원천에 컬럼이 추가되어도 Oracle에서는 이를 승인할 수 없었다.
* 반면 PostgreSQL 수집기 `Main`은 변경 컬럼 승인 버전을 이미 적용하고 있었다. 승인 컬럼이 변경된 테이블은 in-process 신호 채널을 통한 blocking 스냅샷으로 다시 읽히고 스냅샷 종료 레코드에서 버전이 기록(`Sink.approvalResync`)되며, 커서가 스냅샷 후 확인된 원천 위치(`sink_approval.consistent_pos`)를 지날 때까지 cut 제공은 `approval_catching_up` 사유로 거부되었다.

## 3. 변경 컬럼 승인 적용
* `OracleMain`은 `Main`과 동일한 방식으로 변경 컬럼 승인 버전을 적용한다. 시작 시 수집 대상 테이블별로 설정의 승인 컬럼과 `sink_approval`에 기록된 컬럼을 비교한다.
* 원천에 행이 존재하는 변경 테이블은 운영자 재수집 요청(`sink_resync_request`)이 사용하는 것과 동일한 단일 blocking 스냅샷에 참여한다. 스냅샷은 변경된 새 컬럼을 포함하여 데이터를 읽으며, 마지막 레코드에서 현재 SCN을 `consistent_pos`로 하여 버전이 기록된다(`Sink.approvalResync`).
* 원천에서 비어 있는 변경 테이블은 스냅샷을 수행하지 않는다(빈 테이블의 blocking 스냅샷은 레코드를 방출하지 않음). 커서 이후의 스트림이 새 컬럼을 전달한다.
* 행이 있는 변경 테이블이 없으면(컬럼이 같거나 변경 테이블이 모두 비어 있으면) 버전은 시작 시 스냅샷 없이 기록된다(`Sink.approvalUnchanged`). 변경 테이블이 비어 있는 것으로 확인된 경우, 해당 테이블의 이전 행이 싱크에 남아 있고 아직 삭제가 스트림되지 않았을 수 있으므로 비어 있음을 확인한 직후 읽은 SCN을 `consistent_pos`로 기록한다.
* 스냅샷이 필요한 경우 `approval_resync_requested`(`version`, `from_version`, `tables`, `empty`) 이벤트가 방출된다.
* 오프셋 유지: `Main`과 달리 `OracleMain`은 재시작 시 Debezium 오프셋과 스키마 이력을 유지한다. LogMiner는 저장된 SCN에서 재개되며, 유휴 상태의 Oracle 데이터베이스도 간헐적으로 커밋을 발생시키므로 다음 마이닝 레코드와 함께 스냅샷이 시작된다.
* 운영자 재수집 요청: `sink_resync_request`는 이전과 동일하게 단일 스냅샷에 합류하며, 원천에서 비어 있는 요청 테이블은 시작 시 톰스톤 처리된다.
* 클래스 주석에서 컬럼 변경을 거부한다는 설명을 제거하고, 종료 코드 `2`를 반환하던 거부 로직 블록을 삭제했다.

## 4. LogMiner 전략 `hybrid`
* `log.mining.strategy` 설정을 `online_catalog`에서 `hybrid`로 변경했다.
* Debezium Oracle 커넥터 문서에 따르면 `online_catalog`는 스키마 변경이 데이터 변경과 엄격하게 맞물려 진행될 것을 요구하며, 수집 대상 테이블에 DDL이 실행될 경우 LogMiner가 변경 전후를 재구성하지 못하는 문제가 발생할 수 있다. 반면 `hybrid`는 데이터와 교차하는 스키마 변경을 지원한다.
* `hybrid` 전략은 `DBMS_LOGMNR_D.BUILD`를 호출하지 않으므로 읽기 전용 수집 계정(`log.mining.read.only=true`)에 추가 쓰기 권한을 요구하지 않는다.
* `hybrid`는 `lob.enabled`와 호환되지 않으나, `OracleMain`은 `lob.enabled`를 설정하지 않으므로 문제되지 않는다.
* 실행 1 증거: `online_catalog` 상태에서 `V1NEW` 추가 DDL 후 126,785행을 단일 UPDATE 트랜잭션으로 채웠을 때, Debezium이 `"Oracle LogMiner is unable to re-construct the SQL for 'UPDATE' event with SCN 8314600"` 오류와 함께 정지했다. 이후 모든 재시작 시 동일 SCN에서 종료 코드 `1`로 실패했다. `hybrid`로 전환한 실행 2와 실행 6에서 재구성 오류는 0건이었다.

## 5. 단위 시험
* `src/schema_observe_engines.go`의 `collectorAppliesColumnChange` 목록에 `oracle`을 추가하여 `postgres`와 `oracle`이 모두 등록되도록 수정했다.
* 이에 따라 Oracle 대상의 변경 컬럼 승인이 정상 허용되며, MySQL은 수집기가 변경 테이블 재수집을 지원하지 않으므로 계속 거부된다(계획 PR4 대상).
* `src/schema_observe_engines_test.go`에서 `"oracle columns changed"` 및 `"oracle table added"` 케이스가 승인 성공을 기대하도록 변경되었으며, MySQL 케이스는 계속 거부를 기대한다.
* `go test ./...` 통과 및 Java 수집기 `mvn package` 정상 빌드를 확인했다.

## 6. Oracle 확인
* 확인 환경 및 부하:
  * 하네스: `experiments/vslice/v1_approval_apply_oracle.py`
  * 확인 중 트래픽: 별도 스레드에서 `INSPECTION` 및 `LOT`의 지정 컬럼을 대상으로 `DBMS_SESSION.SLEEP(0.5)`를 포함한 PL/SQL `UPDATE` 루프를 60초 블록 단위로 실행(3개 블록 실행, 오류 0건). 기존 writer는 새 컬럼 추가 시 위치 기반 INSERT가 깨지므로 사용하지 않았다.
  * 실행 6 결과: 16개 검사 항목 모두 참(`passed: true`), 총 소요 시간 약 6.5분(제거 단계는 `t=386.1 s`에 완료).

| 단계 | 내용 | 결과 |
| :--- | :--- | :--- |
| baseline | `LOT`, `INSPECTION`, `DEFECT` 승인 버전 1 설정. `collector-supervise`가 수집기 시작. | 초기 동기화 90.0초(1,078,071행). 싱크 버전 1 확인. cut 정상 제공(exit `0`). |
| added | `ALTER TABLE LOT ADD (V1NEW VARCHAR2(16))` 실행 후 10,000행 단위 트랜잭션으로 `V1NEW` 값 채움. | 30초 후 싱크의 `LOT` 행 중 `V1NEW`를 가진 행 0건(126,785행 중 0행: 미승인 컬럼 필터링됨). `collector-supervise` 정상 실행 유지, 수집기 비정상 종료 없음(DDL 스트리밍 유지). |
| approved | `collector-supervise` 정지 후 `schema-approve`로 버전 2(`V1NEW` 포함) 기록. 적용 전 cut 제공 거부 확인(exit `3`, 사유 `approval_not_applied`, `sink_version` 1, `approval_version` 2). 결함 주입 지점 `during_approval_resync:1` 설정 후 시작: 수집기가 `LOT` 스냅샷 요청(`approval_resync_requested` 버전 2 from 1) 후 스냅샷 도중 의도된 종료 코드 `77`로 종료(Job 최대 메모리 424.3 MiB), 싱크는 버전 1 유지. 정상 재시작: `approval_resync_requested` 재발생, `LOT` blocking 스냅샷(126,785행) 적용. | 요청 18.2초 후 `approval_applied` 버전 2 발생. 싱크의 모든 `LOT` 행에 `V1NEW` 존재(126,785행 중 126,785행). 트래픽 정지 후 33.6초 따라잡기를 거쳐 원천과 싱크 일치(1,078,071행, differ 0, missing 0, extra 0). cut 정상 제공(exit `0`). |
| removed | 트래픽 재개 상태에서 원천의 `V1NEW` 컬럼 삭제. `collector-supervise` 실행 중 `schema-approve`로 버전 3(`V1NEW` 제외) 기록. `approval_changed` 2 -> 3 감지, `collector_job_stopped`(사유 `approval_changed`), 새 설정 반영 및 수집기 시작. | `LOT` 스냅샷 적용 후 `approval_changed` 기준 21.6초 만에 `approval_applied` 버전 3 발생. 싱크의 `LOT` 행 중 `V1NEW`를 가진 행 0건(126,785행 중 0행). 31.1초 따라잡기 후 원천과 싱크 일치. cut 정상 제공(exit `0`). |

전 과정에 걸쳐 싱크 범위의 GAP이 없었으며, 수집기 종료는 의도적으로 주입된 `77`이 유일했고, "unable to re-construct" 오류 0건, `OutOfMemoryError` 0건을 기록했다.

## 7. 이전 실행과 하네스 수정

| 실행 | 관찰 | 조치 |
| :--- | :--- | :--- |
| 실행 1 (`oracle-approval-apply-1`) | `online_catalog` 사용. 126,785개 `LOT` 전체 행의 `V1NEW`를 단일 트랜잭션으로 UPDATE한 후 Debezium이 `"Oracle LogMiner is unable to re-construct the SQL for 'UPDATE' event with SCN 8314600"` 오류로 정지. 3회 시작 모두 동일 SCN에서 종료 코드 `1`로 종료되어 `collector-supervise` 종료. 하네스의 added 단계가 수집기 비정상 종료를 확인하지 않아 이를 즉시 감지하지 못함. | `OracleMain`의 설정을 `log.mining.strategy=hybrid`로 변경. 하네스의 added 단계에 수집기가 종료되지 않고 정상 실행 중인지 확인하는 검증 추가. |
| 실행 2 (`oracle-approval-apply-2`) | `hybrid` 전략 적용으로 DDL 스트리밍 정상 통과(재구성 오류 0건). approved 단계에서 이전 수집기가 오프셋을 지나치기 전에 정지되어 단일 126,785행 UPDATE 트랜잭션이 다시 마이닝되었고, `-Xmx256m` 환경에서 blocking 스냅샷과 함께 버퍼링되면서 `java.lang.OutOfMemoryError: Java heap space`(Debezium `TransactionCommitConsumer` / `MemoryLogMinerTransactionCache`) 발생. 결함 주입 시작이 `77` 대신 `1`(OOM)로 종료되었고, 다음 시작은 스냅샷 감시기에 의해 종료 코드 `75`(`snapshot_stalled`, 약 600초 동안 스냅샷 레코드 없음: PR1 감시기 정상 동작 확인)로 종료되었으며, 그 다음 시작에서 다시 OOM(exit `1`) 발생 후 `collector-supervise` 종료. | DBA가 신규 컬럼을 채우는 작업 방식에 맞추어 하네스에서 `V1NEW`를 10,000행 단위 트랜잭션으로 분할하여 채우도록 수정. |
| 실행 3 (`oracle-approval-apply-3`) | 패치 스크립트 실패로 분할 트랜잭션 로직이 하네스에 반영되지 않아 실행 2의 OOM 현상이 동일하게 재현됨. | 하네스 스크립트 수정 재적용(새로운 관찰 사항 없음). |
| 실행 5 (`oracle-approval-apply-5`) | 분할 채우기 적용으로 OOM 없이 `approval_applied` 버전 2 도달. 그러나 하네스가 `approval_consistent` 이벤트를 대기하다가 900초 제한 시간에 걸려 정지. 트래픽이 있을 때 커서는 적용된 원천 트랜잭션과 함께 `consistent_pos`를 넘어가며 이 경우 별도 이벤트가 방출되지 않는 수집기 동작이 정상임(`Main`과 동일, 유휴 경로의 하트비트에서만 방출됨). 싱크 커서(`0x7fa0d6`)가 이미 `consistent_pos`(`0x7f620d`)를 지난 상태였음. | PostgreSQL 하네스가 첫 cut 제공을 대기하는 방식과 동일하게, 싱크 커서가 해당 버전의 `sink_approval.consistent_pos`에 도달할 때까지 대기하도록 하네스 로직 수정. |

실행 4는 잘못된 출력 경로 설정으로 인해 데이터 없이 즉시 정지되었다.

## 8. 큰 트랜잭션 관찰 (R22)
* 실행 2에서 관찰된 상세 현상: Debezium은 원천 트랜잭션을 커밋될 때까지 Java 힙(`TransactionCommitConsumer` / `MemoryLogMinerTransactionCache`)에 버퍼링하며, 수집기는 하나의 원천 트랜잭션을 하나의 싱크 트랜잭션으로 처리한다.
* `-Xmx256m`의 제한된 힙 환경에서 앞서 커밋된 단일 126,785행 UPDATE 트랜잭션이 blocking 스냅샷과 함께 다시 마이닝되는 동안 `java.lang.OutOfMemoryError: Java heap space`가 발생했다.
* 이로 인해 결함 주입 시작이 의도된 종료 코드 `77` 대신 OOM(종료 코드 `1`)으로 종료되었고, 다음 시작에서는 약 600초간 스냅샷 레코드가 처리되지 못하여 스냅샷 감시기가 동작해 종료 코드 `75`(`snapshot_stalled`)로 종료되었으며(PR1 스냅샷 감시기 정상 동작 확인), 재차 시도된 시작에서도 OOM(exit `1`)이 재발하여 `collector-supervise`가 종료되었다.
* 이는 R22(큰 트랜잭션) 과제에 해당하는 관찰 결과이다. 단일 원천 트랜잭션이 수집기 힙에 비해 지나치게 큰 경우 수집기는 재시작마다 실패하며, `collector-supervise`는 종료 코드 `1`을 재시작 대상이 아닌 영구 실패로 취급한다.
* 현재 시점의 해결 방안은 힙 메모리를 증설하거나(`VERDANDI_DBZ_JAVA_OPTS`), 원천 트랜잭션의 크기를 분할하는 것이다.
* 이와 같은 상황을 구분할 수 있는 고유 종료 코드 및 이벤트의 도입과 트랜잭션 크기별 소요 힙 용량의 정량화는 향후 R22에서 다룬다.

## 9. 한계와 다음 단계
* 이전 Oracle 확인(`docs/ORACLE-COLLECTOR-20261113.md`, `CORE-CHECK-ORACLE`, `DOSE-RESPONSE-ORACLE`, `ORACLE-RECONCILER-R1-R8`, `RESYNC-LIFECYCLE`, `ENGINE-SCHEMA-APPROVE`)은 `online_catalog` 환경에서 실행되었으며, 본 PR의 확인은 `hybrid` 환경에서 실행되었다. `hybrid` 환경에서 Oracle 핵심 확인을 다시 실행하여 이전 결과들을 승계하는 작업이 후속 과제로 진행되어야 하며, 그 전까지 이전 결과는 `online_catalog` 기준의 설명으로 유지된다.
* 수집기 힙 크기에 비해 과도하게 큰 단일 원천 트랜잭션(본 확인의 `-Xmx256m` 환경에서 126,785행 갱신 및 blocking 스냅샷 병행)은 매 시작마다 수집기를 종료 코드 `1`로 멈추게 하며, `collector-supervise` 또한 종료된다. 운영자 관점에서는 수집기가 멈추고 싱크는 마지막 일관된 상태를 유지하게 되며, 현재의 조치 방법은 힙 증설(`VERDANDI_DBZ_JAVA_OPTS`) 또는 원천 트랜잭션 크기 축소이다. 이 상황을 명확히 구분하는 고유 종료 코드/이벤트 정의 및 트랜잭션 크기당 힙 요구량 산정은 R22(큰 트랜잭션) 과제에서 해결한다.
* 이전 기록에서 향후 R22 작업으로 명시했던 고유 종료 코드 및 이벤트(`Main.OUT_OF_MEMORY` 78, `collector_out_of_memory`, `collector_supervise_stopped`)는 2026-11-16에 추가되었으며(상세 내용은 `docs/ORACLE-OVERSIZED-TX-20261116.md` 참조), 트랜잭션당 요구되는 힙 크기는 여전히 정량화되지 않았다. [결정]
* MySQL의 변경 컬럼 승인은 여전히 거부 상태이며, 이는 계획 PR4(`MySqlMain` 재수집 및 승인 변경)에서 다룬다.
* Oracle 및 MySQL에 대한 주기적 스키마 검사는 계획 PR5에서 구현한다.
* 본 확인에서는 단일 테이블의 단일 컬럼 추가를 검증하였으며, 원천에서 비어 있는 변경 테이블에 대한 코드 경로(스냅샷 미수행, 비어 있음 확인 후 일관된 위치 기록)는 구현되었으나 이번 실행에서는 직접 실행되지 않았다.

## 10. 변경 파일
* `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: 변경 컬럼 승인 적용(재수집 요청과 함께 단일 blocking 스냅샷 수행), 클래스 주석 갱신, `log.mining.strategy=hybrid` 적용
* `src/schema_observe_engines.go`: `collectorAppliesColumnChange` 목록에 `oracle` 추가
* `src/schema_observe_engines_test.go`: Oracle 컬럼 변경 시험 케이스 기대 결과 수정
* `experiments/vslice/v1_approval_apply_oracle.py`: 신규 Oracle 승인 적용 하네스
* `experiments/vslice/results/v1-approval-apply-oracle.json`: 신규 확인 요약 결과 파일
* `docs/ORACLE-APPROVAL-APPLY-20261113.md`: 본 기록 문서
* `docs/ENGINE-ENVIRONMENT-NOTES.md`: Oracle 섹션에 관찰 항목 추가 및 하네스 수정 이력 반영
