# 호스트 캘리브레이션 증거 묶음 (2026-11-15)

## 목적
- `docs/HOST-CALIBRATION-20261115.md` 작성을 위한 증거 자료다.
- `experiments/vslice/preflight.py`가 `preflight` 종료 시점의 `host_before`와 하네스 실행 후의 `host_after`로 호스트 상태를 기록하도록 변경되었다.
- 호스트 상태에는 Windows 전원 구성표(power scheme), 전원 모드 오버레이(power-mode overlay), AC/배터리(AC/battery) 상태, `% Processor Performance` 및 `% Processor Time` 샘플, 실측 시간(wall time)과 프로세스 CPU 시간(process CPU time)을 측정한 고정 작업량 인메모리 CPU 캘리브레이션이 포함된다.
- 본 묶음은 측정 락 `D:/vs/measure.lock` 하에서 단일 실행 기간(run window) 동안 캘리브레이션이 안정적으로 유지되는지 확인하고, 하네스 실행이 두 레코드를 모두 유지함을 입증한다.

## 디렉터리 구성
- `runs/hostcal-series-1/`:
  - `python preflight.py --host LABEL`로 수집한 19개의 호스트 레코드를 포함한다 (`idle-01..13` 매 60초 간격, 18개의 바쁜 프로세스가 동작하는 동안 수집된 `load-01..03`, 작업 종료 후의 `rest-01..03`).
  - 각 `<label>.json`과 `<label>.err`, 그리고 5초 간격의 `dstats.txt`(docker stats)로 구성된다.
- `runs/oracle-hostcal-prE2-1` .. `runs/oracle-hostcal-prE2-6`:
  - prE2 환경에서의 Oracle R2+R3 하네스 실행 기록이다.
  - `-1`: 해당 워크트리에서 컬렉터가 빌드되지 않아 실패했다 (exit 1, `host_before`만 존재).
  - `-2`: `preflight` 단계에서 거부되었다 (exit 78, -1 이후 싱크 커서 `sink_cursor` 부재).
  - `-3`: 해당 워크트리에서 TLS 신뢰 저장소 누락으로 실패했다 (exit 1, `host_before` 및 `host_after` 존재).
  - `-4`: 통과했다 (passed, R3 767.7 s).
  - `-5`, `-6`: 통과했다 (R3 777.6 s, 764.6 s). `preflight.json`의 `host_after`는 `out_key()` 수정 전 종료 훅이 다시 쓴 기록(`at_exit: true`)이며, 하네스 자체 기록은 `summary.json`의 `preflight.host_after`에 있다.
  - 보존된 공통 파일: `preflight.json`, `run.log`, `exit.txt`, `bin.sha`, `dstats.txt`, 실행 종료 시점에 잘라낸 `host.csv`, 그리고 수집기를 시작한 `-1`, `-3`, `-4`의 `collector.err`, `collector.jsonl`.
  - `-4`, `-5`, `-6` 추가 파일: `summary.json`, `steps.json`, `reconcile.jsonl`, `catchup.jsonl`.
- `observations/atexit-demo.txt`: `scripts/atexit-demo.sh`의 출력(설정 단계에서 실패한 스크립트의 종료 훅 기록, str/`Path` 표기 차이에서의 단일 기록).
- `scripts/`:
  - `scripts/run-series.sh`: 측정 락 하에서 시리즈 실행을 수행한다.
  - `scripts/run-harness.sh N`: docker stats 및 typeperf와 함께 락 하에서 단일 Oracle R2+R3 실행 `oracle-hostcal-prE2-N`을 수행한다.
  - `scripts/bundle.py`: 아카이브에서 작은 파일들을 복사하고, LF 줄바꿈 적용, 경로 및 호스트 이름 치환, 실행 종료 시점 기준 `host.csv` 절단, `MANIFEST.json` 작성을 수행한다.
  - `scripts/atexit-demo.sh`: `require()`의 종료 훅을 하네스 없이 확인한다.
  - `scripts/analyze.py`: `experiments/vslice/results/v1-host-calibration.json` 파일을 재구성한다.
  - 해당 변경에 대한 외부 리뷰 라운드(질의 및 응답)를 보존한다.
- `MANIFEST.json`:
  - 모든 파일의 경로, 크기, sha256 해시를 기록한다.

## 결과 파일 재구성
```bash
python experiments/vslice/evidence/host-calibration-20261115/scripts/analyze.py
```

## 경로·호스트 이름 치환과 인코딩
- 복사 과정에서 경로 및 호스트 이름을 치환했다 (`bundle.py`의 `scrub()`): 워크트리 경로는 `<repo>`, 사용자 홈 디렉터리는 `<home>`, 호스트 이름은 `<host>`로 치환했다.
- 파일 줄바꿈은 LF로 통일했다.
- 시리즈 JSON 파일들은 `preflight.py`가 표준 출력을 UTF-8로 고정하기 전에 cp949로 작성되었으며, 복사 시 UTF-8로 트랜스코딩했다. 해당 내역은 `MANIFEST.json`에 명시되어 있다.

## 전체 실행 디렉터리 보존 위치
- `store/`, `dbz-state/`, `control/` 등을 포함하는 전체 실행 디렉터리는 `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`에 보존되어 있다.
