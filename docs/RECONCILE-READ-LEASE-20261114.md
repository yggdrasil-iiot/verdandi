# 대사기 원천 읽기 리스와 스냅샷 우선 확인 (2026-11-14)

## 0. 문서 성격
본 문서는 Verdandi 프로젝트의 운영 원천 읽기 리스 결함 수정 내역과 제어기 실제 바이너리 점검 결과, 전체 R3 하네스에 도입된 상시 리스 순서 점검 체계 및 PostgreSQL 하네스 정렬 결과를 정리한 기술 보고서다. [결정]

## 1. 배경과 자문 결과
Verdandi는 운영 원천에 대한 읽기 작업이 서로 중첩되지 않음을 보장한다. 단일 공유 제어기가 한 번에 1개의 원천 읽기 리스(TTL 10초)를 발급하며, 수집기의 스냅샷과 대사기가 이를 경합하여 요청한다. 대사기가 리스를 보유 중이어서 거절된 수집기의 스냅샷은 우선권(`SNAPSHOT_WAITING`, PR #50)을 부여받는다. [관측]

PR #53(PostgreSQL 및 Oracle R3 재실행, `docs/R3-RERUN-PG-ORACLE-20261114.md`) 이후 검토자 B와 검토자 A에 자문을 요청했다. 양측 모두 `SNAPSHOT_WAITING` 분기 촉발만을 목적으로 장시간의 전용 엔진 실행을 반복하지 말 것을 권고했다. 대신 다음 4가지 조치를 수행하기로 합의했다 [결정]:
1. 발견된 리스 결함 수정
2. 실제 바이너리를 통한 제어기 직접 확인
3. MySQL 및 Oracle 하네스와 동일하게 PostgreSQL 하네스에서 수집기를 제어기에 연결
4. 모든 R3 하네스에 상시 리스 순서 점검을 배치하고, `SNAPSHOT_WAITING`을 필수 요구 조건 대신 "촉발(fired)" 또는 "불필요(not needed)"로 기록

본 문서는 상기 조치의 구현 및 점검 결과를 종합하여 보고한다. [결정]

## 2. 결함과 수정
- 대상 파일: `src/cdc/reconcile_pace.go`, `src/cdc/reconcile.go`, `src/cdc/reconcile_source.go`

수정 전 상태 [관측]:
- 대사기는 청크 루프 최상단(`reconcile.go`, `cfg.permit`)에서 청크당 1회 리스를 요청했다.
- 이후 예산 페이스 대기(`pacedSource.read` 내부), 청크 읽기, 싱크 대기(`waitApplied`, 최대 `VERDANDI_RECONCILE_WAIT_S` = 60초), 판정, 그리고 키가 불일치할 경우 해당 키들에 대한 재확인 읽기 순서로 처리되었다.
- 이 과정에서 키 재확인 읽기는 리스를 재요청하지 않고 그대로 실행되었다.

영향 및 문제점 [관측] (코드 분석 기준; 실행 중 실제 중첩은 관측되지 않음):
- 싱크 대기 시간이 10초 리스 유효 기간을 초과할 경우(R3 재실행 중 Oracle quiet 대기가 11.1초에 도달함) 재확인 읽기가 만료된 리스 상태에서 실행될 수 있었으며, 수집기의 스냅샷이 리스를 획득한 상태와 겹칠 위험이 존재했다.
- 마찬가지로 10초를 초과하는 페이스 대기(예: 200행/s 미만에서 2,000행 청크 처리) 발생 시 만료된 리스 상태에서 청크 읽기가 시작될 수 있었다.
- 싱크가 단일 원천 위치가 아닌 건너뛰기 경로(미해결 GAP 또는 승인 따라잡기)에서는 5초마다 permit을 거치며 루프를 돌아 실제 읽기 없이 리스를 점유 유지했다.

수정 후 상태 [관측]:
- permit 획득 로직을 `pacedSource.read` 내부로 이동하여 예산 대기를 마친 직후, 그리고 모든 원천 읽기(청크 읽기, 재시도, 재확인 읽기, 원천 전용 모드 일체) 직전에 리스를 요청하도록 변경했다.
- 청크당 1회씩 호출하던 기존 최상단 로직은 제거했다.
- 읽기 작업 자체는 문장 실행 시간 초과(`VERDANDI_RECONCILE_TIMEOUT_MS`, 기본값 2,000ms)로 제한되므로 10초 리스보다 충분히 짧은 시간 내에 완료된다.
- permit 대기 시간은 페이스 시간에 포함되도록 산정되어 `read_ms`는 원천 고유의 지연 지표로 순수하게 유지된다.

단위 점검 및 바이너리 재빌드 [관측]:
- 단위 점검 `TestPacedPermitAfterBudgetWait` 작성: 100행/s, 2,000행 청크 처리 후 2개 키 재확인 조건에서 읽기당 1회 permit을 획득하며, 두 번째 permit이 20초 예산 대기 이후에 요청됨을 확인했다.
- `src/cdc` 및 `src/internal/control` 패키지에 대해 `go vet` 및 `go test` 통과를 확인했다.
- 대사기 바이너리를 `D:/vs/obin/verdandi-cdc.exe`로 재빌드했다(기존 바이너리는 `verdandi-cdc.pre-lease.exe`로 보관).

## 3. 제어기 실제 바이너리 확인
- 점검 스크립트: `experiments/vslice/v1_permit_priority.py`
- 결과 파일: `experiments/vslice/results/v1-permit-priority.json`

점검 방식 [관측]:
- `verdandi-fanout` 바이너리를 제어기 전용(`control-only`) 모드로 실행하고, 실제 시간에 기반하여 HTTP `/source-permit`을 호출하는 2개의 스크립트 점유자를 구동했다.
- 대사기 역할: 매 0.5초 "청크" 직전에 연속 요청(MySQL 기아 발생 패턴)하며, 거절 시 1초에 1회씩 재요청한다.
- 스냅샷 역할: 대기 중에는 1초에 1회 요청하고, 리스 획득 후에는 2초마다 갱신하며 완료 시 명시적으로 반환한다(`SourceBudget.java` 동작 방식 준용).

점검 시나리오 [관측]:
- S1 우선권: 스냅샷이 리스를 8초간 점유.
- S2 요청 포기: 스냅샷이 1회 요청 후 즉시 이탈.
- S3 연속 반복: 3개의 스냅샷이 각각 4초씩 연속으로 리스를 점유.

점검 규칙 [관측]:
1. 스냅샷은 최초 요청 후 3초 이내에 승인되어야 함.
2. 대사기는 최소 1회 이상 `SNAPSHOT_WAITING`으로 거절되어야 함 (S1, S2).
3. 특정 점유자가 만료되지 않고 반환/취소되지 않은 리스를 보유하는 동안 다른 점유자에게 승인이 발급되지 않아야 함 (중첩 방지).
4. 대사기는 마지막 반환 후 2초 이내(S1, S3), 또는 포기된 요청 후 윈도우 + 2.5초 이내(S2)에 다시 승인을 받아야 함.

결과 [관측]:
2회 연속 실행(`permit-priority-1`, `permit-priority-2`)에서 11개 세부 점검 항목을 모두 통과했다.
- S1: 스냅샷 대기 시간 1.003초 / 1.004초, 반환 후 대사기 재개 0.038초 / 0.093초.
- S2: 포기된 요청 후 대사기 재개 3.036초 / 3.104초 (`SNAPSHOT_WAITING` 3회 거절, 3초 윈도우 일치).
- S3: 첫 번째 스냅샷 대기 시간 1.054초 / 1.017초, 후속 스냅샷들은 이전 반환 직후 즉시 리스를 승인받음, 마지막 반환 후 대사기 재개 0.064초 / 0.005초. 읽기 중첩 없음.
- S3 결과는 설계 의도대로 연속적인 스냅샷이 실행되는 동안 전체 기간에 걸쳐 대사기를 배제하고, 마지막 스냅샷 종료 후 대사기가 정상 재개됨을 보여준다 [관측].

| 사례 | 점검 | 실행 1 | 실행 2 |
| :--- | :--- | :--- | :--- |
| S1 (우선권) | 스냅샷 우선 승인 및 대사기 복귀 | 통과 (대기 1.003초, 복귀 0.038초) | 통과 (대기 1.004초, 복귀 0.093초) |
| S2 (요청 포기) | 3초 윈도우 후 대사기 정상 복귀 | 통과 (거절 3회, 복귀 3.036초) | 통과 (거절 3회, 복귀 3.104초) |
| S3 (연속 반복) | 다중 스냅샷 배제 유지 및 최종 복귀 | 통과 (첫 대기 1.054초, 복귀 0.064초) | 통과 (첫 대기 1.017초, 복귀 0.005초) |

## 4. R3 리스 순서 점검
- 공통 모듈: `experiments/vslice/vslice.py` 내 `permit_order` 구현 (`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_oracle.py`의 R3 단계에 연결) [관측].

점검 기준 (`control/admission.jsonl` 감사 기록 기반) [관측]:
- 스냅샷 기준: 최초 `SOURCE_READ_BUSY` 거절부터 승인 시점까지 타 점유자 승인 없음 (`permit_snapshot_not_passed`).
- 스냅샷 대기 시간 제한: 최대 TTL + 2초 이내 (`permit_snapshot_wait_bounded`).
- 보유 기간 독점: 승인부터 반환 시점까지 타 점유자 승인 없음 (`permit_no_grant_while_held`).
- 정상 복귀: 스냅샷 반환 후 대사기가 다시 승인됨 (`permit_reconciler_resumed`).
- 스냅샷 확인: 최소 1회 이상의 스냅샷 permit이 확인됨 (`permit_snapshot_seen`).
- 경합 스냅샷 분류: 우선권 분기 촉발("fired", `SNAPSHOT_WAITING`) 또는 리스 자체 만료("lease_lapsed"). 비경합 스냅샷은 "no_contention"으로 분류.

감사 기록 유의사항 [관측]:
- 승인 내역은 점유자 변경 또는 리스 만료 시에만 감사 로그에 기록된다.
- 거절 내역은 거절 사유가 변경될 때에만 기록된다.
- 사유(`reason`) 필드는 모든 점유자가 공유하므로 거절 행 수가 실제 요청 횟수와 일치하지 않는다.

보관된 감사 기록에 대한 사후 적용 결과 [관측]:
- 기아 결함이 발생했던 과거 MySQL 실행(`mysql-reconcile-source-2`): `wait_bounded` 및 `reconciler_resumed` 실패 (3,600초 기아 확인).
- 결함 수정 후 MySQL 실행(`source-3`, `source-4`, `replica-2`): "fired"로 분류, 스냅샷 대기 1.03~1.04초, 5개 점검 항목 모두 통과.
- Oracle 재실행 기록(`oracle-reconcile-r3-1`): "lease_lapsed"로 분류, 대기 1.023초, 5개 점검 항목 모두 통과.
- 과거 PostgreSQL 재실행 기록(`pg-reconcile-r3-1`): 스냅샷 permit 자체가 기록되지 않아 실패(`permit_snapshot_seen` 미충족).

| 실행 | 분류 | snapshot 대기 | 점검 |
| :--- | :--- | :--- | :--- |
| mysql-reconcile-source-2 | 기아 결함 발생 | - | 실패 (`wait_bounded`, `reconciler_resumed` 미충족) |
| mysql-reconcile-source-3, 4 / replica-2 | fired (우선권 촉발) | 1.03~1.04초 | 통과 (5개 항목 모두 충족) |
| oracle-reconcile-r3-1 | lease_lapsed (리스 만료) | 1.023초 | 통과 (5개 항목 모두 충족) |
| pg-reconcile-r3-1 | 스냅샷 허가 요청 없음 | - | 실패 (`permit_snapshot_seen` 미충족) |

## 5. PostgreSQL 하네스 정렬과 실행
- 하네스 정렬 (`experiments/vslice/v1_reconcile.py`) [관측]:
  - MySQL, Oracle 하네스 및 실제 운영 환경과 일치하도록 수집기에 `VERDANDI_CONTROL_URL` 환경변수를 전달했다.
  - 수집기가 기동 시점에 리스 permit을 요청하므로, 제어기를 수집기보다 먼저 기동하도록 실행 순서를 정렬했다.

실행 결과 (`pg-reconcile-r3-2`, 결과 파일 `experiments/vslice/results/v1-reconcile-pg-r3-lease.json`) [관측]:
- R2, R3 단계 수행, 주 노드 대상, 재빌드된 대사기 바이너리 적용, 공유 측정 잠금 하에서 실행했다.
- 기존 9개 항목과 신규 `permit_*` 5개 항목을 합친 전체 14개 점검 항목을 모두 통과했다.
- R3 측정 지표: 요청부터 해제까지 1,465.9초 소요; 1,799,355개 행 스냅샷 완료; 해제 lot 2바퀴, defect 3바퀴, inspection 3바퀴; quiet를 통한 671개 청크 처리; 싱크와 원천 일치 확인(1,799,355 활성 행, 불일치 0), catch-up 86.8초; `cut` 완료(exit 0).

리스 순서 점검 세부 내역 [관측]:
- 초기 스냅샷은 경합 없이 단독 수행되었다(149.7초간 점유).
- R3 스냅샷은 최초 요청 시 `SOURCE_READ_BUSY`로 1회 거절되었으며, 이어진 대사기의 요청이 `SNAPSHOT_WAITING`으로 거절된 후 스냅샷 최초 요청 시점으로부터 1.054초 만에 리스를 승인받았다.
- 스냅샷은 175.1초간 리스를 유지했으며, 점유 중 타 점유자 승인은 없었다. 스냅샷 반환 후 0.283초 만에 대사기가 다시 승인을 획득했다.
- 우선권 분류 결과는 "fired"로 확정되었다.
- 이로써 실제 PostgreSQL 엔진 실행 환경에서 `SNAPSHOT_WAITING` 분기 촉발이 확인되었다 [관측].
- 판단 배경: PostgreSQL에서 대사기의 대기 목표인 `pg_current_wal_insert_lsn()`은 writer가 중지된 유휴 원천에서 전진하지 않으므로, 수집기 없이 영속화된 `quiet_pos`를 통해 청크가 통과하고 대사기가 MySQL과 마찬가지로 리스를 지속 갱신했기 때문으로 판단된다 [추론].

문서 기록 정정 [관측]:
- `docs/R3-RERUN-PG-ORACLE-20261114.md`에 기재되었던 "대사기 55회 거부" 문구는 55회의 요청이 아닌 감사 로그 55개 행(초당 1회 기준 약 109회 요청에 해당)을 의미한 것이었음을 바로잡는다.

## 6. 분기 실행 현황
`SNAPSHOT_WAITING` 우선권 분기 확인 현황은 다음과 같다.

| 확인 경로 | 결과 |
| :--- | :--- |
| MySQL R3 (source-3, source-4, replica-2) | 우선권 분기 정상 촉발 확인 (fired, 3회 실행) [관측] |
| PostgreSQL R3 (pg-reconcile-r3-2) | 우선권 분기 정상 촉발 확인 (fired, 1회 실행) [관측] |
| 제어기 바이너리 확인 (S1, S2) | 우선권 분기 정상 촉발 확인 (fired, 2회 실행) [관측] |
| 단위 점검 (`TestSourcePermitSnapshotBeforeReconciler`, `TestSourcePermitSnapshotPriorityScope`) | 정상 통과 [관측] |
| Oracle R3 (oracle-reconcile-r3-1) | 리스 만료 경로 확인 (lease_lapsed, 순서 점검 정상 통과) [관측] |

Oracle의 경우 대기 목표인 현재 SCN이 항상 전진하므로 대사기가 수집기를 대기하게 되어 리스가 자체 만료되었으며, 리스 순서 점검 항목은 모두 정상 통과했다 [관측/추론].

## 7. 한계와 다음 단계
한계 [관측]:
- [관측] MySQL 및 Oracle R3는 재빌드된 대사기 바이너리와 permit_order를 내장하여 실 엔진 재실행을 완료했으므로(§10 참조), 보관된 감사 로그 기반의 오프라인 확인에 머물렀던 기존 한계는 해소되었다.
- 현재의 순서 점검은 갱신 내역을 기록하지 않는 감사 로그를 분석하므로, 반환 없이 만료되는 리스가 발생할 경우 점유 중 타 점유자 승인처럼 오인될 가능성이 있다(실제 발생한 적은 없음).
- 연속적인 스냅샷이 인입될 경우 설계상 전체 기간 동안 대사기가 배제되며, 대사기 점검은 스냅샷 종료 후에 정상 재개된다.

다음 단계 [결정]:
- Oracle 및 MySQL R3 실행에는 재빌드된 대사기와 신규 순서 점검이 포함된다(§10에서 실행 완료) [관측].
- SQL Server는 필수 엔진이나 아직 R3 하네스가 미구축 상태이므로, 하네스 개발 초기부터 수집기-제어기 연결 및 `permit_order` 점검을 기본 내장하여 구축한다 [결정].
- SQL Server의 대기 목표인 `sys.fn_cdc_get_max_lsn()` 역시 유휴 원천에서 정적 상태를 유지하므로, 해당 엔진에서도 본 우선권 분기 촉발이 필요할 것으로 예상된다 [추론].

## 8. 변경 파일
- `src/cdc/reconcile_pace.go`
- `src/cdc/reconcile.go`
- `src/cdc/reconcile_source.go`
- `src/cdc/reconcile_pace_test.go`
- `experiments/vslice/v1_permit_priority.py` (신규)
- `experiments/vslice/vslice.py` (`permit_order` 추가)
- `experiments/vslice/v1_reconcile.py`
- `experiments/vslice/v1_reconcile_mysql.py`
- `experiments/vslice/v1_reconcile_oracle.py`
- `experiments/vslice/results/v1-permit-priority.json`
- `experiments/vslice/results/v1-reconcile-pg-r3-lease.json` (신규)
- `docs/RECONCILE-READ-LEASE-20261114.md` (신규)
- `docs/R3-RERUN-PG-ORACLE-20261114.md` (55회 감사 행 문구 정정)
- `docs/ENGINE-ENVIRONMENT-NOTES.md` (항목 1개 및 수정 기록 행 1건 추가)

## 9. 검토 반영

- [관측] 외부 검토에서 차단 결함 없이 병합 승인 판정을 받았으나, `src/cdc/reconcile_pace.go`에 대사기가 읽기를 수행하지 않는 동안 리스를 보유하지 않는다고 잘못 서술된 주석이 확인됨. [관측] 비읽기 상태에서는 리스를 새로 갱신하지 않는 것(보유 중인 리스는 TTL 만료 시 소멸하거나 해제됨)이며 기본 2초의 문장 실행 제한 시간이 리스 유효 범위 내에 머무른다는 것은 강제 규격이 아닌 가정에 불과함. [결정] 코드 주석을 수정하여 읽기 미수행 시의 리스 미갱신 처리 방식과 문장 실행 제한 시간 가정 사항을 명확히 반영함.
- [추론] 기존 `permit_order` 점검 방식은 초기 스냅샷만 정상이어도 통과 처리될 수 있는 한계가 존재함. [결정] R3에 해당하는 마지막 스냅샷이 정상 부여 및 해제 완료되었는지 점검하는 `permit_last_snapshot_completed` 항목을 추가함. [관측] 보관된 감사 기록을 재점검한 결과 Oracle `oracle-reconcile-r3-1`, PostgreSQL `pg-reconcile-r3-2`, MySQL `source-3`, `source-4`, `replica-2`는 모두 점검을 통과하였고, 기존 실패 사례였던 MySQL `source-2`는 3개 항목(`permit_last_snapshot_completed`, `permit_snapshot_wait_bounded`, `permit_reconciler_resumed`)에서 실패함을 확인함.
- [관측] `experiments/vslice/v1_permit_priority.py`의 S3 사례 점검이 첫 스냅샷의 대기 시간만 확인하고 있었음. [추론] 후속 스냅샷의 지연이나 해제 누락 여부를 확인하지 않으면 실제 바이너리 제어기 동작을 완전히 보장하기 어려움. [결정] 각 스냅샷의 최초 요청부터 허가까지의 대기 시간을 3초 이내로 한정하고 전체 스냅샷 해제(`snapshots_released`)를 확인하도록 점검을 보강함. [관측] 3차 실행(`permit-priority-3`)에서 13개 점검이 모두 통과함을 확인하였으며, 세부 수치로 S1 대기 1.004초 및 대사기 복귀 0.111초, S2 대사기 복귀 3.026초, S3 대기 1.004초·0.0초·0.0초 및 대사기 복귀 0.168초를 기록함. [결정] 3회 실행 기록을 반영한 `experiments/vslice/results/v1-permit-priority.json`과 `permit_order` 재계산(15개 점검 통과)을 반영한 `v1-reconcile-pg-r3-lease.json` 결과 파일을 갱신함.

## 10. MySQL·Oracle 재실행

재빌드된 대사기 바이너리와 permit_order 점검 항목을 반영하여 측정 잠금 하에 MySQL과 Oracle의 R2 및 R3를 순차적으로 재실행했다.

| 항목 | MySQL | Oracle |
| :--- | :--- | :--- |
| 점검 항목 | 18/18 통과 (기존 12 + permit_order 6) | 17/17 통과 (기존 11 + permit_order 6) |
| R2 소요시간 | 152.7초 | 952.5초 |
| R3 소요시간 | 441.0초 | 1,826.1초 |
| 상태 확인 행 수 | 원본 979,794행 = 싱크 979,794행 (state_equal) | 원본 1,117,733행 = 싱크 1,117,733행 (state_equal) |
| 대사기 청크 및 대기시간 | 352 청크 (전체 cursor 통과, 대기시간 중앙값 0 ms, 최대 2 ms) | 401 청크 (전체 quiet_pos 통과, 대기시간 중앙값 2,828 ms, 최대 13,116 ms) |
| R3 스냅샷 대기 지연시간 | 1.027초 (1회 거절 후 SNAPSHOT_WAITING 수신) | 6.05초 (SNAPSHOT_WAITING 없음) |
| 우선순위 분류 | fired | lease_lapsed |
| 대사기 복귀 시간 | 0.347초 | 0.858초 |

- [관측] MySQL(mysql-reconcile-r3-lease-1)은 PR #50 수정 전 기아 현상이 발생했던 분기가 재빌드된 대사기 바이너리에서 정상 작동하여 SNAPSHOT_WAITING을 거친 후 1.027초의 지연시간 만에 스냅샷을 획득하는 fired 경로로 18개 점검을 모두 통과했고, Oracle(oracle-reconcile-r3-lease-1)은 SCN이 지속 전진하여 수집기를 기다리는 구조적 특성상 리스가 만료되는 lease_lapsed 경로로 6.05초의 지연시간(허용 범위 12초 이내)을 기록하며 17개 점검을 모두 통과했다.
- [추론] Oracle의 청크 대기시간 최대치(13,116 ms)가 10초 리스 유지시간을 초과했음에도 안전한 이유는 PR #54에서 대기 이후 원본 읽기 직전에 리스를 취득하도록 개선했기 때문이며, 실제 엔진 환경에서 PostgreSQL·MySQL(fired)과 Oracle(lease_lapsed) 모두 설계된 리스 순서 제어 분기를 정상 충족함을 확인했다.
- [결정] 이번 재실행으로 MySQL 및 Oracle R3의 점검이 완결되었으므로 추가 코드 수정 없이 결과 파일(experiments/vslice/results/v1-reconcile-mysql-r3-lease.json, v1-reconcile-oracle-r3-lease.json)을 반영하고, 하네스가 아직 없는 SQL Server는 별도 작업에서 제어기 허가(permit) 및 permit_order를 초기부터 포함하여 수집기를 구축한다.

## 11. 후속 반영 (2026-11-14)

- 감사 기록이 갱신을 기록하지 않아 해제 없이 종료된 리스가 점유 중 부여된 것으로 오독될 수 있었던 한계는 감사 형식 2(PR #58)에서 해소되었다. 모든 점유 기간은 RELEASED, REVOKED 또는 EXPIRED로 끝나며, 구분할 수 없는 형식 1 감사 기록은 불확실한 것으로 보고된다(PR #59). [관측]
- 연속된 스냅샷이 전체 진행 기간 동안 대사기를 배제하는 한계는 설계상 유지된다. PR #58에서는 대기 발생마다 신호로 SOURCE_PERMIT_STARVED 행(VERDANDI_RECONCILE_STARVE_S, 기본값 3,600 s)을 추가했다. [관측]
- 리스 적용 범위(스트리밍 미적용): `src/internal/control/source_permit.go`에서 리스는 승인된 원천 테이블에 대한 모든 과중한 읽기(대사기의 청크, 수집기의 초기 동기화, 재동기화 및 승인 변경 스냅샷)에 적용된다. 수집기의 스트리밍 읽기(PostgreSQL WAL 디코딩, MySQL binlog, Oracle LogMiner, SQL Server CDC 변경 테이블 폴링)는 리스를 요청하지 않고 리스 점유자와 함께 실행되도록 설계되었으며, 이들 역시 원천 자원을 사용한다(검토자 A는 특히 LogMiner 및 SQL Server 변경 테이블 읽기를 지적했다). [결정]
- 점유자 이름 미인증: `/source-permit`에 접근할 수 있는 모든 클라이언트는 임의의 점유자 이름으로 리스를 요청하거나 해제할 수 있다. 제어기는 점유자별 맵을 32개 항목으로 제한하며(PR #58), 고유한 점유자 이름을 가진 원천당 단일 제어기를 가정한다(PR #59). [관측]
- 일시 중단된 스냅샷의 트랜잭션 유지: 수집기의 스냅샷이 리스를 상실할 때(거부 또는 갱신이 제때 반환되지 않아 자체 리스 마감시간 경과; PR #59) 핸들러는 행 수신을 중단하지만, 스냅샷의 원천 트랜잭션과 Debezium의 스냅샷 쿼리는 최대 `VERDANDI_SNAPSHOT_HOLD_S`(기본값 60 s) 동안 열린 상태를 유지하며 이후 수집기가 76(`PERMIT_LOST`)으로 종료되고 트랜잭션이 끝난다(`SourceBudget.java`) [관측]. 그동안 제어기가 다른 점유자(예: 대사기)에게 리스를 부여하여 유휴 스냅샷 트랜잭션이 열려 있는 상태에서 대사기가 읽기를 수행할 수 있으며, 해당 트랜잭션이 열려 있는 동안 원천은 참조 가능한 행 버전(vacuum, undo)을 정리할 수 없다(이러한 공백은 PR #58의 EXPIRED 감사 기록 행으로 확인 가능). [추론]
