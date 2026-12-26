# 호스트 캘리브레이션 기록 (2026-11-15)

## 0. 문서 정보
- 일자: 2026-11-15 KST. [관측]
- 실행 기간: 2026-11-14 22:12 UTC - 2026-11-15 00:10 UTC. [관측]
- 관련 PR: PR #63, PR #64, PR #66. [관측]
- 관련 코드 파일: `experiments/vslice/preflight.py`, `experiments/vslice/test_preflight.py`, `v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`. [관측]
- 결과 파일: `experiments/vslice/results/v1-host-calibration.json`. [관측]
- 증거 번들: `experiments/vslice/evidence/host-calibration-20261115/` (`run-series.sh`, `run-harness.sh`, `bundle.py`, `analyze.py`, runs, `MANIFEST.json`). [관측]
- 측정 잠금 경로: `D:/vs/measure.lock`. [관측]
- 대상 호스트: Intel Core Ultra 5 125H 랩톱, 18개 논리 프로세서. [관측]

## 1. 요약
- PR #66(`docs/SINK-STATE-ISOLATION-20261115.md`)에서 2026-11-14 13:05 UTC 이후 Oracle R3 실행 시간이 PR #63 클린 런(741.6 s, 752.6 s) 대비 797.6-842.9 s로 증가했다. [관측]
- 싱크 컨테이너를 재시작해도 소요 시간이 복구되지 않았으며, wait 합계는 3.4 % 증가한 반면 read/judge/catch-up 구간은 13-18 % 증가했다. [관측]
- 클린 런 당시 호스트 카운터 기록이 존재하지 않아 R3 소요 시간 차이의 원인을 호스트 상태에 귀속할 수 없었다. [관측]
- 외부 자문권고에 따라 각 실행 직전 및 직후에 wall time과 프로세스 CPU time을 측정하는 고정 작업량 인메모리 CPU 캘리브레이션을 도입했다. [결정]
- `experiments/vslice/preflight.py`에 전원 상태, 성능 카운터, 논리 프로세서 효율 클래스, 단일 스레드 인메모리 커널 2종(`py_lcg`, `sha256_1mib`)을 측정하는 `host_state()` 함수를 구현했다. [관측]
- 4개 하네스(`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`)의 `finally` 블록 끝에 `after()`를 배선하고 `require()`에서 atexit 종료 훅(`after_at_exit(out)`)을 등록하여 강제 종료(kill)나 `os._exit`를 제외하면 하네스가 어떻게 종료되든 `host_after`가 기록되도록 구성했다. [결정]
- 호스트 기록 내부 오류는 `errors` 배열에 기록되며 `preflight` 통과/실패 판정을 변경하지 않는다. [결정]

## 2. 기록 항목

| 항목 | 방법 | 기록 위치 |
| :--- | :--- | :--- |
| 전원 상태 | `powercfg /getactivescheme` (GUID, 이름, 원본 문자열), powrprof `PowerGetEffectiveOverlayScheme` / `PowerGetActualOverlayScheme`, `GetSystemPowerStatus` (`ac_line`, `battery_pct`, `battery_flag`, `battery_saver`) | `<out>/preflight.json` (`power`), `summary.json`(축약: `scheme`, `overlay`, `ac_line`) |
| 성능 카운터 | `typeperf` (`\Processor Information(_Total)\% Processor Performance`, `% Processor Time`), `VERDANDI_HOST_SAMPLES`(기본 5개) 1 s 간격 샘플 및 중앙값 (헤더 호스트명 제외) | `<out>/preflight.json` (`counters`), `summary.json`(축약: 두 카운터의 중앙값) |
| 논리 프로세서 효율 클래스 | `GetSystemCpuSetInformation` (논리 프로세서 ID -> EfficiencyClass) | `<out>/preflight.json` (`lp_efficiency_class`) |
| 캘리브레이션 커널 | 단일 스레드 인메모리 커널 2종(`py_lcg` 4,000,000 반복, `sha256_1mib` 1 MiB 1000회 연쇄 해시), `VERDANDI_CALIBRATION_REPS`(기본 5회) 반복 | `<out>/preflight.json` (`calibration`) |
| 캘리브레이션 지표 | 반복별 `wall_ms`, `cpu_ms`, 시작/종료 `lp`, 커널별 중앙값/최소/최대 wall, 중앙값 CPU, `cpu_per_wall`, `spread_pct`, `check_ok` | `<out>/preflight.json` (`calibration.kernels.*`), `summary.json`(축약: 커널별 wall·CPU 중앙값, `cpu_per_wall`, `spread_pct`, `check_ok`) |
| 오류 기록 | 수집 실패 시 예외를 발생시키지 않고 오류 문자열 목록 기록 | `<out>/preflight.json` (`host_before.errors`, `host_after.errors`), `summary.json` |

- `host_state(label)`는 전원 상태, 성능 카운터, 논리 프로세서 효율 클래스, 캘리브레이션 순서로 기록을 진행한다. [관측]
- 유휴 상태에서 1회 기록 소요 시간은 약 12 s이다(`idle-01` 기준 전원 및 카운터 5.8 s, 커널 측정 6.5 s). [관측]
- 현재 호스트(Intel Core Ultra 5 125H)에서 논리 프로세서 0, 1, 10-15는 class 1, 2-9 및 16-17은 class 0이다. [관측]

## 3. 배선
- `preflight()`는 Oracle 아카이브 정리 직후인 `preflight` 마지막 단계에서 `host_before`를 기록하며, `VERDANDI_PREFLIGHT=off`로 검사가 생략된 경우에도 동일하게 기록한다. [관측]
- `after(out)`는 `<out>/preflight.json`에 `host_after`를 추가 저장하고 축약본을 반환한다. [관측]
- 4개 하네스(`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`)의 `finally` 블록 끝에 위치한 자체 `after()` 호출은 유지되며, `require()`는 `preflight` 통과 후 atexit 종료 훅 `after_at_exit(out)`을 등록한다. [결정]
- 종료 훅은 보호 블록 이전의 설정 오류나 `after()` 호출 전 `finally` 블록 내 정리 단계에서 예외가 발생하여 하네스 자체 `after()` 호출에 도달하지 못한 경우에만 인터프리터 종료 시 `at_exit: true`로 표시된 `host_after`를 기록하므로, 강제 종료(kill)나 `os._exit`를 제외하면 하네스가 어떻게 종료되든 기록이 남는다. [결정]
- 디렉터리는 `out_key()`(해결 및 대소문자 정규화된 경로)로 대조된다. [결정]
- `out_key()` 적용 전 코드였던 `oracle-hostcal-prE2-5` 및 `-6`에서는 `require()`가 슬래시를 포함한 문자열(str) 인자를 받고 `after()`가 Slice의 `Path` 객체를 받아 훅이 이전 호출을 감지하지 못하고 `summary.json` 작성 10.6 s 뒤에 `host_after`를 두 번째로 기록했다. [관측]
- 이로 인해 `-5` 및 `-6` 실행의 `preflight.json` 내 `host_after`는 종료 훅 기록(`at_exit: true`)이며, 하네스 자체 기록은 `summary.json`(`preflight.host_after`)에 존재하고, `oracle-hostcal-prE2-4`는 종료 훅이 존재하기 전에 실행되었다. [관측]
- `VERDANDI_CALIBRATION_REPS`와 `VERDANDI_HOST_SAMPLES`는 임포트 시점이 아니라 기록 생성 시점(`host_int()`)에 읽히며, 양의 정수가 아닌 값은 에러 라인으로 처리되고 기본값 5가 사용되며 실제 사용된 값은 `settings`에 기록된다. [결정]
- `summary()`는 `summary.json`의 `preflight` 항목 아래에 `host_before` 축약본을 기록하며, 하네스가 여기에 `host_after`를 추가한다. [관측]
- 호스트 기록 과정에서 발생하는 오류는 `host_before.errors` 또는 `host_after.errors`에 기록되며, `preflight` 통과 여부를 변경하지 않는다. [결정]
- Windows가 아닌 운영체제에서는 전원 상태와 카운터를 기록하지 않고 그 사실을 에러 문자열로 남긴다(캘리브레이션은 기록). [관측]
- `python preflight.py --host LABEL` 명령은 단독으로 호스트 상태만 표준 출력에 출력하며, 출력 인코딩은 UTF-8로 고정되었다. [관측]
- 초기 시리즈 실행 파일이 cp949 인코딩으로 작성되었던 문제는 번들 시 UTF-8로 변환되었으며 `MANIFEST.json`에 명시되었다. [관측]
- `oracle_cursors()`는 `sink_cursor` 테이블이 없는 싱크 데이터베이스를 검사 실패 대신 부재(`<box>/<db>: no sink_cursor table`)로 기록하도록 변경되었다. [결정]
- `Slice.reset`이 `sink_cursor` 테이블을 삭제하고 수집기 기동 시 테이블을 다시 생성(`CREATE TABLE IF NOT EXISTS`, `src/intake-pg` `Main.java`)하므로, 테이블 부재는 마지막 리셋 이후 어떤 수집기도 위치를 쓰지 않았음을 의미한다. [추론]
- 쿼리 실패 등 테이블 확인 자체가 불가능한 오류가 발생하면 기존과 동일하게 정리를 거부한다. [결정]
- 이 변경은 `oracle-hostcal-prE2-1`에서 싱크 리셋 후 수집기 기동에 실패한 뒤 다음 실행인 `oracle-hostcal-prE2-2`가 exit 78(`relation "sink_cursor" does not exist`, 정리 생략)로 거부된 현상을 분석하며 수정되었다. [관측]

## 4. 확인
- Docker 및 데이터베이스 없이 스텁을 활용하는 단위 테스트 `experiments/vslice/test_preflight.py`를 16개 테스트로 확장했다. [관측]
- 신규 단위 테스트는 캘리브레이션 필드 구성, 검증값 불일치 시 `check_ok`의 false 처리, `typeperf` 첫 샘플 공백 파싱 처리를 검증한다. [관측]
- `powercfg` 및 `typeperf` 누락·타임아웃·실패 시 예외 미발생, 카운터 샘플 부족 시 기수집분 유지 및 에러 기록, 호스트 기록 파손 시 `preflight` 통과 유지 및 에러 기록을 검증했다. [관측]
- 검사 생략 설정 시 호스트 기록 보존, `after()`의 `host_after` 추가 및 `preflight.json` 유지, `preflight.json` 쓰기 실패 시 `after()` 예외 미발생을 확인했다. [관측]
- 잘못된 설정값이 예외 대신 에러로 처리되는지, 종료 훅이 `host_after`를 1회만 기록하고 하네스 자체 호출 이후에는 기록하지 않는지, `require()`가 통과 시에만 훅을 등록하는지, 기존 str 키에서는 실패하던 서로 다르게 표기된 동일 디렉터리를 훅이 정상 대조하는지를 추가 검증했다. [관측]
- `sink_cursor` 부재 시 정상 부재 처리, 테이블 확인 쿼리 실패 시 정리 거부, 커밋 SCN 미만의 재시작 SCN 경계 처리 및 비숫자 재시작 값 거부를 확인했다. [관측]
- `python -m pytest experiments/vslice/test_preflight.py experiments/vslice/test_permit_order.py` 실행 결과 23개 테스트가 모두 통과했다. [관측]
- `scripts/atexit-demo.sh`를 실행하여 `observations/atexit-demo.txt` 결과를 확인했다: (1) `require()` 통과(검사 생략, 1회 반복) 후 `RuntimeError('set-up failed')`를 발생시키는 스크립트는 exit 1을 반환하며 `host_after`가 `at_exit: True`로 기록되었고, (2) str 경로로 `require()`를 호출하고 `Path`로 `after()`를 호출하여 정상 종료된 스크립트는 exit 0을 반환하며 `host_after`에 `at_exit` 표시가 남지 않았다. [관측]
- 외부 1차 자문 검토에서 다음과 같은 사항이 지적되었다: (1) `finally` 블록 내 정리 단계에서 `after()` 이전 예외 발생 가능성 및 보호 블록 외부 설정 오류 지적에 따라 종료 훅을 도입했다; (2) 임포트 시점에 신규 설정값이 `int()`로 파싱되던 문제 지적에 따라 `host_int()`를 도입했다; (3) 기존 증거가 조용한 유휴 구간만 뒷받침할 뿐 실제 하네스 윈도우 내 안정성을 입증하지 못한다는 지적에 따라 `-5`, `-6` 실행 및 6개 레코드 산포 분석을 추가했다; (4) 조용한 규칙이 사후적으로 선택되었음을 공개하도록 지적받았다. [관측]
- 검토자 A는 직렬화된 실행과 현재 수집기 동작에 의존하여 `sink_cursor` 변경이 `ORACLE_CURSORS`에 나열된 컨슈머에 안전하다고 판단했다(커서 부재 시 `OracleMain`이 초기 스냅샷을 생성하고 저장된 오프셋을 폐기함). [추론]
- 외부 2차 검토는 차단 문제가 없다고 보고 세 가지를 지적했다: `-6`의 `% Processor Performance` before/after 비교 문장 오류, 산포는 하네스가 직접 남긴 기록(`summary.json`)으로 계산할 것, 안정성 표현을 이 세션의 끝점 관찰로 좁힐 것; 세 가지를 반영했고 3차 검토는 차단 문제가 없다고 답했다. [관측]
- PR #64에서 커밋된 기존 모의 스크립트 `experiments/vslice/evidence/measurement-preflight-20261114/scripts/mock-failures.py`는 수정 없이 실행 시 `MOCK CHECK FAILED (1)`을 보고한다. [관측]
- 해당 모의 스크립트의 스텁 싱크는 신규 `to_regclass` 검사를 포함한 모든 psql 호출에 기존 커서 행을 반환하므로, 스텁 싱크 기반 Oracle 3개 케이스 파싱이 실패한다. [추론]
- 모의 스크립트에서 실패한 Oracle 3개 케이스는 신규 단위 테스트 `test_preflight.py`에서 대체 검증된다. [결정]

## 5. 결과

### 시리즈 측정 (`hostcal-series-1`)
2026-11-14 22:12:37-22:29:50 UTC 실행. 모든 레코드에서 전원 스킴 `381b4222-f694-41f0-9685-ff5bb260df2e`(균형 조정 / Balanced), 전원 오버레이 `ded574b5-45a0-4f42-8737-46345c09c238`(Microsoft 문서상 전원 슬라이더의 Best Performance 모드: https://learn.microsoft.com/windows-hardware/customize/desktop/customize-power-slider), AC 전원, 배터리 100 %, 에러 없음, 모든 `check_ok` true를 기록했다. [관측]

| 레코드 | 상태 | `% Processor Performance` 중앙값 | `% Processor Time` 중앙값 | `py_lcg` wall (ms) | `py_lcg` CPU (ms) | `sha256_1mib` wall (ms) | `sha256_1mib` CPU (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `idle-01` | 유휴 | 260.2 | 11.7 | 540.9 | 531.3 | 735.1 | 734.4 |
| `idle-02` | 유휴 | 160.4 | 19.8 | 503.3 | 515.6 | 591.9 | 578.1 |
| `idle-03` | 조용한 유휴 | 239.1 | 2.6 | 464.5 | 453.1 | 527.0 | 515.6 |
| `idle-04..13` (범위) | 조용한 유휴 (10건) | 270.4-305.1 | 2.0-7.8 | 428.5-463.7 | - | 515.9-525.0 | - |
| `load-01..03` (범위) | 18개 프로세스 부하 | 131.0-140.2 | 88.8-88.9 | 1182.1-1246.4 | 1015.6-1140.6 | 913.8-1146.6 | 718.8-968.8 |
| `rest-01..03` (범위) | 부하 종료 30 s 후 | 278.0-284.7 | 1.5-5.3 | 494.4-511.7 | - | 536.2-542.7 | - |

- 전체 13개 유휴 레코드(`idle-01..13`, 849.8 s 구간): `py_lcg` wall 중앙값 447.91 ms, 변동 범위는 중앙값 대비 25.09 %, CV 7.01 %; `sha256_1mib` wall 중앙값 523.12 ms, 변동 범위는 중앙값 대비 41.89 %, CV 11.24 %. [관측]
- 조용한 유휴 레코드(`% Processor Time` 중앙값 < 10 %, `idle-03..13`, 11개 레코드, 705.8 s 구간): `py_lcg` wall 중앙값 442.95 ms, 변동 범위는 중앙값 대비 8.13 %, CV 2.66 %; `sha256_1mib` wall 중앙값 520.57 ms, 변동 범위는 중앙값 대비 2.12 %, CV 0.75 %. [관측]
- 조용한 유휴 구간에서 `cpu_per_wall`은 `py_lcg`가 0.966-1.001, `sha256_1mib`가 0.971-0.997이었다. [관측]
- 부하 레코드에서 `cpu_per_wall`은 `py_lcg`가 0.838-0.956, `sha256_1mib`가 0.647-0.989였다. [관측]
- 조용한 구간 중앙값 대비 부하 구간 중앙값 비율: `py_lcg` wall x2.793, CPU x2.571, `cpu_per_wall` x0.916; `sha256_1mib` wall x1.881, CPU x1.606, `cpu_per_wall` x0.955. [관측]
- 조용한 구간 중앙값 대비 부하 종료 후(`rest-01..03`) 중앙값 비율: `py_lcg` wall x1.124, `sha256_1mib` wall x1.034. [관측]
- `idle-01` 및 `idle-02` 실행 당시 `dstats.txt`에서 CPU 5.7 %를 초과한 Verdandi 컨테이너는 없었으며, 호스트에서 실행된 다른 프로세스는 기록되지 않았다. [관측]
- 유휴 및 휴식 레코드에서 커널 시작/종료 논리 프로세서의 90-100 %가 efficiency class 1이었으나, 부하 레코드에서는 0-100 %(`py_lcg` `load-01`은 0 %)로 나타났다. [관측]

### 하네스 실행

| 실행 ID | 시작 UTC | 결과 | R3 (s) | read 합계 (s) | judge 합계 (s) | wait 합계 (s) | catch-up (s) | `host_before` sha256 wall (ms) | `host_after` sha256 wall (ms) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `oracle-hostcal-prE2-1` | 22:30 | 수집기 기동 실패 (exit 1) | - | - | - | - | - | 562.2 | - |
| `oracle-hostcal-prE2-2` | 22:32 | `preflight` 거부 (exit 78) | - | - | - | - | - | 564.8 | - |
| `oracle-hostcal-prE2-3` | 22:38 | 수집기 기동 실패 (exit 1) | - | - | - | - | - | 557.0 | 532.5 |
| `oracle-hostcal-prE2-4` | 22:39 | 완료 | 767.7 | 16.9 | 75.9 | 332.0 | 42.3 | 603.5 | 537.2 |
| `oracle-hostcal-prE2-5` | 23:22 | 완료 | 777.6 | 17.3 | 75.8 | 341.0 | 40.7 | 526.1 | 514.2 (`summary.json`; `preflight.json` 종료 훅 기록 511.2) |
| `oracle-hostcal-prE2-6` | 23:46 | 완료 | 764.6 | 17.7 | 77.2 | 331.4 | 41.4 | 518.5 | 515.9 (`summary.json`; `preflight.json` 종료 훅 기록 509.2) |
| (참조) `oracle-afterfra-prE2` | - | 클린 런 (PR #66) | 741.6 | 16.6 | 75.8 | 318.0 | 40.4 | - | - |
| (참조) `oracle-afterfra-prE` | - | 클린 런 (PR #66) | 752.6 | 16.7 | 76.6 | 331.3 | 40.9 | - | - |
| (참조) 후속 6건 실행 | - | 지연 런 범위 (PR #66) | 797.6-842.9 | 19.2-20.9 | 84.9-91.2 | - | - | - | - |

- `oracle-hostcal-prE2-1`(22:30 UTC): `preflight` 통과 후 RMAN 아카이브 로그 5개를 삭제했으나, 워크트리 내 Java 수집기 미빌드로 `ClassNotFoundException: verdandi.intake.OracleMain`이 발생해 exit 1로 종료되었으며 당시 `after()`가 `finally` 블록 바깥에 있어 `host_before`만 남았다. [관측]
- 직후 `after()`를 `finally` 블록 내부로 이동 배치했다. [결정]
- `oracle-hostcal-prE2-2`(22:32 UTC): 싱크에 `sink_cursor` 테이블이 없어 `preflight`에서 거부되어 exit 78로 종료되었다. [관측]
- `oracle-hostcal-prE2-3`(22:38 UTC): git 관리 대상이 아닌 TLS 트러스트스토어(`oracle-truststore.p12`) 누락으로 수집기 기동이 거부되어 exit 1로 종료되었으며, `preflight.json`에 `host_before`와 `host_after`가 모두 기록되었다. [관측]
- 다른 워크트리에서 복사해 온 `oracle-truststore.p12` 파일은 복사 원본을 포함한 두 워크트리의 사본과 같은 sha256 `c5635cad...`였다. [관측]
- `oracle-hostcal-prE2-4`(22:39:40-23:02:25 UTC): 모든 검사를 통과(`consumer_positions.absent`: `verdandi-cdc-sink/verdandivs_oracle: no sink_cursor table`, `verdandi-prot-sink: no container`; cleanup bound_scn 16787335, deleted 0)하여 정상 완료되었다. [관측]
- 원천 데이터 건수는 세 실행(-4, -5, -6) 모두 lot=131835, inspection=879767, defect=106128, mes_audit=270592로 동일하며 각각 401개 청크였다. [관측]
- `oracle-hostcal-prE2-4`의 R3는 767.7 s, 401개 청크, read 합계 16.9 s, judge 합계 75.9 s, wait 합계 332.0 s, catch-up 42.3 s, read 중앙값 40 ms, judge 중앙값 188 ms였다. [관측]
- `oracle-hostcal-prE2-4`의 `host_before`: perf 296.5, time 6.5 %, `py_lcg` wall 476.8 ms / CPU 453.1 ms, `sha256_1mib` wall 603.5 ms / CPU 609.4 ms (5회 반복 589.0-685.7 ms). [관측]
- `oracle-hostcal-prE2-4`의 `host_after`: perf 211.0, time 1.9 %, `py_lcg` wall 482.6 ms / CPU 484.4 ms, `sha256_1mib` wall 537.2 ms / CPU 515.6 ms. [관측]
- `oracle-hostcal-prE2-4`의 after/before wall time 비율은 `py_lcg`가 1.012, `sha256_1mib`가 0.890이었다. [관측]
- `oracle-hostcal-prE2-5`(host_before 23:22:18Z, host_after 23:45:33Z): 정상 완료되었으며 R3는 777.6 s, 401개 청크, read 합계 17.3 s, judge 합계 75.8 s, wait 합계 341.0 s, catch-up 40.7 s, read 중앙값 41 ms, judge 중앙값 188 ms였다. [관측]
- `oracle-hostcal-prE2-5`의 `host_before`는 sha256 wall 526.1 ms, py 458.6 ms였고, `host_after`(`summary.json`)는 sha256 514.2 ms, py 465.4 ms였다. [관측]
- `oracle-hostcal-prE2-5`의 정리는 `vs_reconcile`의 커밋 SCN 16787999, 재시작 SCN 17151024 위치를 유지했으며 아카이브 로그 삭제 건수는 0이었다. [관측]
- `oracle-hostcal-prE2-6`(23:46:02Z-00:08:42Z): 정상 완료되었으며 R3는 764.6 s, 401개 청크, read 합계 17.7 s, judge 합계 77.2 s, wait 합계 331.4 s, catch-up 41.4 s, read 중앙값 41 ms, judge 중앙값 190 ms였다. [관측]
- `oracle-hostcal-prE2-6`의 `host_before`는 sha256 518.5 ms, py 464.2 ms였고, `host_after`(`summary.json`)는 sha256 515.9 ms, py 461.7 ms였다. [관측]
- `oracle-hostcal-prE2-6`의 정리는 커밋 SCN 17159014, 재시작 SCN 17527676 위치를 반영하고 시퀀스 223까지 아카이브 로그 2개를 삭제했다. [관측]
- 세 실행(-4/-5/-6) 동안 5 s 간격 `typeperf`로 측정한 호스트 상태: `% Processor Time` 중앙값은 각각 7.2 / 6.5 / 6.7 %, `% Processor Performance` 중앙값은 각각 298.0 / 299.1 / 298.4였다. [관측]
- `preflight.json`의 `host_after` `% Processor Performance` 중앙값은 각각 211.0 / 214.0 / 214.2(-4/-5/-6)로, 세 실행 모두 실행 중 중앙값(298.0-299.1)보다 낮았고 `-4`, `-5`에서는 `host_before`(296.5 / 303.1)보다 낮았으나 `-6`에서는 `host_before`(197.5)보다 높았으며, 실행 후 sha256 커널이 느려지지는 않았다. [관측]

## 6. 해석과 한계
- 하네스 없이 호스트가 조용했던 시리즈 구간에서는 캘리브레이션이 좁게 모였다: 705.8 s 동안 `sha256_1mib` wall time의 중앙값 대비 변동 범위는 2.12 %였고 `py_lcg`는 8.13 %였다. [관측]
- 호스트에 다른 작업이 존재할 때(`idle-01`, `idle-02`) 변동 범위는 최대 41.89 %(`sha256_1mib`)에 달했으며, 카운터 역시 프로세서 타임 11.7 % 및 19.8 %로 이를 나타냈다. [관측]
- 조용한 규칙(`% Processor Time` 중앙값 < 10 %)은 시리즈를 관찰한 후 선택된 것으로, 기술적·탐색적 성격이며 검증된 안정성 기준은 아니므로 전체 시리즈도 함께 보고한다. [관측]
- `sha256_1mib`가 더 안정적인 커널이며 `py_lcg`는 반복 간 변동이 더 크므로, 실행 비교 시 `sha256_1mib`를 1차 기준으로 삼고 `py_lcg`를 2차 보조 지표로 사용한다. [추론]
- 부하 상황에서 CPU 타임은 wall time과 거의 유사한 비율로 증가(py wall x2.793 대비 CPU x2.571)했으므로, 프로세스 CPU 타임 단독으로는 코어 공유나 클록 저하로 느려진 스레드와 CPU 대기 상태를 구분할 수 없다. [추론]
- `cpu_per_wall`이 대기 비율을 보여주며 동시에 `% Processor Performance`는 약 270-305에서 131-140으로 하강했다. [추론]
- 부하 종료 30-50 s 후에도 커널은 조용한 구간 대비 3.4 %(`sha256_1mib`) 및 12.4 %(`py_lcg`) 느린 상태를 유지했다. [관측]
- 부하 종료 후 지연 유지의 가능한 원인 중 하나로 2분간의 전체 코어 부하에 따른 발열을 들 수 있으나 직접 측정되지 않았다. [근거 필요]
- 통과된 3회 실행의 6개 전/후 레코드(하네스가 직접 남긴 기록 기준: `-5`, `-6`의 after는 `summary.json`의 `preflight.host_after`, `results/v1-host-calibration.json`의 `harness_own_records_spread`): `py_lcg` wall은 458.6-482.6 ms(중앙값 464.8 ms, 변동 범위는 중앙값 대비 5.17 %, CV 2.0 %), `sha256_1mib` wall은 514.2-603.5 ms(중앙값 522.3 ms, 변동 범위는 중앙값 대비 17.1 %, CV 6.38 %)였다. [관측]
- `preflight.json`에 남은 레코드 기준(`-5`, `-6`의 after는 종료 훅의 중복 기록, `harness_records_spread`)으로는 `py_lcg` 5.1 %, `sha256_1mib` 18.07 %(509.2-603.5 ms)였다. [관측]
- 하네스 기록 기준 `sha256_1mib`의 6개 레코드 중 5개는 514.2-537.2 ms 범위 내에 있었으며, 이상치는 `-4`의 `host_before` 603.5 ms(반복 범위 589.0-685.7 ms, `% Processor Time` 6.5 %)였다. [관측]
- 하네스 기록 기준 6개 레코드에서 `cpu_per_wall`은 `py_lcg` 0.978-0.999, `sha256_1mib` 0.979-1.001이었다. [관측]
- 이번 세션의 하네스 실행 전후 레코드는 6개 중 5개가 약 5 % 안에 모였다(`sha256_1mib` 514.2-537.2 ms, `py_lcg` 6개 모두 458.6-482.6 ms); 이는 이 세션에서 표본으로 얻은 끝점에 대한 탐색적 관찰이며 일반적인 보장은 아니고, `-4`처럼 조용한 상태(`% Processor Time` 6.5 %)에서도 단일 레코드가 벗어날 수 있으므로(before 603.5 ms, after 537.2 ms: after가 before보다 11.0 % 짧음), 실행 간 비교는 여러 레코드의 중앙값으로 수행하고 특이 레코드는 반복 산포(`spread_pct`) 및 카운터와 함께 판독해야 한다. [추론]
- 통과된 3회의 실행은 모두 R3 764.6-777.6 s, read 합계 16.9-17.7 s, judge 합계 75.8-77.2 s를 기록하여 2건의 클린 런 수준(16.6-16.7 s, 75.8-76.6 s)이었으며 PR #66의 후속 6건 실행(19.2-20.9 s, 84.9-91.2 s)보다 낮았다. [관측]
- 클린 런이나 지연 실행에 대한 캘리브레이션이 존재하지 않으므로 지연 실행 당시 호스트가 더 느렸는지는 증명할 수 없다. [근거 필요]
- 이번 세션의 실행들은 캘리브레이션 변동 범위가 좁은 상태에서 R3 계산(compute) 구간이 클린 런 수준이었음을 보여줄 뿐이다. [추론]
- 실행 직전의 단일 기록은 특정 시점의 샘플일 뿐 전체 실행 구간을 보증하지 못하므로, 실행 스크립트가 수집하는 연속적인 `typeperf` 기록(`host.csv`)은 계속 유지되어야 한다. [추론]
- 한계와 가능성: 과거 실행의 격차 원인을 소급 증명할 수는 없으나, 향후 실행부터는 하네스 전후 캘리브레이션과 카운터를 통해 호스트 상태 차이를 정량적으로 대조할 수 있게 되었다. [추론]

## 7. 결정
- 모든 하네스 실행은 `host_before`와 `host_after` 기록을 반드시 포함한다. [결정]
- 실행 간 성능 비교는 캘리브레이션 기록이 함께 존재하는 경우에만 수행한다: 후보 런과 베이스라인 모두 캘리브레이션 기록을 보유해야 하며, 소요 시간 차이는 `sha256_1mib` wall time, `cpu_per_wall`, `% Processor Performance`, `% Processor Time`을 종합하여 해석한다. [결정]
- 실행 비교는 단일 기록이 아니라 여러 호스트 레코드(각 실행의 전/후 기록)의 중앙값을 기준으로 수행한다. [결정]
- 호스트 기록 단계에서 발생하는 모든 오류는 `preflight` 판정을 실패 처리하지 않는다. [결정]
- 캘리브레이션 기록이 누적된 다수의 실행이 확보될 때까지, 동일 세션 내 베이스라인과만 비교하도록 한 PR #66의 규칙을 유지한다. [결정]

## 8. 후속 작업
- R3 소요 시간과 캘리브레이션이 함께 움직이는지 확인하기 위해, R3가 다시 느려진 경우를 포함하여 캘리브레이션이 적용된 Oracle 및 MySQL R2+R3 실행을 반복 수행한다. [결정]
- 보정 기록을 붙인 후속 반복 점검 실행(`docs/CALIBRATED-R3-REPEAT-20261115.md`)을 완료하였으며, Oracle R3 시간은 사전/사후 단일 지점 보정이 아닌 전체 실행 기간의 호스트 `% Processor Time` 평균을 추적함을 확인하였다 [관측].
- 현재 캘리브레이션은 Windows 호스트에서 실행되며, 데이터베이스 컨테이너가 동작하는 Docker VM(WSL2) 내부는 캘리브레이션되지 않는다. [근거 필요]
- 워크트리별로 Java 수집기 빌드와 TLS 트러스트스토어가 기본 준비되지 않으므로, 새 워크트리에서 Oracle 하네스를 실행하기 전 `src/intake-pg`에서 `mvn package`를 실행하고 `experiments/vslice/tls/oracle-truststore.p12`를 배치하는 절차가 필요하다. [결정]
