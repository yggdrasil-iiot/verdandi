# host-run-sampler-20261115

이 번들은 동일한 시간대의 외부 5초 주기 `host.csv`를 기준으로 하네스 자체의 실행 전체 호스트 샘플러(`preflight.json` / `summary.json`의 `host_run`, `experiments/vslice/hostrun.py`)를 검증한 단일 Oracle R2+R3 검증 실행(`oracle-hostrun-prE2-1`, 2026-11-15 05:42:08-06:05:25 UTC)의 원시 기록과 스크립트를 보관한다. 관련 문서는 `docs/HOST-RUN-SAMPLER-20261115.md`이다.

## 재생성 방법

```bash
# 커밋된 파일로부터 experiments/vslice/results/v1-host-run-sampler.json 재생성
python experiments/vslice/evidence/host-run-sampler-20261115/scripts/analyze.py

# 커밋된 바이트를 기반으로 MANIFEST.json 재생성
python experiments/vslice/evidence/host-run-sampler-20261115/scripts/bundle.py --manifest-only

# 커밋된 파일과 MANIFEST.json 비교 (기록 없이 불일치 시 종료 코드 1 반환)
python experiments/vslice/evidence/host-run-sampler-20261115/scripts/bundle.py --verify

# 플래그 없이 실행 시 아카이브에서 다시 복사
python experiments/vslice/evidence/host-run-sampler-20261115/scripts/bundle.py
```

## 파일 목록

- `scripts/run-oracle.sh`: 측정 잠금(`D:/vs/measure.lock`) 하에서 외부 `host.csv`와 함께 실행된 스크립트이다. 외부 `typeperf`는 명령줄의 출력 경로로 찾은 자체 Windows PID로 종료된다(실행 1은 이전 사본으로 PID를 잘못 얻어 수동 중지, `observations/run-1.log`).
- `scripts/bundle.py`: 아카이브로부터 복사하는 스크립트이다.
- `scripts/analyze.py`: 비교 분석 스크립트이다.
- `runs/oracle-hostrun-prE2-1/`: 실행 기록 디렉터리이다 (`preflight.json`, `summary.json`, `host.csv`, `run.log`, `reconcile.jsonl`, `collector.jsonl`, `collector.err`, `catchup.jsonl`, `steps.json`, `bin.sha`, `exit.txt`).
- `observations/run-1.log`: `run-oracle.sh`의 시작 및 종료 라인이다.
- `observations/collector-build.txt`: PR #68 워크트리와 동일한 수집기 클래스 트리의 sha256 해시이다.
- `MANIFEST.json`: 모든 파일의 크기 및 sha256 해시 목록이다.
- 실행의 `store/`, `dbz-state/`, `control/` 및 기타 대용량 파일은 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-hostrun-prE2-1`에 보관된다.

## 개인정보 처리

- 줄바꿈 문자는 LF로 정규화되었다.
- 워크트리 경로는 `<repo>`, 사용자 홈 경로는 `<home>`, 기타 `Users/<name>`은 `Users/<user>`, 호스트 이름(`host.csv` 헤더 포함)은 `<host>`로 대체되었다.
- 하네스 샘플러는 프로세스 이름을 저장하지 않으며(합산된 기타 프로세스 시계열만 유지), 원시 `typeperf` 파일은 파싱 후 삭제되는 임시 디렉터리에 위치한다.
