# 부하 유도 실행의 하네스 호스트 기록 (2026-11-15)

## 0. 문서 정보
- 날짜: 2026-11-15 [관측]
- 관련 문서: docs/HOST-RUN-SAMPLER-20261115.md (PR #69), docs/CALIBRATED-R3-REPEAT-20261115.md (PR #68) [관측]
- 증거 위치: experiments/vslice/evidence/host-run-loaded-20261115/ [관측]
- 결과 파일: experiments/vslice/results/v1-host-run-loaded.json [관측]

## 1. 요약
- PR #69는 모든 하네스 실행에 전역 호스트 샘플러(`preflight.json`의 `host_run`, `summary.json`의 `preflight.host_run`)를 도입했으나, 당시 유일한 검증 실행이었던 `oracle-hostrun-prE2-1`은 조용한 상태였으며 부하 유도 또는 고부하 상황에서의 하네스 동작은 미측정 상태(`[근거 필요]`)로 남겨졌다 [관측].
- 본 실행은 해당 공백을 해소하기 위해 수행되었으며, 부하 유도 상태에서 `oracle-hostrun-load-prE2-1` 실행(Oracle R2+R3, 2026-11-15 07:50:15-08:17:47 UTC)을 완료하여 exit 0, passed true, 하네스 에러 없음을 확인했다 [관측].
- R3 소요 시간은 987.4 s로 PR #69의 조용한 실행(776.7 s) 대비 +210.7 s 증가했다 [관측].
- 하네스 자체 샘플러의 `% Processor Time` 평균은 15.45 %로 잠정 Oracle 전용 대역 상한(8.33 %)을 초과하여 `quiet` 플래그가 false로 정상 판정되었다 [관측].
- 동일 구간 외부 `host.csv` 평균(15.44 %)과의 차이는 0.01 pt로 PR #69에서 제시한 허용 오차(0.5 pt) 이내로 일치했다 [관측].

## 2. 방법
- 부하 유도 방식은 PR #68 diag-4/diag-5와 동일하게 중지 파일이 존재할 때까지 단일 스레드 바쁜 루프(busy loop while a stop file exists)를 수행하는 Python 프로세스 1개를 사전 점검(preflight) 전에 시작하고 실행 종료 후에 중지했다 (`load.txt` `busy_processes=1`, `scripts/run-loaded.sh`) [관측].
- 부하 프로세스는 실행 자체 프로세스가 아니므로 하네스 집계에서 호스트 전체 사용률뿐만 아니라 `other_processes_pct`(논리 프로세서 1개 상당인 약 100 pt 예상)에 산입된다 [추론].
- 교차 검증을 위해 PR #68과 동일한 카운터를 기록하는 5초 주기 외부 `host.csv`를 병행 실행했으며, 외부 `typeperf` 프로세스는 커맨드라인에서 조회한 PID(PID 18760 확인, 실행 후 잔여 없음, `observations/run-1.log`)를 통해 종료했다 [관측].
- 측정 락 `D:/vs/measure.lock`을 획득한 후 실행 완료 시점에 해제했다 [관측].
- 바이너리는 PR #69 실행과 동일하며(`prE2`, `bin.sha` 일치), 수집기 클래스 트리 해시 역시 동일하다 (`4eabfa91...`, `observations/collector-build.txt`) [관측].
- 호스트 환경은 18개 논리 프로세서를 갖춘 노트북(Intel Core Ultra 5 125H)이다 [관측].

## 3. 결과
- 실행 식별자 및 상태: `oracle-hostrun-load-prE2-1`, Oracle R2+R3, 2026-11-15 07:50:15-08:17:47 UTC, exit 0, passed true, 하네스 에러 없음 [관측].
- R3 소요 시간은 987.4 s(401 청크; read 25.2 s, judge 107.1 s, wait 420.6 s)이며, 조용한 PR #69 실행(776.7 s; read 18.5 s, judge 79.7 s, wait 343.6 s) 대비 +210.7 s 증가했다 [관측].
- 하네스 `host_run`의 `% Processor Time`은 n 319, 평균 15.45 %, 중앙값 14.38 %, p90 20.42 %를 기록했다 [관측].
- 동일 구간 외부 `host.csv`의 `% Processor Time`은 n 320, 평균 15.44 %, 중앙값 14.45 %, p90 20.35 %이며, 하네스 기록과의 차이는 0.01 pt로 PR #69의 허용 오차 0.5 pt 이내이다 [관측].
- 외부 `typeperf` 시작부터 실행 종료까지의 넓은 PR #68 방식 구간 `% Processor Time` 평균은 15.42 % (n 328)이다 [관측].
- `% Processor Performance`는 하네스 평균 236.36 (n 318), 동일 구간 `host.csv` 평균 236.62로 차이는 -0.26이며, 조용한 실행(283.98) 대비 47.62 감소했다 [관측].
- `other_processes_pct`는 하네스 평균 158.14 (중앙값 156.69, p90 185.32)로 조용한 실행(28.16) 대비 +129.98 pt 증가했다 [관측].
- 18개 논리 프로세서 기준 129.98 pt 증가는 호스트 전체 7.22 pt 상승에 해당하며, 실제 호스트 `% Processor Time` 평균은 7.48 pt 상승(15.45 % 대 7.97 %)했다 [관측].
- `quiet` 플래그는 false(평균 15.45 % > 잠정 Oracle 전용 대역 상한 8.33 %)이며, 외부 넓은 구간 기준 역시 quiet가 아님을 나타냈다 [관측].
- `summary.json` 축약형은 `preflight.json` 기록과 일치하며, 저장된 샘플로부터 재계산한 통계는 세 계열 모두 원본 기록과 일치했다 [관측].
- PR #68 diag-4(동일 부하)는 R3 990.4 s (read 25.6 s, judge 108.5 s, wait 414.1 s), 외부 `host.csv` 평균 16.71 %를 기록했다 [관측].
- PR #68 diag-5(동일 부하)는 R3 878.0 s (read 22.3 s, judge 94.7 s, wait 352.5 s), 외부 `host.csv` 평균 13.85 %를 기록했다 [관측].
- PR #68의 조용한 빠른 대역은 R3 740.7-777.6 s 및 호스트 평균 7.07-8.33 %였으며, 자연적인 느린 대역은 R3 797.6-849.8 s 및 호스트 평균 9.23-11.88 %였다 [관측].

| 계측 항목 | 본 실행 (`oracle-hostrun-load-prE2-1`) | PR #69 조용한 실행 (`oracle-hostrun-prE2-1`) | PR #68 diag-4 (동일 부하) | PR #68 diag-5 (동일 부하) |
| :--- | :--- | :--- | :--- | :--- |
| 부하 상태 | 유도 부하 (Python 1프로세스) | 조용함 (부하 없음) | 유도 부하 (Python 1프로세스) | 유도 부하 (Python 1프로세스) |
| R3 전체 시간 (s) | 987.4 | 776.7 | 990.4 | 878.0 |
| R3 read 시간 (s) | 25.2 | 18.5 | 25.6 | 22.3 |
| R3 judge 시간 (s) | 107.1 | 79.7 | 108.5 | 94.7 |
| R3 wait 시간 (s) | 420.6 | 343.6 | 414.1 | 352.5 |
| 하네스 `% Processor Time` 평균 (%) | 15.45 (n=319) | 7.97 | - | - |
| 동일 구간 외부 `host.csv` 평균 (%) | 15.44 (n=320) | 7.99 | - | - |
| PR #68 방식 넓은 구간 외부 `host.csv` 평균 (%) | 15.42 (n=328) | 8.06 | 16.71 | 13.85 |
| 하네스 `% Processor Performance` 평균 | 236.36 (n=318) | 283.98 | - | - |
| 하네스 `other_processes_pct` 평균 | 158.14 | 28.16 | - | - |
| `quiet` 플래그 | false | true | - | - |

## 4. 해석
- 외부 파일 없이 하네스 자체 샘플러만으로 이 부하 유도 실행을 `quiet=false`로 판정했다 [관측].
- `other_processes_pct`의 상승은 주입한 실행 외부 부하(바쁜 프로세스 1개)와 부합한다 [추론].
- 다만 이 계열만으로 외부 호스트 간섭과 코드 회귀를 구별할 수는 없다. 실행 도중 시작된 외부 프로세스와 Docker VM을 공유하는 무관한 컨테이너 부하는 이 계열에 잡히지 않으며(`docs/HOST-RUN-SAMPLER-20261115.md` 5절), 확인된 것은 한 종류의 부하 1회뿐이다 [추론].
- `other_processes_pct`의 증가량(+129.98 pt)은 단일 바쁜 프로세스의 이론적 기대치(~100 pt)보다 크며, 프로세스별 이름이 저장되지 않아 남은 약 30 pt의 구체적 발생 원인은 귀속되지 않았다 [근거 필요].
- 부하 상태에서 `% Processor Performance`가 저하된 것(283.98 -> 236.36)은 외부 부하가 실효 P-core 성능을 떨어뜨린다는 PR #68의 `lp.csv` 계측 결과와 일치한다 [추론].
- 본 실행의 R3 시간(987.4 s)은 PR #68의 유도 부하 실행 범위(878.0-990.4 s) 내에 위치하며, 자연 발생적 느린 실행 대역(797.6-849.8 s)을 상회함을 확인했다 [관측].

## 5. 한계
- 단 1회의 부하 유도 실행만을 계측한 결과이다 [관측].
- 단일 종류의 부하(단일 스레드 바쁜 루프 1개)만을 검증 대상으로 삼았다 [관측].
- 단일 노트북 하드웨어 환경에서만 계측되었다 [관측].
- Oracle R2+R3 환경만을 대상으로 측정되었다 [관측].
- 본 실행에서는 하네스가 논리 프로세서별 데이터(`lp.csv`)를 기록하지 않았다 [관측].
- `quiet` 대역 판정 기준(8.33 %)은 여전히 잠정적인 Oracle 전용 기준이다 [관측].
- MySQL 및 SQL Server 대상의 부하 유도 실행은 수행되지 않았다 [관측].

## 6. 결정
- `quiet` 판정 기준은 잠정적 Oracle 전용 대역(8.33 %)으로 유지한다 [결정].
- `quiet`가 false인 실행을 분석할 때 `other_processes_pct`를 최우선으로 검토하여, 코드 회귀를 의심하기 전에 실행 외부 호스트 부하 요인을 먼저 확인한다(PR #68 §6 분석 순서: 호스트 우선, 그 다음 코드) [결정].
- 통상적인 실행에서는 PR #69의 결정에 따라 외부 `host.csv` 병행 측정을 생략하며, 본 실행의 외부 측정은 교차 검증 목적으로만 한정하여 유지한 것이다 [결정].

## 7. 증거 묶음
- `scripts/run-loaded.sh`: 부하 유도 실행 스크립트 [관측].
- `scripts/bundle.py`: PR #69 스크립트를 기반으로 본 실행명을 반영한 패키징 스크립트 [관측].
- `scripts/analyze.py`: 하네스 대 `host.csv` 비교 및 PR #69 조용한 실행과의 비교를 수행하여 `results/v1-host-run-loaded.json`을 작성하는 분석 스크립트 [관측].
- `runs/oracle-hostrun-load-prE2-1/`: 실행 아티팩트 디렉터리(`preflight.json`, `summary.json`, 실행 종료 시점 절단 `host.csv`, `load.txt`, `run.log`, `reconcile.jsonl`, `collector.jsonl`, `collector.err`, `catchup.jsonl`, `steps.json`, `bin.sha`, `exit.txt`) [관측].
- `observations/run-1.log`: 외부 `typeperf` PID 확인(18760) 및 프로세스 잔여 없음 로그 [관측].
- `observations/collector-build.txt`: 수집기 클래스 트리 해시(`4eabfa91...`) 기록 [관측].
- `MANIFEST.json`: 증거 묶음 매니페스트 파일 [관측].
- `store/`, `dbz-state/`, `control/`을 포함하는 전체 실행 디렉터리는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-hostrun-load-prE2-1`에 보존된다 [관측].
