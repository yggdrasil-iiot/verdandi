# 대사기 읽기와 리스 계약, 제어기 재시작 대기 (2026-11-14)

## 0. 문서 성격
- [관측] 본 문서는 PR #58(리스 감사 기록 형식 2)을 기반으로 작성됨.
- [결정] 검토자 B와 검토자 A가 계획에 합의하였으며, 본 PR은 해당 계획의 리스 대 읽기 규칙(lease-vs-read rule) 및 제어기 재시작 대기 부분을 다룸.
- [관측] 검토자 A가 네 번 검토하였으며, 네 번째 검토에서 MERGE OK를 반환함.

## 1. 배경
- [관측] 이전에는 대사기 읽기가 리스 종료 시점을 지나쳐 실행될 수 있었으며, 이는 단순 보고(`reconcile_read_overran_lease`)만 수행되었음.

## 2. 대사기 읽기와 리스
- [관측] `leaseFits` 규칙(`src/cdc/reconcile_pace.go`, `reconcile_permit.go`): `2 x 쿼리 제한시간 + leaseMargin (1 s) < lease`. 최초 부여 시점뿐만 아니라 모든 부여 시점마다 점검하며, 조건을 충족하지 않는 리스는 대사기를 중단시킴(`LEASE_TOO_SHORT`).
- [관측] 중단 시점(cut point): `리스 종료 시점 - 1 s`. 전체 어댑터 호출(위치 문장, 트랜잭션, 데이터 문장, 커밋)은 중단 시점에 종료되는 컨텍스트 하에서 실행됨.
- [관측] `statementMS` 계산: 각 어댑터는 데이터 문장 실행 직전에 엔진 측 쿼리 제한시간을 `min(설정된 제한시간, 중단 시점까지 남은 시간)`으로 계산함. 중단 시점까지 남은 시간이 100 ms 미만이면 데이터 문장을 시작하지 않음(`LEASE_TIME_LEFT`).
- [관측] 엔진별 쿼리 제한시간 설정:
  - PostgreSQL: `BEGIN` 후 `SET LOCAL statement_timeout` 설정.
  - MySQL: 데이터 `SELECT`에 `MAX_EXECUTION_TIME` 힌트 적용.
  - Oracle 및 SQL Server: 엔진 측 쿼리 제한시간을 설정하지 않으며, 컨텍스트 종료 시 드라이버의 취소에 의존함.
- [관측] cut 및 재설정: 중단 시점에도 여전히 실행 중인 읽기는 취소되며 `reconcile_read_cut_at_lease` 이벤트를 기록함. 이후 원천 세션을 즉시 버리고 별도 5 s 컨텍스트로 새 세션을 엶(`reset_ms` 항목을 포함한 `reconcile_source_reset` 이벤트). 세션 재설정 실패 시 다음 읽기 전에 재시도하며, 다시 실패하면 읽기를 수행하지 않고 `SOURCE_RESET_FAILED`를 반환함. `reconcile_read_overran_lease`는 여전히 보고됨.
- [관측] 엔진별 물리 연결 버림 및 재설정: 재설정 시 물리 연결을 버리며 풀에 반환하지 않음.
  - PostgreSQL: 1 s로 제한된 `Close` 후 재연결.
  - MySQL, Oracle, SQL Server: `discardConn`(`driver.ErrBadConn`을 반환하는 `Conn.Raw` 호출 후 `Close`), 재연결, 세션 설정 재적용.
  - MySQL의 `KILL QUERY`는 제거됨.

## 3. 수집기
- [관측] `src/intake-pg/.../SourceBudget.java`: `charge()`는 페이싱 전후로 유지를 점검함(`awaitHold`, `pace`, `awaitHold`).
- [추론] 리스를 상실한 후 Debezium 리더가 큐가 가득 찰 때까지 일부 행을 계속 읽고 쿼리를 열어 두는 현상은 배압(backpressure)에 해당하며, 겹침 범위에 대한 상한이 아님(해당 양은 측정되지 않음).
- [관측] `experiments/vslice/lease_check/LeaseCheck.java`의 느린 사례(속도 1 row/s) 점검: `row_ms` 2162(점검 기준: 최소 1500), `exit 0`.

## 4. 제어기 재시작 대기
- [관측] 시작 시 복구 로직(`src/internal/control/control.go`, `recovery.go`)은 감사 기록에서 마지막 `SOURCE_PERMIT_GRANTED` 또는 `QUARANTINE` 행의 `lease_ms`를 기록함(`previousLeaseTTL`). 형식 1 부여(`lease_ms` 부재)는 10 s로 간주함.
- [관측] `StartLeaseQuarantine`(`src/internal/control/source_permit.go`)은 이제 `max(자체 TTL, 이전 TTL)`만큼 대기함. `QUARANTINE` 행은 `lease_ms`, `own_lease_ms`, `previous_lease_ms`를 전달함.
- [관측] `experiments/vslice/vslice.py`의 `permit_order`: `permit_no_grant_while_held` 및 `permit_snapshot_not_passed`의 형식 1 실패는 이제 불확실(uncertain)로 보고됨(형식 1은 리스 종료를 나타낼 수 없음).
- [관측] `v1_permit_priority.py` 신규 사례 S7: 단일 감사 기록을 공유하며, 먼저 TTL 10 s를 갖는 제어기 프로세스를 실행한 뒤 TTL 5 s를 갖는 제어기 프로세스를 실행함.

## 5. 확인
- [관측] Go 단위 점검 통과: `TestPacedCutsReadBeforeLeaseEnd`, `TestGateChecksEveryGrant`, `TestStatementMS`, `TestSourcePermitQuarantineCoversPreviousTTL`. `test_permit_order.py`: 7개 통과.
- [관측] 실환경 점검(`src/cdc/reconcile_reset_live_test.go`, 선택 실행 `VERDANDI_RESET_LIVE_DSNS`, 실행 id `reset-live-3`, 로컬 엔진): 문장이 중단 시점으로부터 1 s 이내에 cut 됨을 단언함; 재설정이 서로 다른 물리 세션을 제공함을 단언함; 이전 세션이 중단 시점으로부터 1 s 이내에 서버에서 사라짐을 단언함.
  - 중단 시점으로부터 측정한 결과:
    - PostgreSQL: 이전 세션 사라짐 19 ms, 설정 사례(데이터 문장 전 800 ms 컨텍스트 내에서 500 ms 설정) 17 ms; 재설정 12-13 ms.
    - MySQL: 문장 사라짐 9 ms, 설정 사례 8 ms.
    - SQL Server: 연결 사라짐 57 ms.
    - Oracle: 문장이 중단 시점 7 ms 후에 반환됨(`ORA-01013`), 재설정으로 다른 세션 제공(Oracle: 다른 세션 제공만 확인되며 이전 세션 제거는 점검되지 않음).
- [관측] 추가 관측(2026-11-16): `reset-live-3`은 끊긴 문장이 서버에서 멈추었는지를 Oracle에서 점검하지 않았고, 해당 SQL Server 문장은 대기(`WAITFOR`)였음. `docs/SERVER-CANCEL-LIVE-20261116.md`는 동일한 로컬 엔진에서 CPU 바운드 문장과 스트리밍 읽기를 대상으로 끊기(드라이버 취소) 및 강제 종료된 대사기 프로세스(취소 미전송)를 관측함. 당시 서버가 문장을 실행하고 있던 경우(두 엔진의 CPU 문장, SQL Server의 스트리밍 읽기), 실행은 `69` ms 이내에 종료되었으며, 강제 종료된 프로세스의 세션은 `54` ms 이내에 사라짐. 페치 사이의 Oracle 스트리밍 읽기는 진행 중인 호출이 없었음.
- [관측] 실제 제어기 바이너리 점검(`v1_permit_priority.py`, 실행 id `permit-prE2-ttl10` 및 `permit-prE2-ttl5`): 각각 32개 중 32개 점검 통과. S7에서 `QUARANTINE` 행은 `lease_ms` 10000, `own_lease_ms` 5000, `previous_lease_ms` 10000 값을 가짐.

| 사례 | TTL 10 s | TTL 5 s |
| :--- | :--- | :--- |
| S1 스냅샷 대기 / 대사기 복귀 | 1.003 s / 0.040 s | 1.003 s / 0.038 s |
| S4 EXPIRED held_ms / 대사기 복귀 | 10,000 / 10.039 s | 5,000 / 5.066 s |
| S5 STARVED 행 발생 시점 | 20.10 s | 20.09 s |
| S6 거부된 요청 / 재시작 후 첫 부여 | 11 / 10.09 s | 3 / 5.559 s |
| S7 거부된 요청 / 재시작 후 첫 부여 | 11 / 10.088 s | 11 / 10.529 s |

- [관측] 최종 바이너리(본 변경 사항 위에 Oracle 묶음 읽기를 추가한 브랜치에서 빌드; MySQL은 이전처럼 대기당 청크 하나를 읽음) 대상 MySQL R2+R3 점검(실행 id `mysql-reconcile-r3-final-1`):
  - 19개 중 19개 점검 통과.
  - R2 171.8 s, R3 556.8 s.
  - R3 원천 979,794 행 = 싱크 979,794 활성 행 (누락 0, 초과 0, 불일치 0).
  - reads_cut_at_lease 0, reads_overran_lease 0.
  - R3의 네 번의 스냅샷 리스 기간:
    - 스냅샷 대기: 0.0 / 1.054 / 0.0 / 1.04 s
    - 유지: 96.422 / 110.894 / 91.829 / 102.383 s
    - 해제 후 대사기 복귀: 4.966 / 0.477 / 0.84 / 0.127 s
  - MySQL 원천 컨테이너(`verdandi-cdc-mysql`) 최대 메모리: 768 MiB 한도 중 707.3 MiB (10 s마다 표본 수집).
- [관측] 본 변경 사항 적용 전 이전 실행(`mysql-reconcile-r3-lease-3`): R2 148.2 s, R3 422.9 s, 최대 메모리 641 MiB.
- 정정: `docs/LEASE-READ-CONTRACT-20261114.md`(PR #59)에서 707.3 MiB를 수집기 컨테이너의 최대치로 기술하였으나, 이는 MySQL 원천 컨테이너의 최대치이다. [관측]
- MySQL 원천 컨테이너에서 21,991초 동안 실행 중이던 남은 쿼리(processlist id 46)가 존재할 때 prC와 prE2 바이너리 모두 지연되었고(mysql-ab-1-prC 548.5초, mysql-ab-2-prE2 567.6초, mysql-ab-3-prE2 545.6초, mysql-ab-4-prC 547.5초; MySQL 컨테이너 CPU 중앙값 99.8~100.0%), KILL 46 이후 두 바이너리 모두 이전 실행(mysql-reconcile-r3-lease-3, 422.9초) 수준인 411.9초(mysql-afterkill-prE2) 및 421.9초(mysql-afterkill-prC)로 복귀하였다. [관측] 최종 실행(mysql-reconcile-r3-final-1, 556.8초)의 지연은 리스 변경 바이너리가 아니라 MySQL 원천의 남은 쿼리로 인한 것이며, 바이너리 사이의 R3 차이는 이번에 측정된 실행 간 편차(411.9초 대 421.9초) 안에 있다(상세 내용은 docs/RECONCILE-SLOWDOWN-CAUSE-20261114.md 참조). [추론]

## 6. 한계
- [관측] 리스는 협력적 클라이언트를 조정하며, 데이터베이스 실행을 펜싱하지 않음. 관측된 초과 실행 0건은 점검된 경로에 대한 증거에 한함.
- [관측] 원천당 하나의 제어기와 고유한 보유자 식별자를 가정함. 보유자 이름은 인증되지 않음.
- [관측] 재시작 보호에는 보존된 감사 기록이 필요함.
- [관측] 로컬 예산 모드(공유 제어기 없음)는 공유 중재를 우회함.
- [관측] 5 s 재설정 컨텍스트는 대체 시도를 제한(bound)하며, 서버 측 종료를 제한하지 않음.
- [관측] 취소 지연시간은 해당 경로들과 해당 로컬 엔진에서만 측정됨. Oracle은 엔진 측 쿼리 제한시간이 없음.
- [추론] 소켓이 닫히지 않은 채 사라진 클라이언트(네트워크 분할, 호스트 스톨)는 취소도 리셋도 보내지 않음. Oracle 및 SQL Server에서 엔진 측 제한이 없으면 이러한 문장은 끝날 때까지 실행될 수 있음(`docs/SERVER-CANCEL-LIVE-20261116.md` §5 참조).
- [추론] 리스 상실 후 수집기의 사전 읽기는 배압이며 상한이 아니고, 해당 양은 측정되지 않음.
- [결정] 1 s 마진과 5 s 재설정 대기 한도는 판단에 따른 것이며, 측정된 최적값이 아님.
- [관측] STARVED는 대기 에피소드당 하나의 행으로 기록되는 신호이며, 공정성 규칙이 아님.

## 7. 변경 파일
- [관측] `src/cdc/reconcile_pace.go`, `reconcile_permit.go`, `reconcile_pg.go`, `reconcile_mysql.go`, `reconcile_oracle.go`, `reconcile_mssql.go`, `reconcile_source.go`, `reconcile.go`, `reconcile_lease_test.go`, `reconcile_reset_live_test.go`
- [관측] `src/internal/control/control.go`, `recovery.go`, `source_permit.go`, `source_permit_test.go`, `src/control_integration.go`
- [관측] `src/intake-pg/.../SourceBudget.java`, `experiments/vslice/lease_check/LeaseCheck.java`
- [관측] `experiments/vslice/vslice.py`, `test_permit_order.py`, `v1_permit_priority.py`, `v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_oracle.py`, `v1_reconcile_mssql.py`
- [관측] `experiments/vslice/results/v1-permit-priority-restart.json`, `experiments/vslice/results/v1-reconcile-mysql-r3-final.json`
