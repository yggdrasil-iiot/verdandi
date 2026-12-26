# 부하 실행의 기타 프로세스 CPU 출처 (2026-11-15)

## 0. 문서 정보
- 일자: 2026-11-15 [관측]
- 관련 문서: docs/HOST-RUN-LOADED-20261115.md (PR #70), docs/HOST-RUN-SAMPLER-20261115.md (PR #69) [관측]
- 증거 묶음: experiments/vslice/evidence/host-run-attribution-20261115/ [관측]
- 결과 파일: experiments/vslice/results/v1-host-run-attribution.json [관측]

## 1. 요약
PR #70의 유도 부하 실행에서 하네스의 other_processes_pct 평균은 158.14로, 부하가 없던 PR #69 실행의 28.16에 비해 크게 높았다. 바쁜 프로세스(busy process)가 약 100포인트를 설명하지만, 하네스가 프로세스 이름을 저장하지 않아 약 30포인트의 출처가 규명되지 않았다. 이에 따라 동일 부하 환경에서 프로세스별 typeperf 기록을 수집하는 추가 실행(oracle-hostrun-attr-prE2-1)을 수행하여 미귀속 30포인트의 출처를 조사했다.

- 바쁜 프로세스는 run 구간에서 98.1포인트를 기록하여, 약 30포인트의 추가분은 바쁜 프로세스 자체의 영향이 아님을 확인했다 [관측].
- 바쁜 프로세스를 제외한 기타 프로세스 점유(56.11포인트)는 본 실행의 일부가 아닌 호스트 프로세스들에 분산되어 있었으며, 가장 큰 비중은 Claude 데스크톱 앱(22.7포인트)이었고 WUDFHost(8.01), System(7.55), dwm(7.07)이 뒤를 이었다 [관측].
- PR #69 실행에는 프로세스별 기록이 없어 어떤 프로세스가 부하 없는 실행 대비 증가했는지 입증할 수 없으나, 약 28~30포인트의 격차는 Claude 앱 점유율 및 구간별 변동 폭(idle 51.35 대비 20~28)과 유사한 크기이므로 측정 호스트에서 실행된 에이전트 도구의 활동 변동이 원인 후보이나 입증되지는 않았다 [추론].
- 하네스 자체 샘플러의 other_processes_pct는 프로세스별 기록으로 재구성한 합계와 평균적으로 같은 수준이었다(부호 있는 평균 차이 -0.04, 절대 차이 평균 5.28포인트) [관측].
- 하네스 실행의 other_processes_pct는 동일 호스트에서 구동 중인 에이전트 도구를 포함하는 호스트 환경 측정값이므로, 프로세스별 기록 없이는 수십 포인트 수준의 차이를 부하나 코드의 영향으로 귀속하지 않기로 결정했다 [결정].

## 2. 방법
- PR #70과 동일한 부하(단일 스레드 Python 바쁜 프로세스 1개), measurement lock, 동일 바이너리(bin.sha 2d8fc3b9...), 동일 수집기 클래스 트리(4eabfa91...) 환경에서 1회의 추가 실행(oracle-hostrun-attr-prE2-1, 스크립트 scripts/run-attr.sh)을 수행했다 [관측].
- 실행은 3개 구간으로 구분했다: idle(바쁜 프로세스 없음, 하네스 없음; 09:43:59 UTC, 120초), hog(바쁜 프로세스 단독 실행; 09:46:04 UTC, 60초), run(바쁜 프로세스와 하네스 Oracle R2+R3 병행 실행; 하네스 윈도우 09:47:34~10:13:43 UTC) [관측].
- 5초 간격의 프로세스별 typeperf(`\Process(*)\% Processor Time` 및 `\Process(*)\ID Process`) 데이터를 수집했다: idle 구간용 proc-idle.csv, 그리고 바쁜 프로세스 시작 후 하네스 시작 전에 구동한 proc.csv를 사용했다 [관측].
- typeperf는 하네스의 자체 샘플러가 preflight 종료 시점에 프로세스 인스턴스를 확정하는 것과 마찬가지로 시작 시점에 프로세스 인스턴스를 고정한다 [관측].
- 명령줄 확인을 통해 식별한 하네스, 바쁜 프로세스, 외부 typeperf의 PID를 roles.txt에 저장했다(명령줄 자체는 기록하지 않음) [관측].
- analyze.py는 각 PID 평균을 역할 또는 이미지 이름별로 그룹화하고, hostrun.parse()의 동작과 동일하게 하네스 PID 및 하네스 제외 대상 이름(vmmem*, docker*, com.docker*; _Total 및 Idle 제외)을 제외했다 [관측].
- bundle.py는 프로세스별 파일을 긴 행(time, pid, name, pct)으로 축약했으며, 파일 전체에서 개별 PID 평균이 0.5포인트 이상인 이미지 이름과 하네스가 제외하는 이름(hostrun.RUN_NAMES)만 유지하고 나머지는 'other'로 통합했다 [관측].
- 전체 프로세스 목록(pids-*.txt)은 증거 묶음에 포함하지 않고 아카이브 실행 디렉터리에만 보관했다 [관측].
- 하네스의 각 샘플을 3초 이내에서 가장 가까운 재구성 샘플과 짝지었으며(311쌍), 부호 있는 평균 차이는 -0.04포인트, 절대 차이는 평균 5.28, 중앙값 3.6, p90 12.15, 최대 30.96포인트였다 [관측].
- 샘플별 차이는 두 typeperf가 서로 다른 시각에 표본을 뜨기 때문으로 보이며, 구간 평균에서는 서로 상쇄된다 [추론].
- 이름 제외는 hostrun.parse()와 같게 적용했다: bundle.py는 하네스가 제외하는 이름(vmmem*, docker*, com.docker*)을 점유가 작아도 'other'로 합치지 않고 이름을 유지한다(외부 1차 검토 반영) [관측].
- 복원된 run 구간 평균은 154.21포인트였고, 하네스 기록 평균은 153.96포인트였다 [관측].

## 3. 결과
- 실행 검증 결과 통과(passed)했으며, R3 소요 시간은 959.1초(read 25.1초, judge 99.6초, wait 409.6초)였다 [관측].
- 하네스 지표: % Processor Time 평균 15.31 % (n=311), % Processor Performance 246.49, other_processes_pct 153.96, quiet false, 하네스 오류 없음(PR #70: R3 987.4초, 15.45 %, other 158.14) [관측].
- 구간별 그룹 평균(단일 논리 프로세서 기준 포인트, 최소 1개 구간에서 0.5 이상인 그룹) 및 합계는 다음과 같다:

| 그룹 / 프로세스 | idle (n=22) | hog (n=10) | run (n=313) |
| :--- | :---: | :---: | :---: |
| busy | - | 98.21 | 98.10 |
| claude | 51.35 | 19.80 | 22.70 |
| WUDFHost | 9.32 | 3.78 | 8.01 |
| dwm | 9.13 | 10.26 | 7.07 |
| System | 7.77 | 3.81 | 7.55 |
| MsMpEng | 6.51 | 0.22 | 0.99 |
| other (미유지 이름) | 5.63 | 5.53 | 5.69 |
| GoogleDriveFS | 1.28 | 1.02 | 1.53 |
| wpmsvc | 0.62 | 0.19 | 0.64 |
| wsl | - | - | 1.09 |
| Memory Compression | - | - | 0.66 |
| **other 합계 (other total)** | **91.63** | **142.99** | **154.21** |
| **busy 제외 합계 (other minus busy)** | **91.63** | **44.78** | **56.11** |
| vmmemWSL (이름 제외) | 10.14 | 8.18 | 82.60 |
| com.docker.backend (이름 제외) | 0.13 | 0.16 | 6.30 |

- 바쁜 프로세스는 run 구간의 5등분한 각 구간(fifths)에서 98.0~98.2를 유지했다 [관측].
- claude(Claude 데스크톱 앱의 16개 PID 합산)의 run 구간 5등분 값은 20.58, 21.26, 28.03, 21.86, 21.84였으며, idle 구간에서는 51.35였다 [관측].

## 4. 해석
- 약 30포인트의 미귀속분은 바쁜 프로세스에 의한 것이 아니다(바쁜 프로세스는 약 98 수준이며 그 이상이 아님) [관측].
- 본 실행에서 바쁜 프로세스를 제외한 기타 포인트(56.11)는 실행의 일부가 아닌 호스트 프로세스들에 분산되어 있었으며, 가장 큰 비중은 Claude 데스크톱 앱(22.7)이고 WUDFHost, System, dwm(각각 약 7~8)이 그 뒤를 이었다 [관측].
- PR #69의 quiet 실행에는 프로세스별 기록이 없으므로, 이들 프로세스 중 어느 것이 quiet 실행에 비해 부하 실행에서 높았는지는 입증할 수 없다 [관측].
- 약 28~30포인트의 차이는 Claude 앱의 점유 비중 및 구간 간 변동 폭(idle 51.35 대비 이후 약 20~28)과 유사한 규모이므로, 측정 대상 호스트에서 실행된 에이전트 세션 도구 자체의 활동 변동이 원인 후보에 해당하며 입증된 원인은 아니다 [추론].
- 하네스 자체 샘플러의 other_processes_pct는 구간 평균에서 프로세스별 재구성 합계와 같은 수준이었으나(부호 있는 평균 차이 -0.04), 샘플 단위로는 절대 차이 평균 5.28포인트(최대 30.96)가 있었다 [관측].

## 5. 한계
- 1회의 단일 실행 결과에 기반한다 [관측].
- 프로세스별 기록이 포함된 quiet 실행이 아직 없어 비교를 위한 프로세스별 기준선(baseline)이 부재하다 [근거 필요].
- Claude 앱의 CPU 점유율은 당시 호스트의 세션에서 수행한 동작에 따라 달라지나, 세션 동작 내용은 기록되지 않았다 [근거 필요].
- 하네스가 제외하는 이름을 뺀, 프로세스별 0.5포인트 미만의 이름은 'other'로 통합되어 개별 식별이 불가능하다 [관측].

## 6. 결정
- 하네스 실행의 other_processes_pct는 동일 호스트에서 실행되는 에이전트 도구를 포함하는 호스트 환경 측정값이므로, 프로세스별 기록 없이는 실행 간 수십 포인트 수준의 차이를 부하나 코드의 영향으로 귀속하지 않는다 [결정].
- 출처 규명이 필요한 경우 run-attr.sh와 같이 프로세스별 데이터를 기록하며, 기준선 확보를 위한 후속 조치로 동일한 기록 방식을 적용한 quiet 실행을 수행한다 [결정].

## 7. 증거 묶음
- 전체 실행 디렉터리 위치: D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-hostrun-attr-prE2-1 [관측]
- 증거 묶음(experiments/vslice/evidence/host-run-attribution-20261115/) 구성 파일: scripts/run-attr.sh, scripts/bundle.py, scripts/analyze.py, runs/oracle-hostrun-attr-prE2-1/ (preflight.json, summary.json, 실행 종료 시점에 절단된 host.csv 및 proc.csv, proc-idle.csv, roles.txt, segments.txt, load.txt, run.log, reconcile.jsonl, collector.jsonl, collector.err, catchup.jsonl, steps.json, bin.sha, exit.txt), observations/run-1.log, observations/collector-build.txt, MANIFEST.json [관측]
