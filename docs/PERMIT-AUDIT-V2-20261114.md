# 제어기 리스 감사 형식 2 (2026-11-14)

## 0. 문서 성격
- [결정] 검토자 B와 검토자 A는 10개의 개선 후보를 검토했으며, 합의된 첫 단계는 신뢰할 수 있는 리스 증거를 확보하는 것이었다.
- 본 문서는 Verdandi 프로젝트에서 제어기 리스 감사 형식 2의 설계, 확인 결과 및 한계를 기록한다.

## 1. 배경
- [관측] 이전 감사(형식 1)는 GRANTED, RELEASED, DENIED만 기록했다.
- [관측] DENIED는 거부 이유가 변경될 때 모든 점유자가 공유하는 단일 필드에 기록되었으므로, 거부 행이 요청 횟수를 나타내지 못했다(PR #53 문서에서 "55"를 약 109회의 요청으로 정정해야 했다).
- [추론] 만료된 리스가 감사 기록 행을 남기지 않아 permit_order가 다음 부여를 "점유 중 부여됨(granted while held)"으로 계산하는 거짓 실패를 유발할 수 있었다.

## 2. 형식 2
- [관측] `src/internal/control/source_permit.go`에서 모든 SOURCE_PERMIT 행은 `"v": 2`를 포함한다.
- [관측] 각 점유 기간은 GRANTED(`lease_ms` 포함)로 시작하며, 정확히 하나의 RELEASED, REVOKED(SNAPSHOT_WAITING이 대사기의 리스를 종료시킴), 또는 EXPIRED(TTL 내에 갱신되지 않음; 다음 요청 또는 해제 시점에 기록되며 실제 만료 시각인 `expired_utc`를 포함) 중 하나로 끝난다.
- [관측] 종료 행은 `renewals`와 `held_ms`를 포함한다.
- [추론] 갱신은 저널링되지 않는데, 모든 감사 행이 제어기의 잠금 아래에서 수행되는 fsync이고 대사기가 모든 읽기 전에 요청하기 때문이다.

## 3. 점유자별 횟수와 굶음 신호
- [관측] DENIED는 이제 해당 점유자의 이유가 변경될 때 점유자별로 감사 기록에 기록된다.
- [관측] 정확한 점유자별 횟수(요청, 부여, 갱신, 이유별 거부)는 메모리에 유지되며 `/status`에서 `source_permit`(현재 점유자, 만료, 횟수, `reconcile_waiting_s`)으로 표시된다. 제어기가 재시작되면 이 횟수들은 소실된다.
- [결정] `/source-permit`이 임의의 점유자 이름을 허용하므로 점유자 맵의 항목 수는 32개로 제한된다.
- [관측] 굶음 신호: 다른 점유자의 리스로 인해 거부된 대사기(SOURCE_READ_BUSY, SNAPSHOT_WAITING)가 `VERDANDI_RECONCILE_STARVE_S`(기본값 3,600 s)보다 오래 대기할 경우 대기 발생 건당 하나의 `SOURCE_PERMIT_STARVED` 행이 기록된다.
- [결정] 스냅샷 우선순위는 변경되지 않는다. 이는 신호이며 공정성 규칙이 아니다(두 검토자 모두 운영상 요구사항 없는 공정성 규칙에 반대 조언을 제시했다).

## 4. permit_order와 이전 기록
- [관측] `experiments/vslice/vslice.py`의 `permit_order`는 두 형식을 모두 읽는다.
- [관측] 형식 2에서 점유 기간은 RELEASED/REVOKED/EXPIRED에서 끝나고, TTL은 `lease_ms`에서 읽히며, 마지막 스냅샷은 해제된 경우에만 완료된 것으로 계산된다.
- [관측] 새로운 `since` 인자(`request_utc`로 파싱되는 R3 재동기화 요청 시각)는 마지막 스냅샷이 R3에서 시작할 것을 요구하므로 초기 동기화만으로는 해당 점검을 충족하지 못한다.
- [관측] 형식 1 감사는 이전과 동일한 점검 및 스냅샷별 값을 제공하며(보관된 6개 실행에서 확인: `mysql-reconcile-source-2`는 여전히 3개 점검 실패, `source-3`, `mysql/oracle r3-lease-1`, `oracle-reconcile-r3-1`, `pg-reconcile-r3-2` 통과) `audit_format 1`로 태그된다.
- [관측] 4개의 R3 하네스(PostgreSQL, MySQL, Oracle, SQL Server) 모두 R3 시작 시각을 `permit_order`에 넘기며, MySQL 하네스는 결과 파일 이름을 `--result`로 받는다.

## 5. 확인
- [관측] Go 단위 점검(점유 기간 종료, 점유자별 거부, status 횟수, 굶음) 통과.
- [관측] `experiments/vslice/test_permit_order.py`의 7개 고정 데이터 점검 통과.
- [관측] 실제 제어기 바이너리(`v1_permit_priority.py`, 실행 `permit-audit-v2-prA-2`): 24개 점검 중 24개 점검 통과.

| 사례 | 결과 |
| --- | --- |
| Go 단위 점검 | 점유 기간 종료, 점유자별 거부, status 횟수, 굶음 점검 통과 [관측] |
| 고정 데이터 점검 (`experiments/vslice/test_permit_order.py`) | 7개 고정 데이터 점검 통과 [관측] |
| 실제 제어기 바이너리 전체 점검 (실행 `permit-audit-v2-prA-2`) | 24개 점검 중 24개 점검 통과 [관측] |
| S1 (실행 `permit-audit-v2-prA-2`) | 스냅샷 대기 1.014 s, 해제 후 0.001 s에 대사기 복귀 [관측] |
| S2 (실행 `permit-audit-v2-prA-2`) | 대사기 복귀 3.074 s [관측] |
| S3 (실행 `permit-audit-v2-prA-2`) | 대기 1.017 s, 0.0 s, 0.0 s, 대사기 복귀 0.091 s [관측] |
| 신규 S4: 스냅샷 리스 획득 후 무응답 (실행 `permit-audit-v2-prA-2`) | `held_ms` 10,000을 가진 EXPIRED 행 1개, 스냅샷의 마지막 요청 후 10.154 s에 대사기 복귀 [관측] |
| 신규 S5: 8 s 스냅샷 3개 연속 발생, 임계값 20 s (실행 `permit-audit-v2-prA-2`) | 20.17 s에 STARVED 행 1개, 마지막 해제 후 0.185 s에 대사기 복귀 [관측] |
| 점유 기간 및 요청 횟수 (실행 `permit-audit-v2-prA-2`) | 18개 점유 기간 부여, 17개 종료(대사기의 마지막 리스는 마지막 요청 후 만료됨), `/status` 요청 횟수는 스크립트 자체 기록과 동일(대사기 149회 요청) [관측] |
| 형식 1 보관 실행 호환성 점검 (보관된 6개 실행) | `mysql-reconcile-source-2`는 여전히 3개 점검 실패, `source-3`, `mysql/oracle r3-lease-1`, `oracle-reconcile-r3-1`, `pg-reconcile-r3-2` 통과 (`audit_format 1` 태그) [관측] |

- [관측] 결과 파일: `experiments/vslice/results/v1-permit-priority-audit-v2.json`

## 6. 한계
- [관측] 횟수는 메모리에만 유지되며 제어기가 재시작되면 소실된다.
- [관측] 갱신은 횟수만 계산되며 한 건씩 저널링되지 않는다.
- [결정] 형식 2를 적용한 최초의 R3 엔진 실행은 이번 PR이 아닌 다음 PR(리스 규칙)에서 제공된다.

## 7. 변경 파일
- `src/internal/control/source_permit.go`, `src/internal/control/control.go`, `src/internal/control/source_permit_test.go`, `src/control_integration.go`
- `experiments/vslice/vslice.py`
- `experiments/vslice/v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_oracle.py`, `v1_reconcile_mssql.py`
- `experiments/vslice/test_permit_order.py`
- `experiments/vslice/v1_permit_priority.py`
- `experiments/vslice/results/v1-permit-priority-audit-v2.json`
