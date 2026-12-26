# calibrated-r3-repeat-20261115

본 디렉터리는 호스트 보정 지표와 R3 실행 시간 간의 관계를 확인하고 Docker VM 부하 민감도를 진단하기 위해 2026-11-15 UTC에 수행된 12번의 R2+R3 반복 및 진단 실행(`oracle-calrep-prE2-1..3`, `mysql-calrep-prE2-1..3`, `oracle-calrep-diag-prE2-1..6`)의 원천 기록과 분석 스크립트를 보관하는 증거 묶음이다.

## 재생성 방법
커밋된 증거로부터 결과 JSON을 다시 만들려면 `analyze.py`, MANIFEST.json을 커밋된 바이트로 다시 쓰려면 `bundle.py --manifest-only`, 커밋된 파일을 MANIFEST.json과 비교하려면(아무것도 쓰지 않고 차이가 있으면 종료 코드 1) `bundle.py --verify`를 실행한다.

```bash
python experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/analyze.py
python experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/bundle.py --manifest-only
python experiments/vslice/evidence/calibrated-r3-repeat-20261115/scripts/bundle.py --verify
```

## 파일 목록
- `scripts/` (5개 스크립트)
  - `run-repeat.sh`: Oracle 및 MySQL R2+R3 교대 반복 실행 스크립트 (`host.csv` 기록)
  - `run-diag.sh`: 논리 프로세서(`lp.csv`) 및 프로세스별(`proc.csv`) 부하와 사전/사후 프로브를 포함한 Oracle 진단 실행 스크립트
  - `probe.py`: VM sha256 및 Oracle 내부 CPU/스캔 속도를 사전/사후 점검하는 프로브 스크립트
  - `bundle.py`: 실행 원시 기록을 수집, 익명화, LF 변환하여 증거 묶음으로 구성하는 스크립트
  - `analyze.py`: 커밋된 증거로부터 `v1-calibrated-r3-repeat.json`을 재생성하는 분석 스크립트
- `runs/` (12개 실행 디렉터리)
  - `oracle-calrep-prE2-1` ~ `oracle-calrep-prE2-3`: Oracle 자연 반복 실행 (3개)
  - `mysql-calrep-prE2-1` ~ `mysql-calrep-prE2-3`: MySQL 자연 반복 실행 (3개)
  - `oracle-calrep-diag-prE2-1` ~ `oracle-calrep-diag-prE2-3`: Oracle 무부하 진단 실행 (3개)
  - `oracle-calrep-diag-prE2-4` ~ `oracle-calrep-diag-prE2-5`: 1개 바쁜 스레드 부하를 유도한 Oracle 진단 실행 (2개)
  - `oracle-calrep-diag-prE2-6`: 부하 유도 직후 비교를 위한 무부하 Oracle 진단 실행 (1개)
- `observations/`: 수집기 빌드 기록(`collector-build.txt`)을 보관한다.
- `MANIFEST.json`: 커밋된 모든 파일의 크기와 sha256 목록

## 개인정보 보호 처리
- 로컬 경로는 `<repo>` 및 `<home>`(MSYS 형식 `C:/c/Users/...` 포함), 기타 `Users/<name>`은 `Users/<user>`, 호스트 이름은 `<host>`로 치환되었으며, 아카이브 경로 `D:/Eidos-Reference-Archive/...`는 유지되었다.
- 호스트 이름은 `<host>`로 치환되었다.
- `proc.csv`는 프로세스 이름 허용 목록(`verdandi*`, `java*`, `python*`, `vmmem*`, `docker*`, `com.docker*`, `_Total`, `Idle`)에 따라 열을 유지하며(해당 이름을 가진 무관한 프로세스도 유지될 수 있음), 그 외 모든 프로세스는 이름 없이 한 열에 합산하여 기록하였다.
- 3개의 MySQL `collector.err` 파일에 포함된 유효하지 않은 UTF-8 바이트는 cp949로 디코딩하고 변환 불가능한 바이트를 대체하여 수록하였다.

## 전체 실행 디렉터리 위치
증거 묶음에 축약되지 않은 전체 실행 원본 디렉터리는 다음 위치에 보관되어 있다.
`D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`
