# 보정 기록을 붙인 R3 반복 실행 (2026-11-15)

## 0. 문서 정보
- 일자: 2026-11-15 UTC
- 실행 기간: 2026-11-15 00:38-04:57 UTC (`run-repeat.sh` 00:38-02:30 UTC, `run-diag.sh` 02:31-04:57 UTC)
- 관련 PR: PR #63, PR #64, PR #66, PR #67 (병합 커밋 `8d9fa8e`), 브랜치 `calibrated-r3-repeat`
- 결과 파일: `experiments/vslice/results/v1-calibrated-r3-repeat.json`
- 증거 묶음: `experiments/vslice/evidence/calibrated-r3-repeat-20261115/`
- 호스트 환경: Intel Core Ultra 5 125H 노트북, 18개 논리 프로세서; 효율 클래스 1(P-cores) = 논리 프로세서 0, 1, 10-15; 효율 클래스 0 = 2-9, 16, 17 (`preflight.json`의 `lp_efficiency_class` 기준)
- 실행 바이너리 및 측정 잠금: `D:/vs/obin/prE2/verdandi-cdc.exe` (sha256 `2d8fc3b9...`), 잠금 파일 `D:/vs/measure.lock`

## 1. 결론
- Oracle R2+R3 실행의 R3 시간은 사전/사후 단일 지점 보정(`sha256_1mib`, `py_lcg`)과는 양의 상관관계를 보이지 않으며(피어슨 상관계수 각각 -0.201, -0.271), 전체 실행 기간 동안 기록된 호스트 `% Processor Time` 평균과 0.946의 강한 상관관계를 나타낸다 [관측].
- 관측된 15번의 Oracle 실행은 790 s를 경계로 빠른 그룹(8개 실행, 740.7-777.6 s, 호스트 시간 평균 7.07-8.33 %)과 느린 그룹(7개 실행, 797.6-849.8 s, 호스트 시간 평균 9.23-11.88 %)으로 나뉘며 이 표본에서 두 그룹 간 호스트 시간 평균 범위는 겹치지 않는다 [관측].
- 인위적으로 1개 단일 스레드 바쁜 Python 프로세스를 주입한 실행(diag-4, diag-5)에서 R3 시간이 990.4 s 및 878.0 s로 증가하여 느린 그룹 범위에 진입하거나 초과함을 확인하였다 [관측].
- 자연 발생적 느린 Oracle R3에 대해 실행 중 추가 호스트 CPU 부하는 데이터에 부합하는 설명 후보이며, 사전/사후 약 12초간 수행되는 지점 보정은 실행 도중 발생하고 사라지는 부하를 반영하지 못하나 전체 실행 기간의 지속적 호스트 기록은 이 설명 후보와 부합하는 것으로 해석된다 [추론].
- 실행 간 성능 비교 시 R3 단독 수치가 아닌 `host.csv`의 전체 실행 기간 호스트 `% Processor Time` 평균(및 기록된 경우 `% Processor Performance`)을 함께 병기하여 비교 기준으로 삼기로 결정하였다 [결정].
- 하네스가 이를 자체 기록하기 전까지, Oracle R2+R3 실행은 결과 확인 후 동일한 8개 빠른 실행에서 선정한 전체 실행 기간 호스트 `% Processor Time` 평균 범위(7.07-8.33 %)를 잠정적 비교 필터로 삼고(코드 퇴행 자체가 호스트 CPU를 높일 수도 있음), 범위 내 실행은 직접 비교하되 이를 초과하는 실행은 코드 퇴행이나 호스트 부하로 곧바로 보고하지 않고 조사(먼저 호스트 부하, 그 다음 코드)하기로 결정하였다 [결정].

## 2. 질문과 방법
- 질문:
  1. Oracle R2+R3의 R3 시간이 호스트 보정 지표와 함께 움직이는가?
  2. MySQL R2+R3 반복 실행에서도 유사한 경향이 나타나는가? (아울러 PR #67 문서 §8에서 언급된 Docker VM(WSL2) 측 미보정 문제를 점검함)
- 방법 및 스크립트:
  - `run-repeat.sh`: Oracle 및 MySQL R2+R3 교대 실행 (`oracle-calrep-prE2-1..3`, `mysql-calrep-prE2-1..3`, 00:38-02:30 UTC), 5초 간격 `host.csv` (`typeperf`) 기록을 수행하였다 [관측].
  - `run-diag.sh`: Oracle 실행 `oracle-calrep-diag-prE2-1..6` (02:31-04:57 UTC)을 수행하며, 5초 간격 `lp.csv`(논리 프로세서별 `% Processor Time`, `% Processor Performance`), `proc.csv`(실행 프로세스 유지 및 기타 프로세스 단일 열 합산 `% Processor Time`), 사전/사후 `probe.py`를 추가하였다 [관측].
  - 부하 유도 조건: diag-4 및 diag-5는 사전 점검 전부터 실행 종료 후까지 바쁜 단일 스레드 Python 프로세스 1개(`busy_processes=1`, `load.txt`)를 실행하였고, diag-6은 비교를 위해 부하 없이 실행하였다 [관측].
  - `probe.py`: `vm_sha256`(싱크 컨테이너 내부 256 MiB 0 대상 sha256 = Docker VM CPU), `oracle_cpu`(Oracle PDB 내 5,000,000회 반복 PL/SQL 루프), `oracle_scan`(`lot`, `inspection`, `defect`, `mes_audit` 대상 COUNT(*) 전체 스캔; 10 ms 해상도에서 0-40 ms로 나와 비교에 사용 불가)을 측정하였다 [관측].
  - `bundle.py`: 실행 결과 복사, LF 변환, 로컬 경로(`<repo>/<home>`) 및 호스트명(`<host>`) 익명화, 실행 종료 시점 기준 `host.csv`, `lp.csv`, `proc.csv` cut을 수행하였다 [관측].
  - `analyze.py`: 커밋된 증거를 바탕으로 `experiments/vslice/results/v1-calibrated-r3-repeat.json`을 재생성하였다 [관측].

## 3. 결과

### Oracle 자연 실행
호스트 기록이 있는 15번의 실행(PR #67 3번, PR #64 3번, PR #66 2번, 이번 작업 7번)의 결과는 다음과 같다. 그룹 경계 790 s는 실행 결과를 본 뒤에 정했다.

| 실행 ID | 그룹 | R3 (s) | read (s) | judge (s) | wait (s) | 호스트 `% Processor Time` 평균 (%) | `sha256_1mib` 이전/이후 (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `oracle-calrep-diag-prE2-2` | 빠름 | 740.7 | 17.2 | 77.0 | 319.2 | 7.33 | 536.96 / 523.47 |
| `oracle-calrep-diag-prE2-3` | 빠름 | 743.6 | 17.1 | 76.1 | 324.1 | 7.37 | 526.03 / 528.02 |
| `oracle-calrep-prE2-2` | 빠름 | 749.6 | 17.2 | 76.3 | 325.8 | 7.47 | 550.55 / 527.0 |
| `oracle-calrep-diag-prE2-6` | 빠름 | 758.6 | 17.1 | 76.9 | 321.4 | 7.16 | 547.88 / 534.96 |
| `oracle-calrep-diag-prE2-1` | 빠름 | 759.6 | 17.4 | 77.6 | 317.9 | 7.49 | 664.31 / 526.69 |
| `oracle-hostcal-prE2-6` | 빠름 | 764.6 | 17.7 | 77.2 | 331.4 | 7.52 | 518.51 / 515.92 |
| `oracle-hostcal-prE2-4` | 빠름 | 767.7 | 16.9 | 75.9 | 332.0 | 8.33 | 603.53 / 537.21 |
| `oracle-hostcal-prE2-5` | 빠름 | 777.6 | 17.3 | 75.8 | 341.0 | 7.07 | 526.13 / 514.21 |
| `oracle-sinkrestart-prE2-1` | 느림 | 797.6 | 19.2 | 85.3 | 335.5 | 9.23 | - |
| `oracle-sinkrestart-prE2-2` | 느림 | 801.7 | 19.5 | 84.9 | 333.7 | 9.47 | - |
| `oracle-preflight-prE2-4` | 느림 | 805.7 | 19.5 | 86.0 | 322.2 | 9.94 | - |
| `oracle-preflight-prE2-5` | 느림 | 816.6 | 19.7 | 85.8 | 334.7 | 9.4 | - |
| `oracle-calrep-prE2-1` | 느림 | 828.9 | 19.7 | 88.0 | 342.9 | 10.01 | 530.11 / 520.52 |
| `oracle-preflight-prE2-6` | 느림 | 842.9 | 20.9 | 91.2 | 352.0 | 11.41 | - |
| `oracle-calrep-prE2-3` | 느림 | 849.8 | 23.5 | 95.7 | 338.3 | 11.88 | 538.34 / 523.2 |

- 빠른 그룹은 8개 실행(`oracle-hostcal-prE2-4/-5/-6`, `oracle-calrep-prE2-2`, `oracle-calrep-diag-prE2-1/-2/-3/-6`)으로 R3 740.7-777.6 s, read 16.9-17.7 s, judge 75.8-77.6 s, wait 317.9-341.0 s, 전체 실행 호스트 `% Processor Time` 평균 7.07-8.33 %, `% Processor Performance` 평균 288.19-294.67을 기록하였다 [관측].
- 느린 그룹은 7개 실행(`oracle-preflight-prE2-4/-5/-6`, `oracle-sinkrestart-prE2-1/-2`, `oracle-calrep-prE2-1`, `oracle-calrep-prE2-3`)으로 R3 797.6-849.8 s, read 19.2-23.5 s, judge 84.9-95.7 s, wait 322.2-352.0 s, 전체 실행 호스트 `% Processor Time` 평균 9.23-11.88 %, `% Processor Performance` 평균 261.04-282.21(이 카운터는 보정된 2개 느린 실행에서만 기록됨)을 나타냈다 [관측].
- 777.6 s와 797.6 s 사이에는 실행 결과가 존재하지 않았으며, 이 표본에서 두 그룹 간 호스트 `% Processor Time` 평균은 겹치지 않는다 [관측].
- 15개 실행 전반에서 R3 대 전체 실행 호스트 `% Processor Time` 평균의 피어슨 상관계수는 0.946, read+judge 합계 대 호스트 평균은 0.971이다 [관측].
- 10개의 보정된 자연 Oracle 실행에서 R3 대 사전/사후 보정 평균의 피어슨 상관계수는 `sha256_1mib` -0.201, `py_lcg` -0.271로 보정 수치가 그룹을 구분하지 못한다 [관측].
- 사전 점검 시점의 호스트 CPU 수치도 그룹을 예측하지 못하여, host_before `% Processor Time` 중앙값은 calrep-1(느림, 828.9 s)에서 4.003 %, calrep-3(느림, 849.8 s)에서 3.026 %였으나 hostcal-5(빠름, 777.6 s)에서는 11.063 %를 기록하였다 [관측].
- 느린 실행 내부의 감속은 R3 전체에 걸쳐 분산되어 나타나며, calrep-1 대 calrep-2 비교 시 청크 수 기준 R3의 5개 연속 부분(경과 시간 기준이 아니며 calrep-2에서 각 부분은 약 114-130 s에 걸침) 및 각 테이블에서 read/judge chunk 중앙값이 더 높았다(INSPECTION 48/218 ms 대 42/193 ms; LOT 47/233 ms 대 37/205 ms; DEFECT 37.5/165.5 ms 대 34/139 ms) [관측].
- calrep-1(828.9 s, 느림)과 calrep-2(749.6 s, 빠름)는 동일한 워크트리, 동일한 바이너리에서 37분 간격으로 실행되었다 [관측].
- 빠른 진단 실행(diag-1, -2, -3, -6)에서 바쁜 시간의 93.6-94.9 %가 클래스 1 논리 프로세서에 위치하였고, 클래스 0 `% Processor Performance` 평균은 34.1-36.0, 클래스 1은 292.2-298.4였으며, Docker VM 프로세스(`vmmemWSL`)는 1개 논리 프로세서 기준 평균 65.99-67.55 %, 기타 프로세스는 23.67-36.63 %를 차지하였다 [관측].

### 부하 유도 실행
단일 스레드 바쁜 Python 프로세스 1개를 주입한 실행 결과는 다음과 같다.

| 실행 ID | 조건 | R3 (s) | read (s) | judge (s) | wait (s) | 호스트 `% Processor Time` 평균 (%) | `sha256_1mib` 이전/이후 (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `oracle-calrep-diag-prE2-4` | 바쁜 프로세스 1개 | 990.4 | 25.6 | 108.5 | 414.1 | 16.71 | 711.85 / 672.93 |
| `oracle-calrep-diag-prE2-5` | 바쁜 프로세스 1개 | 878.0 | 22.3 | 94.7 | 352.5 | 13.85 | 582.8 / 621.87 |
| `oracle-calrep-diag-prE2-6` | 부하 없음(비교) | 758.6 | 17.1 | 76.9 | 321.4 | 7.16 | 547.88 / 534.96 |

- diag-4는 R3 990.4 s, read 25.6 s, judge 108.5 s, wait 414.1 s, 호스트 평균 16.71 %, 보정 `sha256_1mib` 711.85 / 672.93 ms, `py_lcg` 733.18 / 594.06 ms를 나타냈다 [관측].
- diag-4의 사전 프로브는 VM sha256 359 ms, Oracle PL/SQL 루프 1340 ms였으며, 클래스 1 평균 사용률 31.65 %, 클래스 1 `% Processor Performance` 평균 233.8, 클래스 0 51.0, 클래스 1 바쁨 점유율 0.839, `vmmemWSL` 83.74 %, 기타 프로세스 68.34 %를 기록하였다 [관측].
- diag-5는 R3 878.0 s, read 22.3 s, judge 94.7 s, wait 352.5 s, 호스트 평균 13.85 %, 보정 `sha256_1mib` 582.8 / 621.87 ms, 사전 프로브 VM 473 ms, Oracle 루프 1480 ms, 클래스 1 `% Processor Performance` 평균 256.1, 클래스 0 48.5, 클래스 1 바쁨 점유율 0.9, `vmmemWSL` 75.6 %, 기타 프로세스 31.21 %를 기록하였다 [관측].
- 부하가 없던 직후 비교 실행 diag-6은 R3 758.6 s, 호스트 평균 7.16 %, 보정 `sha256_1mib` 547.88 / 534.96 ms였으며, 빠른 진단 실행들의 프로브는 VM sha256 278-337 ms, Oracle 루프 870-900 ms 범위였다 [관측].
- 18개 논리 프로세서 중 1개의 바쁜 추가 스레드 주입만으로 R3 시간이 느린 그룹 범위 내 또는 그 이상으로 이동하였으며, 이 조건에서는 보정 수치도 상승(`sha256_1mib` 582.8-711.85 ms 대 빠른 그룹 514.21-664.31 ms)하였다 [관측].

### MySQL
호스트 기록이 있는 5번의 실행 결과는 다음과 같다.

| 실행 ID | 출처 | R3 (s) | read (s) | judge (s) | wait (s) | 호스트 `% Processor Time` 평균 (%) | `sha256_1mib` 이전/이후 (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `mysql-preflight-prE2-2` | PR #64 | 465.2 | 9.5 | 69.4 | 0.1 | 12.22 | - |
| `mysql-preflight-prE2-4` | PR #64 | 433.9 | 8.7 | 69.2 | 0.1 | 10.96 | - |
| `mysql-calrep-prE2-1` | 이번 작업 | 444.1 | 8.5 | 66.0 | 0.1 | 12.35 | 590.56 / 520.22 |
| `mysql-calrep-prE2-2` | 이번 작업 | 456.1 | 9.3 | 70.1 | 0.1 | 12.47 | 543.96 / 546.3 |
| `mysql-calrep-prE2-3` | 이번 작업 | 480.2 | 10.2 | 74.8 | 0.1 | 13.95 | 575.28 / 556.89 |

- 호스트 기록이 있는 5개 실행(PR #64 `mysql-preflight-prE2-2/-4`, 본 작업 `mysql-calrep-prE2-1..3`)의 R3 시간은 433.9-480.2 s, 전체 실행 기간 호스트 `% Processor Time` 평균은 10.96-13.95 %였다 [관측].
- 본 작업의 세 실행은 각각 calrep-1 444.1 s(read 8.5 s, judge 66.0 s), calrep-2 456.1 s(read 9.3 s, judge 70.1 s), calrep-3 480.2 s(read 10.2 s, judge 74.8 s)를 기록하였다 [관측].
- 5개 실행에서 R3 대 호스트 평균의 피어슨 상관계수는 0.891이며, MySQL R3에서는 명확한 2개 그룹 분리가 나타나지 않는다 [관측].
- 이전 MySQL 실행 중 PR #63 청정 실행(411.9 s / 421.9 s)은 호스트 기록이 없으며, mysql-preflight-prE2-2(465.2 s)는 호스트 기록이 있고 호스트 기록이 있는 5개 MySQL 실행 중 하나이다 [관측].

## 4. 해석
- 유도 부하 실행(1개의 바쁜 프로세스)은 R3가 추가 호스트 부하에 민감함을 보여주며, 자연 발생적 느린 Oracle R3의 경우 실행 중 추가 호스트 부하는 데이터에 부합하는 설명 후보이다 [추론].
- `lp.csv` 기록에 기반할 때 추가 부하는 P-cores의 유효 성능(주파수)을 낮추고 코어를 공유하게 만들며, Docker VM(Oracle 및 싱크가 동작함)은 이에 민감하게 반응하는 것으로 해석된다(1개 바쁜 프로세스가 있던 diag-4 사전 프로브에서 VM sha256 359 ms, Oracle 루프 1340 ms였던 반면 빠른 진단 실행은 278-337 ms 및 870-900 ms 기록) [추론].
- 사전/사후 약 12초간 수행되는 지점 보정은 실행 도중 들어오고 나가는 부하를 놓치지만, 전체 실행 기간의 지속적 호스트 기록은 추가 호스트 부하라는 설명 후보와 부합한다 [추론].

## 5. 한계
- 자연 느린 실행 중에는 프로세스별 또는 프로세서별 세부 기록을 남긴 실행이 없었으므로(자연 진단 실행 4번은 모두 빠른 그룹에 속함), 자연 느린 실행에서 추가 호스트 부하를 유발한 구체적 프로세스는 확인되지 않았다 [근거 필요].
- 호스트 기록이 없던 PR #63의 청정 실행(Oracle 741.6 s / 752.6 s, MySQL 411.9 s / 421.9 s) 및 이전 실행 간극의 원인은 확정할 수 없으나, 빠른 그룹 범위(740.7-777.6 s)와는 부합한다 [근거 필요].
- 자연 추가 부하의 원천(다른 세션의 도구, 사용자의 응용 프로그램, OS 백그라운드 작업 등)은 식별되지 않았다 [근거 필요].
- `run-repeat.sh` 및 `run-diag.sh`는 `taskkill //F //IM typeperf.exe`로 typeperf를 종료하여(자신뿐만 아니라 호스트의 모든 typeperf 프로세스 대상) 별도의 정리 트랩을 설정하지 않으므로, 중단된 실행은 측정 잠금, 수집기 또는 바쁜 프로세스를 남겨둘 수 있으나 커밋된 12번의 실행은 정상 종료되었다 [관측].
- 향후 과제로 매 하네스 실행 종료 시 전체 실행 기간 호스트 카운터(및 기타 프로세스 CPU 합계)를 `summary.json`에 기록하여 각 실행이 자체 호스트 부하를 보고하도록 하는 개선안을 후속 작업으로 제안한다(이번 변경에는 포함하지 않음) [결정].

## 6. 결정
- 실행 결과 비교 시 R3 단독이 아닌 `host.csv`의 전체 실행 기간 호스트 `% Processor Time` 평균(및 기록된 경우 `% Processor Performance`)을 함께 병기하여 비교 기준으로 삼는다 [결정].
- 하네스가 이를 자체 기록하기 전까지, Oracle R2+R3 실행은 결과 확인 후 동일한 8개 빠른 실행에서 선정한 전체 실행 기간 호스트 `% Processor Time` 평균 범위(7.07-8.33 %)를 잠정적 비교 필터로 삼고(코드 퇴행 자체가 호스트 CPU를 높일 수도 있음), 범위 내 실행은 직접 비교하되 이를 초과하는 실행은 코드 퇴행이나 호스트 부하로 곧바로 보고하지 않고 조사(먼저 호스트 부하, 그 다음 코드)한다 [결정].
- PR #66에서 도입된 동일 세션 베이스라인 규칙을 유지한다 [결정].

## 7. 실행 중 사고와 조치
- (a) `run-diag.sh`의 최초 복사본이 `pwd`를 MSYS 형식으로 구성하여 Python이 `C:\c\Users\...` 경로를 전달받았고, 이로 인해 `oracle-calrep-diag-prE2-1`에 사전 프로브가 기록되지 않았다. 이후 임시 shim을 해당 경로에 두어 `oracle-calrep-diag-prE2-3` 종료 후 제거될 때까지 프로브를 실행하였으며, 커밋된 `run-diag.sh`는 `pwd -W`를 사용하도록 수정하고 이를 문서화하였다 [관측].
- (b) `probe.py`가 컨테이너 전환 전에 `SERVEROUTPUT`을 설정하여 diag-1의 사후 프로브 및 diag-2의 사전 프로브에서 Oracle 프로브 출력이 출력되지 않았다. 컨테이너 전환(`ALTER SESSION SET CONTAINER`) 이후에 `SET SERVEROUTPUT`을 호출하도록 수정하였다 [관측].
- (c) 실행 후 재빌드 없이 기록된 `observations/collector-build.txt`에 따르면, 현재 워크트리와 PR #67 워크트리의 `src/intake-pg/target/classes`(19개 파일)는 동일한 트리 sha256을 가지며, `target/lib`는 PR #67 워크트리에만 존재하는 2개 파일 이름(`debezium-connector-sqlserver-3.7.0.Final.jar`, `mssql-jdbc-12.4.2.jre8.jar`)만 달랐다 [관측].
- 12번의 하네스 실행은 모두 통과하였다(종료 코드 0, `summary`의 `passed` true) [관측].

## 8. 증거 묶음
- `scripts/`: 실행 및 진단 자동화 스크립트 5개 (`run-repeat.sh`, `run-diag.sh`, `probe.py`, `bundle.py`, `analyze.py`) [관측].
- `runs/`: 12번의 하네스 실행 결과 디렉터리(`oracle-calrep-prE2-1..3`, `mysql-calrep-prE2-1..3`, `oracle-calrep-diag-prE2-1..6`) [관측].
- `MANIFEST.json`: 커밋된 모든 파일의 크기와 sha256 목록(유효하지 않은 UTF-8 바이트가 포함된 MySQL `collector.err` 파일 3개는 cp949 디코딩 및 대체 처리 내역 기록) [관측].
- `observations/collector-build.txt`: 실행 후(그 사이 재빌드 없음) 기록되었으며, `src/intake-pg/target/classes`(19개 파일)가 본 작업 트리와 PR #67 작업 트리에서 동일한 트리 sha256을 가지고 `target/lib`는 PR #67 작업 트리에만 존재하는 2개 파일 이름(`debezium-connector-sqlserver-3.7.0.Final.jar`, `mssql-jdbc-12.4.2.jre8.jar`)만 다름을 기록한다 [관측].
- `README.md`: 증거 묶음 설명, 재현 방법 및 개인정보 보호 처리 내역 기술 [관측].
