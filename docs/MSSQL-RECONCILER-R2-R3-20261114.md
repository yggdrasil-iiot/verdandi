# SQL Server 대사기 R2·R3 확인 (2026-11-14)

## 0. 문서 성격
* PostgreSQL, MySQL, Oracle 문서(`v1_reconcile_mysql.py`, `v1_reconcile_oracle.py`)에 이미 정리된 대사기 점검 R2(불일치 주입, 컷 거부) 및 R3(운영자 재수집, 해제, 컷)의 SQL Server 실행을 기록한다.
* SQL Server 수집기(PR #56, `docs/MSSQL-COLLECTOR-20261114.md`)와 원천 읽기 리스(`docs/RECONCILE-READ-LEASE-20261114.md`)를 기반으로 한다.
* 분류는 등록 외다. 측정 락 `D:/vs/measure.lock` 하에서 수행된 최종 실행은 "실행 vr3"(`D:/vs/vr3`)이다.

## 1. 요약
* `experiments/vslice/v1_reconcile_mssql.py`가 19개 점검을 모두 통과했다(결과 파일은 `experiments/vslice/results/v1-reconcile-mssql-r2-r3.json`이다).
* R2: 3개 테이블에 각각 3개 키의 불일치를 주입했다. 불일치가 없는 테이블의 부분 컷은 제공되었고, 전체 컷은 거부되었다(`reconcile_diverged`).
* R3: `verdandi-cdc reconcile-resync` 명령 후 수집기가 종료 코드 75로 종료 및 재시작되었으며 blocking 스냅샷이 실행되었다. 이후 바퀴에서 3개 테이블이 해제되었고, 싱크와 원천이 일치(985,698행)했으며 커버리지 `APPROVAL_RESYNCED`로 컷이 제공되었다.
* 재수집 스냅샷에서 `SNAPSHOT_WAITING`이 발동했다. 대사기의 리스를 1.042 s 대기했으며 추월되지 않았다(`passed_by` 0, 보유 중 승인 0). 이는 기록 대상이며 필수 조건은 아니다.
* 작업 중 발견 및 수정 사항: 트랜잭션이 없는 원천에서 Debezium이 단일 하트비트 이후 침묵하여 수집기가 운영자 요청을 감지하지 못했다(실행 vr1). `SqlServerMain`의 1 s 유휴 타이머로 이를 수정했다. 수정 후 m2 수집기 점검을 재실행하여 7개 점검을 모두 다시 통과했다(`experiments/vslice/results/m2-mssql-collector-idle-timer.json`).

## 2. 하네스
* `experiments/vslice/v1_reconcile_mssql.py`는 `v1_reconcile_oracle.py` 및 `v1_reconcile_mysql.py`를 모델로 하며, 기본 단계로 R4, R2, R3를 실행한다.
* 컨트롤러(`verdandi-fanout control-only`)가 수집기보다 먼저 시작된다. 수집기는 `VERDANDI_CONTROL_URL`을 전달받는다. 대사기는 `VERDANDI_CONTROL_URL` 환경 변수와 함께 `verdandi-cdc reconcile sqlserver://verdandi_reconcile:...?database=verdandimes&encrypt=disable <sink> vs_reconcile primary`를 실행한다.
* R4: 대사기는 대기 타임아웃 없이 유휴 원천에서 청크를 처리한다.
* R2 주입: 싱크 `inspection` 행을 변경(스테이션 `R2-INJ`, 첫 3개 키)한 뒤 부분 컷(`lot`, `defect`만 해당)이 제공되고 전체 컷은 거부된다. 이어서 싱크 `lot` 행을 삭제(첫 3개 키)한다. 스트림에 전달되지 않는 3개 `defect` 행을 원천에 삽입한다. 이때 수집 작업을 중지하고, 행을 커밋한 뒤 `sp_repldone @reset = 1`을 실행하여 수집 작업이 해당 행 이후부터 재개되도록 한 후 작업을 재시작한다.
* R3: `dbo.defect`, `dbo.inspection`, `dbo.lot`에 대해 `reconcile-resync`를 수행한다. 3개 테이블에 대해 `resync_restart`, `approval_applied`, `reconcile_released`를 대기한 뒤 검증을 거쳐 컷을 수행한다.
* `permit_order`: `vslice.permit_order(control/admission.jsonl)` 점검이 R3 결과 및 점검 항목에 추가되었다.

## 3. 결과
* R4: 4.3 s 동안 5개 청크를 처리했으며, 대기 타임아웃은 0이다.
* R2: 160.3 s가 소요되었다. 주입 9.4 s 후 부분 컷(`dbo.defect` 91,198행, `dbo.lot` 114,506행)이 제공되었고, 전체 컷은 `reconcile_diverged`(`dbo.inspection`) 사유로 거부되었다. 대사기 불일치 종류는 `dbo.defect` `missing` 3, `dbo.inspection` `sink_state` 6, `dbo.lot` `sink_state` 3이다. 3개 `defect` 행은 원천에 3개가 삽입되었으나 변경 테이블에는 전후 모두 0개였다(`R2_nolog_not_captured`).
* R3: 468.4 s가 소요되었다. 수집기 재시작 1회(종료 코드 75)와 승인 버전 1이 적용되었다. 스냅샷은 985,698행이다. 테이블은 바퀴에 따라 순차 해제되었다.
  * `dbo.lot`은 바퀴 2에서 해제되었다.
  * `dbo.defect`는 바퀴 3에서 해제되었다.
  * `dbo.inspection`은 바퀴 3에서 해제되었다.
  * 이후 불일치 테이블은 없었으며 대기 중인 요청은 0이다. 따라잡기는 56.4 s가 소요되었다. 검증 결과 원천 985,698 = 싱크 985,698, `state_equal` true, `missing` 0, `differ` 0, `extra` 0이다. 커버리지 `APPROVAL_RESYNCED`로 컷이 제공되었다.
* R3 구간 대사기 소요 시간: 354개 청크에 대해 읽기 중앙값 46 ms(최대 69), 판정 중앙값 201 ms(최대 321), 대기 중앙값 0 ms(최대 2)를 기록했다.
* `permit_order`: 2회의 스냅샷이 실행되었다.
  * 초기 스냅샷: 대기 0.0 s, 보유 72.6 s이며 경합은 없었다.
  * 재수집 스냅샷: 대기 1.042 s, 보유 89.1 s, `SNAPSHOT_WAITING` 1(우선순위 발동), `passed_by` 0, 보유 중 승인 0이었으며 해제 0.635 s 후 대사기가 재개되었다.
  * 6개 허가 점검이 모두 true다.
* 19개 점검 항목이 모두 true다: `no_gap`, `collector_ok`, `R4_chunks_on_idle`, `R2_three_tables`, `R2_three_keys_each`, `R2_nolog_not_captured`, `R2_other_tables_served`, `R2_partial_refused`, `R2_cut_refused`, `R3_collector_restarted`, `R3_released`, `R3_sink_equals_source`, `R3_cut_served`, `permit_snapshot_seen`, `permit_last_snapshot_completed`, `permit_snapshot_not_passed`, `permit_snapshot_wait_bounded`, `permit_no_grant_while_held`, `permit_reconciler_resumed`.

## 4. 수집기 수정: 유휴 원천의 점검 타이머
* 관찰(실행 vr1): 초기 스냅샷 이후 원천에 신규 트랜잭션이 없었다. 스냅샷 지점은 마지막 트랜잭션 LSN보다 높은 트랜잭션 없는 항목 LSN(`tran_id 0x00`)이었다. Debezium은 시작 직후 1회 하트비트를 전송한 뒤 실행 종료 시까지 아무런 레코드도 전송하지 않았다. 이로 인해 운영자 요청이 확인되지 않아 R3가 "resync_restart: not seen in 120 s"로 중단되었다.
* Debezium 3.7.0은 `Heartbeat.ScheduledHeartbeat.emitWithDelay`를 통해 하트비트를 예약한다. 이번 실행에서는 오프셋이 동일하게 유지되는 동안 하트비트가 방출되지 않았다(Debezium 코드로 확인한 것이 아니라 관찰한 사실이다).
* 수정: `SqlServerMain`에서 1 s 주기의 데몬 타이머를 실행한다. 2 s 동안 레코드가 도착하지 않고, 열린 트랜잭션이 없으며, 싱크를 채우는 스냅샷이 없을 때 수집기가 수락한 마지막 하트비트의 오프셋으로 유휴 점검(운영자 재수집 요청, 승인 일관성, 대사기 안정 위치, `GAP` 점검)을 반복한다. 해당 하트비트 이후 아무것도 도착하지 않았으므로 해당 위치까지의 모든 변경 사항은 적용 상태로 유지된다. `handleBatch`와 타이머는 단일 락을 공유한다. 트랜잭션이나 스냅샷 레코드가 도착하면 저장된 오프셋을 초기화한다.
* 수정 후 `m2_mssql_collector.py` 재실행(실행 mm2h, `experiments/vslice/results/m2-mssql-collector-idle-timer.json`): 7/7 점검을 통과했다. 따라잡기 소요 시간은 초기 63.9 s, 강제 종료 31.2 s, 정리 30.1 s, 스트림 33.0 s다. 유휴 대기 위치에는 2.7 s 만에 도달했다.

## 5. 하네스 수정
* 실행 vr2는 19개 점검 중 18개를 통과했다. 하네스가 스테이션 `R2-NOLOG`를 가진 모든 변경 행을 집계하여 `R2_nolog_not_captured`가 실패했다.
* 발견된 3개 행은 원천 재설정 시 제거된 이전 실행 키의 삭제분(`__$operation 1`)이었다.
* 원천에 존재하는 `R2-NOLOG` 키의 삽입분(`__$operation 2`)만 집계하도록 하네스를 수정했다(실행 vr3에서는 0건이다).

## 6. 한계와 남은 일
* main 브랜치에서 진행 중인 원천 읽기 리스 변경 사항(요청 시각 `since`가 포함된 컨트롤러 감사 형식 2, `reconcile_read_overran_lease` 및 타임아웃 상한, `CONTROLLER_STARTING`)은 이번 실행에 포함되지 않았다. 해당 변경이 병합되면 하네스의 `permit_order`에 `since=` 및 `no_read_overran_lease` 점검이 추가되고, `reconcile_mssql.go`는 다른 엔진처럼 구문 타임아웃으로 위치 쿼리를 제한해야 한다.
* TLS는 이번 실행에 포함되지 않았다(`ssl_mode=disabled`, `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` 4단계).
* 유휴 하트비트 동작은 관찰된 사실이며 Debezium 코드에서 직접 확인한 것은 아니다. 타이머는 이 동작에 의존하지 않는다.
* 재수집 후 일관된 위치는 스냅샷 이후 읽은 마지막 트랜잭션 LSN이다(`log_end_lsn`을 조회하는 DBA 함수 없이는 상한을 둘 수 없다, `docs/S1-MSSQL-LSN-VISIBILITY-20261113.md` §5).

## 7. 재현
* `python experiments/vslice/mes_env_mssql.py accounts` 명령을 1회 실행한다.
* `cd src/intake-pg && mvn -o package -DskipTests` 명령으로 빌드한다.
* `cd experiments/vslice && VERDANDI_CDC_BIN=<verdandi-cdc.exe> python v1_reconcile_mssql.py <out-dir> <bin-dir>` 명령을 실행한다.
* 모든 실행은 측정 락(`D:/vs/measure.lock`) 하에서 수행한다.
