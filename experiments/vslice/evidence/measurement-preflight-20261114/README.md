# 측정 사전 점검 증거 묶음 (2026-11-14)

## 목적
2026-11-14/15 측정 사전 점검(`preflight.py`) 도입 및 확인 과정에서 수집된 로그, 설정, 결과 지표 및 확인 스크립트를 보존한다.

## 디렉터리 구성
- `runs/`: 각 실행별 세부 산출물 디렉터리
  - `preflight-check-1`, `preflight-check-2`, `preflight-check-3`: 음성 점검 실행 결과(`loaded/` 및 `after/` 디렉터리의 `preflight.json`, `result.txt`; `preflight-check-3`은 기동 프로그램 표준 오류 로그 `launch-*.err`, `launch-oracle.out` 포함)
  - `msys-pathconv`: MSYS 경로 변환으로 인한 SQL Server 및 Oracle 문 누락 재현 결과
  - 4개 하네스의 `preflight-refuse-<harness>` 실행(`v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`): 거부 동작 확인 결과(`preflight.json`, `run.log`, `exit.txt`, `files.txt`)
  - `oracle-preflight-prE2-3`, `mysql-preflight-prE2-3`: 사전 점검 호출 위치를 옮긴 직후 하네스 실행 중 `FileNotFoundError: [WinError 2]`로 실패한 실행 결과
  - `oracle-preflight-prE2-4`, `mysql-preflight-prE2-4`: 모든 수정 사항 적용 후 사전 점검을 통과한 하네스 측정 실행 결과
  - `preflight-check-4`, `oracle-preflight-prE2-5`: 묶음의 새 실행 디렉터리다(`preflight-check-4`의 `launched.txt` 포함).
  - `oracle-preflight-prE2-6`: `host.csv`를 포함하는 새 실행 디렉터리.
  - `oracle-preflight-prE2`, `mysql-preflight-prE2`, `mysql-preflight-prE2-2`: 사전 점검을 적용한 하네스 측정 실행 결과(`preflight.json`, `summary.json`, `steps.json`, `run.log`, `exit.txt`, `bin.sha`, `dstats.txt`, `reconcile.jsonl`, `collector.jsonl`, `catchup.jsonl`; `mysql-preflight-prE2-2`는 추가로 `host.csv`, `procs-start.txt`, `procs-end.txt` 포함)
- `observations/`: 점검 및 관찰 산출물 디렉터리
  - `mock-failures.txt`: 모의 실패 시나리오(13개 상황) 점검 출력 결과
- `scripts/`: 확인 및 처리 스크립트
  - `run-verify.sh`: 사전 점검 거부 확인, Oracle 및 MySQL 하네스 측정 실행 스크립트
  - `run-verify-2.sh`: 호스트 카운터 수집을 포함한 두 번째 MySQL 하네스 측정 실행 스크립트
  - `run-verify-3.sh`: 추가 확인 측정 실행 스크립트
  - `run-verify-4.sh`: 모든 수정 사항을 반영한 확인 측정 실행 스크립트
  - `run-verify-5.sh`: `preflight-check-4` 및 `oracle-preflight-prE2-5` 재확인을 실행하는 스크립트다.
- `run-verify-6.sh`: `oracle-preflight-prE2-6`만을 실행하는 새 스크립트.
  - `mock-failures.py`: 사전 점검 모의 실패 시나리오(13개 상황) 점검 스크립트
  - `bundle.py`: 소형 파일 수집, `host.csv` 실행 종료 시점 정리, 줄바꿈(LF) 정규화 및 `MANIFEST.json` 작성 스크립트
  - `analyze.py`: 증거 데이터를 기반으로 결과 JSON 파일(`experiments/vslice/results/v1-measurement-preflight.json`)을 다시 구성하는 스크립트
- `MANIFEST.json`: 묶음에 포함된 파일 목록과 각 파일의 크기(바이트) 및 sha256 해시

## 결과 파일 재구성
다음 명령을 실행하여 결과 요약 파일(`experiments/vslice/results/v1-measurement-preflight.json`)을 재구성할 수 있다.

```bash
python experiments/vslice/evidence/measurement-preflight-20261114/scripts/analyze.py
```

## 개인정보 보호 및 줄바꿈 정규화
- `bundle.py`가 복사한 실행 파일과 `scripts/`의 줄바꿈을 LF로 정규화했다.
- 로컬 사용자 경로 등 개인정보에 해당하는 경로는 `<home>`, `<repo>`, `<work>`로, `host.csv`의 호스트 이름은 `<host>`로 치환하여 저장했다.
- `bundle.py`는 `host.csv`의 행을 실행 종료 시점(`exit.txt` 시간)까지만 남기도록 정리했다.

## 전체 실행 디렉터리 보존 위치
대용량 데이터 디렉터리(`store/`, `dbz-state/`, `control/`)를 포함한 전체 실행 디렉터리는 저장소 외부에 보존된다:
- `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`
