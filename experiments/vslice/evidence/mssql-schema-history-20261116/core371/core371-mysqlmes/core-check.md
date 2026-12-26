# Core-promise check (mysqlmes, 2026-11-17)

| # | promise | verdict | checks |
|---|---|---|---|
| 1 | 소비자는 원천에 추가 작업을 유발하지 않는다 | FAIL | recovery:C1_no_table_reads_by_verdandi=-, recovery:C1_no_new_connections=-, recovery:C1_one_replication_connection=-, recovery:C1_same_sources_for_1_3_6=-, recovery:C1_consumers_ok=- |
| 2 | 모든 원천 읽기는 강제되는 예산 하에서 수행된다 | FAIL | budget:N_refused_without_slot=PASS, budget:L_within_budget=PASS, budget:C_controller_rate=PASS, inventory:reconciler_granted_controller_budget=-, inventory:reconciler_pass_within_budget=-, unit:go_test=PASS |
| 3 | 원천 읽기 허가는 연산 모드와 분리된 계약이다 | FAIL | budget:C_waited_for_lease=PASS, inventory:snapshot_granted_before_stream=-, unit:go_test=PASS |
| 4 | 실패는 항상 가시적이다 | FAIL | cut:pass=FAIL, recovery:C2_newer_refused=-, recovery:C2_older_snapshot_refused=-, recovery:C3_sink_equal_after_kills=-, recovery:C3_one_snapshot_only=- |
| 5 | 중단·철수 시 제한된 시간 안에 원천 작업과 자원을 해제한다 | FAIL | inventory:stop_reconciler_sessions_10s=-, inventory:stop_reconciler_lease_free_15s=-, inventory:stop_collector_sessions_30s=-, inventory:stop_controller_sessions_10s=-, inventory:stop_no_source_work_after=-, inventory:withdrawal_steps_succeeded=-, inventory:withdrawal_nothing_left=-, inventory:restored=- |
| 6 | 실행 결과로부터 원천 작업 목록을 생성한다 | FAIL | inventory:inventory_three_accounts_only=-, inventory:inventory_no_write_statement=-, inventory:inventory_reads_approved_tables_only=-, inventory:inventory_monitor_reads_no_table=-, inventory:inventory_no_owned_objects=-, inventory:inventory_one_dump_thread=- |
| 7 | 예산을 낮추면 원천 교란이 감소한다 (부분: 원천 읽기 속도만, 지연시간은 단계 4) | PASS | budget:peak_order_U_L_C=PASS |

Part durations (s): cut 646.8, recovery 187.1, inventory 758.9, unit reused, budget reused
