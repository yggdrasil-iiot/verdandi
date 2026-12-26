# 수집기 대사 결과: PostgreSQL 청크 대사 v1 (2026-10-30)

## 0. 문서 성격
- 설계서 `docs/RECONCILIATION-DESIGN-20261030.md`, 계획서 `docs/RECONCILIATION-PLAN-20261030.md`의 결과 보고서이다.
- 본 보고서는 `docs/RECONCILIATION-RESULT-PG-20261030.md`이다. 브랜치는 `chunk-reconciliation`, 베이스 커밋은 `b95a993`이다.
- 원시 자료는 `D:/Eidos-Reference-Archive/working/runtime/vertical-slice/` 아래에 있다. 각 실행 폴더는 `base-commit.txt`, `uncommitted.diff`, `untracked.tar`, `binary-hashes.txt`, `NOTE.txt`를 포함한다.
- 호스트: 통제된 호스트가 아닌 소유자의 Windows 랩톱이다. 시간 수치는 참고용 단일 실측값이다.
- 시험 원천: 데이터베이스 `eidosmes`, 승인 테이블 `lot`, `inspection`, `defect`. 감사 테이블 `mes_audit`는 수집되나 보존되지 않는다.
- 모든 실행의 청크 크기는 5,000행이다(환경 변수 `EIDOS_RECONCILE_CHUNK`, 설계서의 예시값은 2,000).
- 실행 중 3개 승인 테이블의 행 수는 약 627,000~788,000행이다(프라이머리 실행 종료 시점 627,174행, 스탠바이 실행의 재수집에서 읽은 행 수 788,150행).

## 1. 산출물
| 파일 | 내용 |
| --- | --- |
| `src/cdc/reconcile_rules.go` | 신규. 순수 규칙 — `pg_current_snapshot()` 파싱, `txn_key` 파싱, 32비트 xid의 64비트 확장, 노드별 가시성, 키별 기대 상태, 행 비교 종류. |
| `src/cdc/reconcile_rules_test.go` | 단위 시험 8건(`TestParseSnapshot`, `TestParseTxnKey`, `TestWidenXid`, `TestVisibilityPrimary`, `TestVisibilityStandby`, `TestExpectedState`, `TestNextChunkSize`, `TestClassify`), 모두 통과. |
| `src/cdc/reconcile.go` | 신규. 명령어 `reconcile <source-dsn> <sink-dsn> <slot> <primary|standby>` — 싱크 테이블, 진행 상황(`sink_reconcile_progress`), 청크 읽기, 커서 또는 `quiet_pos` 대기, 재확인, 기록(`sink_reconcile`, `sink_reconcile_tables`), 해제, Governor 검사. 명령어 `reconcile-resync` — 운영자 재수집 요청을 `sink_resync_request`에 기록. |
| `src/cdc/main.go` | 두 명령어 연결. |
| `src/intake-pg/src/main/java/eidos/intake/Main.java` | 수집기. 싱크 스키마 추가. 대기 위치가 있는 하트비트에서 유휴 판정을 수행하고 `sink_cursor.quiet_pos` 기록. 운영자 재수집 요청: 실행 중 새 요청이 나타나면 종료 코드 75로 종료, 시작 시 요청된 테이블을 blocking 스냅샷으로 읽고 스냅샷에 없는 싱크 행 툼스톤 처리(원천에서 비어 있는 테이블은 시작 시 툼스톤 처리). |
| `src/collector_supervise.go` | 종료 코드 75 발생 시 수집기 재시작(수집기 실행 시간이 30초 미만이면 30초 대기). |
| `src/cut.go` | 요청된 테이블이 `DIVERGED`로 기록되어 있는 동안 `reconcile_diverged`로 거부. |
| `experiments/vslice/v1_reconcile.py` | 신규 하네스, 단계 R1–R8. |
| `experiments/vslice/vslice.py` | 재설정 시 신규 싱크 테이블 삭제. |
| `experiments/vslice/mes_env.py` | 대사 계정 설정. |
| `docs/RECONCILIATION-DESIGN-20261030.md` | 설계서 변경. |
| `docs/SOURCE-DBA-CHECKLIST-PG.md` | §4 대사 계정 변경. |

## 2. 실측 중 확인해 고친 점
1. 거짓 `reconcile_transient`: 첫 실행의 R1에서 5건의 `reconcile_transient` 이벤트가 기록되었다. 수집기가 반영하는 동안 대사기가 싱크 변경 이력(`raw_changes`)과 싱크 현재 행(`state_rows`)을 별개의 두 문장으로 읽었다. 수집기는 두 영역을 단일 트랜잭션으로 기록한다. 수정: 두 영역을 하나의 `REPEATABLE READ READ ONLY` 싱크 트랜잭션에서 읽도록 수정했다. 수정 후 두 노드의 R1에서 모두 0건이 기록되었다.
2. 연결 제한: 첫 실행의 R3에서 운영자 요청 blocking 스냅샷 종료 시점에 대사기가 동일한 `eidos_capture` 계정(연결 제한 4)으로 세션 1개를 유지하는 동안 수집기가 세션 하나를 더 열었다. 수집기가 `FATAL: too many connections for role "eidos_capture"` 오류로 실패하며 종료되었고, `collector-supervise`도 종료되었다 [관측]. 소유자 결정(2026-10-30): 대사기는 자체 계정인 `eidos_reconcile`을 부여받는다(대사 계정: LOGIN, NOREPLICATION, 연결 제한 1, 승인 테이블에 대한 `SELECT` 권한만 부여). 거부된 연결은 재시도한다(2초 간격 10회). 또한 수집기는 첫 blocking 스냅샷 기록 시점에 유휴 판정에 사용하던 짧은 프로브 연결을 닫는다.
3. 하네스: 재실행 시 첫 실행에서 이미 동일한 값(`'R2-' || defect_id`)을 기록했기 때문에 R2의 `defect` 주입이 값을 변경하지 않았다. `-r2` 실행에서는 실행 중에 해당 실행에 고유한 값으로 3개의 `defect` 키를 수동으로 재주입했다. 이후 하네스가 값에 현재 시간을 포함하도록 수정되었다. 스탠바이 실행은 수정된 하네스를 사용했다.

첫 실행 폴더의 이름을 변경할 수 없어(폴더에 대한 Windows "Permission denied"), 해당 폴더 옆에 `v1-reconcile-20261030.NOTE.txt`로 기록을 남겼다.

## 3. 실측 결과
실측은 `v1-reconcile-20261030-r2`(프라이머리, 검사 13/13 통과)와 `v1-reconcile-20261030-standby`(스탠바이, R7 포함 검사 14/14 통과)의 두 실행으로 수행했다.

| 단계 | 내용 | 프라이머리 (`-r2`) | 스탠바이 |
| --- | --- | --- | --- |
| 초기 동기화 | 초기 데이터 동기화 | 54.0초 | 67.2초 |
| R1 | 정상 부하 (writer 50 tx/s, 1바퀴) | 1바퀴 163.1초, 불일치 발견 0건, `reconcile_transient` 0건, 판정 불가 0건, 대기 타임아웃 0건 | 1바퀴 1,378.7초, 불일치 발견 0건, `reconcile_transient` 0건, 판정 불가 4개 키(다음 바퀴에서 재확인, 차이로 미계산), 대기 타임아웃 4건(각 60초, 청크 다시 읽음) |
| R1 뒤 | 원천 따라잡기 | 38.3초, 싱크와 원천 일치 | 50.3초, 싱크와 원천 일치 |
| R4 | 유휴 상태 (writer 없음) | 5개 청크 16.5초, `quiet_pos`로 대기 종료, 대기 타임아웃 0건 | 5개 청크 41.2초, `quiet_pos`로 대기 종료, 대기 타임아웃 0건 |
| R8 | 발행 외 테이블 커밋만 발생 | 5개 청크 49.2초, 커서 유지, `quiet_pos` 전진 | 5개 청크 48.2초, 커서 유지, `quiet_pos` 전진 |
| R5 | Governor (수집 지표 20초 중단 → 지표 경과 시간으로 `PAUSED`) | 중단 중 원천 문장 로그 내 대사기 문장 0건, 복구 후 54건 | 중단 중 원천 문장 로그 내 대사기 문장 0건, 복구 후 24건 |
| R6 | 재시작 (바퀴 중간에 대사기 강제 종료) | 저장된 진행 상황에서 재개: 2바퀴 `public.inspection` 키 115000 이후 | 저장된 진행 상황에서 재개: 2바퀴 `public.inspection` 키 80000 이후 |
| R2 | 불일치 주입: (1) `inspection`의 싱크 `state_rows` 3개 값 변경, (2) `lot`의 싱크 `state_rows` 3개 행 삭제, (3) `defect`를 발행에서 제외하고 원천 행 3개 수정 후 재추가 | 338.7초. 3개 테이블 모두 각 3개 키에 대해 `DIVERGED` 기록. 종류: `inspection` `sink_state`, `lot` `sink_state`, `defect` `differ`(키 2, 3, 7). `cut`이 `reconcile_diverged`로 거부됨 | 1,396.1초. 3개 테이블 모두 각 3개 키에 대해 `DIVERGED` 기록. 종류: `inspection` `sink_state`, `lot` `sink_state`, `defect` `differ`(키 2, 3, 7). `cut`이 `reconcile_diverged`로 거부됨 |
| R3 | 복구 (3개 테이블에 대해 `eidos-cdc reconcile-resync`) | 수집기가 종료 코드 75로 종료되고 `collector-supervise`가 재시작함. blocking 스냅샷에서 627,174행 읽음. 이후 바퀴에서 3개 테이블 모두 해제(4바퀴에서 `inspection`, `lot`, 5바퀴에서 `defect`). 보류 요청 없음. 싱크와 원천 일치. coverage `APPROVAL_RESYNCED`로 `cut` 제공됨. 요청부터 제공된 `cut`까지 203.3초 | 수집기가 종료 코드 75로 종료되고 `collector-supervise`가 재시작함. blocking 스냅샷에서 788,150행 읽음. 이후 바퀴에서 3개 테이블 모두 해제(3바퀴에서 `lot`, 4바퀴에서 `defect`, `inspection`). 보류 요청 없음. 싱크와 원천 일치. coverage `APPROVAL_RESYNCED`로 `cut` 제공됨. 요청부터 제공된 `cut`까지 2,824.3초 |
| R7 | 스탠바이 전용: 청크 읽기에 걸쳐 프라이머리 트랜잭션을 20초간 유지한 채 커밋 | 해당 없음 | 7개 청크, 불일치 발견 0건, `reconcile_transient` 0건 |

공통: 두 노드 모두 원천 문장 로그 내 대사기 쓰기 문장은 0건이었고(측정된 문장 수: 프라이머리 3,324건, 스탠바이 4,002건), `GAP`은 0건이었다.

## 4. 스탠바이 대기 시간
스탠바이에서 각 청크는 W = `pg_last_wal_receive_lsn()`을 대기한다(설계는 수신 위치를 L1으로 사용하여 재생 중인 레코드보다 뒤처지지 않도록 한다). 승인 테이블에 대한 원천 커밋이 없으면 대기는 `quiet_pos`를 통해 종료된다. 스탠바이 실측에서 수집기가 보고한 `write_lsn`과 `reply_time`은 약 10초마다 전진했고, W는 마지막으로 보고된 `write_lsn`보다 앞서 있었다. 이에 따라 유휴 청크는 약 1회의 보고 주기 동안 대기했다(R4: 5개 청크에 41.2초, 청크당 약 8초; 프라이머리는 청크당 3.3초) [관측]. 10초 주기가 Debezium의 상태 갱신 주기인지는 확인하지 않았다 [근거 필요]. 50 tx/s 부하 writer 환경에서 스탠바이의 1바퀴는 4회의 대기 타임아웃과 함께 1,378.7초가 소요되었다. 본 실측에서는 청크별 대기 시간을 기록하지 않았으므로, 수집기 지연과 보고 주기 사이에 시간이 어떻게 분배되는지는 실측되지 않았다 [근거 필요]. 결과는 스탠바이에서 정확했다(거짓 불일치 없음). 바퀴 소요 시간과 R3의 해제까지 걸린 시간이 그 비용이다.

## 5. 회귀 실측
수집기의 하트비트 분기가 대사 유휴 판정도 함께 수행하도록 변경되었다.
- `spike-quiet-20261030-reconcile` (`spike_quiet.py`, 프라이머리): 승인 버전 2가 유휴 판정으로 `approval_consistent`에 도달했다. 승인 후 34.1초 만에 `cut`이 제공되었다(이전 실행 `spike-quiet-20261030-grant`: 36.7초). `approval_quiet_error`는 없었으며 싱크와 원천이 일치했다.
- `v1-approval-apply-20261030-reconcile` (`v1_approval_apply.py`, 프라이머리): 검사 15/15 통과했다.

## 6. 설계와 다른 점과 다루지 않은 항목
- 설계서 §7 R1에는 writer가 일부 키에 집중적인 수정을 섞도록 기술되어 있으나, 하네스는 50 tx/s writer만 실행했다.
- 설계서 §7 R2에는 차이가 없는 다른 테이블의 `cut`은 정상 제공된다고 기술되어 있으나, 하네스가 3개 테이블 전체에 불일치를 주입하여 그 경우는 확인하지 못했다.
- 대사기는 `eidos_capture` 대신 전용 계정인 `eidos_reconcile`을 사용한다(설계서 및 체크리스트 갱신 완료).
- 대사기 실행 중 원천 보호(대사기 실행 유무에 따른 p99 마진)와 대형 테이블에서의 바퀴 소요 시간은 후속 과제로 남는다(설계서 §8).
- 위의 스탠바이 대기 시간과 관련하여 후속 과제가 추가된다: 스탠바이에서 청크별 대기 시간을 실측하고, 스탠바이의 청크 크기 또는 대기 규칙을 결정해야 한다.
- `docs/GLOSSARY.md`의 대사 항목은 여전히 실행 후 토큰 비교로 기술되어 있으며, 이를 개정하는 것은 후속 과제이다(설계서 §8).

## 7. 판정
두 노드에서 단계 R1–R8 시험을 모두 통과했다. 부하 상태에서 거짓 불일치가 없었고, 주입된 불일치가 키별로 탐지되어 `cut`이 거부되었으며, 운영자 재수집을 통해 해제되었다. 미결 항목은 §6의 항목들과 스탠바이 대기 시간이다.

## 8. 후속 실측 (2026-10-30)

### 8.1 청크별 기록
대사기는 청크마다 `read_ms`, `wait_ms`, `via`(`cursor` 또는 유휴 판정인 `quiet`: 대기를 종료시킨 원인), `behind`(대기 시작 시 커서가 대기 위치 W보다 뒤처진 바이트 수), `judge_ms`를 포함하는 `reconcile_chunk`를 기록한다. `reconcile_wait_timeout` 역시 `behind`를 포함한다. 하네스 `v1_reconcile.py`는 단계별로 이를 요약한다. 하네스에 일부 단계만 실행하는 `--steps`와 `--status-ms` 옵션이 추가되었다.

### 8.2 스탠바이 대기
Debezium 3.7.0.Final의 바이트코드(`PostgresConnectorConfig`)에 따르면 `status.update.interval.ms`는 복제 연결 상태 갱신 빈도이며 기본값은 10초이다 [관측]. 수집기는 환경 변수 `EIDOS_DBZ_STATUS_MS`가 설정된 경우에만 해당 값을 지정한다 [설정]. 2026-10-30 소유자 결정으로 기본값 10초를 유지하기로 하였다.

스탠바이 실측은 R1과 R4 단계를 대상으로 수행되었다. R1은 50 tx/s의 writer와 5개의 `inspection` 키 및 5개의 `lot` 키에 대한 약 10커밋/s의 집중 갱신 조건이다.
`reconcile-standby-wait-20261030-default`(상태 갱신 주기 기본값) 실측에서 R1은 1바퀴에 378.6초가 소요되었고 217개 청크를 처리하였다. 모든 대기는 `cursor`로 종료되었다. 대기 중앙값은 0.40초, 최대값은 0.81초이며 대기 시간 초과는 0건, 판정 불가 키는 5개였고 불일치는 없었다. 유휴 상태인 R4는 5개 청크 처리에 36.1초가 소요되었고 대기는 `quiet`로 종료되었으며 대기 중앙값은 8.1초였다.
`reconcile-standby-wait-20261030-status1s`(`--status-ms 1000`) 실측에서 R1은 367.3초 동안 224개 청크를 처리하였다. 대기 중앙값은 0.40초, 최대값은 0.61초이며 대기 시간 초과는 0건, 판정 불가 키는 3개였고 불일치는 없었다. R4는 5개 청크 처리에 12.2초가 소요되었고 대기 중앙값은 0.81초였다.

| 설정 | R1 바퀴 | R1 청크 대기 중앙값 | R4 5청크 | R4 청크 대기 중앙값 |
|---|---|---|---|---|
| 기본 10초 | 378.6 s | 0.40 s | 36.1 s | 8.1 s |
| 1초 | 367.3 s | 0.40 s | 12.2 s | 0.81 s |

유휴 대기는 상태 갱신 주기를 따른다 [관측]. 부하 상황에서 대기는 커서에 의해 종료되며 상태 갱신 주기에 의존하지 않는다 [관측].

첫 번째 시도인 `reconcile-standby-wait-20261030-status10s`는 writer 부하보다 많은 약 70커밋/s의 집중 갱신을 적용하였다. R1 진행 중 55개 청크 처리 시점에 수동으로 중단되었다. 모든 대기는 `cursor`로 종료되었으나 대기 중앙값은 41.3초(최대 46.6초)였고 대기 시작 시점의 커서 지연(`behind`)은 중앙값 7.1 MB(최대 60.9 MB)였다 [관측]. 해당 부하에서 스탠바이 대기는 수집기의 수신 위치 대비 지연을 따랐다. 이후 집중 갱신 빈도를 약 10커밋/s로 낮추었다.

이전 스탠바이 실측의 R1(대기 시간 초과 4건 발생, 1,378.7초, §4)은 50 tx/s writer와 집중 갱신 환경(378.6초, 367.3초)에서 재현되지 않았다. 당시에는 청크별 소요 시간이 존재하지 않아 대기 시간 초과의 원인이 기록되지 않았다 [근거 필요].

### 8.3 프라이머리 재실측
프라이머리 재실측 `v1-reconcile-20261030-followups`(모든 단계 수행, 상태 갱신 주기 기본값)에서 15개 검증 항목을 모두 통과하였다.

집중 갱신(4,000커밋)이 적용된 R1은 1바퀴에 486.9초가 소요되었으며 236개 청크와 원천 1,175,379행을 처리하였다. 불일치는 없었으며 판정 불가 키 0개, 대기 시간 초과 0건을 기록하였다. 모든 대기는 `cursor`로 종료되었고 대기 중앙값은 0.40초였다.

R2는 두 단계로 진행되었다. 1단계에서는 `inspection`의 싱크 값만 변경하였다. `inspection`이 `DIVERGED`로 판정되었을 때(207.8초), `lot` 및 `defect`의 `cut`이 제공되었고(coverage `INITIAL_SNAPSHOT`), `inspection`이 포함된 `cut`은 `public.inspection`만 명시된 `reconcile_diverged`와 함께 거부되었다. 2단계에서는 `lot` 삭제 및 `defect` 발행 제외 사례를 시험하였다. 3개 테이블이 각각 3개 키에 대해 `DIVERGED`로 판정되었으며 `cut`은 거부되었다.

R3에서는 바퀴 4에서 `inspection`과 `lot`을 해제하고 바퀴 5에서 `defect`를 해제하였다. 재수집을 통해 1,175,379행을 읽었으며 싱크는 원천과 일치하였다. 요청 후 602.7초 시점에 coverage `APPROVAL_RESYNCED`의 `cut`이 제공되었다.

대사기 문장은 6,030건, 쓰기는 0건, `GAP`은 0건이다.

이로써 §6의 두 항목인 설계상의 R1 집중 갱신과 R2의 다른 테이블 `cut` 제공이 종결되었다.

### 8.4 용어 사전과 원천 보호 계획
`docs/GLOSSARY.md`의 대사 항목을 개정하였다. 대사는 보호 시험 후 토큰 비교와 수집기 동작 중 대사기에 의한 행 비교의 두 용례로 정리되었다. 대사기, 바퀴, 통계적 `UNKNOWN`과 구별되는 판정 불가 키, 재수집 항목이 신설되었다.

2026-10-30 소유자 결정에 따라 원천 보호 계획을 먼저 작성하고 실행 일자는 소유자가 지정하기로 하였다. 계획 초안은 `docs/PROTECTION-TEST-PLAN-RECONCILE-PG-20261030.md`이다.
해당 계획은 v3.5 보호 환경의 프라이머리에서 400 tx/s 부하 조건으로 등록된 C2DR−C1을 대상으로 한다. C2DR은 Debezium 수집기에 대사기의 원천 전용 모드를 추가한다. 원천 전용 모드는 동일한 원천 문장을 실행하되 싱크 조회와 대기를 생략하므로 대사기 원천 조회 빈도의 상한이 된다. 시험은 총 12세트로 구성된다. 원천 전용 모드 개발, 계정 준비, 하네스 변경은 동결 전에 완료되어야 한다.

### 8.5 남은 항목
- 동결 전 선행 작업을 완료한 후 원천 보호 계획에 따른 실측을 실행한다.
- 대형 테이블에서의 1바퀴 소요 시간을 실측한다.
- `collector-supervise`를 통한 대사기 실행 및 서비스 등록을 구현한다.
