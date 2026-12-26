# 원천 읽기 허가와 예산 — PostgreSQL (2026-11-12)

## 0. 문서 성격
- `docs/DIRECTION-CORE-CLAIMS-20261112.md`의 2단계(약속 2와 약속 3) 구현 문서다.
- 노트북 클러스터(MES 원천의 PostgreSQL 16 프라이머리, 스탠바이 미사용, writer 정지 상태)에서 수행한 등록 외 단기 확인 결과다.
- 원천 지연시간에 대한 판정은 포함하지 않는다.
- 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vslice/v2-budget-2/`에 있고, 요약은 `experiments/vslice/results/v2-source-budget.json`에 있으며, 하네스는 `experiments/vslice/v2_source_budget.py`다.

## 1. 요약
- 원천 읽기는 단일 임대 기반의 허가 구조와 초당 행 수 예산으로 제어된다.
- 제어기의 `/source-permit` 엔드포인트는 원천당 하나의 임대만 유지하며, 대사기와 수집기 스냅샷 간 경합을 조정한다.
- 예산 설정이 없으면 실행이 거부되며, 측정 목적에 한해 `EIDOS_ALLOW_UNBUDGETED=1` 설정으로 무예산 실행을 허용한다.
- 수집기 스냅샷은 단일 원천 트랜잭션 내에서 예산 속도로 진행되며, 인출 크기와 큐 크기로 선행 읽기 범위를 제한한다.
- 하네스 확인 시험에서 원천의 10초 최고 전송 속도는 예산의 1.07배 이내로 유지되었으며 모든 검증 항목을 통과했다.

## 2. 계약

### 2.1 허가
- 제어기(`src/internal/control/source_permit.go`, HTTP 엔드포인트 `/source-permit` 및 `/source-permit/release`)는 원천당 하나의 임대만 관리한다.
- 대량 읽기 주체는 보유자 이름과 `kind`(`reconcile` 또는 `snapshot`)를 명시하여 허가를 요청한다.
- 제어기는 허가 여부, 부여된 예산(행/초), 사유, 임대 시간(10초), 정보 제공용 Governor 원천 모드를 반환한다.
- 10초 내에 갱신되지 않은 임대는 자동으로 만료되므로 보유자가 비정상 종료되더라도 원천 점유가 해제된다.
- 거부 사유에는 `BUDGET_NOT_SET`(`EIDOS_SOURCE_BUDGET` 미설정), 제어기 장애나 감사 저널 복구 중(`CONTROLLER_FAILED`, `CONTROLLER_RECONCILING`), 타 보유자의 임대 점유(`SOURCE_READ_BUSY`)가 포함된다.
- `kind`가 `reconcile`인 경우 수집 판정(지연, `GAP`, 잔여 WAL 경고, 지연된 수집 지표) 및 `SOURCE_DOWN` 발생 시에도 거부되며, 스트리밍이 아닐 때는 지표가 오래된 경우 거부된다.
- `kind`가 `snapshot`인 경우 새로운 수집 지표가 보고한 `SOURCE_DOWN` 상태에서만 거부된다. 초기 동기화나 재동기화는 `GAP`이나 누락된 슬롯을 해소하는 작업이므로 수집 판정 결과로 거부하지 않는다.
- Governor의 1초 p99 모드는 허가 판정에 관여하지 않으며 참고 정보로만 제공된다(`docs/GOVERNOR-REPLAY-NOTE-PG-20261112.md`). 재생과 그림자 모드로 검증된 차단기로만 활용될 계획이다.
- 허가 부여와 거부는 변경 시점에만 제어기 감사 저널에 기록되며 갱신과 반복 거부는 기록되지 않는다.

### 2.2 예산
- 제어기 예산으로 `EIDOS_SOURCE_BUDGET`(행/초) 설정이 필수이며, 미설정 시 모든 허가 요청이 거부된다.
- 대사기는 `EIDOS_CONTROL_URL`이 없으면 `EIDOS_RECONCILE_RATE`를 필수 예산으로 사용한다. 제어기 연결 시에는 부여된 예산이 적용되며 `EIDOS_RECONCILE_RATE`가 설정되어 있으면 그 값으로 상한이 제한된다. 둘 다 없으면 대사기는 `BUDGET_NOT_SET`으로 시작을 거부한다.
- 수집기는 설정 파일에 `source_read_rate`(행/초)가 필요하며, 제어기 연결 시 부여된 예산이 적용되되 로컬 설정값 이하로 제한된다. 둘 다 없으면 슬롯 연결 전 종료 코드 2(`BUDGET_NOT_SET`)로 시작을 거부한다.
- 시험 목적의 측정에 한해 `EIDOS_ALLOW_UNBUDGETED=1`로 예산 없는 실행을 허용하며, 보호 계획 main에서 등록된 설정을 재현하기 위해 사용된다.

### 2.3 대사기
- 대사기(`src/cdc/reconcile_permit.go`)는 각 읽기 수행 전 계산 모드를 확인하던 `governorMode()`(제거됨) 대신 `kind=reconcile` 허가를 보유해야 한다.
- 부여된 예산 속도는 `pacedSource`에 적용된다.
- 제어기 연결 불가 상태는 `CONTROLLER_UNREACHABLE` 거부로 처리된다.

### 2.4 수집기 스냅샷
- 수집기(`src/intake-pg/.../SourceBudget.java`, `Main.java`)는 초기 동기화, 재동기화, 승인 변경 스냅샷 실행 전 원천 트랜잭션이 시작되지 않은 상태에서 `kind=snapshot` 허가를 대기한다.
- 별도 스레드가 스냅샷의 마지막 행을 읽을 때까지 2초마다 임대를 갱신한다.
- 스냅샷의 각 행은 핸들러가 다음 행을 가져오기 전에 예산 속도에 따라 차감되며, Debezium 내부 큐가 차면 스냅샷 커서의 읽기 문장 실행이 멈춘다.
- 예산에 앞선 선행 읽기는 `snapshot.fetch.size` 1,000, `max.batch.size` 500, `max.queue.size` 2,000 기본값으로 제한된다.
- 유휴 시간은 최대 50밀리초까지만 적립되어 늦게 깨어난 sleep을 흡수하며 급격한 읽기 집중에는 사용되지 않는다.
- 수집기는 5초마다 읽은 행 수와 속도를 담은 `snapshot_progress`를 보고한다.
- 스냅샷 진행 중 거부가 발생하면 최대 `EIDOS_SNAPSHOT_HOLD_S`(기본값 60초) 동안 대기한 뒤 종료 코드 75로 수집기를 중단하여 원천 트랜잭션을 끝내며, 감독 프로세스가 스냅샷을 처음부터 다시 실행한다.
- 하네스 기본 설정 파일(`src/intake-pg/mes.properties`)은 `source_read_rate=20000`을 정의하고, 하네스 제어기는 기본값으로 `EIDOS_SOURCE_BUDGET=20000`을 설정한다.

## 3. 맞교환
- 예산이 적용된 스냅샷은 단일 원천 트랜잭션을 더 오래 유지한다(행 수 / 예산 속도). 확인 시험에서 1,245,474행 기준 무예산 시 73초, 10,000 행/초 예산 시 163초가 소요되었다. 트랜잭션이 활성 상태인 동안 원천의 `vacuum`은 해당 트랜잭션이 계속 조회할 수 있는 행(`xmin`)을 정리하지 못한다.
- 짧은 트랜잭션으로 분할된 증분 스냅샷(Debezium incremental snapshot)은 PostgreSQL 원천에 신호 테이블 쓰기가 필요하다. 이는 수집기 계정이 읽기 전용이어야 한다는 최소 권한 원칙에 위배되므로 채택하지 않았다.
- 단일 임대 구조이므로 실행 중인 스냅샷은 대사기를 대기시키며, 그 반대의 경우도 대기시킨다.

## 4. 확인 결과
| 케이스 | 예산 행/초 | 읽기 시간 s | 평균 행/초 | 원천 10초 최고 행/초 | 수집기 5초 최고 행/초 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| U 예산 없음 (`EIDOS_ALLOW_UNBUDGETED=1`) | - | 73.0 | 17,051 | 44,213 | 42,793 |
| L 로컬 예산 | 10,000 | 162.5 | 7,663 | 10,610 (1.061×) | 10,026 |
| C 제어기 예산 (로컬 20,000) | 8,000 | 192.2 | 6,480 | 8,551 (1.069×) | 8,044 |

- 2026-11-12에 3개 테이블(lot, inspection, defect) 총 1,245,474행을 대상으로 writer가 정지된 환경에서 케이스당 1회 실행했다.
- 허가 획득부터 해제까지의 읽기 시간 범위 동안 원천 프라이머리 컨테이너의 전송 바이트 수를 2초 간격으로 표본 수집하고 해당 범위의 행당 바이트 수(84.1)로 환산하여 10초 최고 속도를 산출했다.
- `pg_stat_user_tables`는 스냅샷이 단일 트랜잭션이라 종료 시점에만 통계가 보고되므로 활용할 수 없었다(첫 시도에서 확인되어 제외되었다).
- 핸들러 측 속도는 `snapshot_progress`로 측정했다.
- N 케이스: 예산과 제어기가 모두 없으면 `BUDGET_NOT_SET`과 함께 종료 코드 2로 종료되며 복제 슬롯도 생성하지 않았다.
- C 케이스: 타 보유자가 20초간 임대를 갱신한 후 만료되도록 두었을 때, 수집기는 `SOURCE_READ_BUSY`를 보고하며 28.7초(점유 20초 + 만료 대기 10초) 동안 대기했다. 대기 중 원천은 1,642바이트만 전송하여 스냅샷 읽기가 없었음을 보여 준다. 이후 제어기와 로컬 중 낮은 값인 8,000 행/초를 부여받아 작업을 완료하고 임대를 해제했다.
- 하네스의 4개 확인 항목(예산의 1.1배 이내 최고 속도, 읽기 없는 대기, 부여된 속도 준수, 슬롯 없는 거부)을 모두 통과했다.
- 원천 측 10초 최고 속도는 예산을 약 6–7% 초과했으나 핸들러 측은 예산을 유지했다. 차이는 Debezium의 선행 읽기(인출 크기 및 큐 크기로 제한)와 평균 행당 바이트 수 환산 오차에서 비롯된다.
- 평균 속도가 예산보다 낮은 이유는 테이블별 시작 지연과 종료 시 싱크 커밋 처리 때문이다.

## 5. 변경 파일
- `src/internal/control/source_permit.go`, `source_permit_test.go`: 허가 계약 구현 및 단위 시험.
- `src/internal/control/control.go`: 예산 및 임대 필드 추가.
- `src/control_integration.go`: `EIDOS_SOURCE_BUDGET` 설정 및 두 HTTP 핸들러 추가.
- `src/cdc/reconcile_permit.go`, `reconcile_permit_test.go`: 대사기 게이트 구현 및 단위 시험.
- `src/cdc/reconcile.go`, `reconcile_source.go`, `reconcile_pace.go`, `reconcile_pace_test.go`: 읽기 전 게이트 검사 적용, `governorMode()` 제거, 가변 속도 설정.
- `src/intake-pg/src/main/java/eidos/intake/SourceBudget.java`, `Main.java`: 스냅샷 허가 및 예산 제어, 선행 읽기 한도 설정.
- `src/intake-pg/mes.properties`: 하네스 기본 예산 정의.
- `experiments/vslice/vslice.py`: 하네스 제어기 예산 반영.
- `experiments/protect/reconcile_protect.py`, `protect_env.py`: 보호 계획 main의 명시적 무예산 실행 지정.
- `experiments/vslice/v2_source_budget.py`, `experiments/vslice/results/v2-source-budget.json`: 확인 시험 하네스 및 결과 데이터.

## 6. 한계와 후속 항목
- 케이스당 1회 실행, writer 정지, 단일 호스트 조건에서 수행되어 부하 환경에서의 원천 지연시간 측정은 포함되지 않았다(대표 시나리오를 다루는 4단계에서 진행된다).
- 대사기의 허가 경로는 단위 시험으로 검증되었으며 제어기와 연동된 대사기 실시간 동작은 이번 확인에서 다루지 않았다.
- 행 수 환산은 평균 행당 바이트 수를 가정한 것으로 테이블마다 행 너비가 다른 특성을 반영하지 못한다.
- Pull 경로의 기존 `Credit("source")` 구조는 수정 없이 유지된다.
- 신호가 유실된 승인 변경 스냅샷은 수집기가 재시작되기 전까지 임대를 계속 갱신한다(드문 경우로 확인되었으며 별도 처리하지 않았다).
- 3단계(핵심 약속 확인 묶음)에서 본 확인 시험 결과를 포함하여 처리할 계획이다.
