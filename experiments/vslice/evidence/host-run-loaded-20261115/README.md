# host-run-loaded-20261115

본 증거 묶음은 부하 유도 환경에서 수행된 1회의 Oracle R2+R3 실행인 `oracle-hostrun-load-prE2-1`(2026-11-15 07:50:15-08:17:47 UTC)의 계측 데이터를 포함한다. 하네스 자체 호스트 샘플러와 교차 검증을 위한 외부 `host.csv`를 통해 기록되었으며, 상세 분석 내용은 `docs/HOST-RUN-LOADED-20261115.md`에 기술되어 있다.

## 재생성 방법
```bash
# 하네스 데이터와 외부 host.csv 비교 분석 및 결과 JSON 생성
python experiments/vslice/evidence/host-run-loaded-20261115/scripts/analyze.py
# 매니페스트 파일 단독 갱신
python experiments/vslice/evidence/host-run-loaded-20261115/scripts/bundle.py --manifest-only
# 증거 묶음 무결성 검증 수행
python experiments/vslice/evidence/host-run-loaded-20261115/scripts/bundle.py --verify
# 아카이브에서 다시 복사하고 MANIFEST.json 재작성
python experiments/vslice/evidence/host-run-loaded-20261115/scripts/bundle.py
```

## 파일 목록
- `scripts/run-loaded.sh`: 부하 유도 실행 스크립트
- `scripts/bundle.py`: PR #69 스크립트 복사본 (본 실행명 적용)
- `scripts/analyze.py`: 하네스 대 `host.csv` 및 PR #69 조용한 실행과의 비교 분석 스크립트 (`results/v1-host-run-loaded.json` 생성)
- `runs/oracle-hostrun-load-prE2-1/`: 실행 산출물 디렉터리 (`preflight.json`, `summary.json`, 실행 종료 시점 절단 `host.csv`, `load.txt`, `run.log`, `reconcile.jsonl`, `collector.jsonl`, `collector.err`, `catchup.jsonl`, `steps.json`, `bin.sha`, `exit.txt`)
- `observations/run-1.log`: 외부 `typeperf` PID 확인(18760) 및 잔여 프로세스 없음 확인 로그
- `observations/collector-build.txt`: 수집기 클래스 트리 해시 기록
- `observations/trap-test.txt`: `run-loaded.sh` 정리 trap 시험 기록(하네스 대신 sleep, 임시 경로, TERM 전송)
- `MANIFEST.json`: 증거 묶음 매니페스트 파일
- 전체 실행 디렉터리(`store/`, `dbz-state/`, `control/` 포함)는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-hostrun-load-prE2-1`에 보존됨

## 개인정보 처리
- 줄바꿈 문자는 LF로 정규화되었다.
- 작업 트리 경로는 `<repo>`, 사용자 홈 경로는 `<home>`, 기타 `Users/<name>` 경로는 `Users/<user>`, 호스트명(`host.csv` 헤더 포함)은 `<host>`로 치환되었다.
- 하네스 샘플러는 개별 프로세스명을 저장하지 않고 합산된 외부 프로세스 계열(`other_processes_pct`)만 저장하며, 원시 `typeperf` 파일은 임시 디렉터리에 생성된 후 파싱 완료 즉시 삭제되었다.
