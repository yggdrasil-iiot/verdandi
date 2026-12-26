# 운영자 재수집 수명 주기: 종료 코드·완료 시점·멈춘 스냅샷 (2026-11-13)

## 0. 문서 성격
- 문서 성격: `docs/ORACLE-RECONCILER-R1-R8-20261113.md` 기록 뒤 계획의 PR1 문서이며, 수집기 내 운영자 재수집의 재시작 및 요청 수명 주기를 다룬다. 검토자 B 및 외부 자문가 2인과 사전 설계 검토를 진행하여 식별된 결함 3건을 해결했다.
- 분류: 등록 외 (unregistered short check)
- 일자: 2026-11-13
- 환경: 원천 `verdandi-prot-oracle`, Oracle AI Database 26ai Free, PDB `FREEPDB1`, TCPS 연결의 `OracleMain` 수집기 (모든 컬럼 승인), 제어기 원천 읽기 예산 20,000 rows/s, 확인용으로 생성 후 삭제된 탐침 테이블 `VERDANDIMES.RESYNC_PROBE` (승인 완료, supplemental logging 활성화, 수집 계정에 SELECT 권한 부여)
- 실행 명령: `python experiments/vslice/v1_resync_lifecycle_oracle.py <out> <bin-dir>   (--stall 60)`
- 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-resync-life-2/` (기록된 실행), `oracle-resync-life-1/` (하네스 결함으로 중단된 이전 실행)
- 요약 파일: `experiments/vslice/results/v1-resync-lifecycle-oracle.json`
- 잠금 및 바이너리: 공유 잠금 `D:/vs/measure.lock`, 바이너리 `D:/vs/obin`

## 1. 요약
- PostgreSQL 수집기 `Main.java`와 Oracle 수집기 `OracleMain.java`가 공유하는 운영자 재수집 경로(`Main.Sink` 포함)에서 사전 설계 검토를 통해 확인된 3가지 결함을 수정했다.
- 제어기의 원천 읽기 허가 거부에 따른 종료 코드를 76(`SourceBudget.PERMIT_LOST`)으로 분리하고, 75(`Main.RESTART`)는 다음 시작 시 처리할 작업(신규 요청 또는 멈춘 스냅샷) 전용으로 한정했다.
- 빈 테이블과 행이 있는 테이블이 함께 포함된 혼합 요청에서 `Sink.resyncEmpty`가 전체 요청을 조기 완료 처리하던 결함을 수정하여, 읽을 테이블이 남은 경우 `approvalResync`의 스냅샷 커밋 시점에만 완료되도록 조정했다.
- 레코드가 전송되지 않는 blocking 스냅샷을 감시하는 별도 스레드 감시자(`Main.snapshotWatchdog`)를 추가하여, `VERDANDI_SNAPSHOT_STALL_S`(기본값 600초) 동안 레코드가 없으면 `snapshot_stalled` 이벤트를 발행하고 종료 코드 75로 재시작하도록 했다.
- `collector-supervise`(`src/collector_supervise.go`)에 재시작 지연 백오프(`restartDelay`)를 도입하여 15분 미만 실행의 연속 재시작 루프를 억제하고, 종료 코드 76은 계수 없이 5초 후 재시작하도록 개선했다.
- Oracle 확인 환경(`v1_resync_lifecycle_oracle.py`)에서 혼합 요청 중 크래시 복구 및 멈춘 스냅샷 재시작을 포함한 13개 검사 항목 모두 통과(`true`)를 확인했다.

## 2. 결함과 수정

### 1. 종료 코드 75의 이중 의미 (허가 상실과 재시작 작업의 혼재)
- 증상: 스트리밍 도중 새 운영자 재수집 요청을 감지하면 수집기는 다음 시작에서 처리하기 위해 종료 코드 75로 종료했다. 그러나 `SourceBudget.charge()` 역시 제어기가 스냅샷 원천 읽기 허가를 `holdSeconds`보다 길게 거부할 때 스냅샷 원천 트랜잭션을 유지하지 않고 닫으면서 동일하게 75로 종료했다. 관리자(supervisor)는 "다음 시작에서 처리할 작업"과 "허가 거부로 인한 지연 재시도"를 구분하지 못하므로, 재시작 루프 방지 로직이 허가 상실까지 재시작 횟수에 합산하는 결함이 있었다.
- 수정: 허가 상실 종료 코드를 76(`SourceBudget.PERMIT_LOST`)으로 변경했다. 종료 코드 75는 `Main.RESTART`로 정의되어 다음 시작에서 가져갈 작업(신규 요청 또는 멈춘 스냅샷)에만 독점적으로 사용된다.

### 2. 혼합 요청의 조기 완료 표시로 인한 크래시 유실
- 증상: 원천에서 일부 요청 테이블은 비어 있고 일부 테이블에는 행이 존재하는 혼합 요청을 처리할 때, `Sink.resyncEmpty`가 빈 테이블의 싱크 행을 tombstone 처리하면서 동일한 커밋에서 전체 요청을 완료로 표시했다. 이는 행이 존재하는 테이블의 blocking 스냅샷이 커밋되기 전에 완료 처리가 이루어진 것이어서, 그 사이에 크래시가 발생하면 행이 있는 테이블에 대한 요청 정보가 유실되었다.
- 수정: `resyncEmpty`는 읽어야 할 요청 테이블이 더 이상 남아있지 않을 때만 요청을 완료 처리하도록 변경했다. 읽을 테이블이 남아있다면 `approvalResync`가 스냅샷의 싱크 커밋 시점에 요청을 완료로 표시한다. 크래시 후 다음 시작에서 요청을 다시 수행하더라도 위치 가드(position guard)가 동작하므로 tombstone 처리를 다시 수행하는 것은 무해하다.

### 3. 레코드를 보내지 않는 blocking 스냅샷의 수집기 점유
- 증상: 시작 시점의 행 확인 후 요청 테이블이 비워지거나, 프로세스 내 신호가 유실되는 경우(작업 시작 5초 후 1회 전송), 스냅샷 레코드가 전혀 도착하지 않았다. 이로 인해 요청이 완료되지 않고 원천 읽기 허가가 계속 유지되며, 스냅샷 대기 중에는 신규 요청 확인이 차단되므로 5초 주기 신규 요청 확인도 꺼진 상태로 수집기가 멈추어 있었다.
- 수정: 신호 전송과 함께 시작되는 별도 스레드 감시자(`Main.snapshotWatchdog`, `Main` 및 `OracleMain` 공용)를 추가했다. 스냅샷이 대기 상태인 동안 `VERDANDI_SNAPSHOT_STALL_S`초(기본값 600초) 동안 스냅샷 레코드가 도착하지 않으면, 수집기는 `snapshot_stalled` 이벤트를 발행하고 종료 코드 75로 종료한다. 요청은 싱크에 여전히 대기 상태로 유지되므로, 다음 시작 시 테이블을 다시 확인하고(빈 테이블은 tombstone 처리) 신호를 새로 보낸다. 기본값 600초는 속도 조절(paced) 스냅샷의 레코드 간격보다 훨씬 크며, 허가 거부 상황은 이미 `holdSeconds` 경과 후 종료 코드 76으로 종료 처리된다.

## 3. collector-supervise 재시작
- 이전 동작: 종료 코드 75 발생 시 수집기를 다시 시작했으며, 실행 지속 시간이 30초 미만인 경우 30초 동안 대기 후 시작했다. 그 외의 종료 코드는 supervisor 자체를 해당 코드로 종료시켰다.
- 변경 동작:
  - 종료 코드 76: `collector_permit_lost` 이벤트를 기록하고, 연속 횟수에 합산하지 않은 채 5초 후 재시작한다.
  - 종료 코드 75: 실행 지속 시간이 15분(`restartQuietRun`, 기본 멈춤 한도 600초보다 길어 멈춘 루프가 정상 합산됨) 미만인 경우 "연속(in a row)" 횟수로 계수하며, 15분 이상 실행되면 0으로 초기화된다.
  - 다음 시작 전 대기 시간은 `restartDelay(k)` 함수를 적용한다. k = 0일 때 0초이며, 이후 30초부터 시작하여 2배씩 증가(30초, 1분, 2분, 4분, 8분)하여 최대 10분까지 늘어난다.
  - 매 재시작 시 `collector_restart_backoff` 이벤트를 발행하고, 연속 5회 도달 시 `collector_restart_loop` 이벤트를 1회 발행한다. supervisor는 스스로 작업을 포기하지 않고 실행을 유지한다.
- 신규 단위 시험: `src/collector_supervise_test.go`에 `TestRestartDelay`를 추가했다. `go test ./...`와 Java 빌드가 통과했다.

## 4. Oracle 확인
신규 확인 하네스 `experiments/vslice/v1_resync_lifecycle_oracle.py`를 사용하여 Oracle 환경에서 동작을 검증했다. 하네스는 `collector-supervise`와 동일하게 종료 코드 75 발생 시 수집기를 다시 시작한다. 13개 검사 항목 모두 `true`, 전체 `passed: true`를 기록했다. 초기 동기화 소요 시간은 88.0초(1,078,071 보존 행)였다.

| 단계 | 내용 | 결과 | 근거 |
| :--- | :--- | :--- | :--- |
| A | 혼합 요청 및 크래시 확인: 행이 있는 `LOT`와 빈 테이블 `RESYNC_PROBE`를 동시 요청. 수집기 종료 코드 75 종료 후 `during_approval_resync` 결함(스냅샷 싱크 커밋 직전 중단, 종료 코드 77)을 주입하여 재시작. | 통과 | 크래시 전 `RESYNC_PROBE`의 `resync_empty` 커밋 및 `approval_applied` 미발생 확인. 크래시 후 대기 요청 1건 정상 유지. 다음 시작 시 `resync_empty` 재실행 및 126,785행 `LOT` 스냅샷 커밋으로 `approval_applied` 발생, 대기 요청 0건 도달. 36.8초 따라잡기 후 원천과 싱크 일치 (1,078,071행, differ 0, missing 0, extra 0). |
| B | 멈춘 스냅샷 확인 (`VERDANDI_SNAPSHOT_STALL_S=60`): `RESYNC_PROBE`에 1행이 있는 상태에서 해당 테이블 재수집 요청. 수집기 종료 코드 75 종료 후 재시작. `resync_requested` 0.3초 후 하네스가 행을 삭제하여 blocking 스냅샷이 빈 테이블을 확인하도록 유도. | 통과 | `resync_snapshot_signaled` 후 레코드 미도착 상태로 60초 경과 시 `snapshot_stalled` 발행(`approval_applied` 없음) 및 종료 코드 75 종료. 다음 시작 시 빈 테이블 감지로 `resync_empty` 수행, 대기 요청 0건 도달. 싱크 행이 tombstone으로 전환(유효 행 0건). 32.0초 따라잡기 후 원천과 싱크 일치. |

전체 실행 과정에서 발생한 종료 코드는 순서대로 `75`, `77` (주입된 결함), `75`, `75` 였으며, 그 외의 다른 비정상 종료는 발생하지 않았다.

## 5. 하네스 결함과 수정
첫 번째 실행(`oracle-resync-life-1`)에서 `RESYNC_PROBE`의 컬럼 승인은 수행했으나, 수집기의 `tables=` 설정 목록에 해당 테이블을 포함하지 않는 하네스 결함이 발생했다. 이로 인해 수집기가 탐침 테이블을 수집 대상에서 제외하여, 단계 A는 `LOT`만으로 실행되어 `resync_empty`가 발생하지 않아 혼합 요청 시험 조건을 만족하지 못했고, 단계 B는 싱크에 탐침 행이 반영되기를 300초 동안 대기하다가 중단되었다. 수집기 설정의 `tables=` 목록에 `RESYNC_PROBE`를 추가하여 결함을 수정했으며, 정상 기록된 실행은 `oracle-resync-life-2`이다.

## 6. 한계
- Oracle 확인 과정에서 종료 코드 75 발생 시의 재시작은 현재 하네스가 직접 수행한다. `collector-supervise`는 현재 PostgreSQL 원천만 구성 가능한 스키마 승인 카탈로그를 기반으로 설정을 생성하므로, 다음 PR에서 엔진 인식 스키마 승인(Oracle, MySQL) 기능이 추가된 후 `collector-supervise`의 백오프 로직을 통해 Oracle 수집기를 직접 구동할 예정이다.
- 백오프 알고리즘과 종료 코드 76 경로는 단위 시험과 코드 검토를 통해 확인되었으며, 실제 확인 실행 중에는 원천 허가 거부 상황이 발생하지 않아 실행 로그로 확인되지는 않았다.
- 멈춘 스냅샷 상황은 행 확인 직후 행을 삭제하는 방식으로 유도되었으며, 동일 경로(레코드 미도착)를 거치는 신호 유실 상황은 직접 재현되지 않았다.
- WAL 트래픽이 없는 원천에서의 PostgreSQL 승인 스냅샷은 다음 스트리밍 메시지를 대기할 수 있다(`requestSnapshot`의 기존 주석 참고). 이제 `VERDANDI_SNAPSHOT_STALL_S` 초과 시 무한정 대기하는 대신 재시작하여 신호를 다시 전송하며, 빈번한 재시작은 `collector-supervise`의 백오프 범위 내에서 제어된다.
- `MySqlMain`은 현재 `resync_request_unsupported`를 보고하고 있으며, 후속 PR에서 지원을 추가할 예정이다.

## 7. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/SourceBudget.java`: `PERMIT_LOST = 76`, 주석
- `src/intake-pg/src/main/java/verdandi/intake/Main.java`: `RESTART = 75`, `snapshotWatchdog`, 남은 읽기 대상 테이블이 없을 때만 `resyncEmpty`가 요청 완료 표시, 승인/재수집 스냅샷 대상 감시 스레드 적용
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: 재수집 스냅샷 대상 감시 스레드 적용, `Main.RESTART`, 클래스 주석 갱신
- `src/collector_supervise.go`: 종료 코드 76 처리, 재시작 백오프 로직(`restartDelay`), 이벤트 발행
- `src/collector_supervise_test.go` (신규): `TestRestartDelay` 단위 시험
- `experiments/vslice/v1_resync_lifecycle_oracle.py` (신규): 재수집 수명 주기 확인 하네스
- `experiments/vslice/results/v1-resync-lifecycle-oracle.json` (신규): 실행 결과 요약
- `docs/RESYNC-LIFECYCLE-20261113.md` (신규): 본 문서
- `docs/ENGINE-ENVIRONMENT-NOTES.md`: 관찰 항목 1건 추가, 하네스 개정 내역 1행 추가
