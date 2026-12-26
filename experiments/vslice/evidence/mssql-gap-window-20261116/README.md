# SQL Server GAP 점검 사이 유실 틈 재현 근거 (2026-11-16)

이 근거 묶음은 SQL Server 수집기에서 GAP 점검 사이의 비정상 종료로 인해 발생하는 변경 사항 유실 틈을 재현하고 수정을 확인한 기록을 보관한다. 세부적인 분석 내용과 전후 맥락은 `docs/MSSQL-GAP-WINDOW-20261116.md` 문서를 참고한다.

## 파일
- `scripts/run.sh`: 재현 시나리오를 구동하는 셸 스크립트다.
- `scripts/run-regress.sh`: 회귀 점검을 구동하는 셸 스크립트다.
- `scripts/collect.py`: 실행 결과를 수집하여 요약하는 스크립트다.
- `scripts/manifest.py`: 근거 묶음 파일들의 체크섬을 기록하고 확인하는 스크립트다.
- `observations/collect.txt`: 실행 결과 취합 내용을 정리한 요약 파일이다.
- `observations/procedure-before.log`: 수정 전 일시 정지 없는 조건의 절차 기록이다.
- `observations/procedure-before-pause.log`: 수정 전 `1.5` s 일시 정지 조건의 절차 기록이다.
- `observations/procedure-after-pause.log`: 수정 후 `1.5` s 일시 정지 조건의 절차 기록이다.
- `observations/procedure-after.log`: 수정 후 일시 정지 없는 조건의 절차 기록이다.
- `observations/procedure-regress.log`: 회귀 점검 절차 기록이다.
- `runs/before`: 수정 전 일시 정지 없는 실행 디렉터리다.
- `runs/before-pause`: 수정 전 `1.5` s 일시 정지 실행 디렉터리다.
- `runs/after-pause`: 수정 후 `1.5` s 일시 정지 실행 디렉터리다.
- `runs/after`: 수정 후 일시 정지 없는 실행 디렉터리다.
- `runs/regress`: 회귀 점검 실행 디렉터리다.
- `runs/<run>/result.json`: 각 실행의 시도별 결과와 판정을 저장한 파일이다.
- `runs/<run>/steps.json`: 각 실행별 단계별 진행 상태를 기록한 파일이다.
- `runs/<run>/collector.jsonl`: 수집기 이벤트 출력(JSON 줄)을 보관한 파일이다.
- `runs/<run>/catchup.jsonl`: 따라잡기 과정의 로그를 기록한 파일이다.
- `runs/before-pause/collector-err-excerpt.txt`: Debezium 자체 시작 거부 예외의 첫 줄을 발췌한 파일이다.
- `MANIFEST.json`: 근거 묶음 내 파일들의 해시 및 메타데이터 목록이다.
- `runs/<run>.log`: 각 실행의 하네스 표준 출력이다.
- 파일 안의 경로는 `<repo>`, `<runs>`(저장소 밖 실행 디렉터리), `<home>`으로 치환되어 있다.

## 다시 실행
1. 측정 잠금 하에서 `bash experiments/vslice/evidence/mssql-gap-window-20261116/scripts/run.sh <label> <runs> <bin> [--trials N] [--pause S]` 명령을 실행한다 (수정 전 코드는 `before`, `before-pause`, 수정 후 코드는 `after-pause`, `after`).
2. `scripts/run-regress.sh <runs> <bin>` 명령으로 회귀 점검을 수행한다.
3. `python .../scripts/collect.py <runs> > observations/collect.txt` 명령으로 결과를 취합한다.
4. `python .../scripts/manifest.py` 스크립트를 실행하거나 `--verify` 인자를 전달하여 확인한다.
