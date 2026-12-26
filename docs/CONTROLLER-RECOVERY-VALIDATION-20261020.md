# Controller 재기동 장애 주입 검증 — 2026-10-20

최종 빌드와 Go 단위 테스트 **15개**가 통과했습니다. 원천 PostgreSQL 두 개를 중지한 상태에서 controller만 강제 종료한 뒤 동일한 D: 실행 폴더를 다시 기동했습니다. 외부 시험 Job 핸들은 닫지 않아 controller 자체의 named Job·독점 소유권이 이전 실행을 정리하는지 확인했습니다.

| 항목 | 결과 |
|---|---|
| 동시 controller 소유 시도 | 두 번째 기동 거부, 기존 controller 유지 |
| 변환 실행 중 controller 종료 | caller 파일 없이 영속 명세에서 자동 2회차 성공 |
| journal 수용 기록 후 명세 저장 전 종료 | ACK 전 고아 예약 회수, worker·게시 없음 |
| 명세 저장 후 HTTP 응답 전 종료 | caller 파일 없이 자동 1회차 실행 |
| 게시 intent 전 종료 | 완료 manifest·stage를 검증하여 worker 재실행 없이 게시 |
| intent 저장 후 종료 | intent로 게시 완료, 재실행 없음 |
| final 파일 설치 후 종료 | 기존 파일을 검증·채택, 중복 게시 없음 |
| 게시 트랜잭션 커밋 직전 종료 | SQLite 롤백 상태와 intent·파일을 조정해 게시 1건 |
| 게시 커밋 직후·예약 반환 전 종료 | 기존 게시 유지, stale 예약만 회수 |
| 반복 controller 종료 | 누적 3회에서 FAILED, 네 번째 실행 없음 |

controller **12세대**를 실제 기동했습니다. 성공 작업 7개는 각각 **600,000행을 독립 행별 검증**했고, 게시 행은 작업당 1개였습니다. 복구 후 동일 요청을 총 56번 다시 전달해도 추가 실행·게시가 없었습니다. 복구를 위해 작업을 재제출한 횟수는 0입니다. 불완전 journal 꼬리는 별도 보존됐고 감사 순번은 연속적이었습니다.

자원 감사 journal을 처음부터 다시 계산했습니다. 예약 9건 중 정상 반환 2건·재조정 회수 7건으로 잔액은 0이었습니다. 최대 예약은 {'memory_mib': 192, 'cpu_milli': 400, 'spill_mib': 2048, 'slots': 1}로 예산을 넘지 않았습니다. 누적 시도·원래 생성 시각·180초 기한도 재시작으로 초기화되지 않았습니다. pending 작업이 있으면 새 운영 지표와 정상 회복 대기 전에는 새 worker가 시작되지 않았습니다.

최종 publication_intents는 0건, SQLite integrity_check는 OK였습니다. 게시 파일 7개의 SHA256과 D: 입력 6개의 SHA256을 확인했습니다. source credit은 0건이며 원천 DB는 실행 전후 모두 중지 상태였습니다. 종료 후 작업 영역의 프로세스와 잔여 spill은 없었습니다.

기존 worker 자동 복구 5개 시나리오와 22개 요청 기능 회귀도 통과했습니다. 상세 기록은 [controller 결과](file:///D:/Eidos-Reference-Archive/working/runtime/controller-recovery-20261020-111534/result.json), [worker 회귀](file:///D:/Eidos-Reference-Archive/working/runtime/automatic-recovery-20261020-112043/result.json), [기능 회귀](file:///D:/Eidos-Reference-Archive/working/runtime/functional-confirmed-20261020-111323/result.json), [journal 재계산과 바이너리 해시](file:///D:/Eidos-Reference-Archive/validation/controller-20261020-112418/summary.json)에 있습니다. 각 generation의 이벤트·stderr도 controller 결과 폴더에 보존했습니다.

단위 테스트 과정에서 Windows append 전용 journal 핸들로 tail 절단이 실패하는 문제를 발견해 읽기/쓰기 핸들과 명시적 seek로 수정했습니다. 중간 기록 손상은 자동 절단하지 않는 테스트도 통과했습니다.

이 결과는 관리형 Local controller 프로세스의 강제 종료·재기동 검증입니다. 운영 지표는 합성값이며 운영 부하 SLO·처리 용량, 기존 combo 수집·Backfill 전체 재기동, 호스트 전원 손실, 외부 sink의 exactly-once 처리를 인증하지 않습니다. [복구 계약](CONTROLLER-RECOVERY.md)을 참조하세요.
