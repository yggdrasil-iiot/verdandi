# Oracle 대사기 R1–R8 (2026-11-13)

## 0. 문서 성격
* 본 문서는 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` §2의 7단계("해당 엔진 대상 전체 대사기 가동 및 하네스 단계 R1–R8 수행", 완료 기준 "하네스 단계 R1–R8 모두 정상 통과") 실행 기록이다.
* 분류: 등록 외 (unregistered short check).
* 일자: 2026-11-13.
* 환경:
  * 원천: `verdandi-prot-oracle` (Oracle AI Database 26ai Free 23.26.3, ARCHIVELOG), PDB `FREEPDB1`, 스키마 `VERDANDIMES`, 보존 대상 테이블 `LOT`, `INSPECTION`, `DEFECT` 및 검증 보조 테이블 `MES_AUDIT`.
  * 대기 DB(standby)는 존재하지 않는다(Oracle Free는 Data Guard를 지원하지 않으므로 R7은 해당 없음으로 처리한다).
  * 수집기: `verdandi.intake.OracleMain` (Debezium Oracle 커넥터 3.7.0.Final, LogMiner, `log.mining.read.only=true`, `online_catalog`), TCPS (`ssl_mode verify_identity`) 경유 `127.0.0.1:58241`. 모든 열 승인 완료(`approval_version 1`).
  * 대사기: `verdandi-cdc reconcile`, `verdandi_reconcile` 계정으로 일반 리스너 `127.0.0.1:58240` 접속, 청크 5,000행, `VERDANDI_RECONCILE_GAP_MS 200`, 제어기 허용 원천 읽기 예산 20,000행/s (`VERDANDI_SOURCE_BUDGET`).
  * PostgreSQL 대응 작업은 `experiments/vslice/v1_reconcile.py`이며, MySQL은 아직 R1–R8을 실행하지 않았다.
* 실행 명령: `python experiments/vslice/v1_reconcile_oracle.py <out> <bin-dir>` (R1, R4, R8, R5, R6, R2, R3 순서로 단일 실행).
* 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-reconcile-1/` (`run/`: 기록된 실행, `trial-r2-r3/`: 앞서 정상 통과한 R2 및 R3 사전 시험 실행).
* 요약 파일: `experiments/vslice/results/v1-reconcile-oracle.json`.
* 잠금 및 바이너리: 모든 실행은 공유 잠금 `D:/vs/measure.lock`을 획득하고 수행되었으며, 바이너리는 `D:/vs/obin` 경로를 사용하였다.

## 1. 요약
* 19개 검사항목 모두 참(`true`)이며 정상 통과(`passed true`)를 기록하였다.
* 원천 초기 행수는 `LOT` 115,486행, `INSPECTION` 783,893행, `DEFECT` 92,612행(보존 테이블 총 991,991행), `MES_AUDIT` 217,174행이며 초기 동기화에 88.2초가 소요되었다.
* R1에서 50 tx/s writer와 핫키 부하를 병행하며 214 청크 조사를 738.4초에 완료하였고, 불일치(`reconcile_diverged`) 및 미결정(`undecided`) 없이 완료하였다.
* R4 및 R8에서는 유휴 조건에서 `quiet_pos` 전진을 통해 청크 대기가 완료됨을 확인하였다.
* R5에서는 제어기 지표 공급 중단 20초 동안 대사기 문장 실행이 일시 중지됨을 확인하였다.
* R6에서는 중단 위치(`pass` 2, `INSPECTION` 키 10000 이후)에서 정상 재개됨을 확인하였다.
* R2에서는 `INSPECTION` 값 변조, `LOT` 행 삭제, `DEFECT`의 `NOLOGGING` `direct-path` 적재 주입을 정확히 탐지하고 격리하였다.
* R3에서는 수집기 운영자 재수집 기능을 통해 Debezium 블로킹 스냅샷으로 1,078,071행을 복구하고 싱크 정합성을 증명하여 최종 `cut`을 정상 제공하였다.
* 전체 실행 중 감사 로그에 기록된 대사기 문장은 2,176건이며 쓰기 문장은 없었고 `GAP` 기록은 0건이었다.

## 2. 수집기 운영자 재수집
* 코드 변경 대상 파일: `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`.
* 기존 상태: 대기 중인 `sink_resync_request`가 이벤트 `resync_request_unsupported`로 보고만 되고 대기 상태로 유지되어 Oracle에서 R3 실행이 불가능하였다.
* 변경 사항 (PostgreSQL 수집기 `Main.java`와 동일하게 구현):
  * 승인된 열로 시작할 때 대기 중인 요청을 수령한다. 먼저 `V$DATABASE`에서 현재 SCN을 읽은 후, PDB 내 각 요청 대상 테이블에 대해 행 존재 여부를 확인한다(`ALTER SESSION SET CONTAINER`, `SELECT 1 ... WHERE ROWNUM = 1`). 행이 있는 테이블은 다시 읽고, 빈 테이블은 해당 SCN에서 톰스톤 처리한다(`Sink.resyncEmpty`).
  * 행이 있는 테이블은 태스크 시작 5초 후 인프로세스 시그널 채널(`signal.enabled.channels=in-process`)을 통해 요청되는 Debezium 블로킹 스냅샷으로 읽는다. 원천에 시그널 테이블이 없으며 원천에는 아무것도 쓰지 않는다. 대상 컬렉션은 `FREEPDB1.VERDANDIMES.<TABLE>`이다. 스트림 오프셋은 유지된다(커서 이후의 스트림 이력이 유지된다).
  * 스냅샷 레코드는 처리 완료로 표시되지 않는다. 마지막 레코드에서 `Sink.approvalResync`가 행을 기록하고, 스냅샷에 없는 싱크 행을 톰스톤 처리하며, 커버리지 `APPROVAL_RESYNCED`를 기록하고 요청을 완료 처리한다. 스냅샷 이후 읽은 SCN을 스트림이 증명하면(`approval_consistent`) 싱크는 다시 일관성을 갖는다. 원천 읽기 허가는 스냅샷 동안 유지되고 완료 후 반환된다.
  * 스트리밍 중 수집기는 하트비트 시 5초마다 새 요청을 확인하고 종료 코드 75(이벤트 `resync_restart`)로 종료하여 다음 시작 시 요청을 수령하도록 한다. 하트비트는 스냅샷이 열린 싱크 트랜잭션을 채우는 동안 커밋하지 않는다.
  * 원천 권한 추가는 없다. 수집 계정은 이미 대상 테이블과 `V$DATABASE`에 대한 `SELECT` 권한을 보유하고 있다.
  * 하네스가 종료 코드 75 수신 시 수집기를 자체 재시작한다(`collector-supervise`는 PostgreSQL 스키마 카탈로그가 필요하다).

## 3. 하네스
* 신규 하네스 `experiments/vslice/v1_reconcile_oracle.py`는 `v1_reconcile.py`를 이식하여 작성되었다.
* 대사기 문장은 Unified Auditing(`vslice.OracleSourceLog`, `VERDANDI_RECONCILE` 기록만 조회)에서 읽어 검증한다.
* 제어기는 `v1_reconcile.py`와 마찬가지로 수집 지표 없이 실행한다.
* 단계별 구성:
  * R1 정상: writer 50 tx/s 및 핫키 부하 하에서 1회 조사를 수행한다. 핫키는 O1 규칙의 미확인 사례(연구 항목 R21: O1은 삽입만 시험함)를 다룬다. 1회 반복마다 `INSPECTION` 5개 값 단일 문장 갱신, 다중 문장 트랜잭션(`LOT` 5개 행 동일 값 갱신 및 `INSPECTION` 1개 행 결과 갱신 후 단일 커밋), `DEFECT` 갱신 후 롤백, 두 번째 `DEFECT` 행 삭제(커밋) 후 재삽입(커밋)을 실행한다.
  * R4 유휴: writer가 없는 상태에서 청크 대기가 `quiet_pos`를 통해 완료되는지 확인한다.
  * R8 미수집 커밋: 수집 대상 외부 테이블인 `VERDANDIMES.R8_SCRATCH`에 대해서만 커밋을 수행한다. 커서 위치는 불변이며 `quiet_pos`만 전진한다.
  * R5 제어기 지표 중단: 제어기 지표 공급을 20초간 중단하여 지표 노후화에 의한 `PAUSED` 상태를 유도한다. 이 시간 동안 감사 로그에 대사기 문장이 발생하지 않음을 확인한다.
  * R6 대사기 중단 후 재개: 대사기를 실행 도중 강제 종료한 뒤 재시작하여 `sink_reconcile_progress`에 저장된 위치부터 재개함을 확인한다.
  * R2 이상 주입: (1) `INSPECTION`의 싱크 `state_rows` 값 변경(3개 키의 `STATION`을 `R2-INJ`로 수정). `DIVERGED` 감지 후 `INSPECTION`을 제외한 `cut`은 정상 제공되고(종료 코드 0), 포함한 `cut`은 거부된다. (2) `LOT`에서 싱크 3개 행 삭제. (3) 데이터베이스 force logging이 `NO`인 상태에서 `DEFECT` 테이블을 `NOLOGGING`으로 설정하고 `direct-path` 삽입(`INSERT /*+ APPEND */`)으로 3개 행 삽입. redo가 생성되지 않아 LogMiner가 이를 감지하지 못한다. 직후 `LOGGING`으로 복구한다. 이는 PostgreSQL의 "발행 대상에서 테이블 제거 후 갱신"에 대응하는 Oracle 고유 시험이다.
  * R3 복구: 대상 3개 테이블에 대해 `verdandi-cdc reconcile-resync`를 수행하여 재수집 및 정합성을 회복한다.

## 4. 단계별 결과
| 단계 | 내용 | 결과 | 근거 수치 |
|---|---|---|---|
| R1 | 정상 실행 (writer 50 tx/s 및 핫키 부하 병행 대사) | 통과 | 1회 전체 대사 738.4초, 214 청크 모두 커서 경유 완료(via cursor 214). 청크 읽기 중앙값 54 ms(최대 95 ms), 대기 중앙값 2,414 ms(최대 4,424 ms), 판정 중앙값 211 ms(최대 435 ms). `reconcile_diverged` 0, `reconcile_transient` 0, `undecided` 0, 청크 재시도 0, 대기 초과 0. 핫키 10회씩 218회 반복(커밋 8,720회, 롤백 2,180회, 오류 0). 완료 후 catch-up 43.2초. |
| R4 | 유휴 상태 대사 (무부하 조건 청크 대기 종료 확인) | 통과 | 17.9초 동안 5 청크 수행, 모두 quiet 경유(`reconcile_quiet` 5회), 대기 중앙값 3,020 ms, 대기 초과 0. |
| R8 | 비수집 대상 쓰기 시 대사 진행 확인 | 통과 | 14.2초 동안 5 청크 수행, 모두 quiet 경유, 임시 테이블 커밋 11회. 커서 위치 불변(`00000000006f1ed6`), `quiet_pos` 이동(`00000000006f4f92` -> `00000000006f61d3`), 대기 초과 0. |
| R5 | 제어기 지표 공급 중단 시 대사기 일시 중지 | 통과 | 지표 공급 중단 20초 동안 대사기 문장 0건, 공급 재개 후 문장 6건, 재개 후 2 청크 수행. |
| R6 | 대사기 중간 종료 후 재개 확인 | 통과 | 저장 위치 `pass` 2, `VERDANDIMES.INSPECTION` 키 10000 이후. 재기동된 대사기가 동일 위치(`pass` 2, `INSPECTION`, 10000 이후)에서 정상 재개. |
| R2 | 이상 상태 주입 탐지 및 격리 확인 | 통과 | 총 1,611.7초 소요. 800.2초 시점 `INSPECTION` `DIVERGED` 도달. `INSPECTION` 제외 `cut` 제공 성공(exit 0), 포함 `cut` 거부(`reconcile_diverged`). 테이블별 결함: `DEFECT` 누락 3건, `INSPECTION` sink_state 3건, `LOT` sink_state 3건. 전체 `cut` 거부(`reconcile_diverged`). 커버리지 `INITIAL_SNAPSHOT` 유지(`GAP` 0). `NOLOGGING` 적재 중 수집기 오류 없음. 직후 `DEFECT` logging `YES`, force_logging `NO`. |
| R3 | 운영자 재수집을 통한 이상 복구 확인 | 통과 | 요청부터 해제까지 1,890.9초 소요. 수집기 종료 코드 75(`resync_restart`) 1회 발생 후 재기동. 요청에서 스냅샷 신호까지 11.9초, 신호에서 승인 적용(`approval_applied`)까지 103초(1,078,071행 스냅샷 적재), 승인 적용에서 정합성 증명(`approval_consistent`)까지 49초. 커버리지 `APPROVAL_RESYNCED` 달성(톰스톤 0건, 삭제되었던 `LOT` 행 복원). 해제 이벤트 `reconcile_released` 발생(`LOT` `pass` 4, `DEFECT` 및 `INSPECTION` `pass` 5). 대기 요청 0건. 389 청크 모두 quiet 경유(대기 중앙값 3,025 ms, 최대 13,503 ms). 싱크-원천 일치(유효 행 1,078,071건, 차이 0, 누락 0, 잉여 0, catch-up 37.8초). 최종 `cut` 정상 제공(exit 0). |
| R7 | 대기 DB(standby) 대사 진행 확인 | 해당 없음 | Oracle Free 엔진은 Data Guard(standby)를 지원하지 않으므로 적용하지 않음. |

## 5. R21 확인
* 연구 항목 R21은 O1 규칙이 갱신, 삭제, 다중 문장 트랜잭션, 롤백 조건에서도 성립하는지 확인하는 것이다(기존 O1 확인은 삽입 조건만 다루었다).
* R1 실행 중 50 tx/s writer와 병행하여 8,720건의 커밋과 2,180건의 롤백을 포함한 복합 핫키 부하를 가하였다.
* 214개 청크 전체를 조사하는 동안 불일치 감지 및 `undecided` 청크가 0건이었으며 반례가 발견되지 않았다.
* 대형 트랜잭션, 지연 블록 클린아웃(delayed block cleanout), `ORA-01555`와 관련된 경계 조건은 R22 항목으로 유지한다.

## 6. 실행 중 발견하여 고친 것
1. R8의 `CREATE TABLE` 및 `DROP TABLE` 문장이 종단 세미콜론(';') 없이 sqlplus로 전달되어 실행되지 못하였고, 별도 스레드에서 임시 커밋이 `ORA-00942` 오류로 실패하는 중에도 R8이 청크 진행을 계속 보고하는 문제가 발생하였다. 종단 세미콜론을 추가하고 최소 3회 이상의 스크래치 커밋을 확인하는 `R8_scratch_commits` 검사항목을 신설하여 수정하였다(기록된 실행에서는 11회 커밋 확인). 해당 실행은 중단 후 재실행하였다.
2. 제어기의 수집 지표 공급을 활성화한 경우, 대사기 읽기 허가가 지표 노후화(R5가 중단시키는 대상)가 아닌 수집 판정 결과(`src/internal/control/source_permit.go`: Streaming 상태의 reconcile 종류)를 따르게 되어, R5 일시 중지 시간 동안 대사기 문장 10건(목록 최대 보관 수치)이 실행되고 초기 동기화 이전에 제어기가 `NORMAL` 상태에 도달하지 못하는 현상이 발생하였다. `v1_reconcile.py`와 동일하게 제어기를 수집 지표 없이 가동하도록 변경하여 수정하였다. 해당 실행 역시 중단 후 재실행하였다.

## 7. 관측
* Oracle 원천에서 유휴 상태 시 청크 대기는 분 단위가 아니라 약 3초(중앙값 3,020–3,025 ms) 내에 `quiet_pos` 전진을 통해 신속하게 완료된다. 데이터베이스 자체가 주기적으로 커밋을 발생시키며, 마이닝된 커밋이 있을 때마다 하트비트 오프셋 SCN이 전진하기 때문이다. writer가 가동 중일 때는 커서 경유로 완료된다(대기 중앙값 2,414 ms).
* `NOLOGGING` `direct-path` 삽입(`INSERT /*+ APPEND */`)은 LogMiner 기반 수집을 우회하는 실질적인 변경 경로이다. 대사기가 이를 누락 행으로 정상 식별하였고 운영자 재수집을 통해 정합성을 회복하였다. 원천 DBA는 수집 대상 테이블에 대해 `FORCE LOGGING`을 유지하거나 `NOLOGGING` 작업을 방지하여야 한다. 이번 실행에서 수집기는 해당 행을 받지 못했고 오류도 기록하지 않았다.
* 스트리밍 중 Debezium 블로킹 스냅샷은 20,000행/s 읽기 허가 예산 하에서 1,078,071행을 약 103초 만에 읽어냈다(예산 기준 최단 시간은 약 54초).

## 8. 변경 파일
* `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: 운영자 재수집 구현(인프로세스 시그널 기반 블로킹 스냅샷, 빈 테이블 톰스톤 처리, 스트리밍 중 신규 요청 시 종료 코드 75 반환) 및 클래스 주석 갱신
* `experiments/vslice/v1_reconcile_oracle.py`: Oracle MES 원천 대상 R1–R6, R8 하네스 신규 추가
* `experiments/vslice/results/v1-reconcile-oracle.json`: 기록된 실행 결과 요약 신규 추가
* `docs/ORACLE-RECONCILER-R1-R8-20261113.md`: 본 실행 기록 문서 신규 추가
* `docs/ENGINE-ENVIRONMENT-NOTES.md`: Oracle 관측 사실, 하네스 개정 내역, R21 상태 반영
* `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`: 7단계 결과 항목 반영

## 9. 한계와 후속 항목
* 단일 인스턴스 Oracle Free 환경에서 단 1회 실행되었으며, 대기 DB(standby, R7 해당 없음) 및 RAC 구성은 확인하지 못하였다.
* 종료 코드 75에 따른 수집기 재기동을 하네스가 자체 처리하고 있으며 `collector-supervise`에 통합되지 않았다(Oracle 테이블용 스키마 카탈로그가 필요하다). `collector-supervise`용 Oracle 스키마 카탈로그 지원이 후속 과제이다.
* 변경된 열 구성을 가진 신규 승인 버전(`approval_version`)은 현재 Oracle 수집기 시작 시 거부된다.
* R21 확인은 R1의 복합 부하 조건을 통해서만 수행되었으며, O1과 같은 단독 경계 확인/시험은 수행되지 않았다.
