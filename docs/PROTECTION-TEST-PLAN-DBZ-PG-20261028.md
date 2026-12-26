# 원천 보호 쌍대 비교 계획: Debezium Engine 수집기 — PostgreSQL (2026-10-28)

## 0. 문서 성격
- 계획서 `docs/CDC-DEBEZIUM-COMPARISON-PLAN-20261027.md` §6에서 예고된 단기 쌍대 비교 계획이다.
- 수직 기능의 PostgreSQL 수집기로 Debezium Engine이 채택된 후(`docs/DECISION-CDC-PG-ADAPTER-20261028.md`), 그 원천 보호를 v3.5 방법으로 측정한다.
- 동결된 v3.5 하네스와 판정 규칙(`docs/PROTECTION-TEST-PLAN-v3.5-PG-20261024.md`, 결과 `docs/PROTECTION-MAIN-RESULT-PG-20261027.md`: 전체 `PROTECTED`, C2−C1 쓰기 지연시간 p50 +0.269 ms [0.194, 0.328], p99 +2.263 ms [1.199, 3.165])을 재사용한다.
- 본 계획의 판정 규칙은 등록 실행 전에 확정된다.
- 일정과 바이너리는 첫 등록 세션 전에 `experiments/protect/freeze-dbz-PG.json`에 동결된다.
- 코드: `experiments/protect/dbz_protect.py`(일정, 수집기 시작, 러너), `experiments/protect/analyze_dbz.py`(v3.5 분석 함수를 사용한 판정).

## 1. 질문과 주장 범위
- 질문: Debezium Engine 수집기는 논리적 WAL이 설정된 원천에 추가되었을 때, Go 수집기가 수행했던 것처럼 원천의 쓰기 지연시간을 v3.5 마진 이내로 유지하는가?
- 등록(확증) 비교: 프라이머리에서 400 tx/s 부하의 C2D−C1.
- 기술적 비교(판정 없음):
  - C2−C1: Go 수집기, v3.5 결과와 병치.
  - C2D−C2: Debezium 수집기 대 Go 수집기.
- 주장 범위:
  - 소유자의 통제된 랩톱 호스트 1대
  - 합성 v3.5 부하
  - PostgreSQL 16
  - 프라이머리 노드
  - 400 tx/s
- 스탠바이 경로(v3.5 C3) 및 200/s 수준은 본 비교 범위 밖이다.

## 2. 환경
- 변경 없는 v3.5 원천 보호 환경(`experiments/protect/protect_env.py`):
  - `eidos-prot-pg-primary` (cpuset 2,3, 2 GiB)
  - `eidos-prot-pg-standby` (cpuset 4,5)
  - `eidos-prot-sink` (cpuset 7, tmpfs 2 GB)
  - 부하 발생기 (cpuset 8,9)
  - 샘플러 (cpuset 10)
  - 수집기 컨테이너 `eidos-prot-collector` (cpuset 6, 메모리 1 GiB)
  - 1,000,000행의 원천 테이블 `cdc_src`
  - 감사 테이블 `cdc_audit`
  - 발행 `eidos_pub`
  - 복제 슬롯 `prot`
- C2는 v3.5와 동일하게 Go 수집기 `eidos-cdc capture-pg`를 실행한다.
- C2D는 동일한 수집기 컨테이너 슬롯에서 로컬 이미지 `eclipse-temurin:25-jdk`(JDK 25.0.4.1), JVM 힙 `-Xmx256m`, Debezium 폴링 설정(`max.batch.size` 기본값 2048, `poll.interval.ms`는 §6의 규칙으로 결정), 오프셋 1 s 플러시 주기로 수집기 비교의 Eidos 연결 코드(`experiments/cdc/dbz`, 클래스 `eidos.dbz.Main`)를 갖춘 Debezium Engine 3.7.0.Final을 실행한다.
- C2D는 Go 수집기와 동일한 싱크 테이블(`sink_rows`, `sink_audit`, `sink_txns`, `sink_cursor`, `sink_coverage`)에 기록하므로, v3.5 싱크 초기화가 변경 없이 적용된다.
- 연결 코드는 Go 수집기 형식(감사 토큰당 1행: 토큰, 싱크 커밋의 `CLOCK_MONOTONIC` ns)으로 수집 지연 로그 `EIDOS_CDC_LAGLOG`를 기록하므로, v3.5 지연 검사가 적용된다.
- `src/intake-pg`를 사용하지 않는 이유:
  - 스모크 시험에서 1,000,000행의 초기 동기화가 2 GB 싱크 tmpfs를 채웠다(싱크에 변경 이력과 스냅샷 테이블을 유지하기 때문이다).
  - 원천은 두 연결 코드 모두에서 동일한 Debezium Engine 동작(복제 연결, 스냅샷 읽기, 메타데이터 쿼리)을 관찰한다.
  - 비교 연결 코드는 v3.5 싱크를 변경 없이 유지한다.
- 호스트:
  - 소유자의 통제된 랩톱 호스트이다.
  - 각 세션 전에 v3.5 사전 점검(`experiments/protect/preflight.py`)을 통과해야 한다.
  - 호스트의 다른 컨테이너는 등록 세션을 위해 중지되고 이후 재시작된다.

## 3. 조건과 배치
- 조건 표:

| 조건 | 설명 |
| :--- | :--- |
| C1 | `wal_level=logical`, 수집기 없음 |
| C2 | 프라이머리의 Go 수집기 (v3.5 C2) |
| C2D | 프라이머리의 Debezium 수집기 |

- 블록 절차: v3.5 §3.2가 변경 없이 적용된다(`main_test.run_block`):
  - 수집기를 중지하고 복제 슬롯을 삭제한다.
  - 초기화: 싱크 비우기, `cdc_audit` 비우기, `VACUUM (ANALYZE) cdc_src`, `CHECKPOINT`.
  - 조건 진입: C2 및 C2D의 경우 초기 동기화를 포함하여 수집기가 스트리밍한다.
  - 웜업: 최소 240 s, 최대 900 s 동안 진행하며, 최근 1분간 복제 슬롯 지연이 최대 16 MiB 이하로 유지될 때까지 수행한다.
  - 측정 창: 600 s.
  - 부하를 중지한다.
  - 원천 `cdc_audit` 토큰과 싱크 `sink_audit`을 대사한다.
- C2D 블록의 동작:
  - main_test의 C2 경로에서 수집기 시작 부분만 교체하여 실행한다.
  - 레코드에는 C2D(`collector`: `debezium`)로 표기된다.
  - 모든 v3.5 유효성 및 축 2 검사가 변경 없이 적용된다.
- 배치:
  - 400 tx/s에서 12 세트를 실행한다.
  - 각 세트는 C1, C2, C2D를 하나의 순서로 실행한다.
  - 6가지 순서가 각각 2회씩 나타난다.
  - 세트는 시드가 지정된 무작위 순서로 배치된다.
  - 모든 블록은 자체 부하 시드를 갖는다.
  - 재시작 쌍, 이벤트, 임베디드 A/A 쌍은 없다.
- 세션:
  - 최대 480분이다.
  - 세트당 약 47분이 소요되므로 세션 0은 10 세트, 세션 1은 2 세트로 구성된다.
  - 무효 블록, 교체 시도(단위 및 세션당 최대 3회), 무효 세션(무효 비율 0.25 초과)에 대한 v3.5 규칙이 적용된다.

## 4. 지표와 판정

모든 규칙은 `docs/PROTECTION-TEST-PLAN-v3.5-PG-20261024.md` §5-§6의 v3.5 규칙을 적용하며, v3.5 함수로 계산한다.

### 축 1: 등록된 비교 C2D−C1
세트당 블록 값의 차이로 평가한다.
- 쓰기 지연시간 p50 및 p99:
  - 95% 신뢰구간의 Hodges-Lehmann 추정치를 사용한다.
  - 사전 등록된 마진 δ는 쓰기 p50 0.406 ms, p99 6.33 ms이다.
  - 상한이 δ 미만이면 `NON_INFERIOR`, 하한이 δ 초과이면 `NOT_PROTECTED`, 그 외는 `UNKNOWN`으로 판정한다.
  - 6개 미만의 세트는 `UNKNOWN`을 부여한다.
- 오류율 및 250 ms 초과 쓰기 비율인 데드라인 초과율: 실패 전용 판정이며, 허용치는 각각 0.001 %p 및 0.05 %p이다.
- 정지 시간: 단측 부호순위검정(α 0.05)을 적용한다.
- 원천 자원: 모든 시도의 C2D 블록마다 다음 한도를 적용한다.
  - 복제 슬롯의 보존 WAL 최대 1 GiB.
  - 프라이머리 WAL 디렉터리 최대 1.5 GiB.
  - 여유 디스크 최소 20 GB.
- 축 1 판정: 두 쓰기 지연시간 판정이 모두 `NON_INFERIOR`이고 실패 전용 판정, 정지 시간 검정, 자원 한도 중 실패가 모두 없으면 `PROTECTED`로 판정한다.

### 축 2: 수집 유지
모든 유효한 C2D 블록에 대해 평가한다.
- 수집기 종료 시 생존, 웜업 수렴, 측정 창 내 수집 지연 p99 최대 1,000 ms.
- 지연 증가 없음: 마지막 1분의 지연 p50이 첫 1분의 p50 대비 최대 2배(하한 1 ms).
- `capture_started` 로그 기록 확인.
- 원천과 싱크 간 대사에서 불일치 토큰 0건.
- 수집 시작 후 GAP 또는 재동기화 없음, OOM 없음.
- 확정 사실(수집기 정지, OOM, GAP 또는 재동기화, 다른 확정 사실과 동반된 대사 불일치 토큰)은 무효 블록에서도 집계한다.

### 종합 판정
- 축 2 실패, 자원 한도 실패, 또는 축 1이 `NOT_PROTECTED`이면 `NOT_PROTECTED`로 판정한다.
- 등록된 세트가 완료되지 않은 상태이면 `INCOMPLETE`로 판정한다.
- 축 1이 `PROTECTED`이면 `PROTECTED`로 판정한다.
- 그 외는 `NOT_ESTABLISHED`로 판정한다.

### 기술 통계 및 A/A 게이트
- 판정 없는 기술 통계: C2−C1 및 C2D−C2(동일 추정치 및 구간), C2 및 C2D 블록의 수집 지연 p50/p99, 블록당 Debezium 시작 시간.
- A/A 게이트: 임베디드 A/A 쌍은 없다. 동일 호스트, 컨테이너, 블록 절차의 잡음은 v3.5 게이트(PASS: p50 +0.080 ms [−0.091, 0.251], p99 −0.908 ms [−2.667, 1.826])로 측정되었다.

## 5. 표본 크기

- 표본 크기는 12 세트[제안값]이며, 세트당 각 조건을 1회씩 수행한다.
- v3.5에서는 20 세트에서 C2−C1 p50 [0.194, 0.328]에 도달하였다.
- 12 세트는 6개 순서를 각각 2회씩 균형 있게 배치하며 두 세션에 부합한다.

## 6. 사전 확인과 설정 결정

스모크 시험 (단축 모드: 30초 웜업, 40초 측정 창, 미등록, 호스트 유효성은 판정하지 않음):
- 연결 코드 `src/intake-pg`에서는 2 GB 싱크 tmpfs가 가득 차(`No space left on device`) 초기 동기화 중 C2D 블록이 중단되었다.
- 해당 결과는 `dbz-smoke1-intake-sink-full`로 보존되었다.
- 연결 코드 `experiments/cdc/dbz`에서는 세 조건이 모두 실행되었다.
- Debezium은 1개 코어에서 1,000,000개 행의 초기 동기화를 마치고 시작 43-55초 후 스트리밍을 수행했다.
- C2D 블록에서는 20,809개의 원천 토큰이 모두 싱크에 도달하여 대사를 완료했다.
- 수집 지연 로그는 완전했고, `capture_started`는 1회 기록되었으며 GAP은 없었다.
- 이 블록에서 실패한 검사는 호스트 유효성 검사뿐이었다.

바쁜 호스트에서의 미등록 블록 시험 결과:
- 다른 작업이 평균 2.3 코어를 쓰는 바쁜 호스트에서 정규 길이의 미등록 블록을 수행했다.
- C2D 수집 지연은 p50 1.35초, p99 2.88초였으며, 10분 측정 창 동안 증가하지 않고 안정적이었다.
- 뒤이어 실행된 Go 수집기 블록은 다른 작업이 평균 6.8 코어를 쓰는 상태에서 수행되어 사용할 수 없다.
- 동일한 바쁜 호스트에서 `poll.interval.ms`를 100으로 설정한 단축 블록의 수집 지연은 p50 224 ms, p99 807 ms였다.

동결 전 등록되는 설정 결정 규칙:
- 다른 컨테이너를 중지한 상태에서, 캠페인은 v3.5 사전 점검 하에 Debezium의 `poll.interval.ms` 기본값(500 ms)으로 정규 길이의 C2D 블록을 먼저 실행한다.
- 첫 번째 유효한 블록을 기준으로 판정한다.
- 수집 지연 p99가 최대 1,000 ms이면 기본값을 유지하고, 그렇지 않으면 `poll.interval.ms`를 100 ms로 설정한다.
- 최대 3회 시도하며, 유효한 블록이 없으면 캠페인은 동결 전에 중단된다.
- 선택된 값은 `experiments/protect/freeze-dbz-PG.json`에 기록된다.
- 이 값은 등록된 세션의 모든 C2D 블록에 사용된다.
- §4의 보호 규칙은 이 설정에 따라 변경되지 않는다.

## 7. 실행과 산출물

- 총 실행 시간은 두 세션에 걸쳐 약 9.4시간이다.
- 하네스 명령은 다음과 같다.
  - 동결 시: `python dbz_protect.py schedule <seed> <schedule.json>`
  - 세션별 실행: `python dbz_protect.py run <schedule.json> <session> <run-dir>`
    - v3.5 사전 점검을 먼저 수행하며, 등록된 실행에 대한 단축 모드 및 사전 점검 생략은 거부된다.
  - 두 세션 종료 후 분석: `python analyze_dbz.py <analysis.json> <schedule.json> <run-dir>`
- 산출물 경로:
  - 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/protect/dbz-main/`
  - 분석 결과: `experiments/protect/results/dbz-main/analysis.json`
  - 결과 보고서: `docs/PROTECTION-DBZ-RESULT-PG-<date>.md`

## 8. 소유자 결정 (2026-10-28)

무인 실행 환경:
- 등록된 실행은 소유자 부재 중에 무인으로 진행된다.
- 실행 중에는 컴퓨터를 사용하지 않는다.
- 실행을 위해 실행 중인 다른 모든 컨테이너(다른 프로젝트의 컨테이너 및 다른 Eidos 시험 컨테이너)를 중지하고 종료 시 다시 시작한다.

하네스 동작 및 기록:
- 하네스인 `experiments/protect/dbz_campaign.py`가 컨테이너 제어를 수행한다.
- 하네스가 사전 점검, 동결, 세션 0 및 1, 분석을 실행한다.
- 모든 실행 단계는 `campaign.jsonl`에 기록된다.

설정 결정 및 재시도 규칙:
- Debezium의 `poll.interval.ms`는 §6의 규칙에 따라 선택된다.
- 사전 점검 실패 시 10분 대기 후 재시도하며, 세션 호출당 최대 6회까지 재시도한다.
- 480분에서 중단된 세션은 종료될 때까지 다시 호출된다.
