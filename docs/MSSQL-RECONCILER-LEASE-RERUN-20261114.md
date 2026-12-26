# SQL Server 대사기 리스 반영 재실행 (2026-11-14)

## 0. 문서 성격
* 본 문서는 리스 변경 이전의 실행 `vr3`을 다룬 `docs/MSSQL-RECONCILER-R2-R3-20261114.md` 및 PR #58의 감사 포맷 2, PR #59의 리스 읽기 계약과 제어기 재시작 대기를 다룬 `docs/LEASE-READ-CONTRACT-20261114.md`의 후속 문서다.
* 해당 변경사항들을 반영한 `experiments/vslice/v1_reconcile_mssql.py`의 재실행(실행 `vr4`, `D:/vs/vr4`)을 측정 락 `D:/vs/measure.lock` 하에서 기록한다.
* 분류는 등록 외다.

## 1. 변경
* PR #59를 통해 `permit_order`를 위한 `since=`(R3 재수집 요청의 `vslice.request_utc`)와 `no_read_overran_lease` 검사(`reconcile_read_overran_lease` 이벤트 없음)가 하네스에 이미 반영되었다.
* 본 변경에서는 Oracle 어댑터가 `CURRENT_SCN` 구문을 제한하는 것과 마찬가지로, `src/cdc/reconcile_mssql.go`에서 읽기의 두 위치 구문(데이터 구문 전의 `sys.fn_cdc_get_max_lsn()`, 데이터 구문 후의 `MAX(start_lsn) FROM cdc.lsn_time_mapping`)을 쿼리 타임아웃으로 제한했다.
  * 전체 읽기는 여전히 중단 시점에서 종료되는 컨텍스트 하에서 실행된다.
  * 행을 반환한 후 Oracle과 동일하게 데이터 구문의 컨텍스트 에러를 반환한다.

## 2. 결과
* 실행 `vr4`에서 20개 검사가 모두 `true`였으며, 결과는 `experiments/vslice/results/v1-reconcile-mssql-r3-lease.json`에 저장되었다.
* 초기 동기화는 82.2초 소요되었으며, R4는 4.5초 동안 5개 청크를 처리했고 대기 타임아웃은 0회였다.
* R2는 166.8초 소요되었다.
  * 주입 8.4초 후 부분 컷(`dbo.defect` 91,198행, `dbo.lot` 114,506행)이 제공되었다.
  * 전체 컷은 `reconcile_diverged`(`dbo.inspection`)로 거부되었다.
  * 차이 유형은 `dbo.defect` 누락(`missing`) 3건, `dbo.inspection` `sink_state` 3건, `dbo.lot` `sink_state` 3건이었다.
  * 원천에 3건의 defect 행이 삽입되었으나 전후 변경 테이블에는 0건이었다.
* R3은 562.4초 소요되었다.
  * 수집기 재시작 1회(`exit 75`)가 발생했다.
  * 승인 버전 1이 적용되었으며 스냅샷은 985,698행이었다.
  * `dbo.lot`은 바퀴 2, `dbo.defect`와 `dbo.inspection`은 바퀴 3에서 해제되었다.
  * 따라잡기는 71.7초 소요되었다.
  * 검증 결과 원천 985,698 = 싱크 985,698, `state_equal` true, `missing` 0, `differ` 0, `extra` 0이었다.
  * `APPROVAL_RESYNCED` 커버리지로 컷이 제공되었다.
* R3 구간 동안 대사기는 353개 청크를 처리했으며, 읽기 중앙값 55 ms (최대 253), 판정 중앙값 251 ms (최대 1040), 대기 중앙값 1 ms (최대 2)를 기록했다.
* `permit_order`는 감사 포맷 2, TTL 10초, `since`는 R3 요청 시점이었다.
  * 초기 스냅샷: 대기 0.0초, 유지 79.5초, 해제로 종료되었으며 경합은 없었다.
  * 재수집 스냅샷: 대기 1.044초, 유지 100.4초, 해제로 종료되었고 `SNAPSHOT_WAITING` 1(우선순위 발동), 추월 0회, 유지 중 허가 0회였으며, 해제 0.174초 후 대사기가 재개되었다.
  * 6개의 허가 검사가 모두 true였다.
  * `permit_last_snapshot_completed`는 이제 R3 스냅샷(`since`)을 참조하며 해제를 요구한다.
* `no_read_overran_lease`는 true였다.
  * `reconcile_read_overran_lease` 및 `reconcile_read_cut_at_lease` 이벤트는 발생하지 않았다.
  * 대사기 오류는 0건이었고 `GAP`은 0건이었다.
* `vr3`(19개 검사, 포맷 1 감사)과 비교했을 때 동일한 결과였으며 추가된 검사도 충족되었다.

## 3. 한계
* 이번 실행에서는 어떤 읽기도 중단 시점에 도달하지 않았으므로, SQL Server의 컷 및 세션 초기화 경로는 본 실행이 아니라 PR #59의 라이브 테스트(`src/cdc/reconcile_reset_live_test.go`)를 통해 검증된다.
* SQL Server는 엔진 수준의 쿼리 타임아웃을 설정하지 않으며, 컨텍스트 종료 시 드라이버의 취소 처리에 의존한다(`docs/LEASE-READ-CONTRACT-20261114.md`).
* 본 실행에는 TLS가 포함되지 않았다(`docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`의 4단계).

## 4. 재현
* 빌드 및 패키징을 수행한다.
  * `cd src && go build -o <bin-dir>/verdandi-fanout.exe . ; cd src/cdc && go build -o <bin-dir>/verdandi-cdc.exe . ; cd src/intake-pg && mvn -o package -DskipTests`
* 측정 락 하에서 실행 스크립트를 수행한다.
  * `cd experiments/vslice && VERDANDI_CDC_BIN=<bin-dir>/verdandi-cdc.exe python v1_reconcile_mssql.py <out-dir> <bin-dir>`
* 모든 실행은 측정 락 `D:/vs/measure.lock` 하에서 진행한다.
