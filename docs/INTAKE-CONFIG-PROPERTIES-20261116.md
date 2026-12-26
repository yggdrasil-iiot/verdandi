# 수집기 설정 사본의 논리 줄 처리 (2026-11-16)

## 0. 문서 정보
- 일자는 `2026-11-16`이다. [관측]
- 연관 문서는 `docs/PREFLIGHT-COLLECTOR-BUILD-20261116.md` (PR `#75`)이다. [관측]
- 관련 코드는 `src/properties.go`, `src/properties_probe_test.go`, `src/schema_check.go`, `src/schema_check_test.go`, `experiments/vslice/preflight.py`, `experiments/vslice/test_preflight.py` 및 열 개의 하네스다. [관측]
- 관련 증거는 `experiments/vslice/evidence/intake-config-properties-20261116/` (`scripts/`, `observations/`, `MANIFEST.json`)이다. [관측]

## 1. 요약
- PR `#75`(`23e1541`)에서 제기된 물리 줄 단위 삭제 한계를 해결하기 위해, 수집기 설정 사본 생성 시 물리 줄이 아닌 논리 줄 단위로 처리하도록 Go와 Python 구현을 개선했다. [관측]
- `src/properties.go`에 Java의 `Properties.load`와 호환되는 논리 줄 파서 `javaProperties`를 추가하고, `src/schema_check.go`의 `intakeConfig` 및 `intakeRewrite`가 논리 줄 단위로 `columns`와 `approval_version`을 제거하고 다시 읽기 확인을 수행하도록 변경했다. [관측]
- `experiments/vslice/preflight.py`에 `collector_config`를 추가하여 논리 줄 처리와 다시 읽기 확인을 제공하고, 열 개의 Python 하네스가 물리 줄 정규식 치환 대신 이를 호출하여 설정 사본을 작성하도록 일원화했다. [관측]
- `scripts/config-copy-compat.py 20000`을 통해 `Java 25.0.2`와의 비교 확인에서 `24,042`건 중 생성된 사본들이 의도한 키 구성을 유지함을 확인했으며, 모든 Go 단위 점검 통과와 `test_preflight.py` `51`건 통과를 확인했다. [관측]

## 2. 배경
- PR `#75`(`23e1541`로 병합)에서는 `docs/PREFLIGHT-COLLECTOR-BUILD-20261116.md`에서 두 가지 한계를 제시했다. [관측]
- 첫 번째 한계 `(1)`은 `collector-supervise`가 작성하는 설정(`src/schema_check.go`의 `intakeConfig`)이 Go 코드가 아닌 해당 줄 규칙의 Python 복사본을 통해서만 확인되었다는 점이다. [관측]
- 두 번째 한계 `(2)`는 `intakeConfig`가 물리 줄 단위로 줄을 제거(각 줄이 `columns` 또는 `approval_version`으로 시작하는 정규식)하여, 제거된 줄에서 이어지던 연결 줄이 독립된 키로 인식되었고, `supervise-continued-lines` 사례에서 `ssl_mode`가 `disabled`에서 `verify_identity`로 변경(트러스트스토어는 확인된 상태 유지)되었다는 점이다. [관측]
- 동일한 방식의 물리 줄 제거가 열 개의 Python 하네스에도 존재했다. [관측]
- 네 개 하네스(`v1_approval_apply_oracle.py`, `v1_reconcile_mysql.py`, `v1_resync_approval_mysql.py`, `v1_supervise_oracle.py`)는 `^(columns|approval_version)=`와 일치하는 물리 줄을 제거했다. [관측]
- 다섯 개 하네스(`v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`, `v1_resync_lifecycle_oracle.py`, `v2_inventory_withdraw_oracle.py`, `v2_inventory_withdraw_mysql.py`)는 `^columns=` 물리 줄을 제거했고, `v1_resync_lifecycle_oracle.py`는 물리 `^tables=` 줄도 다시 작성했으며, `v2_source_budget.py`는 `^source_read_rate=` 줄을 제거했다. [관측]
- 기준 설정의 `tables`와 승인된 `tables`가 일치하는지 확인하는 `tablesMatch` 또한 정규식으로 `tables=`와 일치하는 모든 물리 줄을 읽어 결합했으나, 수집기들(`Main.java`, `MySqlMain.java`, `OracleMain.java`, `SqlServerMain.java`)은 `getProperty("tables")`를 통해 마지막 값을 읽고(연결 줄 내부의 tables 줄은 다른 키의 값임) 이를 `\s*,\s*` 기준으로 분리했다. [관측]

## 3. 변경
- 신규 `src/properties.go`에 `preflight.java_properties`(PR `#75`에서 `22,030`개 텍스트를 대상으로 Java의 `Properties.load`와 비교한 파서)를 Go로 이식한 `javaProperties`를 추가했다. [관측]
- `javaProperties`는 각 논리 줄이 차지하는 물리 줄들의 바이트 범위를 포함하며, 키와 값을 역슬래시 이스케이프 해제 처리하고 마지막 값을 취한다. [관측]
- `javaProperties`는 UTF-8이 아닌 텍스트(수집기는 엄격한 UTF-8을 읽음), 잘못된 형식의 `\uXXXX`(Java는 `IllegalArgumentException` 발생), 쌍을 이루지 않는 UTF-16 서로게이트 이스케이프(Go 문자열에 담을 수 없음)를 거부하며, `javaSplitComma`는 Java의 `String.split("\\s*,\\s*")` 동작을 수행한다. [관측]
- `src/schema_check.go`의 `intakeConfig`는 `javaProperties`로 기준 설정을 읽고, `tablesMatch`는 수집기와 동일하게 분리한 `tables` 속성의 마지막 값을 비교한다. [관측]
- 신규 `intakeRewrite`는 키가 `columns` 또는 `approval_version`인 모든 논리 줄을 연결 줄과 함께 제거하고, 다른 모든 바이트는 원형 그대로 유지(이전에는 줄 끝이 LF로 변환되었으나 CRLF 유지)하며, 텍스트가 LF로 끝나지 않으면 줄 끝을 추가한 뒤 빈 줄과 승인 줄을 덧붙인다. [관측]
- 기준 설정이 빈 키(역슬래시만 있는 마지막 줄)로 끝나는 경우 빈 키를 다시 작성하며, 작성된 텍스트를 다시 읽어 `approval_version` 및 `columns`만 교체된 기준 설정의 키 집합과 일치하지 않으면 작성을 거부(아무것도 쓰지 않음)한다. [관측]
- `experiments/vslice/preflight.py`에서는 논리 줄과 범위를 다루는 `java_entries`(`java_properties`가 이를 기반으로 구성됨)를 도입하고, `rebase_truststore`에서 `jescape` 및 `original_truststore`를 분리했다. [관측]
- `experiments/vslice/preflight.py`에 신규 `collector_config(original, out, **values)`를 구현하여 수집기 방식으로 원본을 읽고, 지정된 키의 논리 줄을 제거하며, `rebase_truststore`를 통해 원본의 트러스트스토어를 유지하고, None이 아닌 각 값에 대해 `key=value`를 추가(None은 제거만 수행)하도록 했다. [관측]
- `collector_config`는 바이트 단위로 쓰기를 수행(`write_text` 사용 시 Windows 환경에서 유지된 CRLF가 CR CR LF로 변환되는 현상 방지)하며, 파일을 다시 읽어 원본 디렉터리 기준으로 해석된 `ssl_truststore`와 지정된 변경 키만 반영되었는지 확인하고 그렇지 않으면 `ValueError`를 발생시킨다. [관측]
- 열 개의 하네스는 이제 `preflight.collector_config`를 호출하여 사본을 작성한다. [관측]
- 세 개의 MySQL 하네스(`v1_reconcile_mysql.py`, `v1_resync_approval_mysql.py`, `v2_inventory_withdraw_mysql.py`)는 이전에 트러스트스토어 기준 경로 재지정을 수행하지 않았으므로 사본에 빈 `ssl_truststore` 줄이 포함되지만, `ssl_truststore`를 읽는 수집기는 `OracleMain`과 `SqlServerMain`뿐이며 `mes-mysql.properties`와 `mes.properties`에는 `ssl_truststore` 키가 없다. [관측]

## 4. 확인
- `go test ./...` 실행 결과 전체 통과를 확인했다 (`observations/go-test-all.txt`). [관측]
- 신규 Go 점검 `TestIntakeConfigReadsLogicalLines`(`supervise-continued-lines` 사례, 연결된 `columns` 줄, 다른 키의 값인 `columns` 줄, 이스케이프된 `colu\mns` 키, 주석, 연결 줄 내부의 `tables` 줄 거부, 마지막 `tables` 값 취득, 잘못된 형식의 이스케이프, 쌍을 이루지 않는 서로게이트, 끝부분의 빈 키, 비 UTF-8 처리) 및 `TestJavaSplitComma`를 추가했다 (`observations/go-test-intake.txt`). [관측]
- `TestIntakeConfigReplacesColumns`를 갱신하여 CRLF 유지 및 승인 줄 앞의 빈 줄 추가를 확인했다 (`observations/go-test-intake.txt`). [관측]
- `test_preflight.py` 실행 결과 `51`건 통과를 확인했다 (`observations/test-preflight.txt`). [관측]
- 신규 `test_collector_config_replaces_logical_lines`를 추가하고, `test_harnesses_rebase_with_preflight`를 통해 열 개의 하네스가 `collector_config`를 호출하는지 및 어떤 `.py` 파일도 `^ssl_truststore`, `^columns`, `^approval_version`, `^tables`, `^source_read_rate` 줄에 대한 `re.sub` 재작성을 유지하지 않는지 확인하도록 했다. [관측]
- 이번 `preflight.py`로 PR `#75`의 `scripts/props-compat.py 20000`을 다시 실행했을 때 커밋된 `observations/props-compat.txt`와 바이트 단위로 동일한 출력이 생성됨을 확인하여, 구조 재정비 후에도 `java_properties` 동작이 변함없음을 확인했다. [관측]
- `scripts/config-copy-compat.py 20000`(`Java 25.0.2`, `observations/config-copy-compat.txt`)을 실행하여 총 `24,042`건(지정 이름 케이스 `38`건, 시드 `20261116` 무작위 `20,000`건, PR `#75`와 동일한 시드 `20261117` 무작위 `ssl_truststore` 줄 `2,000`건, 연결 줄을 포함한 다양한 철자의 `columns`, `approval_version`, `tables`, `ssl_*` 키를 포함하는 시드 `20261118` 무작위 줄 `2,000`건, 커밋된 `src/intake-pg/*.properties` `4`건)을 점검했다. [관측]
- Go 리더는 `23,257`건에서 Java와 동일한 키를 반환했고, 잘못된 `\uXXXX` 형식 `784`건은 Java와 함께 거부했으며(Java에서도 예외 발생), Java가 읽을 수 있는 `1`건(쌍을 이루지 않는 서로게이트 이스케이프)은 읽기를 거부했다. [관측]
- `intakeRewrite`(버전 `7`, 열 `S.T.C`)는 `23,257`개 텍스트를 작성했고 이들은 모두 Java에서 두 개 키가 교체된 기준 설정의 키로 읽혔으며, 잘못된 `\uXXXX` 형식(`784`건, Java에서도 예외 발생)과 쌍을 이루지 않는 서로게이트(`1`건)를 포함한 `785`건의 작성을 거부했다. [관측]
- `collector_config`는 `23,258`개 사본을 작성하여 모두 Java에서 Python이 읽는 것과 동일하게 읽힘을 확인했고, 잘못된 `\uXXXX` 형식 `784`건(Java에서도 예외 발생)의 작성을 거부했다. [관측]
- 이번 변경 이전의 물리 줄 단위 규칙을 동일 케이스들에 적용했을 때, 작성된 `23,257`건 중 `2,720`건에서 Java가 다르게 읽는 텍스트를 생성했다. [관측]
- 비교 과정에서 초기 버전이 다시 읽기 확인을 통해 거부했던 두 가지 사례(마지막 줄이 연결 줄이면서 줄 끝이 없거나 단독 CR로 끝나 덧붙여진 주석이 값의 일부가 되는 현상)를 발견하여 줄 끝을 먼저 추가하도록 수정했으며, 끝부분의 빈 키를 거부하는 대신 다시 작성하도록 보완했다. [관측]

## 5. 검토 경과
- 검토자 A가 `PR #76`을 읽기 전용으로 검토하였고. [관측]
- 지적 `1`에서 문서, `README`, `scripts/config-copy-compat.py`의 요약 줄은 `Go` 리더가 `Java`의 키를 제공한 건수를 `24,041`건으로 기재하였으나, 이 수치에는 `Go`와 `Java`가 모두 거부한 `784`건(잘못된 `\uXXXX` 형식이며 `Java`는 `IllegalArgumentException`을 발생시킴)이 포함되어 있었고, 올바른 세부 내역은 동일 키 `23,257`건, 양측 모두 거부 `784`건, `Go` 단독 거부 `1`건(짝이 맞지 않는 서로게이트 이스케이프)이므로, 요약 줄이 세 수치를 분리하여 출력하도록 수정하고 문서, `README`, PR 본문에도 이를 반영하였다. [결정]
- 지적 `2`에서 비교 시 키 맵을 출력하는 형식(`Python`의 `show()`, `src/properties_probe_test.go`의 `Go` `probeShow`, `preflight-collector-build-20261116` 묶음의 `PropsProbe.java`)이 `=`, `;`, 백슬래시를 그대로 두어 서로 다른 두 키 맵이 동일한 줄로 출력될 수 있었으나(예: `{"a":"b;c=d"}` 및 `{"a":"b","c":"d"}`) 검토자 A는 이로 인한 잘못된 재작성을 발견하지 못하였고, `=`, `;`, 백슬래시도 `\uXXXX`로 작성하는 새로운 `scripts/KeysProbe.java`를 도입하고 `show()`와 `probeShow`에도 동일한 변경을 적용하여 동일한 줄이 동일한 키 맵을 의미하도록 수정하였으며, `20000` 재실행에서 이전과 동일한 총계(`24,042`건; `intakeRewrite` 쓰기 `23,257`건, 거부 `785`건; `collector_config` 쓰기 `23,258`건, 거부 `784`건; `23,257`건 중 기존 줄 규칙 `2,720`건) 및 `CONFIG COPY COMPAT OK`를 다시 출력하였고 변경 후 `go test` 관측 결과도 동일하였다. [관측]
- 지적 `3`부터 `7`까지는 `[ok]`로, 육안 점검 결과 파서나 재작성 결함이 발견되지 않았고, `tablesMatch`는 `4`개의 수집기를 따르며, `10`개의 하네스 수정은 기존 값과 출력 이름을 유지하고, 매니페스트 및 프라이버시 점검은 명시된 범위와 일치함을 확인하였으며(검토자 A는 본 변경 외 저장소의 다른 파일에 로컬 경로가 포함되어 있어 `README`의 프라이버시 진술이 이 묶음을 다룸을 언급함), 검토는 읽기 전용으로 유지되었다. [관측]
- PR `#76`에 대한 두 번째 외부 읽기 전용 검토가 진행되었다. 지적 `1`~`5` [ok]로는 세 직렬화기(`show()`, `probeShow`, `KeysProbe.java`)가 `=`, `;`, 역슬래시 및 `U+0020-U+007E` 범위 밖의 단위를 동일하게 이스케이프하고 키를 UTF-16 단위로 정렬하는 점, 건수 `23,257` + `784` + `1` = `24,042`가 상호 중복 없이 분리된 점, `1`차 수정 사항이 마무리되어 신규 결함이 없는 점, 문서와 PR 본문이 코드 및 근거 자료와 일치하는 점, `manifest.py --verify` 점검 결과 예상대로 검토 요청 파일만 `DIFF`로 보고되었고 추가되거나 변경된 내용에서 식별 가능한 이름, 이메일, 호스트 이름, 로컬 경로가 발견되지 않은 점이 확인되었다. 지적 `6` [risk]으로는 비교한 텍스트 범위를 넘어선 Java 호환성을 동일 파서의 역판독으로 확인할 수 없다는 문서화된 한계가 유지되었으며, 답변은 `MERGE OK`로 마무리되었다. [관측]

## 6. 한계
- 이번 변경을 위해 실제 하네스 및 `collector-supervise` 프로세스를 구동하지는 않았으며, 사본의 정상 처리는 단위 점검과 생성 및 커밋된 텍스트에 대한 Java와의 비교를 통해 확인되었다. [관측]
- `javaProperties`는 해당 텍스트들을 바탕으로 Java와 비교 확인한 이식본이며 Java 구현 자체는 아니므로, 해당 범위를 벗어난 텍스트는 다르게 읽힐 수 있다(다시 읽기 확인도 같은 파서를 쓰므로 이런 차이는 잡지 못한다). [추론]
- 이스케이프된 쌍을 이루지 않는 서로게이트는 Java에서는 읽히지만 Go 구현에서는 읽기가 거부된다. [관측]
- `m2_oracle_tls.py`(M2 TLS 실험)는 TLS 키를 제거하기 위해 의도적으로 물리 줄 단위로 `ssl_` 줄을 제거하는 방식을 유지하고 있으며, 해당 스크립트가 읽는 커밋된 `mes-oracle.properties`에는 연결 줄이 없다. [관측]
- PR `#75`의 묶음(`preflight-collector-build-20261116`)의 `MANIFEST.json`에는 `preflight.py`, `test_preflight.py`, 하네스들이 해당 묶음에 커밋된 상태로 기록되어 있어, `manifest.py --verify` 실행 시 이후 변경된 코드에 대해 예상대로 `DIFF`로 보고된다. [관측]

## 7. 결정
- `collector-supervise` 및 하네스는 수집기 설정을 논리 줄 단위로 작성하고, 다시 읽은 결과가 의도와 일치하지 않는 사본은 작성을 거부한다. [결정]
