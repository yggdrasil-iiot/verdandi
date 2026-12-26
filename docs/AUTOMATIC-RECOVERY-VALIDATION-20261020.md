# Worker 자동 복구 장애 주입 검증 — 2026-10-20

최종 빌드와 캐시 없이 실행한 Go 단위 테스트 **12개**가 통과했습니다. 실제 프로세스 장애 주입과 기존 최소 기능 회귀도 통과했습니다.

| 장애/조건 | 결과 |
|---|---|
| worker 강제 종료 | 자동 2회차 성공, 600,000행 행별 검증, 게시 1건 |
| DuckDB만 강제 종료 | 자동 2회차 성공, 600,000행 행별 검증, 게시 1건 |
| staging fsync 후 게시 직전 worker 종료 | 게시 전 최종 결과 없음, 자동 2회차 성공·게시 1건 |
| worker를 연속 3회 종료 | FAILED, 네 번째 실행 없음, 게시 없음, 자원 예약 반환 |
| 불변 원본 유실 | 시도 0에서 FAILED, worker 시작·원천 재수집 없음 |

첫 worker 종료 시 하위 프로세스의 실제 종료를 약 43.1ms에 확인했습니다. Windows Job의 종료 확인과 함께 생성 시각·종료 상태를 확인합니다. 초기 반복에서 PID 존재 여부만 검사하던 assertion이 실패했고, PID 목록 반영 지연/재사용을 실제 생존과 구분하도록 보완했습니다. 실패 실행 로그는 D:에 보존했습니다.

Governor HOST_PRESSURE 동안 재시도가 시작되지 않았고, 원본 쓰기 시도가 OS에서 차단되었습니다. caller의 원래 work 파일을 대기 중 변경해도 고정된 명세로 복구됐습니다. 강제 종료 전에 주입한 1MiB 잔여 spill도 다음 시도 전에 제거됐습니다. 완료 후 같은 요청을 각 16번, 총 48번 전달해도 추가 worker·게시가 없었습니다.

원천 PostgreSQL 두 개는 시험 전후 중지 상태였습니다. 실제 입력은 D: 불변 CSV이며 source credit은 0건, 복구 목적 재제출도 0건이었습니다. 게시 행은 성공 작업당 정확히 하나, 각 600,000행·attempt 2였습니다. worker 시작·트리 정리·spill 정리 각 9건, 최초 논리 수용·예약 반환 각 5건을 대조했습니다. SQLite integrity_check는 OK였고 최종 출력 SHA256과 불변 입력 6개 SHA256도 확인했습니다. 종료 후 실행 프로세스는 남지 않았습니다.

별도 `functional_guard` 회귀에서 22개 요청 중 2개 수용·20개 거부, 결과 검증·빨간 상태·지표 만료 차단·native 일시정지와 자동 600,000행 복구가 통과했습니다.

기록: [자동 복구 결과](file:///D:/Eidos-Reference-Archive/working/runtime/automatic-recovery-20261020-104535/result.json), [회귀 결과](file:///D:/Eidos-Reference-Archive/working/runtime/functional-confirmed-20261020-104640/result.json), [빌드 해시와 사후 감사](file:///D:/Eidos-Reference-Archive/validation/automatic-final-20261020-104534/summary.json).

운영 지표는 합성값입니다. 이 검증은 실제 Local worker 장애·불변 파일·SQLite 게시·OS Job의 동작을 확인한 것이며, 원천 운영 부하 SLO·처리 용량·controller/호스트 재시작·외부 sink의 중복 방지를 인증한 것이 아닙니다. 계약과 재현은 [AUTOMATIC-RECOVERY.md](AUTOMATIC-RECOVERY.md)를 참조하세요.
