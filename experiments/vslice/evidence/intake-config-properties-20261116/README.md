# 수집기 설정 사본 논리 줄 처리 증거 묶음 (2026-11-16)

이 문서는 `docs/INTAKE-CONFIG-PROPERTIES-20261116.md`의 증거 묶음입니다.

## 파일

- `scripts/config-copy-compat.py`: `scripts/KeysProbe.java`를 사용하고 `go test`를 통해 `src/properties_probe_test.go`의 `TestPropsProbe`를 실행하여 Java의 `Properties.load` 동작과 비교 점검·확인합니다. 이름이 지정된 `38`개 사례, 무작위 `20,000`개 사례(시드 `20261116`), 무작위 `ssl_truststore` 줄 `2,000`개 사례(시드 `20261117`), 연속 줄을 포함하고 무작위 철자로 작성된 `columns`, `approval_version`, `tables`, `ssl_*` 키 줄 `2,000`개 사례(시드 `20261118`), 커밋된 `src/intake-pg/*.properties` 파일 `4`개 등 총 `24,042`개 사례에 대해 Go의 `javaProperties` 판독기, Go `src/schema_check.go`의 `intakeRewrite`, Python `experiments/vslice/preflight.py`의 `collector_config`, 그리고 변경 전의 줄 단위 처리 규칙이 생성한 사본을 Java 판독 동작과 비교합니다. 이번 변경에서는 하네스 및 `collector-supervise` 프로세스를 직접 실행하지 않았으며, 생성 및 커밋된 텍스트에 대한 Java와의 비교 및 단위 점검·확인을 통해 사본 동작을 확인하였습니다.
- `scripts/KeysProbe.java`: `preflight-collector-build-20261116` 묶음의 `PropsProbe.java`가 `=`, `;`, 백슬래시를 그대로 두어 서로 다른 키 맵(예: `{"a":"b;c=d"}` 및 `{"a":"b","c":"d"}`)이 동일한 줄로 출력될 수 있었던 것과 달리, 이들 문자 역시 `\uXXXX`로 작성하여 동일한 줄이 동일한 키 맵을 의미하도록 키 맵을 출력합니다.
- `scripts/manifest.py`: `MANIFEST.json`을 작성하거나, `--verify` 옵션 지정 시 커밋된 파일들을 기존 매니페스트와 비교하여 파일을 새로 작성하지 않고 `OK` 또는 경로와 함께 `DIFF`를 출력하며 차이가 있을 경우 종료 코드 `1`로 종료합니다. 또한 점검·확인 대상 코드인 Go 파일 `4`개, `preflight.py`, `test_preflight.py`, 그리고 `10`개의 하네스(`v1_approval_apply_oracle.py`, `v1_reconcile_mysql.py`, `v1_resync_approval_mysql.py`, `v1_supervise_oracle.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`, `v1_resync_lifecycle_oracle.py`, `v2_inventory_withdraw_oracle.py`, `v2_inventory_withdraw_mysql.py`, `v2_source_budget.py`) 목록을 기록합니다.
- `observations/config-copy-compat.txt`: `scripts/config-copy-compat.py 20000` 실행에 대한 결과 및 합계 기록입니다. 총 `24,042`개 사례(지정된 `38`개, 시드 `20261116`의 무작위 `20,000`개, 시드 `20261117`의 무작위 `ssl_truststore` 줄 `2,000`개, 시드 `20261118`의 `columns`, `approval_version`, `tables`, `ssl_*` 키 줄 `2,000`개, 커밋된 `src/intake-pg/*.properties` `4`개)를 점검·확인하였습니다. Go 판독기는 `23,257`개 사례에서 Java의 키와 일치하였고, 잘못된 형식의 `\uXXXX` `784`개 사례는 Java와 함께 거부하였으며, Java가 판독하는 `1`개 사례(짝이 맞지 않는 서로게이트 이스케이프)는 판독을 거부하였습니다. `intakeRewrite`(버전 `7`, 열 S.T.C)는 `23,257`개 텍스트를 작성하여 모두 Java에서 `columns` 및 `approval_version`만 교체된 기본 설정 키로 판독되었으며, `785`개(잘못된 형식의 `\uXXXX` `784`개[Java도 예외 발생] 및 짝이 맞지 않는 서로게이트 `1`개)의 처리를 거부하였습니다. `collector_config`는 `23,258`개 사본을 작성하여 모두 Java에서 Python이 읽는 것과 일치하게 판독되었으며, `784`개(잘못된 형식의 `\uXXXX`, Java도 예외 발생)의 처리를 거부하였습니다. 변경 전의 줄 단위 규칙을 동일 사례에 적용했을 때 작성된 `23,257`개 사례 중 `2,720`개에서 Java가 다르게 판독하는 텍스트가 생성되었습니다. 또한 역판독 점검·확인 과정에서 첫 버전이 거부했던 `2`개 사례(마지막 줄이 연속 줄이면서 줄 끝 문자가 없거나 단독 `CR`로 끝나는 경우 줄 끝 문자를 먼저 추가하도록 조치, 끝부분의 빈 키를 다시 작성하도록 조치)를 확인하고 반영하였습니다.
- `observations/java-version.txt`: 점검·확인 환경에서 실행된 Java 버전(`25.0.2`) 정보가 기록되어 있습니다.
- `observations/go-test-all.txt`: `go test ./...` 명령을 실행하여 모든 점검·확인을 통과한 기록입니다.
- `observations/go-test-intake.txt`: `intakeConfig`, `JavaSplitComma`, `PropsProbe` 관련 점검 항목을 대상으로 `go test -v`를 실행한 상세 기록입니다. 신규 점검인 `TestIntakeConfigReadsLogicalLines`(`supervise-continued-lines` 사례, 연속된 `columns` 줄, 다른 키의 값인 `columns` 줄, 이스케이프된 `colu\mns` 키, 주석, 연속 줄 내부의 `tables` 줄 거부, 마지막 `tables` 값, 잘못된 형식의 이스케이프, 짝이 맞지 않는 서로게이트, 끝부분의 빈 키, UTF-8이 아닌 텍스트) 및 `TestJavaSplitComma`, 갱신된 `TestIntakeConfigReplacesColumns`(CRLF 유지, 승인 줄 앞의 빈 줄)의 실행 결과를 포함하며, `TestPropsProbe`는 해당 환경 변수가 없어 건너뜀(skipped) 처리되었습니다.
- `observations/test-preflight.txt`: `pytest -v` 실행 결과 기록으로, 총 `51`개 점검 항목을 모두 통과하였습니다. 신규 추가된 `test_collector_config_replaces_logical_lines`와 `10`개 하네스가 `collector_config`를 호출하고 어떤 `.py` 파일도 `^ssl_truststore`, `^columns`, `^approval_version`, `^tables`, `^source_read_rate` 줄에 대해 `re.sub` 치환을 유지하지 않는지 점검·확인하는 `test_harnesses_rebase_with_preflight`의 통과 결과가 포함되어 있습니다.
- `MANIFEST.json`: 증거 묶음에 포함된 파일들의 목록과 해시가 기록된 매니페스트 파일입니다.

## 다시 실행

```bash
python experiments/vslice/evidence/intake-config-properties-20261116/scripts/config-copy-compat.py 20000
python experiments/vslice/test_preflight.py
(cd src && go test ./...)
python experiments/vslice/evidence/intake-config-properties-20261116/scripts/manifest.py --verify
```

## 개인정보

사용자 이름, 이메일, 호스트 이름 및 사용자를 식별할 수 있는 로컬 경로는 이 묶음의 커밋된 파일에 포함되지 않았습니다. 경로는 저장소 상대 경로이거나 `<repo>` / `<tmp>` / `<home>`으로 대체되었습니다.
