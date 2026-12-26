# 사전 점검 수집기 빌드·트러스트스토어 확인 증거 묶음 (2026-11-16)

이 증거 묶음은 `docs/PREFLIGHT-COLLECTOR-BUILD-20261116.md`의 증거이며, 파일 이름에 커밋 ID가 없는 파일은 최종 코드에서 가져왔습니다.

## 파일

- `scripts/run-live.sh`: 측정 잠금(`D:/vs/measure.lock`) 하에서 순서대로 진행되는 실환경 점검입니다. 임시 디렉터리에 `origin/main`의 새로운 작업트리를 생성하고, `mvn -o -DskipTests package` 전후 및 트러스트스토어 복사 후 `live-check.py`를 실행하며, 현재 체크아웃을 재빌드하고, Oracle 점검을 포함한 사전 점검 CLI를 두 번(한 번은 `--no-cleanup`, 한 번은 트러스트스토어를 다른 곳으로 옮긴 상태에서 cleanup 포함) 실행한 뒤, 새로운 작업트리를 삭제하고 잠금을 해제합니다. 각 단계의 UTC 시간, 종료 코드 및 사용된 `preflight.py`의 sha256은 `observations/procedure.log`에 기록됩니다.
- `scripts/live-check.py`: 실제 `src/intake-pg` 트리에서 네 가지 하네스 각각의 수집기를 대상으로 `preflight.collector_build()`를 실행하며, (레이블, 하네스)마다 한 줄의 JSON으로 기록합니다. 메시지의 절대 경로는 `<repo>` / `<home>`으로 대체됩니다.
- `scripts/props-compat.py` 및 `scripts/PropsProbe.java`: `java.util.Properties.load`(Java 단일 파일 실행기) 및 `preflight.read_config()`(`collector_build`의 파일 읽기 후 `java_properties()`)로 동일한 설정 텍스트를 읽습니다. 28개의 지정된 사례와 고정된 시드의 무작위 사례, 그리고 (`rebase_truststore`를 사용한) 무작위 `ssl_truststore` 행 및 커밋된 Oracle과 SQL Server 설정이 포함됩니다. 각 설정은 하네스가 복사하는 방식대로 편집 및 리베이스된 후 복사본을 Java로 읽고, `collector-supervise`(`intakeConfig`)가 행 규칙의 Python 복사본으로 다시 작성하는 방식대로 다시 작성된 후 Java로 다시 읽힙니다. `--preflight FILE` 옵션은 다른 `preflight.py`의 파서와 비교하며, 차이가 있을 경우 종료 코드 1로 끝납니다.
- `scripts/classify-supervised.py`: `props-compat.py` 출력의 `DIFF supervised` 행을 종류별(`ssl_truststore` 키 없음, 빈 값, 비어 있지 않은 다른 트러스트스토어)로 집계합니다.
- `scripts/manifest.py`: `MANIFEST.json`을 작성하거나, `--verify` 옵션으로 커밋된 파일들을 매니페스트와 비교합니다(파일은 쓰지 않고 `OK` 또는 `DIFF <경로>`를 출력하며, 차이가 있을 경우 종료 코드 1). 또한 점검 대상 코드(`preflight.py`, `test_preflight.py`, 네 가지 하네스 및 `rebase_truststore`를 사용하는 추가 5개 하네스인 `v1_approval_apply_oracle.py`, `v1_resync_lifecycle_oracle.py`, `v1_supervise_oracle.py`, `v2_inventory_withdraw_oracle.py`, `v2_source_budget.py`)를 나열합니다.
- `observations/procedure.log`: 최종 `run-live.sh` 실행의 단계별 로그입니다(경로는 `<repo>` / `<scratch>`로 대체됨).
- `observations/live-check.ndjson`: 최종 코드에서 가져온 20개 행으로, 5개 레이블 × 4개 하네스(`this-worktree-before-build`, `fresh-worktree-of-main`, `fresh-worktree-after-build-no-truststore`, `fresh-worktree-after-build-and-truststore`, `this-worktree-after-build`)로 구성됩니다.
- `observations/props-compat.txt`: 최종 코드(Java 25.0.2)로 실행한 `props-compat.py 20000` 결과입니다. 22,030개 사례가 모두 일치하며, 21,246개의 리베이스 복사본과 그에 해당하는 21,246개의 `intakeConfig` 복사본이 모두 예상대로 확인되었습니다.
- `observations/props-compat-380f15e.txt`: 커밋 `380f15e`의 `preflight.py`와 비교한 동일한 비교 결과입니다. 파서는 동일하지만 20,138개의 `intakeConfig` 복사본이 확인 대상 트러스트스토어를 지정하지 않았습니다. `observations/props-compat-380f15e-classified.txt`에는 이 중 키가 없는 것 19,773개, 비어 있지 않은 다른 트러스트스토어를 지정한 것 365개가 분류되어 있습니다.
- `observations/props-compat-15fa261.txt`: 커밋 `15fa261`의 파서와 동일하게 비교한 결과이며, 99개의 차이가 발생합니다.
- `observations/test-preflight.txt`: `test_preflight.py`의 `pytest -v` 출력 결과입니다(50개 통과, 시간 및 루트 디렉터리는 대체됨).
- `observations/mock-failures-now.txt`: 2026-11-14 스크립트인 `measurement-preflight-20261114/scripts/mock-failures.py`의 현재 출력입니다(`MOCK CHECK FAILED (1)`).
- `observations/live-check-9d9104e.ndjson`, `observations/live-check-0ff7134.ndjson`, `observations/procedure-0ff7134.log`, `observations/live-check-15fa261.ndjson`, `observations/live-check-3de0b6d.ndjson`, `observations/procedure-3de0b6d.log`, `observations/live-check-e570abc.ndjson`, `observations/procedure-e570abc.log`, `observations/live-check-faf9802.ndjson`, `observations/procedure-faf9802.log`, `observations/live-check-380f15e.ndjson`, `observations/procedure-380f15e.log`: 이전 커밋들의 결과로, 생성 당시 그대로 보존되어 있습니다(`9d9104e`: 현재 작업트리가 재빌드되기 전, `15fa261`: `this-worktree` 4개 행만 해당).
- `runs/cli-oracle-collector/preflight.json` 및 `runs/cli-oracle-collector.err`, `runs/cli-oracle-collector-exit.txt` (exit=0): `--oracle --no-cleanup --collector verdandi.intake.OracleMain mes-oracle.properties` 옵션으로 실행한 사전 점검 CLI 실행 결과입니다.
- `runs/cli-oracle-no-truststore/preflight.json` 및 해당 `.err`, `-exit.txt` (exit=78): 트러스트스토어를 다른 곳으로 옮긴 상태에서 cleanup을 활성화하여 실행한 동일한 결과이며, cleanup은 `skipped: other checks failed`로 기록되었습니다.
- `runs/0ff7134/`, `runs/3de0b6d/`, `runs/e570abc/`, `runs/faf9802/`, `runs/380f15e/`: 커밋 `0ff7134`, `3de0b6d`, `e570abc`, `faf9802`, `380f15e`에서 수행된 동일한 두 번의 CLI 실행 결과입니다.
- `MANIFEST.json`: 증거 묶음의 모든 파일과 코드 파일들의 바이트 크기 및 sha256 해시값입니다.

## 다시 실행

```bash
python experiments/vslice/test_preflight.py
python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/props-compat.py 20000
bash experiments/vslice/evidence/preflight-collector-build-20261116/scripts/run-live.sh SCRATCH_DIR
python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/live-check.py LABEL [INTAKE_DIR]
python experiments/vslice/evidence/preflight-collector-build-20261116/scripts/manifest.py --verify
```

## 개인정보

- 사용자 이름, 이메일, 호스트 이름 및 사용자를 식별할 수 있는 로컬 경로는 커밋된 파일에 포함되지 않습니다(잠금 경로인 `D:/vs/measure.lock`은 사용자를 지정하지 않는 실행 경로입니다). 경로는 저장소 기준 상대 경로이거나 `<repo>` / `<home>` / `<scratch>`로 대체되었습니다.
