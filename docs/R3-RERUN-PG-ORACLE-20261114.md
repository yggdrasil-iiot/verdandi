# PostgreSQL·Oracle R3 재실행: 제어기 스냅샷 우선 적용 후 (2026-11-14)

## 0. 문서 성격
본 문서는 공유 제어기(`src/internal/control/source_permit.go`)에 스냅샷 우선권 로직(PR #50)을 도입한 이후, PostgreSQL 및 Oracle 환경에서 R2 및 R3 단계를 재실행하여 동작 상태와 허가 기록을 확인하고 분석한 기술 보고서이다. [관측]

## 1. 배경
- 이전 변경(PR #50)을 통해 공유 제어기에 스냅샷 우선권 로직이 추가되었다. 대사기가 원천 읽기 리스를 보유하여 수집기의 스냅샷 허가 요청이 `SOURCE_READ_BUSY`로 거부되면 제어기는 해당 거부 이력을 기록한다. [관측]
- 이후 `SnapshotPriorityWindow`(3초) 내에 대사기의 리스 요청이 들어오면 `SNAPSHOT_WAITING`으로 거부되며, 해당 대사기가 기존에 보유하던 리스는 즉시 종료된다. [관측]
- 도입 사유: MySQL 실행(`mysql-reconcile-source-2`)에서 대사기가 매 청크마다 요청을 수행하여 10초 리스가 만료되지 않았고, 이로 인해 R3 재동기화 스냅샷이 대사기(6,467 청크) 뒤에서 3,600초 동안 대기하는 기아 현상이 관측되었기 때문이다. [관측]
- 선행 MySQL 문서의 한계: 단위 점검과 MySQL R3 실행을 통해서는 스냅샷 우선권이 확인되었으나, 변경 적용 후 PostgreSQL 및 Oracle R3에 대한 재실행은 이루어지지 않았다. 또한 동일한 리스 구조 하에서 PostgreSQL과 Oracle이 기존에 R3를 통과했던 이유도 명확히 규명되지 않은 상태였다. [관측]

## 2. 실행 조건
- 실행 바이너리: PR #50 변경이 반영된 동일 바이너리(`verdandi-fanout`, 2026-11-14 빌드). [관측]
- 수행 단계: R2 및 R3 단계만 재실행. [관측]
- R2 조건: 3개 테이블(테이블당 3개 키)에 불일치 주입. [관측]
- R3 조건: 3개 테이블 대상 reconcile-resync 요청. 수집기가 종료 코드 75(`resync_restart`)로 종료 후 재시작하여 Debezium blocking 스냅샷을 수행하고, 대사기는 이후 바퀴에서 해당 테이블을 해제하며, 싱크와 원천이 일치하고 cut이 정상 제공되어야 함. [관측]
- 실행 제약: 공유 측정 잠금 하에서 실행. [관측]
- 원시 로그 경로: `D:/Eidos-Reference-Archive/working/runtime/vslice/pg-reconcile-r3-1`, `oracle-reconcile-r3-1`. [관측]

## 3. 결과

| 엔진 | 점검 | R3 소요 | 스냅샷 행 | 싱크-원천 | 허가 기록 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| PostgreSQL | 9개 항목 전원 통과 [관측] | 1,450.1초 [관측] | 1,799,355행 [관측] | 일치 (활성 행 1,799,355건, differ 0, missing 0, extra 0) [관측] | 대사기 6회 허가, SOURCE_READ_BUSY 0회, SNAPSHOT_WAITING 0회 [관측] |
| Oracle | 11개 항목 전원 통과 [관측] | 1,897.6초 [관측] | 1,117,733행 [관측] | 일치 (활성 행 1,117,733건, differ 0, missing 0, extra 0) [관측] | 수집기 1회 거부 후 1.02초 뒤 허가, 대사기 거부 감사 기록 55행(약 109초 대기), SNAPSHOT_WAITING 0회 [관측] |

### PostgreSQL 실행 상세
- 하네스: `experiments/vslice/v1_reconcile.py`, 프라이머리 노드. [관측]
- 점검 결과: 9개 항목 전원 통과(`no_reconciler_writes`, `R2_three_tables`, `R2_three_keys_each`, `R2_other_tables_served`, `R2_partial_refused`, `R2_cut_refused`, `R3_released`, `R3_sink_equals_source`, `R3_cut_served`). [관측]
- R2 불일치 유형: defect differ 3건, inspection sink_state 3건, lot sink_state 3건; cut 거부 사유 `reconcile_diverged`. [관측]
- R3 진행 내역: 요청부터 해제까지 1,450.1초 소요. 1회 `resync_restart` 발생. 1,799,355행 스냅샷으로 `approval_applied` 완료. 해제 시점은 lot 2바퀴, defect 3바퀴, inspection 3바퀴. 잔여 대기 요청 0건. 672 청크 전체 quiet 경유. 싱크-원천 일치(활성 행 1,799,355건, differ 0, missing 0, extra 0), 캐치업 소요 87.7초, 최종 cut 제공 정상 완료(종료 코드 0). [관측]

### Oracle 실행 상세
- 하네스: `experiments/vslice/v1_reconcile_oracle.py`, 처리 예산 초당 20,000행, 수집기가 제어기에 허가를 요청함(`VERDANDI_CONTROL_URL` 제공). [관측]
- 점검 결과: 11개 항목 전원 통과(상기 9개 항목 및 `no_gap`, `collector_ok`). [관측]
- R2 불일치 유형: DEFECT missing 3건, INSPECTION sink_state 3건, LOT sink_state 3건. [관측]
- R3 진행 내역: 요청부터 해제까지 1,897.6초 소요. 1회 재시작(종료 코드 75). 요청부터 스냅샷 신호까지 약 14.8초 소요. 1,117,733행 스냅샷으로 `approval_applied` 완료. 해제 시점은 LOT 2바퀴, DEFECT 3바퀴, INSPECTION 3바퀴. 잔여 대기 요청 0건. 401 청크 quiet 경유. 싱크-원천 일치(활성 행 1,117,733건, differ 0, missing 0, extra 0), 캐치업 소요 40.1초, 최종 cut 제공 완료(종료 코드 0). [관측]

## 4. 허가 기록 분석

### Oracle 허가 시간선
- 수집기의 스냅샷 허가 요청은 대사기가 리스를 보유하고 있어 1회 `SOURCE_READ_BUSY`로 거부되었으나, 1.02초 후 다음 요청에서 정상 허가되었다. `SNAPSHOT_WAITING` 발생 건수는 0건이다. [관측]
- 대사기의 직전 요청은 이보다 약 9초 전이었다. 해당 청크는 수집기가 재동기화를 위해 재시작하는 동안 수집기의 위치 보고를 대기하는 quiet 대기 상태에 머물러 있었다. 이에 따라 대사기가 리스 갱신 요청을 보내지 않았고, 10초 리스가 자연 만료되었다. [시점: 관측, 원인: 추론]
- 스냅샷이 리스를 획득한 후, 대사기는 수집기가 스냅샷 리스를 반납할 때까지 약 109초 동안 `SOURCE_READ_BUSY` 거부를 받았다. 감사 기록은 55행이지만 요청 횟수가 아니다. 거부 사유 필드(`permitDenied`)를 모든 holder가 함께 쓰고 수집기의 2초 주기 갱신이 이를 비우므로, 1초마다 요청한 대사기의 거부는 약 2초에 한 번만 기록되었다(요청 약 109회) [추론]. 이후 수집기 반납 0.2초 뒤 대사기가 정상적으로 리스를 획득하였다. [관측]
- 따라서 설계 의도대로 스냅샷이 우선적으로 진행되었고 대사기는 스냅샷 완료 후 작업을 재개하였다. [관측]

### PostgreSQL 허가 기록 부재 원인
- 제어기 허가 감사 결과 대사기에 대해 단 6회의 `SOURCE_PERMIT_GRANTED`만 기록되었으며, `SOURCE_READ_BUSY` 0건, `SNAPSHOT_WAITING` 0건으로 확인되었다. [관측]
- 원인: 해당 PostgreSQL 하네스에서는 수집기에 제어기 URL(`VERDANDI_CONTROL_URL`)이 전달되지 않는다. 따라서 수집기가 제어기에 스냅샷 허가를 요청하지 않으며, 원천 읽기 속도는 수집기 자체 설정(`source_read_rate`)에만 의존한다. [관측]
- 이에 따라 본 PostgreSQL 하네스에서는 스냅샷 우선권 경로가 활성화될 수 없었으며, 이번 실행은 제어기 변경 후에도 대사기 허가 경로에 기능 퇴행이 없음을 확인한 것에 해당한다. [추론]

## 5. 이전에 PostgreSQL·Oracle이 R3를 통과한 이유
- PostgreSQL과 Oracle에서는 대사기의 청크가 quiet을 경유하여 각 청크마다 수집기가 보고한 위치를 대기한다. 수집기의 재동기화 재시작 동안 이 대기가 지연되면서 대사기의 갱신 요청이 멈추고 10초 리스가 자연 만료된다 (이번 실행에서 Oracle의 최대 quiet 대기 시간 11.1초 관측). [추론, Oracle 지연 시간: 관측]
- 반면 실패했던 MySQL 실행에서는 7,050 청크 전체가 수집기를 대기하지 않는 커서(cursor)를 경유하여 대기 시간 중앙값이 0초였으며, 대사기가 매 청크마다 쉼 없이 리스를 갱신하였다. [관측]
- 이로 인해 MySQL에서는 스냅샷 우선권이 필수적이었던 반면, PostgreSQL과 Oracle에서는 별도의 우선권 개입 없이도 통과할 수 있었던 것으로 추론된다. [추론]
- 한편 PostgreSQL의 경우 현재 하네스 상에서 수집기가 제어기에 요청을 전혀 보내지 않으므로 리스 경합 자체가 발생하지 않는다. [관측]

## 6. 한계와 다음 단계
- 한계:
  - 제어기의 스냅샷 우선권 경로 자체는 MySQL R3 및 단위 점검에서만 동작이 확인된 상태이다. [관측]
  - PostgreSQL 및 Oracle 재실행을 통해 기능 퇴행이 없고 스냅샷 기아가 발생하지 않음은 확인되었으나, `SNAPSHOT_WAITING` 분기 자체는 실행되지 않았다. [관측]
  - Oracle 환경에서 대사기 청크가 재시작 중 수집기를 대기하지 않고 지속 갱신하는 특수한 상황은 아직 구성되지 않았다. [근거 필요]
- 다음 단계:
  - PostgreSQL 하네스의 수집기에 제어기 URL(`VERDANDI_CONTROL_URL`)을 주입하여 제어기 연동 경로를 점검하는 방안은 향후 검토할 수 있는 후보 과제이며, 적용 여부는 아직 정하지 않았다.
  - Oracle 환경에서 대사기가 리스를 연속 갱신하는 상황을 구성하여 `SNAPSHOT_WAITING` 분기의 정상 동작을 점검하는 방안을 추가 검토할 수 있다.

## 7. 변경 파일
- `docs/R3-RERUN-PG-ORACLE-20261114.md` (신규: 본 문서)
- `experiments/vslice/results/v1-reconcile-pg-r3.json` (신규: 실행 요약 및 허가 감사 집계)
- `experiments/vslice/results/v1-reconcile-oracle-r3.json` (신규: 실행 요약 및 허가 감사 집계)
- `docs/ENGINE-ENVIRONMENT-NOTES.md` (공통 제어기 항목 하위에 1개 글머리 추가)
- `docs/MYSQL-RECONCILER-R1-R9-20261114.md` (PostgreSQL/Oracle 재실행 미수행 관련 한계 문구를 본 문서로 연결하도록 갱신)
- 코드 변경 없음.

## 후속
- 이후 대사기 재확인 읽기의 리스 결함을 고치고, PostgreSQL 하네스 수집기를 제어기에 연결한 뒤 R3를 다시 실행하였다. PostgreSQL에서도 `SNAPSHOT_WAITING` 분기가 실행되었다. 상세는 `docs/RECONCILE-READ-LEASE-20261114.md`에 있다 [관측].
