# 수집기 설정 사본 실환경 실행 증거 묶음 (2026-11-16)

이 문서는 `docs/HARNESS-CONFIG-LIVE-20261116.md`의 실환경 실행 증거 묶음입니다.

## 파일

- `scripts/run-live.sh`: 측정 잠금 `D:/vs/measure.lock` 환경에서 해당 브랜치에서 빌드된 바이너리(`verdandi-fanout.exe` sha256 `01c4e229a4b5881d…`, `verdandi-cdc.exe` `68d01bc9052337d2…`)를 사용하여 `v1_supervise_oracle.py`(`3 min 42 s`) 및 `v1_resync_approval_mysql.py`(`10 min 34 s`)를 실행합니다. 두 실행 모두 `verdandi-fanout collector-supervise` 하에서 실제 수집기를 시작하며, 하네스가 `preflight.collector_config`로 작성한 사본(`intake-base.properties`)으로부터 `intakeRewrite`를 거쳐 `intake.properties`를 작성합니다. 하네스는 결과를 `experiments/vslice/results/`에 작성하며, `run-live.sh`는 이를 실행 폴더로 복사하고 git을 통해 커밋된 파일을 복원합니다. `collector-supervise`를 거치는 엔진 경로당 `1`개씩 총 `2`개 하네스(트러스트스토어가 있는 Oracle, 트러스트스토어가 없는 MySQL)가 실행되었으며, 수정 후 각 하네스는 `1`회 실행되었습니다. `collector_config`를 호출하는 나머지 `8`개 하네스는 이번 변경을 위해 실행되지 않았습니다(동일한 함수를 사용하며 PR `#76`에서 Java를 대상으로 점검·확인되었습니다).
- `scripts/collect.py`: 각 실행에서 작성된 두 파일을 Java로 읽어 확인하는 스크립트입니다. 사본 파일은 원본 키에서 `columns`와 `approval_version`을 제외하고 `ssl_truststore`에 `src/intake-pg`를 기준으로 확인된 원본 트러스트스토어(Oracle: `<repo>/experiments/vslice/tls/oracle-truststore.p12`, MySQL: 비어 있음)를 제공합니다. `collector-supervise` 파일은 사본의 키에 `approval_version`과 `columns`를 추가하고 다른 변경 사항은 없으며, `approval_version`은 마지막으로 적용된 버전(Oracle `2`, MySQL `3`)이 반영되어 `CONFIG LIVE OK`를 출력합니다.
- `scripts/m2-config-equiv.py`: 이전 규칙(스크립트 내 복사됨)과 새로운 `config()`로 작성된 `m2_oracle_tls.py`의 `7`개 설정을 Java(`intake-config-properties-20261116` 묶음의 `KeysProbe.java`)로 읽어 확인하는 스크립트입니다. `5`개 사례는 동일한 키를 가집니다. `no_truststore`와 `disabled`는 `ssl_truststore`(이전에는 부재, 현재는 비어 있음)에서만 차이가 나며, `OracleMain`은 둘 다 `""`(`getProperty("ssl_truststore", "").trim()`)로 읽고 `ssl_mode verify_*`는 "needs ssl_truststore"와 함께 중단됩니다. `M2 CONFIG EQUIV OK`를 출력하며, `m2_oracle_tls.py` 자체는 실행되지 않았습니다(완료된 `m2_oracle_collector.py` 실행 상태가 필요합니다).
- `scripts/manifest.py`: `MANIFEST.json`을 작성하거나 `--verify` 옵션 지정 시 커밋된 파일들을 해당 파일과 비교하여(파일을 작성하지 않음) `OK` 또는 경로와 함께 `DIFF`를 출력하고 차이가 있을 때 종료 코드 `1`로 종료하는 스크립트입니다. 대상 코드로 `preflight.py`, `test_preflight.py`, `m2_oracle_tls.py`, `v1_supervise_oracle.py`, `v1_resync_approval_mysql.py`를 나열합니다.
- `observations/procedure.log` 및 `observations/collect.txt`: 수정 후 실행 기록입니다. `v1_supervise_oracle`은 `16`개 점검·확인 항목 중 `16`개가 참으로 `True`를 통과하였고(`S2` 카탈로그 설정, 초기 동기화, 컷 제공; `S3` `reconcile-resync`, 종료 코드 `75`, `collector-supervise`에 의한 재시작, 싱크와 원천 일치; `S4` 버전 `2` 적용; `S5` 타 엔진 거부; `S6`), `v1_resync_approval_mysql`은 `23`개 항목 중 `23`개가 참으로 `True`를 통과하였습니다(재수집, 유휴 재수집, 추가된 컬럼, 주입된 비정상 종료와 함께 승인 버전 `2`, 제거 및 버전 `3`). `collect.py` 확인 결과 `CONFIG LIVE OK`가 기록되었습니다.
- `observations/procedure-first.log` 및 `observations/collect-first.txt`: 첫 번째 실행 기록입니다. `S5`/`S6` 수정 전 동일한 두 실행에서 `v1_supervise_oracle`은 `16`개 중 `13`개가 참이었으며(`S5_changed_columns_refused`, `S5_catalog_unchanged`, `S6_mysql_changed_refused` 거짓: 승인이 버전 `3` 및 `2`로 수락됨), `v1_resync_approval_mysql`은 `23`개 중 `23`개가 참이었습니다. `collect.py`의 `3`개 설정 점검·확인 항목은 두 실행 모두 충족되었습니다. 첫 번째 실행의 결과 JSON은 보관되지 않았으나(복사 전 `results/`의 하네스 파일이 복원됨), 모든 점검·확인이 기록된 표준 출력(`stdout.txt`)은 유지되었습니다.
- `observations/m2-config-equiv.txt`: `scripts/m2-config-equiv.py`의 실행 결과이며, `M2 CONFIG EQUIV OK`가 기록되어 있습니다.
- `scripts/first-run-catalogs.py`: 첫 실행이 실행 디렉터리에 남긴 두 카탈로그(`store/catalog.sqlite` 및 `mysql-catalog.sqlite`)를 읽습니다.
- `observations/first-run-catalogs.txt`: 첫 실행 카탈로그 내용을 기록한 파일로, Oracle 카탈로그에 버전 `1` 및 `2`(`DEFECT`, `INSPECTION`, `LOT` 포함)와 버전 `3`(`INSPECTION`, `LOT`만 포함)이 있고, MySQL 카탈로그에 버전 `1`(`defect`, `inspection`, `lot` 포함)과 버전 `2`(`inspection`, `lot`만 포함)가 있음을 기록합니다.
- `observations/test-preflight.txt`: `test_preflight.py`의 실행 결과이며, `51 passed`가 기록되어 있습니다.
- `runs/<harness>/`: 각 하네스의 `intake-base.properties`, `intake.properties`, `stdout.txt` 및 결과 JSON 파일이 포함되어 있습니다(저장소 경로는 `<repo>`로 대체되었습니다).
- `runs-first/<harness>/`: 결과 JSON을 제외하고 `runs/<harness>/`와 동일한 파일들(`intake-base.properties`, `intake.properties`, `stdout.txt`)이 포함되어 있습니다.
- `MANIFEST.json`: 묶음 내 파일들의 목록과 무결성 점검·확인용 정보를 기록한 매니페스트 파일입니다.

## 다시 실행

```bash
bash experiments/vslice/evidence/harness-config-live-20261116/scripts/run-live.sh <runs-dir> <bin-dir>
python experiments/vslice/evidence/harness-config-live-20261116/scripts/m2-config-equiv.py
python experiments/vslice/test_preflight.py
python experiments/vslice/evidence/harness-config-live-20261116/scripts/manifest.py --verify
```

`run-live.sh` 실행에는 Oracle 및 MySQL MES 컨테이너 기동(`mes_env_oracle.py up` 및 `tls`, `mes_env_mysql.py up`)과 `<bin-dir>`에 해당 브랜치에서 빌드된 바이너리가 필요합니다.

## 개인정보

본 묶음의 커밋된 파일에는 사용자 이름, 이메일, 호스트 이름 및 사용자를 식별할 수 있는 로컬 경로가 포함되어 있지 않습니다. 경로는 저장소 상대 경로이거나 `<repo>` / `<runs>` / `<bin>` / `<tmp>`로 대체되었습니다. 설정에 포함된 트러스트스토어 비밀번호는 커밋된 `mes-oracle.properties`의 점검용 값입니다.
