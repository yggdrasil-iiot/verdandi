# A/A 기준선 검증 (2026-10-20)

Eidos 작업이 0인 상태에서 동결된 운영 gate를 연속 창으로 반복해, gate가 Eidos 없이 얼마나 자주 실패하는지 측정했다. A/B 판정(Eidos on/off)이 의미를 가지려면 이 A/A 실패율이 0에 가까워야 한다.

## 방법

- harness: `experiments/control/baseline_aa.py`, 분석: `experiments/control/analyze_baseline_aa.py`
- 재현: `python tools/run_experiment.py baseline_aa --run-heavy`. 기본값은 예열 180초와 93초 창 24개다.
- 부하 생성기 `ops.py`·`host_probe.py`, `ramp_final.py`의 `gate()`, `frozen-limits.json`을 그대로 썼다. Eidos 바이너리는 실행하지 않았다.
- 창마다 다음을 기록했다: 독립 heartbeat 지연(VM·Windows), 프로세스별 CPU·I/O, PostgreSQL dead tuple·checkpoint·autovacuum·WAL 통계.
- 원천 컨테이너는 실행 전의 정지 상태로 복원했다.
- 호스트는 공유 상태 그대로였다. 다른 에이전트 세션, 테스트·서버 프로세스, ChatGPT가 실행 중이었고 explorer.exe가 약 1.7코어를 상시 사용했다. 정리하지 않은 것은 의도한 선택이다.
- 원자료: `D:/Eidos-Reference-Archive/working/runtime/baseline-aa-shared-20261020/`

## 결과

| 항목 | 값 |
|---|---|
| 창 | 24 |
| 실패 | 4 (w04, w08, w11, w24) |
| A/A 실패율 | 16.7%, 단측 95% 상한 34.2% |
| 주된 실패 항목 | Linux scheduled p99 (8건 중 7건이 scheduled) |

- **실패는 짧은 정지 하나로 결정된다.** 실패한 창에서 Linux 예정 지연이 100ms를 넘은 초는 1~3초뿐이다. 93초 창의 p99는 약 1초 분량의 밀린 요청으로 넘어간다. 그래서 정지 한 번이 창 전체를 실패로 만든다.
- **정지는 호스트 이벤트와 겹친다.** w04에서는 SearchIndexer의 쓰기와 C: 1,040 writes/s가 같은 초에 있었고 호스트 CPU가 51%로 튀었다. w24에서는 vmmemWSL이 5.5코어로 급증했고 호스트 CPU가 75%까지 올랐다. 같은 시점에 VM 내부 heartbeat 최대 지연도 13~28ms로 커졌다.
- **원천 DB 상태는 원인이 아니다.** `operational` dead tuple은 약 7.2~8.2천으로 일정했고 autovacuum은 0회였다. checkpoint는 약 5분 주기로 돌았다. 실패 창 중 3개가 checkpoint와 겹쳤지만, checkpoint가 있었던 다른 창 5개는 통과했다.
- **잡음 구간과 조용한 구간이 따로 있다.** w01~w11은 11창 중 3개가 실패했고, w12~w23은 12창 모두 통과했다(Linux p99 약 8.7ms). 외부 부하의 시간 변화로 보인다.
- **Windows 프로브의 타이머 오차가 재확인됐다.** Windows heartbeat p99는 정상 구간에서도 16.5ms다. 그래서 Windows scheduled p99(약 24ms)는 RTT(약 10ms)보다 늘 14ms쯤 높다. 이 차이는 원천 지연이 아니라 Python 프로브의 Windows 타이머 해상도에서 나온다.

## 해석

- 이 환경에서는 Eidos가 아무 영향을 주지 않아도 한 창이 실패할 확률이 약 17%다. "3회 모두 통과" 규칙이라면 영향이 없어도 통과 확률은 약 58%(0.833³)에 그친다. 2026-10-19 무부하 대조군의 실패는 이 잡음 수준과 모순되지 않는다.
- 따라서 현재 gate와 환경으로는 운영 지연 실패를 Eidos 탓으로 돌릴 수 없다. 반대로 통과 기록을 용량 인증의 근거로 쓸 수도 없다.
- 이번 결과는 공유 호스트 조건의 측정이다. 외부 앱을 정리한 상태의 비교 실행은 아직 하지 않았다.

## 다음 단계 후보

1. 외부 앱을 정리한 상태와 전용 호스트에서 같은 A/A를 실행해 실패율이 0에 가까워지는지 확인한다.
2. 동시에 독립 heartbeat로 감지한 호스트 정지는 Eidos 실패가 아닌 `UNKNOWN`으로 분리하는 gate 규칙을 검토한다. 단, 동결 기준을 바꾸는 일이므로 사전 등록이 필요하다.
3. Windows 프로브 타이머를 고해상도로 교체할지 결정한다. 교체하면 Windows scheduled 기준을 다시 동결해야 한다.
4. A/B는 A/A와 같은 harness로 번갈아 실행하고, 실패율 차이를 통계적으로 비교한다.
