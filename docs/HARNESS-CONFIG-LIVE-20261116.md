# 수집기 설정 사본의 실환경 실행 확인 (2026-11-16)

## 0. 문서 정보
- 일자: `2026-11-16`이다. [관측]
- 분류: 등록 외 short check이다. [관측]
- 관련 문서: `docs/INTAKE-CONFIG-PROPERTIES-20261116.md` (`PR #76`)이다. [관측]
- 대상 코드: `experiments/vslice/m2_oracle_tls.py`, `experiments/vslice/v1_supervise_oracle.py`, `experiments/vslice/test_preflight.py`이다. [관측]
- 증거 자료: `experiments/vslice/evidence/harness-config-live-20261116/` (`scripts/`, `observations/`, `runs/`, `runs-first/`, `MANIFEST.json`)이다. [관측]
- 실행 명령: `bash experiments/vslice/evidence/harness-config-live-20261116/scripts/run-live.sh <runs-dir> <bin-dir>`이다. [관측]

## 1. 요약
- `PR #76`(`1565947`) 이후 논리행 단위 설정을 수용하도록 `experiments/vslice/m2_oracle_tls.py`의 `config()`를 `preflight.collector_config` 기반으로 정비하고, `experiments/vslice/v1_supervise_oracle.py`의 `S5` 및 `S6` 확인 항목을 최신 엔진 동작에 맞게 수정했다. [관측]
- `scripts/m2-config-equiv.py`를 통해 `m2_oracle_tls.py`의 `7`개 설정을 Java로 읽어 `5`개는 기존 규칙과 같은 키이고 `2`개는 `ssl_truststore`가 없던 것이 빈 값으로 바뀐 차이뿐임을 확인했고(`M2 CONFIG EQUIV OK`), `test_preflight.py`의 `51`개 점검·확인 항목을 통과했다. [관측]
- 측정 잠금 `D:/vs/measure.lock` 환경에서 `scripts/run-live.sh`로 실행한 `v1_supervise_oracle.py`(`16`개 중 `16`개 참)와 `v1_resync_approval_mysql.py`(`23`개 중 `23`개 참)를 통해 `collector-supervise` 설정 사본 생성이 실환경 경로에서 정상 작동함을 확인했다(`CONFIG LIVE OK`). [관측]

## 2. 배경
- `PR #76`(`1565947`로 병합됨, `docs/INTAKE-CONFIG-PROPERTIES-20261116.md`)은 `collector-supervise`(`src/schema_check.go`의 `intakeRewrite`)와 `10`개 하네스(`preflight.collector_config`)를 수집기 설정의 논리행 사본 방식으로 전환했고, `24,042`개 텍스트에 대해 `java.util.Properties.load`와 비교 점검·확인했다. [관측]
- 당시 문서의 한계에는 해당 변경에 대해 하네스와 `collector-supervise` 프로세스를 실행하지 않았다는 점이 명시되었다. [관측]
- `experiments/vslice/m2_oracle_tls.py`는 입력 파일인 `mes-oracle.properties`에 행 연속이 없었기 때문에 의도적으로 물리행 단위로 `ssl_` 행을 제거하는 방식을 유지했었다. [관측]

## 3. 변경
- `experiments/vslice/m2_oracle_tls.py`: `config()`는 이제 `src/intake-pg/mes-oracle.properties`로부터 `preflight.collector_config`를 사용하여 `7`개의 설정을 작성한다. [관측]
- 해당 파일의 모든 `ssl_*` 키는 논리행 단위로 제거되고, 빈 `ssl_truststore`(트러스트스토어 없음)를 지정한 뒤 각 사례의 값을 반영하며 사본을 다시 읽는다. [관측]
- `test_preflight.py`의 `test_harnesses_rebase_with_preflight`는 `m2_oracle_tls.py`가 `collector_config`를 호출하고 `ssl_` 물리행 필터를 유지하지 않는지 점검·확인하도록 변경되었다. [관측]
- `experiments/vslice/v1_supervise_oracle.py`: 기존 `S5` 및 `S6` 점검·확인은 `schema-approve`가 변경된 컬럼에 대한 승인을 거부할 것으로 기대했다("the oracle collector does not read changed tables again yet"). [관측]
- 해당 거부는 커밋 `a42654a`(`2026-11-13`, "Oracle 수집기의 변경 컬럼 승인 적용")에서 Oracle에 대해, 커밋 `e535e6c`(`2026-11-14`, "MySQL 수집기의 재수집과 변경 컬럼 승인")에서 MySQL에 대해 의도적으로 해제되었으며, `src/schema_observe_engines.go`의 `collectorAppliesColumnChange`는 `postgres`, `oracle`, `mysql`에 대해 `true`이다. [관측]
- 해당 하네스는 그 변경 이후 실행되지 않았으며, 커밋되어 있던 결과(`experiments/vslice/results/v1-supervise-oracle.json`)는 그 이전 시점의 결과였다. [관측]
- 수정된 `S5`는 여전히 유지되는 거부 동작인 Oracle 카탈로그에 대한 MySQL MES 테이블 승인이 거부("use another catalog")되고 카탈로그가 버전 `2`로 유지되는지 점검·확인한다. [관측]
- 수정된 `S6`는 컬럼이 변경된 MySQL 승인이 버전 `2`로 기록되는지 점검·확인한다. [관측]
- Oracle에 대한 변경 컬럼 승인은 `v1_approval_apply_oracle.py`에서 점검·확인된다. [관측]
- MySQL 수집기가 재수집 요청을 수용하지 않는다고 언급한 docstring 행도 수정되었다. [관측]

## 4. 확인
- `scripts/m2-config-equiv.py`(`observations/m2-config-equiv.txt`): 기존 규칙(스크립트 내에 복사됨)과 새 `config()`로 작성된 `m2_oracle_tls.py`의 `7`개 설정을 `intake-config-properties-20261116` 묶음의 Java(`KeysProbe.java`)로 읽어 점검·확인했다. [관측]
- `5`개 사례는 키가 동일했고, `no_truststore`와 `disabled`는 `ssl_truststore` 항목만 차이가 있었으며(이전에는 부재, 현재는 빈 값), `OracleMain`은 두 경우 모두 `""`로 읽고(`getProperty("ssl_truststore", "").trim()`), `ssl_mode`가 `verify_*`이면 `needs ssl_truststore`로 중단되므로 동작이 일치함을 확인했다(`M2 CONFIG EQUIV OK`). [관측]
- `m2_oracle_tls.py` 자체는 완료된 `m2_oracle_collector.py` 실행 상태가 필요하므로 직접 실행하지 않았다. [관측]
- `scripts/run-live.sh`(`observations/procedure.log`): 측정 잠금 `D:/vs/measure.lock` 아래에서 현재 브랜치에서 빌드된 바이너리(`verdandi-fanout.exe` sha256 `01c4e229a4b5881d…`, `verdandi-cdc.exe` `68d01bc9052337d2…`)를 사용하여 `v1_supervise_oracle.py`(`3`분 `42`초)와 `v1_resync_approval_mysql.py`(`10`분 `34`초)를 실행했다. [관측]
- 두 실행 모두 `verdandi-fanout collector-supervise` 아래에서 실제 수집기를 시작하며, 이는 하네스가 `preflight.collector_config`로 작성한 사본(`intake-base.properties`)으로부터 `intakeRewrite`를 통해 `intake.properties`를 작성한다. [관측]
- 하네스는 결과를 `experiments/vslice/results/`에 작성하며, `run-live.sh`는 이를 실행 기록 디렉터리에 복사한 후 이전 문서들의 증거 보존을 위해 git에서 커밋된 기존 파일을 복구한다. [관측]
- 실행 결과: `v1_supervise_oracle`은 `16`개 중 `16`개 점검·확인 항목이 참으로 판정되어 `passed True`를 기록했다(`S2` 카탈로그 기반 설정, 초기 동기화, 컷 제공; `S3` `reconcile-resync`, 종료 코드 `75`, `collector-supervise`에 의한 재시작, 싱크와 원천 일치; `S4` 버전 `2` 적용; `S5` 타 엔진 거부; `S6`). [관측]
- `v1_resync_approval_mysql`은 `23`개 중 `23`개 점검·확인 항목이 참으로 판정되어 `passed True`를 기록했다(재동기화, 유휴 재동기화, 컬럼 추가, 주입된 장애 상황에서의 버전 `2` 승인, 컬럼 제거 및 버전 `3`). [관측]
- `scripts/collect.py`(`observations/collect.txt`): 각 실행에서 작성된 `2`개 파일을 Java로 읽어 점검·확인했다. [관측]
- 사본 파일은 `columns`와 `approval_version`을 제외한 원본의 키를 유지하며, `ssl_truststore`는 `src/intake-pg` 기준으로 해석된 원본 트러스트스토어 경로를 가진다(Oracle: `<repo>/experiments/vslice/tls/oracle-truststore.p12`, MySQL: 빈 값). [관측]
- `collector-supervise` 파일은 사본의 키에 `approval_version` 및 `columns`만 추가되고 그 외 변경이 없었으며, `approval_version`은 마지막으로 적용된 버전(Oracle `2`, MySQL `3`)과 일치함을 확인했다(`CONFIG LIVE OK`). [관측]
- 해당 파일들은 저장소 경로가 `<repo>`로 치환된 상태로 `runs/<harness>/`에 저장되어 있다. [관측]
- 최초 실행(`observations/procedure-first.log`, `collect-first.txt`, `runs-first/`): `S5`/`S6` 수정 전에 수행된 동일한 `2`개의 실행에서 `v1_supervise_oracle`은 `16`개 중 `13`개 성공(`S5_changed_columns_refused`, `S5_catalog_unchanged`, `S6_mysql_changed_refused` 거짓: 승인이 버전 `3` 및 버전 `2`로 수용됨)을 보였고, `v1_resync_approval_mysql`은 `23`개 중 `23`개 성공을 기록했다. [관측]
- 최초 실행에서도 `collect.py`의 `3`개 설정 점검·확인 항목은 성립했다. [관측]
- `observations/first-run-catalogs.txt`를 통해 첫 실행의 승인 버전(`3`(Oracle), `2`(MySQL))과 관련하여, Oracle 카탈로그에는 `DEFECT`, `INSPECTION`, `LOT`을 포함하는 버전 `1`과 `2` 및 `INSPECTION`, `LOT`만 포함하는 버전 `3`이 있고, MySQL 카탈로그에는 `defect`, `inspection`, `lot`을 포함하는 버전 `1`과 `inspection`, `lot`만 포함하는 버전 `2`가 기록되어 있음을 확인했다. [관측]
- 최초 실행의 결과 JSON은 `results/` 내의 파일이 복사되기 전에 복구되어 보존되지 않았으나, 모든 점검·확인 결과가 포함된 표준 출력 로그는 유지되었다. [관측]
- `test_preflight.py`: `51`개 점검·확인 항목을 통과했다(`observations/test-preflight.txt`). [관측]

## 5. 검토 경과
- 검토자 A가 PR `#77`을 읽기 전용으로 검토하였으며. [관측]
- 지적 `1`[doc]에서 README에는 경로가 대체된다고 기술되었으나 `runs/` 내 `2`개의 결과 JSON 파일에 실행 디렉터리가 JSON 이스케이프된 Windows 경로(`D:\vs\hcl\...`, 개인 식별 정보가 없는 일반 임시 경로)로 유지된 점이 확인되어, `scripts/collect.py`가 저장소, 실행 디렉터리, 홈 디렉터리를 Windows 및 JSON 이스케이프 형태(현재 `<runs>`)로도 대체하고 작성 전 출력 폴더를 비우도록 수정하였으며, 두 수집 결과를 다시 생성하여 설정 점검과 판정 결과(수정 후 실행의 `CONFIG LIVE OK`, 첫 실행의 `3`개 설정 점검 `true` 및 하네스 통과 `False`)를 변경 없이 유지하였다. [결정]
- 지적 `5`[risk]에서 첫 실행의 승인 버전 `3`(Oracle) 및 `2`(MySQL)가 보관된 기록 없이 기술되었다는 점(첫 실행의 결과 JSON 미보관)에 따라, 첫 실행이 실행 디렉터리에 남긴 두 카탈로그(`store/catalog.sqlite`, `mysql-catalog.sqlite`)를 읽는 `scripts/first-run-catalogs.py`를 추가하고, Oracle 카탈로그에 버전 `1`과 `2`(`DEFECT`, `INSPECTION`, `LOT`) 및 버전 `3`(`INSPECTION`, `LOT`만 포함)이 있고 MySQL 카탈로그에 버전 `1`(`defect`, `inspection`, `lot`)과 버전 `2`(`inspection`, `lot`만 포함)가 있음을 `observations/first-run-catalogs.txt`에 기록하였다. [결정]
- 지적 `2`, `3`, `4`, `6`은 `[ok]`로 확인되었으며, `7`개의 `m2` 설정은 문서화된 `ssl_truststore` 부재(`absent`)에서 비어 있음(`empty`)으로의 변경(OracleMain에서는 동일하게 취급)을 제외하면 이전 값을 유지하고, `S5`/`S6`은 `approvalFollows`와 일치하여 해당 이유로 낡은 기대치는 없으며, 최종 근거 자료가 설정 점검, 버전 `2`/`3`, 판정 `16`/`16` 및 `23`/`23`을 뒷받침하고 기록된 해시가 일치하며 복원된 `results/*.json`이 `origin/main`과 일치하고, `manifest.py --verify`가 예상대로 검토 요청 파일만 `DIFF`로 보고하였으며 개인 이름, 이메일, 호스트 이름이나 사용자 식별 로컬 경로는 발견되지 않았다. [관측]
- PR #77 2차 외부 읽기 전용 검토: 지적 5건이 모두 [ok]로 확인되었다. `hide()`가 POSIX, Windows 및 JSON 이스케이프된 Windows 경로 형식을 처리하고 대체 후 `runs/`와 `runs-first/`의 `14`개 파일은 절대 경로가 남지 않고 원본과 일치하였다. `runs/<harness>/` 정리는 생성된 복사본만 제거하며 `runs-first/`에는 결과 JSON이 없었다. `first-run-catalogs.py`는 올바른 열과 JSON 필드를 읽기 전용으로 읽어 보관된 첫 실행 카탈로그 대상 실행 시 `first-run-catalogs.txt`를 재현하였고 승인 시각도 첫 실행에 부합하였다. 1차 수정은 새로운 결함을 유발하지 않았으며 문서 및 PR 본문은 근거 자료(최종 `16`/`16` 및 `23`/`23`, 첫 실행 `13`/`16` 및 `23`/`23`)와 일치하였다. `manifest.py --verify` 점검에서 예상대로 검토 요청 파일만 DIFF로 보고되었으며 식별 가능한 이름, 이메일, 호스트 이름, 로컬 경로는 발견되지 않았다. 답변은 MERGE OK로 마무리되었다. [관측]

## 6. 한계
- `collector-supervise`를 거치는 엔진 경로당 하나씩 총 `2`개의 하네스(트러스트스토어가 있는 Oracle, 트러스트스토어가 없는 MySQL)를 실행했고, `collector_config`를 호출하는 나머지 `8`개의 하네스는 이번 변경을 위해 실행하지 않았으나 해당 사본들은 `PR #76`에서 Java와 비교 점검·확인된 동일한 함수를 사용한다. [관측]
- `m2_oracle_tls.py`는 실제 실행이 아닌 작성된 설정을 통해 점검·확인되었다. [관측]
- 같은 파서를 쓰는 다시 읽기 확인에 대한 `PR #76`의 한계는 유지되며, 이번 실환경 실행은 다른 텍스트가 아닌 해당 `2`개의 설정을 보여준다. [관측]
- 각 하네스는 수정 후 `1`번 실행되었다(등록 외 short check). [관측]

## 7. 결정
- 수집기 설정의 하네스 사본, `collector-supervise`의 생성 파일 및 `m2_oracle_tls.py`의 설정은 논리행 단위로 작성되며, `2`번의 `collector-supervise` 실행을 통해 실환경 경로에서 정상 동작을 확인했으므로 이를 확정한다. [결정]
