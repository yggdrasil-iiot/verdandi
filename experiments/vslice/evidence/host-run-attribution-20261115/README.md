# host-run-attribution-20261115

2026-11-15에 수행된 oracle-hostrun-attr-prE2-1은 PR #70에서 나타난 초과 기타 프로세스 포인트를 귀속하기 위해 idle, hog, run 구간에서 프로세스별 기록을 수집한 1회의 유도 부하 Oracle R2+R3 실행이다. 상세 분석 및 결과는 docs/HOST-RUN-ATTRIBUTION-20261115.md에 기술되어 있다. 같은 스크립트로 부하 없이 돌린 조용한 기준선 실행 oracle-hostrun-attr-prE2-2(runs/oracle-hostrun-attr-prE2-2/, 같은 파일 구성)는 docs/HOST-RUN-ATTRIBUTION-QUIET-20261115.md에 기술되어 있다.

## 재생성 방법

```bash
# analyze.py 실행: 결과 JSON 작성
python experiments/vslice/evidence/host-run-attribution-20261115/scripts/analyze.py
# bundle.py 실행: 커밋된 바이트 기반으로 MANIFEST.json 재작성
python experiments/vslice/evidence/host-run-attribution-20261115/scripts/bundle.py --manifest-only
# bundle.py 검증: 커밋된 파일과 MANIFEST.json 비교, 기록 없음 (차이 발생 시 exit 1)
python experiments/vslice/evidence/host-run-attribution-20261115/scripts/bundle.py --verify
# bundle.py 실행: 아카이브에서 다시 복사하고 MANIFEST.json 재작성
python experiments/vslice/evidence/host-run-attribution-20261115/scripts/bundle.py
```

## 파일 목록

- scripts/run-attr.sh
- scripts/run-interleaved.sh (run-attr.sh 4회 교차 실행: run 3 부하, 4 무부하, 5 부하, 6 무부하)
- scripts/bundle.py
- scripts/analyze.py
- runs/oracle-hostrun-attr-prE2-1/
  - preflight.json
  - summary.json
  - host.csv (실행 종료 시점에 절단)
  - proc.csv (실행 종료 시점에 절단)
  - proc-idle.csv
  - roles.txt
  - segments.txt
  - load.txt
  - run.log
  - reconcile.jsonl
  - collector.jsonl
  - collector.err
  - catchup.jsonl
  - steps.json
  - bin.sha
  - exit.txt
- observations/run-1.log
- observations/interleaved.log (run 3~6 교차 실행 기록, docs/HOST-RUN-INTERLEAVED-20261115.md)
- runs/oracle-hostrun-attr-prE2-3/ ~ runs/oracle-hostrun-attr-prE2-6/ (같은 파일 구성)
- observations/run-2.log (조용한 기준선 실행 oracle-hostrun-attr-prE2-2, docs/HOST-RUN-ATTRIBUTION-QUIET-20261115.md)
- observations/collector-build.txt
- MANIFEST.json

## 개인정보 처리

- 줄바꿈 문자로 LF line endings를 적용했다.
- worktree 경로는 `<repo>`, 사용자 홈 경로는 `<home>`, 기타 Users/<name> 경로는 Users/<user>, 호스트 이름은 `<host>`로 치환했다.
- 프로세스별 파일은 설명된 방식에 따라 축약하여, 개별 PID의 평균 점유율이 0.5포인트 이상인 프로세스 이름과 하네스가 제외하는 이름(hostrun.RUN_NAMES: vmmem*, docker*, com.docker*)만 유지하고 그 외는 'other'로 통합했다.
- pids-*.txt 파일은 복사하지 않고 아카이브 실행 디렉터리에만 보관했다.
- roles.txt는 PID만 포함하며 프로세스 실행 명령줄(command lines)은 저장하지 않았다.
