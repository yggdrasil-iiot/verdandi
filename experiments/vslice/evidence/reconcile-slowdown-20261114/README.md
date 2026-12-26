# 대사기 최종 실행 지연 원인 증거 묶음 (2026-11-14)

## 목적
2026-11-14 대사기 최종 실행 지연 원인 규명 과정에서 수행된 14개 실행의 전체 측정 데이터와 분석 도구를 보관한다.

## 디렉터리 구조
- `runs/<run>/`: 각 실행의 세부 기록 보관(`reconcile.jsonl`, `collector.jsonl`, `summary.json`, `steps.json`, `run.log`, `catchup.jsonl`, `dstats.txt`, `host.csv`, `mem.txt`, `bin.sha`, `exit.txt`, `inject.txt`, `collector.err`)
- `scripts/`: 실행 재현 스크립트(`run-r3-final.sh`, `run-ab.sh`, `run-after-kill.sh`, `run-after-fra.sh`, `run-inject.sh`) 및 결과 분석 스크립트(`analyze.py`)
- `observations/`: 세션 관찰 기록(`session-observations.txt`, `origin-session-excerpt.json`, `pr59-reset-live-3-go-test.log`)
- `MANIFEST.json`: 자신을 제외한 모든 파일의 경로, 크기, sha256 목록

## 결과 파일 재생성
`runs/` 디렉터리의 원시 데이터로부터 결과 파일 `experiments/vslice/results/v1-reconcile-slowdown-cause.json`을 재생성하려면 다음 명령을 실행한다:
```sh
python scripts/analyze.py
```

## 개인정보 및 파일 정규화
- 파일 경로 내 사용자 로컬 경로는 `<home>`, `<repo>`, `<work>`로 치환되었다.
- 모든 텍스트 파일의 줄바꿈은 LF로 정규화되었다.

## 대용량 데이터 보관
대용량 실행 데이터(`store/`, `dbz-state/`)는 저장소 정책(`docs/STORAGE.md`)에 따라 Git 저장소 외부인 `D:/Eidos-Reference-Archive/working/runtime/vslice/<run>`에 유지된다.
