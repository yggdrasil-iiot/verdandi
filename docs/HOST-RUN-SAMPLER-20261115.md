# 실행 전체 호스트 부하 기록 (2026-11-15)

## 0. 문서 정보

- 날짜: 2026-11-15 UTC. [관측]
- 검증 실행 기간: 2026-11-15 05:42:08 ~ 06:05:25 UTC. [관측]
- 관련 PR: PR #67, PR #68 (머지 커밋 `2c9e233`). [관측]
- 관련 코드 파일: `experiments/vslice/hostrun.py`, `experiments/vslice/preflight.py`, `experiments/vslice/v1_reconcile.py`, `experiments/vslice/v1_reconcile_mysql.py`, `experiments/vslice/v1_reconcile_mssql.py`, `experiments/vslice/v1_reconcile_oracle.py`, `experiments/vslice/test_preflight.py`. [관측]
- 결과 파일: `experiments/vslice/results/v1-host-run-sampler.json`. [관측]
- 증거 묶음: `experiments/vslice/evidence/host-run-sampler-20261115/`. [관측]
- 측정 락: `D:/vs/measure.lock`. [관측]
- 호스트 CPU: Intel Core Ultra 5 125H. [관측]

## 1. 요약

- PR #68 (`docs/CALIBRATED-R3-REPEAT-20261115.md`)에 따르면 실행 전후의 시점별 호스트 캘리브레이션(PR #67)은 빠른 Oracle R3 실행(740.7~777.6초)과 느린 실행(797.6~849.8초)을 분리하지 못했으나, 실행 전체에 걸친 호스트 `\Processor(_Total)\% Processor Time` 평균값(7.07~8.33% 대 9.23~11.88%, 15회 실행 기준 피어슨 상관계수 0.946)은 이를 명확히 분리했다. [관측]
- 인위적으로 유도된 단일 스레드 비지(busy) 프로세스 1개는 지연 현상을 재현했다(R3 990.4초 및 878.0초). [관측]
- 지금까지 실행 전체 부하 수치는 외부 실행 스크립트(`run-repeat.sh`, `run-diag.sh`)가 작성한 `host.csv`를 통해서만 획득되었으며, PR #68 5절에서는 이를 하네스 자체에서 직접 기록할 것을 제안했다. [관측]
- 본 변경에서는 신규 모듈 `experiments/vslice/hostrun.py`를 추가하고 `experiments/vslice/preflight.py`에 연동하여 하네스가 실행 전체의 호스트 부하를 자체 기록하도록 구현했다. [결정]
- 하네스가 `require()`를 호출하면 `preflight` 검사 통과 직후 백그라운드 `typeperf` 샘플러가 시작되며, 실행 종료 시 `after()`에서 사후 캘리브레이션 이전에 샘플러를 중지하고 통계를 집계하여 `<out>/preflight.json` 및 `summary.json`에 기록한다. [관측]
- 실제 Oracle R2+R3 검증 실행(`oracle-hostrun-prE2-1`)에서 하네스 `host_run`이 계측한 `% Processor Time` 평균은 7.97%였고, 외부 `host.csv`를 하네스 구간으로 한정한 평균은 7.99%로 차이는 -0.02%p에 불과하여 사전 설정 허용치인 0.5%p 이내로 일치함을 확인했다. [관측]
- 향후 모든 하네스 실행은 자체적으로 실행 전체 호스트 부하(`host_run`)를 기록하므로, 부하 비교를 위해 외부 `host.csv`에 의존할 필요가 없다. [결정]

## 2. 기록 항목

| 필드 | 상위 위치 | 타입 | 설명 |
| :--- | :--- | :--- | :--- |
| `start_utc` | `host_run`, `summary` | 정수 | 계측 시작 시각 (나노초, `time.time_ns()`). |
| `end_utc` | `host_run`, `summary` | 정수 | 계측 종료 시각 (나노초, `time.time_ns()`). |
| `interval_s` | `host_run`, `summary()` (실행 중) | 정수 | `typeperf` 샘플링 주기 (5초). |
| `running` | `summary()` (실행 중) | 불리언 | 계측 진행 여부. |
| `counters` | `host_run` | 문자열 배열 | 수집 대상 카운터 4종 경로 목록. |
| `processor_time_pct` | `host_run` | 객체 | `\Processor(_Total)\% Processor Time` 통계 (`n`, `mean`, `median`, `p90`). |
| `processor_performance_pct` | `host_run` | 객체 | `\Processor Information(_Total)\% Processor Performance` 통계 (`n`, `mean`, `median`, `p90`). |
| `other_processes_pct` | `host_run` | 객체 | 하네스·샘플러·`_Total`·`Idle`·Docker(`vmmem*`, `docker*`, `com.docker*`)를 제외한 프로세스 사용률 합의 통계 (`n`, `mean`, `median`, `p90`). |
| `samples_total` | `host_run` | 정수 | 수집된 총 샘플 수. |
| `samples` | `host_run` | 배열 | 각 샘플의 에포크 초(epoch seconds) 및 세 시계열 값 목록. |
| `errors` | `host_run`, `summary` | 문자열 배열 | 시작·실행·파싱·종료 시 발생한 에러 문자열 목록 (정상 시 빈 목록). |
| `quiet` | `host_run`, `summary` | 불리언 / `null` | 호스트 정숙 상태 판정 (Oracle 한정 8.33% 이하 시 `true`, 비 Oracle 시 `null`). |
| `quiet_basis` | `host_run`, `summary` | 문자열 / `null` | `quiet` 판정의 근거 설명 문자열. |
| `processor_time_pct_mean` | `summary` | 부동소수점 | 전체 프로세서 사용률 평균값. |
| `processor_time_pct_p90` | `summary` | 부동소수점 | 전체 프로세서 사용률 90백분위수. |
| `processor_performance_pct_mean` | `summary` | 부동소수점 | 프로세서 동작 성능 평균값. |
| `other_processes_pct_mean` | `summary` | 부동소수점 | 외부 프로세스 점유율 평균값. |

- 통계 지표의 p90은 정렬된 배열에서 `int(0.9 * (n - 1))` 인덱스에 위치한 값을 취하며, 이는 PR #68의 `analyze.py`와 동일한 정의다. [관측]
- `other_processes_pct`는 샘플별로 하네스 자체와 샘플러(동일 샘플 내 PID 매칭을 통해 `python#1`과 같이 `typeperf`가 재색인한 인스턴스 처리), `_Total`, `Idle`, Docker VM(`vmmem*`), Docker Desktop(`docker*`, `com.docker*`)을 제외한 모든 프로세스 인스턴스의 `% Processor Time`을 합산한다(100은 논리 프로세서 1개 전유에 해당). [관측]
- 개별 프로세스 이름은 저장되지 않으며 수치 통계만 집계된다. [관측]
- 실행이 끝나기 전까지 하네스의 요약(`summary()`)에는 `preflight.host_run`으로 `start_utc`, `interval_s`, `running`, `errors`만 들어 있으며, 실행 종료 후 `summary.json`을 쓰기 전에 단축 통계 필드로 대체된다. [관측]

## 3. 배선

- 신규 모듈 `experiments/vslice/hostrun.py`(`Sampler` 클래스, `parse`, `stats`, `quiet`, `short` 함수 포함)를 추가하고, `experiments/vslice/preflight.py`가 이를 소유하도록 구성했다. [관측]
- `preflight(out, oracle, cleanup, sample=False)` 함수는 `sample=True`이고 `out` 경로가 주어지며 `preflight` 검사를 통과한 경우, `preflight()` 종료 시점(`host_before` 캘리브레이션 직후)에 `Sampler`를 시작한다. [관측]
- 각 하네스가 호출하는 `require()`는 `sample=True`를 전달하지만, 수동 CLI 실행인 `python preflight.py`는 샘플러를 시작하지 않으며(`sample=False`), `preflight` 검사에 실패한 경우에도 샘플러는 시작되지 않는다. [관측]
- 샘플러는 단일 `typeperf` 프로세스로 구동되어 5초 주기로 `\Processor(_Total)\% Processor Time`, `\Processor Information(_Total)\% Processor Performance`, `\Process(*)\% Processor Time`, `\Process(*)\ID Process` 카운터를 수집한다. [관측]
- 샘플러는 실행 디렉터리 외부의 임시 디렉터리에 CSV를 기록하며, 해당 임시 디렉터리는 데이터 파싱 후 즉시 삭제된다. [관측]
- 샘플러 종료는 프로세스 자체 핸들(`terminate`, 15 s 안에 끝나지 않으면 `kill`)을 통해 수행되고, 끝났음이 확인되지 않은 샘플러는 종료 훅이 다시 정리를 시도하며, 호스트 상의 모든 `typeperf` 프로세스에 영향을 주는 이미지 이름 기반 종료(PR #68의 `taskkill //F //IM typeperf.exe`)를 사용하지 않는다. [결정]
- `after(out)`는 호스트에 부하를 유발하는 `host_after` 캘리브레이션보다 앞서 샘플러를 가장 먼저 중지한 후, 파싱을 거쳐 `<out>/preflight.json`에 `host_run` 레코드를 기록한다. [결정]
- `preflight.host_run(out)`은 단축 형태를 반환하며, 4개 하네스(`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`)는 모두 이를 `summary.json`의 `preflight.host_run` 필드에 기록한다. [관측]
- 하네스가 자체 `after()` 호출에 도달하지 못하고 종료될 때를 대비하여 기존 종료 훅인 `after_at_exit`(PR #67)에서도 샘플러를 중지하며, 추가로 `hostrun` 모듈은 인터프리터 종료 시점(`atexit`)에 여전히 실행 중인 샘플러를 강제 종료하고 임시 디렉터리를 삭제하며, `preflight.json` 쓰기가 실패하면 그 자리에서 샘플러를 정리한다. [관측]
- 샘플러 시작 실패, `typeperf` 조기 종료, 파일 누락, 파싱 불가 출력, 샘플러 객체 손상, 정지 시 예외 발생 등 어떠한 예외 상황에서도 `preflight`나 하네스 실행 전체를 실패시키지 않으며, 모든 실패는 `errors` 필드에 문자열로 기록된다. [결정]
- Windows가 아닌 비 Windows 환경에서는 샘플링이 수행되지 않았다는 안내 문자열이 `errors`에 기록된다. [관측]
- `quiet` 플래그는 잠정적이며 Oracle 하네스에만 적용된다. [결정]
- Oracle 하네스의 경우 실행 전체 `% Processor Time` 평균이 8.33%(PR #68 6절에서 확인된 빠른 실행군 밴드 7.07~8.33%의 상한치) 이하일 때 `quiet`를 `true`로 설정하고 `quiet_basis`에 해당 근거를 명시한다. [결정]
- 나머지 3개 하네스(MySQL, MSSQL, PostgreSQL/reconcile)에서는 `quiet`를 `null`로 설정하고 `quiet_basis`에 잠정 밴드가 Oracle R2+R3에만 국한된다는 설명을 기록하며, 평균값이 산출되지 않은 경우에도 `null`로 처리한다. [결정]
- 단위 테스트 `experiments/vslice/test_preflight.py`에 스텁 `typeperf` CSV 및 스텁 프로세스를 활용한 샘플러 검증 테스트 11건을 추가하여 총 27건의 테스트를 통과시켰다. [관측]
- 단위 테스트는 프로세스 이름 및 실행 자체 프로세스 제외, 재색인된 인스턴스(PID 변경) 계상, `analyze.py`와 동일한 통계 산출, `quiet` 경계 조건(8.33% 시 `true`, 8.34% 시 `false`, 비 Oracle 시 `null`), 임시 디렉터리 생성 및 삭제, 오류 발생 시 `errors` 문자열 기록, `preflight` 시작 및 `after()`의 `host_run` 작성, CLI 또는 실패한 `preflight`에서의 샘플러 미구동, 결함 있는 샘플러가 `preflight` 및 `after()`를 실패시키지 않음, `terminate` 실패 시 `kill` 대체와 끝나지 않은 샘플러의 종료 훅 재시도, 종료 훅의 임시 디렉터리 삭제, `preflight.json` 쓰기 실패 시 샘플러 정리를 검증한다. [관측]

## 4. 검증 실행

- 검증 실행 `oracle-hostrun-prE2-1`은 2026-11-15 05:42:08 ~ 06:05:25 UTC에 측정 락 `D:/vs/measure.lock`(디렉터리 생성, 소유자 파일 기록, 종료 시 디렉터리 삭제 방식) 하에서 `run-oracle.sh` 스크립트를 통해 수행되었다. [관측]
- 실행 바이너리는 `D:/vs/obin/prE2/verdandi-cdc.exe`(PR #68과 동일한 바이너리)이며, 수집기 클래스 `src/intake-pg/target/classes`는 PR #68 워크트리와 바이트 단위로 동일하다(모든 파일에 대한 트리 sha256 일치). [관측]
- 실행 결과 종료 코드 0으로 정상 완료되었으며, `passed`는 `true`였다. [관측]
- 하네스와 병행하여 PR #68의 `run-repeat.sh`와 동일한 카운터를 수집하는 외부 5초 주기 `host.csv`를 하네스 시작 전에 기동했다. [관측]
- 실행 당시 `run-oracle.sh`가 `/proc/$!/winpid`에서 얻은 값은 `typeperf`의 PID가 아니어서 `taskkill`이 빗나갔고, 외부 `typeperf`는 측정 잠금 해제 후에도 06:17:19 UTC까지 계속 기록하다가 명령줄(출력 경로)로 찾은 PID로 수동 중지되었다(`observations/run-1.log`). [관측]
- 증거 묶음의 `host.csv`는 `bundle.py`가 실행 종료 시점(`exit.txt` 수정 시각)에서 자르므로 분석 구간에는 영향이 없으며, 커밋된 `run-oracle.sh`는 PID를 명령줄의 출력 경로로 찾도록 수정되었다. [관측]
- 본 검증 실행은 Oracle R2+R3 실행으로, R3 소요 시간은 776.7초(read 18.5초, judge 79.7초, wait 343.6초)를 기록하여 빠른 실행군 범위(740.7~777.6초)의 상단에 위치했다. [관측]
- 하네스 내부 `host_run` 계측 결과: 계측 구간 1354.1초 동안 `% Processor Time`은 n = 268, 평균 7.97%, 중앙값 6.1%, p90 13.56%를 기록했다. [관측]
- 동일 구간에서 `% Processor Performance`는 평균 283.98%, 중앙값 293.59%, p90 310.08%였으며, `other_processes_pct`는 평균 28.16%, 중앙값 17.6%, p90 43.31%였고, `quiet`는 `true`, `errors`는 빈 목록이었다. [관측]
- 저장된 샘플 원시 데이터로부터 통계를 재산출한 결과 3개 시계열 모두 완전히 일치하는 값을 보였으며, `summary.json`의 단축 레코드 역시 `preflight.json`의 기록과 일치했다. [관측]
- 외부 `host.csv` 데이터를 하네스 계측 구간 `[start_utc, end_utc]`로 한정한 결과: n = 270, `% Processor Time` 평균 7.99%, 중앙값 6.07%, p90 13.84%, `% Processor Performance` 평균 284.06%로 집계되었다. [관측]
- 하네스 측정값에서 `host.csv` 측정값을 뺀 차이는 `% Processor Time`이 -0.02%p, `% Processor Performance`가 -0.08%p로, 분석 전 설정한 허용 오차 한계인 0.5%p 이내였다. [관측]
- PR #68의 전체 측정 구간(`preflight` 검사 약 25초, `host_before`, `host_after`를 포함하여 외부 `typeperf` 시작부터 실행 종료까지)으로 확장 집계한 `host.csv`는 n = 277, `% Processor Time` 평균 8.06%, 성능 평균 283.92%였으며, 하네스 측정값과의 차이는 -0.09%p에 불과했고 해당 구간에서도 `quiet` 판정은 `true`였다. [관측]
- 하네스 계측 구간은 `host_before` 이후에 시작하여 `host_after` 이전에 종료되므로 PR #68의 밴드가 도출된 구간보다 좁지만, 이번 실행에서 두 구간의 평균 차이(0.09%p)는 빠른 군 상한(8.33%)과 느린 군 하한(9.23%) 사이의 간격(0.90%p)에 비해 충분히 작았다. [추론]
- 다만 `preflight` 과정에서 RMAN 정리가 길어지는 등 다른 실행 조건에서도 이 차이가 작게 유지될지는 단 1회의 실행 결과만으로는 입증되지 않았다. [근거 필요]
- 본 실행에서의 시점별 캘리브레이션 결과, `sha256_1mib` 중앙값은 실행 전 577.67 ms, 실행 후 665.65 ms로 계측되었다. [관측]
- 분석 도구 `analyze.py`는 `experiments/vslice/results/v1-host-run-sampler.json`을 작성했으며, 호스트 로컬 시각(UTC+9, `run-oracle.sh`의 05:42:08Z 출력 대비 `host.csv` 첫 행의 14:42 로컬 시각)으로 기록된 `host.csv` 타임스탬프를 UTC 기준으로 보정하여 비교를 수행했다. [관측]

## 5. 한계

- `typeperf`는 시작 시점의 프로세스 인스턴스만을 컬럼으로 고정하므로, 이후 실행 도중 기동된 프로세스는 추적 컬럼에 포함되지 않는다. 실행 자체의 수집기는 나중에 시작되므로 의도대로 제외되지만, 실행 중에 시작된 무관한 외부 프로세스 역시 `other_processes_pct` 집계에서 누락된다(단, 호스트 전체 `% Processor Time` 합계에는 정상 반영된다). [관측]
- 이름 기반 제외 규칙으로 인해 `vmmem*` 또는 `docker*`라는 이름을 가진 무관한 프로세스가 존재할 경우 제외 대상이 되며, Docker VM은 실행의 데이터베이스뿐만 아니라 다른 모든 컨테이너 부하를 공유하므로 무관한 컨테이너 부하는 `other_processes_pct`에 분리되지 않는다. [관측]
- `quiet` 밴드는 8회의 빠른 실행 결과를 사후적으로 관찰하여 선정한 잠정 기준이며, 단일 랩톱(Intel Core Ultra 5 125H)의 Oracle R2+R3 환경에만 국한된다. MySQL, SQL Server 또는 전체 스텝 실행에 대한 밴드는 아직 수립되지 않았으므로, 밴드를 벗어난 실행이 발생하더라도 PR #68 6절에 따라 호스트 부하를 우선 조사한 후 코드를 조사해야 하며 소프트웨어 회귀로 즉시 단정해서는 안 된다. [추론]
- 하네스 샘플러를 통한 검증 실행이 단 1회(빠르고 정숙한 실행)만 수행되었으므로, 부하가 인위적으로 유도되거나 높은 호스트 부하 조건에서의 하네스 샘플러 동작과 지표는 아직 실측되지 않았다. [근거 필요]

## 6. 결정

- 이후 모든 하네스 실행은 자체적으로 실행 전체 호스트 부하(`host_run`)를 기록하며, 부하 비교를 위해 외부 `host.csv`를 더 이상 병행 기록하지 않는다. [결정]
- 향후 실행 비교 보고 시 R3 소요 시간과 함께 `preflight.host_run.processor_time_pct_mean`(Oracle의 경우 `quiet` 포함)을 필수로 명시한다. [결정]
- `quiet` 판정은 부하 상태의 실행을 포함하여 하네스로 계측된 실행 데이터가 충분히 누적될 때까지 Oracle 한정 잠정 기준으로 유지하며, 이후 밴드 기준을 재검토한다. [결정]

## 7. 증거 묶음

- `scripts/run-oracle.sh`: 측정 락 하에서 외부 `host.csv`와 함께 실행을 수행한 스크립트. [관측]
- `scripts/bundle.py`: 아카이브로부터 LF 줄바꿈을 유지하며 복사하고, 로컬 경로는 `<repo>`/`<home>`으로, 호스트 이름은 `<host>`로 치환하며, `host.csv`를 실행 종료 시점에서 절단하는 번들 생성 스크립트(`--manifest-only`, `--verify` 지원). [관측]
- `scripts/analyze.py`: 하네스 데이터와 외부 `host.csv` 간 비교 분석을 수행하고 결과 JSON을 작성하는 스크립트. [관측]
- `runs/oracle-hostrun-prE2-1/`: `preflight.json`(`host_run` 포함), `summary.json`, `host.csv`, `run.log`, `reconcile.jsonl`, 수집기 로그, `steps.json`, `bin.sha`, `exit.txt`를 포함하는 실행 결과 디렉터리. [관측]
- `observations/run-1.log`: `run-oracle.sh`의 시작 및 종료 로그 라인. [관측]
- `observations/collector-build.txt`: 수집기 클래스 빌드 확인 기록. [관측]
- `MANIFEST.json`: 증거 묶음 내 모든 파일의 크기(size) 및 sha256 해시 목록. [관측]
- 전체 실행 원본 디렉터리는 아카이브 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-hostrun-prE2-1`에 보존된다. [관측]
