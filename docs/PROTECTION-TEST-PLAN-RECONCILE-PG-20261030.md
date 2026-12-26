# 원천 보호 쌍대 비교 계획: 대사기 — PostgreSQL (2026-10-30, 초안)

## 0. 문서 성격
- `docs/RECONCILIATION-DESIGN-20261030.md` §8 및 `docs/RECONCILIATION-RESULT-PG-20261030.md` §6에서 예고된 단기 쌍대 비교 계획이다.
- 이전 계획 `docs/PROTECTION-TEST-PLAN-DBZ-PG-20261028.md`과 그 실측 결과 `docs/PROTECTION-DBZ-RESULT-PG-20261029.md`(C2D−C1, 프라이머리 400 tx/s, 12세트: 종합 `PROTECTED`; 쓰기 지연시간 p50 HL +0.104 ms [−0.002, 0.191], p99 −1.839 ms [−5.141, 0.696]), 그리고 동결된 v3.5 하네스와 판정 규칙(`docs/PROTECTION-TEST-PLAN-v3.5-PG-20261024.md` §5–§6)을 재사용한다.
- 본 계획의 `[제안값]` 항목과 판정 규칙은 등록 실행 전 동결을 통해 확정된다.
- 상태는 초안이다. 소유자 결정(2026-10-30)에 따라 계획서를 먼저 작성하며, 실행 일시는 호스트를 무인 실행할 수 있는 시점에 소유자가 지정한다.
- 2026-11-11: §6의 동결 전 작업 중 원천 전용 모드, 대사기 계정, 하네스와 분석, 단축 스모크 블록 시험, 전체 길이 셰이크다운을 완료했다 (§6).

## 1. 질문과 주장 범위
- 질문: Debezium 수집기 옆에서 대사기가 원천을 읽을 때, 원천 쓰기 지연시간이 v3.5 마진 이내로 유지되는가?
- 등록(확증) 비교: 프라이머리에서 400 tx/s 부하의 C2DR−C1.
- 기술 통계 비교 (판정 없음): C2DR−C2D (대사기 증가분), C2D−C1 (이전 실측 결과와 병치).
- 주장 범위: 소유자의 랩톱 호스트, 합성 v3.5 부하, PostgreSQL 16, 프라이머리, 400 tx/s, 아래 명시된 대사기 설정.
- 주장 외 범위: 스탠바이 경로, 다른 트랜잭션 전송률, 다른 청크 크기 및 간격 (실측 결과는 등록된 설정에 대해서만 상한을 형성함).

## 2. 환경
- 변경 없는 v3.5 보호 환경 `experiments/protect/protect_env.py`를 사용한다:
  - 컨테이너: `eidos-prot-pg-primary`, `eidos-prot-pg-standby`, `eidos-prot-sink`, 수집기 컨테이너 `eidos-prot-collector`.
  - 데이터베이스 객체: 1,000,000개 행의 원천 테이블 `cdc_src(id bigint PRIMARY KEY, val bigint, note text, ver bigint)`, 감사 테이블 `cdc_audit`, 발행 `eidos_pub`, 복제 슬롯 `prot`.
- C2D 조건은 이전 계획과 동일하다: Debezium Engine 3.7.0.Final과 비교 커넥터 `experiments/cdc/dbz`, `poll.interval.ms` 100 (`experiments/protect/freeze-dbz-PG.json`에 동결된 값).
- 대사기가 수직 슬라이스와 동일하게 실행될 수 없는 사유:
  - 대사기는 `src/intake-pg`의 싱크 테이블(`raw_changes`, `state_rows`)과 비교하지만, 비교 커넥터는 v3.5 싱크 테이블(`sink_rows` 등)을 기록한다.
  - `src/intake-pg`는 이전 스모크 시험에서 2 GB 싱크 tmpfs를 모두 소진하였다.
- 따라서 C2DR 조건은 대사기의 원천 전용 모드를 추가한다 `[제안값: 동결 전 구현할 eidos-cdc reconcile의 신규 옵션]`:
  - 청크당 대사기와 동일한 원천 문장을 전송한다: L0 읽기, 첫 문장으로 `pg_current_snapshot()` 및 L1을 읽는 `REPEATABLE READ READ ONLY` 트랜잭션, 그리고 대상 테이블의 컬럼들을 조회하는 `SELECT` 문장(`WHERE id > $1 ORDER BY id LIMIT n`).
  - 싱크를 읽지 않고, 커서를 대기하지 않으며, 재확인을 수행하지 않는다.
  - 대기 단계가 제외되므로 읽기 전송률은 실제 대사기 이상이 되며, 동일한 청크 크기와 간격에서 대사기의 원천 부하에 대한 상한을 형성한다.
- 대사기 설정 `[제안값]`:
  - 청크 5,000개 행, 간격 200 ms (수직 슬라이스 실측 설정값; 설계 예시는 2,000개 행, 코드 기본 간격은 1,000 ms), 문장 타임아웃 2,000 ms (코드 기본값).
  - 1,000,000개 행 기준 1바퀴는 201개 청크(5,000개 행의 완전한 청크 200개와 마지막 빈 읽기 1개, 코드가 청크 크기보다 짧은 청크가 나올 때까지 읽기 때문)를 읽는다. 대사기는 웜업 시작부터 측정 윈도우 종료까지 바퀴를 연속하여 반복 실행한다.
- 대사기 계정 `[제안값]`:
  - `protect_env.py`에 추가되는 보호 환경 내 로그인 역할이다 (`docs/SOURCE-DBA-CHECKLIST-PG.md` §4의 `eidos_reconcile`).
  - `cdc_src`에 대한 `SELECT` 권한만 부여하며, NOREPLICATION 속성, 연결 제한(connection limit) 1을 적용한다.
  - 프로세스는 수집기 컨테이너의 cpuset 6에서 수집기와 함께 실행된다 (수집기와 마찬가지로 네트워크를 통해 원천을 읽음) `[제안값]`.
  - 해당 역할에만 `log_statement = 'all'`이 설정되어(`ALTER ROLE ... SET`), 대사기가 전송하는 모든 문장이 프라이머리 자체 로그에 기록된다; 이는 §4 C2DR 요건의 증거가 된다. 로깅 비용은 C2DR 처치의 일부이므로 비교를 더 보수적으로 만들 뿐이다.
  - 대사기는 별도의 런타임 폴더 `reconcile/`에서 컨테이너 `eidos-prot-reconciler`(메모리 256 MiB)로 실행되므로, `bin/`의 동결된 v3.5 바이너리는 변경되지 않는다.
- 호스트:
  - 소유자의 통제된 랩톱 환경이다.
  - 각 세션 시작 전 v3.5 사전 점검 `experiments/protect/preflight.py`을 수행한다.
  - 등록 세션 실행 중에는 다른 컨테이너를 중지하고, 세션 종료 후 재시작한다.

## 3. 조건과 배치
- 조건 구성:
  - `C1`: `wal_level=logical`, 수집기 없음.
  - `C2D`: 프라이머리에서 Debezium 수집기 동작.
  - `C2DR`: C2D 조건에 대사기 원천 전용 모드 병행 실행.

| 조건 | 설명 | 원천 부하 | 수집기 | 대사기 |
|---|---|---|---|---|
| `C1` | 기준선 | 400 tx/s | 없음 (`wal_level=logical`) | 없음 |
| `C2D` | 수집기 단독 | 400 tx/s | Debezium Engine 3.7.0.Final (`prot` 슬롯) | 없음 |
| `C2DR` | 수집기 + 대사기 | 400 tx/s | Debezium Engine 3.7.0.Final (`prot` 슬롯) | 원천 전용 모드 (청크 5,000행, 간격 200 ms) `[제안값]` |

- 블록 절차: v3.5 §3.2 절차를 변경 없이 준수한다.
  1. 수집기 중지 및 복제 슬롯 삭제.
  2. 재설정: 싱크 비우기, `cdc_audit` 비우기, `VACUUM (ANALYZE) cdc_src`, `CHECKPOINT`.
  3. 조건 진입.
  4. 웜업: 240–900초 동안 실행하며, 최근 1분간 복제 슬롯 지연 최대치가 16 MiB 이하가 될 때까지 진행.
  5. 측정: 600초 윈도우.
  6. 부하 중지.
  7. `cdc_audit` 토큰과 `sink_audit` 토큰 일치 확인.
  - `C2DR` 블록에서는 수집기가 스트리밍을 시작할 때 대사기를 시작하고 측정 윈도우 종료 후 중지한다. 블록별 대사기 청크 수와 문장 수를 기록한다.
- 배치:
  - 400 tx/s에서 12세트를 실행한다.
  - 각 세트는 `C1`, `C2D`, `C2DR`을 6개 순서 중 하나로 1회씩 실행하며, 6개 순서가 각 2회씩 배정된다.
  - 세트 순서는 시드 기반 무작위로 결정하며, 블록마다 고유한 부하 시드를 부여한다.
  - 세션 최대 시간은 480분이다. 세트당 약 47분이 소요되므로 세션 0에 10세트, 세션 1에 2세트를 배정한다.
  - 무효 블록, 대체 시도(단위 및 세션당 최대 3회), 무효 세션(무효 블록 비율 0.25 초과) 처리는 v3.5 규칙을 따른다.

## 4. 지표와 판정
### 축 1
- 등록(확증) 비교 C2DR−C1의 세트별 차이를 평가한다:
  - 쓰기 지연시간 p50 및 p99: Hodges-Lehmann 추정치 및 95% 신뢰구간 산출.
  - 마진 δ: p50 0.406 ms, p99 6.33 ms.
  - 판정 규칙: 신뢰구간 상한이 δ 미만이면 `NON_INFERIOR`, 신뢰구간 하한이 δ 초과이면 `NOT_PROTECTED`, 그 외는 `UNKNOWN`이다 (완료 세트 수가 6세트 미만인 경우 `UNKNOWN`).
  - 오류율 및 마감 초과율(쓰기 지연시간 250 ms 초과): 허용 한계 각 0.001 %p, 0.05 %p를 적용하는 fail-only 규칙.
  - 스톨 시간: 단측 부호 순위 검정(signed-rank) α 0.05 적용.
  - C2DR 블록 원천 자원 한도: 복제 슬롯 보존 WAL 최대 1 GiB, 프라이머리 WAL 디렉터리 최대 1.5 GiB, 잔여 디스크 최소 20 GB.
- 판정: 두 쓰기 지연시간 판정이 모두 `NON_INFERIOR`이고 fail-only, 스톨 시간, 자원 실패가 없으면 `PROTECTED`로 판정한다.

### 축 2
- 모든 유효 `C2DR` 블록에서 수집 유지를 판정한다:
  - 측정 종료 시점에 수집기가 정상 동작 상태일 것.
  - 웜업 수렴 조건을 충족하였을 것.
  - 윈도우 내 수집 지연 p99 ≤ 1,000 ms를 유지할 것.
  - 수집 지연 증가가 없을 것 (윈도우 마지막 1분 p50 ≤ 첫 1분 p50의 2배, 바닥값 1 ms).
  - `capture_started` 로그가 기록되었을 것.
  - 불일치 토큰이 0건일 것.
  - 수집 시작 후 GAP 또는 resync가 없을 것.
  - OOM이 발생하지 않았을 것.
  - C2DR 추가 요건 `[제안값]`: 대사기가 윈도우 종료 시점에 정상 실행 중이고, 스톨(`reconcile_stalled`)이 없으며, 윈도우 내에서 시작과 종료가 모두 이루어진 바퀴를 최소 1바퀴 완료하고, 대사기 문장에 대한 프라이머리 로그가 문장 점검을 통과해야 한다: 모든 문장은 `SELECT`, `REPEATABLE READ READ ONLY` 시작, 해당 `SET LOCAL statement_timeout` 또는 트랜잭션 종료여야 하며, `cdc_src`의 모든 읽기는 `READ ONLY` 트랜잭션 내부여야 한다. L0 읽기와 시작 카탈로그 읽기는 어떤 테이블도 읽지 않는 `SELECT` 문장이며 트랜잭션 외부에서 전송된다(§2에서 청크를 설명한 바와 같다).

### 종합 판정
- 축 2 실패, 자원 실패, 또는 축 1 `NOT_PROTECTED` 발생 시: `NOT_PROTECTED`.
- 등록 세트 미완료 시: `INCOMPLETE`.
- 축 1 `PROTECTED` 달성 시 (축 2 및 자원 요건 충족): `PROTECTED`.
- 그 외의 경우: `NOT_ESTABLISHED`.

### 기술 통계
- 판정 없이 다음 기술 통계를 산출한다:
  - C2DR−C2D 및 C2D−C1 차이 (Hodges-Lehmann 추정치 및 신뢰구간).
  - `C2D` 및 `C2DR` 블록의 수집 지연.
  - 윈도우당 대사기 청크 수 및 바퀴 수.

## 5. 표본 크기
- 12세트 `[제안값]`로 설정한다. 이전 계획(6개 순서 각 2회, 2개 세션)과 동일하다.
- 이전 C2D−C1 실측은 12세트에서 p50 HL +0.104 ms [−0.002, 0.191] 구간을 확보하였다.

## 6. 동결 전 작업
- 원천 전용 모드 및 해당 기록 단위(청크 수, 문장 수) 구현: `eidos-cdc reconcile-source`(`src/cdc/reconcile_source.go`)로 구현을 완료했다.
- `protect_env.py`에 대사기 계정 추가: `eidos_reconcile` 계정을 추가하여 완료했다.
- `dbz_protect.py`(C2DR을 포함한 스케줄, 수집기 시작과 대사기 연계) 및 `analyze_dbz.py`(또는 신규 분석 파일) 확장; 3개 조건을 모두 포함하는 단축 스모크 블록 시험 (미등록): `dbz_protect.py` 자체는 동결된 Debezium 비교에 속하므로 변경하지 않고, `reconcile_protect.py`, `analyze_reconcile.py`, 캠페인 스크립트 `reconcile_campaign.py`를 작성하여 완료했다.
  - 단축 스모크 블록 (미등록, 2026-11-11): C1, C2D, C2DR 모두 유효, 불일치 토큰 0건이다. 40초의 단축 윈도우는 1바퀴보다 짧으므로 단축 모드에서는 바퀴 요건을 충족할 수 없다.
  - 전체 길이 셰이크다운 (미등록, 2026-11-11, 사전 점검 통과): C1, C2D, C2DR 모두 유효하다. C2DR에서 대사기는 윈도우 내 2,579개 청크를 읽었고, 윈도우 내에서 12바퀴를 완료했으며(각 약 47초), 재시도나 스톨이 없었고, 문장 점검을 통과했다(21,787개 문장). 이 1회의 셰이크다운은 판정이 아니다.
  - 첫 단축 스모크 시도는 부하 발생기의 마커 포트 57070이 Windows 제외 포트 범위(57027–57126)에 포함되어 C1 블록에서 중단되었다. 소유자가 winnat을 재시작했으며, 캠페인 스크립트는 실행 전 및 매 세션 전에 이 범위를 점검한다.
- 실행 일시에 대한 소유자 결정 (호스트 무인 실행 환경 확보, 2개 세션에 걸쳐 약 9.4시간): 미결 상태로 남아 있다.

## 7. 산출물
- 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/protect/reconcile-main/`
- 분석 결과: `experiments/protect/results/reconcile-main/analysis.json`
- 결과 보고서: `docs/PROTECTION-RECONCILE-RESULT-PG-<date>.md`
- 동결 기록: `experiments/protect/freeze-reconcile-PG.json`
- 캠페인 스크립트: `experiments/protect/reconcile_campaign.py` (컨테이너 정리, 마커 포트 확인, C2DR 셰이크다운 진입 점검, 동결, 세션 0·1, 분석)
