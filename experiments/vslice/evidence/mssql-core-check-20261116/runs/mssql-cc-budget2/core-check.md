# Core-promise check (mssqlmes, 2026-11-16)

| # | promise | verdict | checks |
|---|---|---|---|
| 1 | 소비자는 원천에 추가 작업을 유발하지 않는다 | - |  |
| 2 | 모든 원천 읽기는 강제되는 예산 하에서 수행된다 | PASS | budget:N_refused_without_slot=PASS, budget:L_within_budget=PASS, budget:C_controller_rate=PASS |
| 3 | 원천 읽기 허가는 연산 모드와 분리된 계약이다 | FAIL | budget:C_waited_for_lease=FAIL |
| 4 | 실패는 항상 가시적이다 | - |  |
| 5 | 중단·철수 시 제한된 시간 안에 원천 작업과 자원을 해제한다 | - |  |
| 6 | 실행 결과로부터 원천 작업 목록을 생성한다 | - |  |
| 7 | 예산을 낮추면 원천 교란이 감소한다 (부분: 원천 읽기 속도만, 지연시간은 단계 4) | PASS | budget:peak_order_U_L_C=PASS |

Part durations (s): budget 380.8
