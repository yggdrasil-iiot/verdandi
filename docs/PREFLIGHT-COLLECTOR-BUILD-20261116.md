# 사전 점검의 수집기 빌드·트러스트스토어 확인 (2026-11-16)

## 0. 문서 정보

- 날짜: 2026-11-16이다. [관측]
- 관련 문서: `docs/HOST-CALIBRATION-20261115.md` (PR #67), `docs/CALIBRATED-R3-REPEAT-20261115.md` (PR #68), `docs/MEASUREMENT-PREFLIGHT-20261114.md`이다. [관측]
- 관련 코드: `experiments/vslice/preflight.py`, `experiments/vslice/test_preflight.py`, 네 개 하네스 `v1_reconcile.py`, `v1_reconcile_mysql.py`, `v1_reconcile_mssql.py`, `v1_reconcile_oracle.py`이다. [관측]
- 증거 자료: `experiments/vslice/evidence/preflight-collector-build-20261116/` (`scripts/`, `observations/`, `runs/`, `MANIFEST.json`)이다. [관측]

## 1. 요약

- PR #67에서 나타난 두 건의 실패(작업 트리 내 수집기 미빌드 상태 및 트러스트스토어 판독 불가)를 사전에 방지하기 위해 사전 점검에 수집기 빌드 상태 및 트러스트스토어 점검·확인 항목을 추가했다. [추론]
- 수집기 관련 결함이 확인되면 Oracle 아카이브 정리 이전에 exit 78로 실행을 중단한다. [결정]
- 최종 코드 확인 결과 50건의 단위 점검·확인이 통과했고, 설정 파서는 22,030건의 사례에서 Java `Properties.load`와 일치했으며, 하네스가 작성한 설정 사본이 트러스트스토어를 유지함을 Java 판독 기준으로 확인했고, 최종 코드로 실환경 점검·확인을 완료했다. [관측]
- 본 변경은 아홉 차례의 외부 읽기 전용 검토를 거쳤다. [관측]

## 2. 배경

- `src/intake-pg/target`(컴파일된 수집기 클래스 및 의존성 jar 파일)과 `experiments/vslice/tls/oracle-truststore.p12`는 git에 포함되지 않으므로, 새 작업 트리에서는 `src/intake-pg`에서 `mvn package`를 실행하고 트러스트스토어를 둘 때까지 둘 다 존재하지 않는다. [관측]
- PR #67 실행 `oracle-hostcal-prE2-1`에서는 사전 점검이 통과하여 RMAN으로 5개 아카이브된 redo 로그를 삭제했으나, 작업 트리에 빌드가 없어 수집기가 `ClassNotFoundException: verdandi.intake.OracleMain` 오류를 내며 exit 1로 실패했다. [관측]
- PR #67 실행 `oracle-hostcal-prE2-3`에서는 수집기가 `ssl_truststore ... oracle-truststore.p12 is not readable`을 이유로 시작을 거부하고 exit 1로 종료했다. [관측]
- PR #67은 수동 절차만 결정했고 사전 점검에서는 이를 점검·확인하지 않았으며, 2026-11-16의 미해결 과제 보고서는 이를 미결 운영 항목으로 기재했다. [관측]

## 3. 변경

- `preflight.py`에 `preflight(collector=...)`로 호출되는 `collector_build(main_class, config)`를 추가했고, 네 개 하네스는 엔진이 `vslice.Slice.collector_cmd`에 전달하는 값인 `require(..., collector=(main class, configuration))`를 전달한다: `v1_reconcile.py`는 `verdandi.intake.Main` / `mes.properties`, `v1_reconcile_mysql.py`는 `verdandi.intake.MySqlMain` / `mes-mysql.properties`, `v1_reconcile_mssql.py`는 `verdandi.intake.SqlServerMain` / `mes-mssql.properties`, `v1_reconcile_oracle.py`는 `verdandi.intake.OracleMain` / `mes-oracle.properties`를 전달한다. [관측]
- 결함(exit 78) 판정 기준: `target/classes/**/X.class`가 없는 `src/main/java/**/X.java`(`package-info.java`와 `module-info.java` 제외), 메인 클래스 부재, 또는 `target/maven-status/maven-compiler-plugin/compile/default-compile/createdFiles.lst`에 나열된 클래스 파일(`Main$1.class` 같은 내부 클래스 포함)이 빠진 경우 "not built", 해당 목록 파일이 없는 classes 디렉터리는 "not built by maven?", 원천 파일보다 오래된 클래스 파일은 "stale build", `pom.xml`에 선언된 컴파일/런타임 의존성의 `<artifactId>-<version>.jar`가 `target/lib`에 빠진 경우, 설정된 `ssl_truststore` 파일을 읽을 수 없는 경우이며, 각 결함 메시지에 조치 방법이 명시된다. [관측]
- 설정 파일은 수집기가 읽는 방식(`Files.newBufferedReader`: 엄격한 UTF-8, 줄 끝 유지)과 동일하게 `read_config()`로 읽은 후, 수집기(`Main.java`)가 사용하는 `java.util.Properties.load` 규칙에 따라 `java_properties()`로 처리한다: `=`, `:` 또는 공백 구분자, 아무것도 추가하지 않은 줄 연속 뒤의 주석 줄을 포함한 주석 줄, 줄 연속, 이스케이프, 반복된 키는 마지막 값 적용, 줄 끝은 오직 CR, LF, CRLF에서만 인식, 줄 연속 직후 텍스트가 끝날 때 Java처럼 빈 키 생성을 반영한다. [관측]
- 이스케이프된 UTF-16 서로게이트 쌍(예: `\ud83d\ude00`)은 Java 문자열처럼 단일 문자로 읽히며, 잘못된 형태의 `\uXXXX` 이스케이프(Java에서 `IllegalArgumentException` 발생)는 점검·확인 실패를 일으킨다. [관측]
- `ssl_truststore` 값은 `OracleMain`(`cfg.getProperty("ssl_truststore", "").trim()`)과 동일하게 Java의 `String.trim`(U+0020 이하 문자만) 방식으로 공백을 정리하고, `OracleMain`(`Path.of(VERDANDI_INTAKE_CONFIG).toAbsolutePath().getParent().resolve(ts).normalize()`; 네 하네스 설정은 `src/intake-pg`에 위치함)과 동일하게 설정 파일의 디렉터리를 기준으로 경로를 해석하며, 다른 Windows 드라이브에 있는 트러스트스토어는 거부하지 않고 절대 경로로 기록한다. [관측]
- 점검·확인을 수행할 수 없는 상황은 일반적인 `collector: check failed: ...` 메시지와 함께 결함으로 처리된다: 설정 파일 부재, 잘못된 형태의 이스케이프, jar 이름을 알 수 없는 `pom.xml` 의존성(중첩 해석 후에도 미해결된 `${property}`, 버전 부재, classifier 또는 jar가 아닌 type) 등이 해당한다. [관측]
- 하네스는 기본 설정을 수집기에 직접 전달하지 않고 출력 디렉터리에 사본(`intake-approved.properties`, `intake-base.properties`, `intake-<rate>.properties`)을 작성하며(`collector-supervise`는 전달받은 기본 설정을 바탕으로 `intake.properties`를 작성함: `src/schema_check.go`의 `intakeConfig`는 공백, `=`, `:`가 뒤따르는 `columns` 또는 `approval_version`으로 시작하는 모든 줄을 줄 단위로 제거하고(다른 줄에서 이어진 줄이어도 제거하며, 그 줄에서 이어지는 다음 줄은 남김) 승인된 `approval_version`과 `columns`를 덧붙임), `OracleMain`과 `SqlServerMain`은 읽어 들인 파일의 디렉터리를 기준으로 `ssl_truststore`를 해석한다. [관측]
- `preflight.py`의 `rebase_truststore(text, original)`는 원본 설정 파일의 유효한 `ssl_truststore` 값을 읽어(`read_config`, 하네스가 사본에서 `columns=` 줄을 제거하는 등의 수정을 가하기 전 상태), 해당 파일 디렉터리를 기준으로 해석한 뒤 사본 텍스트 끝에 있을 수 있는 줄 연속을 끝내는 빈 줄을 두고 마지막 `ssl_truststore` 줄로 덧붙인다(마지막 값이 적용됨). [관측]
- 이 줄은 원본에 트러스트스토어가 지정되지 않은 경우에도 빈 값으로 작성되어 사본 역시 트러스트스토어를 지정하지 않게 되며, 차후 `intakeConfig`에 의해 줄이 제거되더라도 줄 연속 뒤에 숨겨진 `ssl_truststore` 줄이 드러나지 않도록 방지하고, 텍스트가 빈 연속 줄로 끝난 경우 해당 빈 키를 그 값과 함께 다시 작성하며, 덧붙여진 값은 Java가 읽을 수 있도록 ASCII(`\uXXXX`, U+FFFF를 초과하는 문자는 UTF-16 서로게이트 쌍)로 작성된다. [관측]
- 하네스는 원본 파일로 `cm.INTAKE / intake_config`를 전달하며, 이 기능은 7개 하네스(`v1_reconcile_oracle.py`, `v1_approval_apply_oracle.py`, `v1_resync_lifecycle_oracle.py`, `v1_supervise_oracle.py`, `v2_inventory_withdraw_oracle.py`, 기존에 `ssl_truststore=`로 시작하는 줄만 다시 작성하던 `v2_source_budget.py`, 기존에 기준 경로 재조정 없이 값을 복사했고 커밋된 설정에 `ssl_mode=disabled` 및 트러스트스토어 미지정 상태인 `v1_reconcile_mssql.py`)에서 사용하므로, 사전 점검이 점검·확인하는 트러스트스토어는 사본이 지정하는 대상과 일치한다. [관측]
- 점검·확인은 Oracle 블록 이전에 실행되므로, 수집기 결함이 발생하면 RMAN 아카이브 정리도 건너뛴다. [결정]
- `collector_build` 기록(메인 클래스, 설정, 원천 파일 수, 클래스 파일 수, `createdFiles.lst` 항목 수, `classes_tree_sha256`, lib 파일 수, 선언된 jar 수, 트러스트스토어 경로 및 `truststore_sha256`)은 `preflight.json`과 하네스 요약에 저장되며, `classes_tree_sha256`은 PR #68의 `observations/collector-build.txt` 목록 방식(Git Bash 환경의 `find . -type f | sort | xargs sha256sum`)을 사용하여 해당 값인 `b6fac516037963fb2722d6d2edeb44dca355c204fd2099f37a43899b519713a8`를 재현한다. [관측]
- 수동 실행 방식: `python experiments/vslice/preflight.py --collector MAIN CONFIG` (이전과 동일하게 `--oracle` / `--no-cleanup` 옵션 지원)이다. [관측]

## 4. 확인

- 단위 점검·확인: `test_preflight.py`에는 50건의 점검·확인이 있으며(본 PR 이전 27건, 신규 23건), 모두 통과했다(`observations/test-preflight.txt`). [관측]
- Java 대상 파서 비교: `scripts/props-compat.py`는 각 사례를 파일에 작성하고 이를 `java.util.Properties.load`(`scripts/PropsProbe.java`, Java 25.0.2) 및 `read_config()`(`collector_build`의 파일 읽기 방식)로 읽어 비교했다: 이름이 지정된 28개 사례(U+FFFF 초과 문자를 포함하는 2건, `columns : \` 및 `approval_version : \` 줄이 `ssl_mode` 및 `ssl_truststore` 줄로 연속되는 `supervise-continued-lines` 1건 포함), `Properties.load`에 영향을 주는 문자들을 대상으로 고정된 시드(20261116)로 생성한 20,000개의 무작위 사례, 무작위 표기와 주변 환경으로 구성된 2,000개의 무작위 `ssl_truststore` 줄(시드 20261117), 커밋된 `mes-oracle.properties` 및 `mes-mssql.properties`를 포함한 총 22,030개 사례 전체에서 동일한 결과를 보였다(`observations/props-compat.txt`). [관측]
- 모든 사례에 대해 하네스가 사본을 수정하는 방식(`columns=` 줄 제거)을 적용하고, 사례 파일을 원본으로 삼아 `rebase_truststore`로 기준 경로를 재조정한 뒤 Java로 사본을 읽었다: 잘못된 이스케이프가 없는 21,246개 사본 전체(비어 있지 않은 트러스트스토어 포함 1,021건, 수정 시 제거되는 `columns=` 줄 포함 931건, U+FFFF 초과 문자 포함 247건)가 수정된 텍스트의 키와 함께 원본 디렉터리 기준으로 해석된 원본의 `ssl_truststore`(원본에 지정되지 않은 경우 빈 값)를 나타냈다. [관측]
- 기준 경로가 재조정된 각 사본을 `intakeConfig`의 수정 방식(Go 코드가 아닌 해당 줄 규칙을 Python으로 복제한 `scripts/props-compat.py`의 `supervise()`)으로 다시 작성한 후 Java로 읽은 결과, 21,246개 사본 전체가 원본의 트러스트스토어를 가리켰다(804개 사례는 공백이나 콜론으로 표기된 `columns` 또는 `approval_version` 줄을 포함함). [관측]
- 커밋 `380f15e`의 `rebase_truststore`(원본과 사본 모두 트러스트스토어를 지정하지 않았을 때 텍스트를 변경하지 않고 유지함)에서는 이 사본 중 20,138개가 점검·확인된 트러스트스토어를 가리키지 않았다: 19,773개는 `ssl_truststore` 키가 없었고(수집기는 트러스트스토어가 없는 것으로 판독), 365개는 비어 있지 않은 다른 트러스트스토어를 가리켰으며 그중에는 `supervise-continued-lines`(`other.p12`, `ssl_mode`가 `disabled`에서 `verify_identity`로 변경됨)가 포함되었다(`observations/props-compat-380f15e.txt`, `scripts/classify-supervised.py`에 의한 `observations/props-compat-380f15e-classified.txt`); `src/intake-pg`를 기준으로 재조정된 커밋된 `mes-oracle.properties`는 읽기 가능한 파일인 `<repo>/experiments/vslice/tls/oracle-truststore.p12`를 가리켰다. [관측]
- 이 비교 과정에서 빈 연속 줄로 끝나는 텍스트가 사본에서 빈 키를 잃어버리는 현상이 확인되었으며, 현재의 `rebase_truststore`는 이를 다시 작성하도록 반영했다. [관측]
- 세 번째 검토에 답변하기 이전의 커밋 `15fa261` 파서(해당 커밋에는 `read_config()`가 없어 텍스트에 `java_properties()`를 사용함)는 주어진 20,025개 사례 중 99개에서 Java와 차이를 보였다(해당 커밋에는 `rebase_truststore`가 없어 `ssl_truststore` 및 커밋된 파일 사례는 추가되지 않았음)(`observations/props-compat-15fa261.txt`). [관측]
- 가장 먼저 획득하고 가장 마지막에 해제한 측정 잠금 하에서 최종 코드를 사용하여 `scripts/run-live.sh`로 실환경 점검·확인을 수행했다(`observations/procedure.log`, 2026-11-15T19:24:40Z-19:26:28Z UTC; 로그에는 사용된 `preflight.py`의 sha256 값인 `25c8ba5a…`가 기록되어 있으며 이는 `MANIFEST.json`의 코드 항목과 일치함). [관측]
- 실환경 점검·확인 대상인 현재 작업 트리: 모든 하네스에서 결함이 없었으며, 19개 클래스 파일, 19개 `createdFiles.lst` 항목, 169개 lib 파일, `classes_tree_sha256` `b6fac516…`을 기록했다. [관측]
- `origin/main`(`62b9814`) 기반 새 작업 트리: 모든 하네스에서 5개 클래스 파일 부재 및 10개 선언된 jar 부재가 확인되었고, Oracle 하네스의 경우 `ssl_truststore experiments/vslice/tls/oracle-truststore.p12 not readable (FileNotFoundError)`도 함께 확인되었다. [관측]
- 해당 새 작업 트리에서 `mvn -o -DskipTests package` 실행 후(exit 0): Oracle 외 세 개 하네스는 결함이 없었고 Oracle 하네스는 트러스트스토어 결함만 남았으며, 트러스트스토어를 복사한 후(sha256 `c5635cad…`, PR #67에 기록된 값) 결함이 없었다. [관측]
- 현재 작업 트리에서 다시 `mvn -o -DskipTests package` 실행 후(exit 0): 결함이 없었다. [관측]
- 실행 중인 컨테이너에 대한 사전 점검 CLI 점검·확인(`runs/`): `--oracle --no-cleanup --collector verdandi.intake.OracleMain mes-oracle.properties`는 exit 0으로 통과했고 정리 작업은 `not asked (--no-cleanup)` 상태였으며, 정리를 활성화하고 트러스트스토어를 다른 곳으로 치운 동일 명령 실행 시에는 exit 78, 결함 `collector: ssl_truststore experiments/vslice/tls/oracle-truststore.p12 not readable (FileNotFoundError); ...`, 정리 작업 `skipped: other checks failed`(RMAN 삭제 미수행)가 나타났고, 이후 트러스트스토어를 원위치에 두었다(sha256 `c5635cad…`). [관측]
- 새 작업 트리는 제거되었고(exit 0, `git worktree list`에 더 이상 나타나지 않음) 잠금이 해제되었다(exit 0). [관측]
- `observations/live-check.ndjson`의 20줄은 커밋 `0ff7134`, `3de0b6d`, `e570abc`, `faf9802`, `380f15e` 실행의 20줄과 동일하다(`observations/live-check-0ff7134.ndjson`, `observations/live-check-3de0b6d.ndjson`, `observations/live-check-e570abc.ndjson`, `observations/live-check-faf9802.ndjson`, `observations/live-check-380f15e.ndjson`). [관측]

## 5. 검토 경과

- 커밋 `9d9104e`(초기 버전): 실환경 점검·확인(`observations/live-check-9d9104e.ndjson`)에서 재빌드 전 현재 작업 트리가 4개 하네스 모두에서 `debezium-connector-sqlserver-3.7.0.Final.jar`가 빠진 상태임(lib 파일 167개; PR #68 `collector-build.txt`에서도 현재 작업 트리에 167개, 다른 작업 트리에 169개로 기록됨)을 확인하였고, 이후 현재 작업 트리를 재빌드했다. [관측]
- 커밋 `9d9104e`에 대한 외부 1차 검토: 트러스트스토어 줄을 `ssl_truststore=` 형태만 읽고 첫 번째 값이 적용되도록 한 점, 다른 드라이브의 트러스트스토어에서 예외가 발생한 점, 빠진 내부 클래스를 통과시킨 점, 빌드 종료 코드·작업 트리 제거·잠금이 기록되지 않은 점이 지적되었으며, `0ff7134`에서 수정되었다(Properties 방식 파싱, 절대 경로 대체 처리, `createdFiles.lst` 반영, `observations/procedure-0ff7134.log`, `live-check-0ff7134.ndjson`, `runs/0ff7134/`를 포함한 `scripts/run-live.sh`). [관측]
- 커밋 `0ff7134`에 대한 외부 2차 검토: 서식 공급 문자(form feed)에서도 줄이 분리되어(`ssl_truststore=missing.p12<form feed>ssl_truststore=`가 빈 값으로 읽힘) 잘못된 형태의 `\uXXXX`를 수용한 점이 지적되었으며, `15fa261`에서 수정되었고 `observations/live-check-15fa261.ndjson`에서 현재 작업 트리의 4줄이 변경 없이 재현되었다. [관측]
- 커밋 `15fa261`에 대한 외부 3차 검토: 아무것도 추가하지 않은 줄 연속 뒤의 주석 줄을 데이터로 읽어 뒤따르는 `ssl_truststore` 줄을 숨긴 점, Java의 `trim()`이 유지하는 U+2003 등의 문자를 Python의 `strip()`이 제거하여 `ssl_truststore= ` 값을 건너뛴 점, 문서에서 이전 커밋의 결과를 "최종 코드"로 지칭한 점이 지적되었으며, Java 비교에서 발견된 텍스트 끝의 빈 키 사례와 함께 `3de0b6d`에서 수정되었고 해당 코드로 모든 실환경 점검·확인을 재실행했다(`observations/live-check-3de0b6d.ndjson`, `observations/procedure-3de0b6d.log`, `runs/3de0b6d/`). `965c583`에서는 두 props-compat 파일의 CRLF `java -version` 줄이 git에 의해 LF로 저장되어 `MANIFEST.json`을 재생성했다. [관측]
- 커밋 `965c583`에 대한 외부 4차 검토: `OracleMain`은 설정 파일 디렉터리를 기준으로 트러스트스토어를 해석하는 반면 코드에서는 `src/intake-pg`를 기준으로 해석하여 하위 디렉터리 설정 시 잘못된 파일로 통과할 수 있었던 점(네 하네스 설정은 `src/intake-pg`에 있어 영향 없음), 설정을 CRLF를 LF로 변경하는 `read_text`로 읽어 역슬래시와 CRLF로 끝나는 파일에서 Java가 생성하지 않는 빈 키를 생성한 점(이로 인해 `ssl_truststore`가 비워지지는 않음)이 지적되었으며, `e570abc`에서 수정되었고(`read_config()`, 설정 디렉터리 기준 경로 해석, `test_collector_truststore_round4_cases`, `scripts/props-compat.py`가 `read_config()`를 통해 읽도록 변경) 해당 코드로 모든 실환경 점검·확인을 재실행했다(`observations/live-check-e570abc.ndjson`, `observations/procedure-e570abc.log`, `runs/e570abc/`); `67006c8`에서는 본 문서의 커밋 참조를 바로잡았다. [관측]
- 커밋 `67006c8`에 대한 외부 5차 검토: 수집기는 하네스가 작성한 사본을 읽는데 Oracle 하네스가 `ssl_truststore=`로 시작하는 줄만 기준 경로를 재조정하여 `ssl_truststore = ...`와 같은 유효한 표기가 원본 디렉터리 기준 사전 점검을 통과한 뒤 출력 디렉터리 상대 경로로 지정되어 RMAN 정리 후 실패할 수 있었던 점(커밋된 표기는 영향 없음), 문서에 사전 점검이 사본이 아닌 기본 설정을 읽는다는 점이 명시되지 않은 점이 지적되었으며, `faf9802`에서 수정되었고(7개 하네스의 `rebase_truststore`, `test_rebase_truststore_keeps_the_checked_trust_store`, `test_harnesses_rebase_with_preflight`, `scripts/props-compat.py`의 재조정 사본 비교, 3절 및 7절) 해당 코드로 모든 실환경 점검·확인을 재실행했다(`observations/live-check-faf9802.ndjson`, `observations/procedure-faf9802.log`, `runs/faf9802/`). [관측]
- 커밋 `faf9802`에 대한 외부 6차 검토(사용자 결정에 따라 계획된 5회를 넘어 1회 추가 진행): 하네스가 기준 경로 재조정 전에 `columns=` 줄을 제거하고 해당 수정 사본에서 값을 읽었기 때문에 `columns=` 줄로 이어진 값(`ssl_truststore=trust\` 이후 `columns=.p12`)을 사전 점검에서는 `trustcolumns=.p12`로 점검·확인했으나 사본에는 `trust`로 지정된 점, U+FFFF 초과 문자를 `\u1f600`로 작성하여 Java가 이를 U+1F60 및 `0`으로 읽게 된 점, 문서에서 선언된 jar 항목이 개수인데 목록으로 지칭한 점이 지적되었으며, `380f15e`에서 수정되었고(원본 파일을 읽는 `rebase_truststore(text, original)`, 하네스의 원본 전달, 서로게이트 쌍 처리, 이스케이프된 서로게이트 쌍을 단일 문자로 판독, `scripts/props-compat.py`에서 하네스와 동일하게 사본 수정 및 U+FFFF 초과 사례 추가) 해당 코드로 모든 실환경 점검·확인을 재실행했다(`observations/live-check-380f15e.ndjson`, `observations/procedure-380f15e.log`, `runs/380f15e/`). [관측]
- 커밋 `380f15e`에 대한 외부 7차 검토: `rebase_truststore`가 원본과 사본 모두 트러스트스토어를 지정하지 않은 경우 텍스트를 변경 없이 반환하여 `columns : \` 또는 `approval_version : \` 줄의 연속 내부에 `ssl_truststore` 줄이 숨겨진 설정이 트러스트스토어 없음으로 사전 점검을 통과한 뒤 `collector-supervise`가 해당 줄들을 제거하면서 다른 트러스트스토어를 가리키게 된 점(검토자 A가 파일이나 실행 없이 텍스트 변환만으로 사례를 따져 봄), 문서에서 `collector-supervise`가 기본 설정의 줄을 유지한다고 기술한 점, 묶음 README에 이름이 지정된 사례를 25건으로 기술한 점(실제 27건)이 지적되었으며, 다음 커밋에서 수정되었고(빈 값으로도 줄 작성, `intakeConfig`의 Python 복제본 및 하네스가 재조정 후 덧붙이는 줄을 포함한 `test_rebase_truststore_keeps_the_checked_trust_store`, `scripts/props-compat.py`에서 Java를 통한 `intakeConfig` 사본 판독) 해당 코드로 모든 실환경 점검·확인을 재실행했다(4절). [관측]
- 커밋 `44971e0`에 대한 외부 8차 검토에서는 버그가 발견되지 않았으며, 7차 트러스트스토어 수정 사항이 유지되고 `scripts/props-compat.py`의 `supervise()`가 Go 언어 `intakeConfig`의 행 반복(CR/LF 잘라내기, LF 기준 분할, RE2의 `\s` 집합)과 일치하며 빈 `ssl_truststore` 값이 PostgreSQL, MySQL, SQL Server 수집기에 아무런 변화를 주지 않음을 점검·확인하였고, 28개 명명 사례에 포함된 3개 특수 명명 사례를 추가 집계한 PR 본문과 `manifest.py --verify`가 아무것도 출력하지 않는다고 기술했던 묶음 README(실제로는 `OK` 또는 경로와 함께 `DIFF` 출력) 등 다음 커밋에서 수정된 두 가지 문서 지적 사항을 제기했다. [관측]
- 커밋 `12fd42c`에 대한 외부 9차 검토에서 8차 문서 지적 사항 2건 수정 완료, 본문과 코드 또는 증거 간 새로운 불일치 부재, 커밋된 파일과 `MANIFEST.json`의 일치, 식별 가능한 개인정보 부재를 점검·확인하여 MERGE OK로 종료되었다 [관측]

## 6. mock-failures.py 정리

- `experiments/vslice/evidence/measurement-preflight-20261114/scripts/mock-failures.py`는 현재 `MOCK CHECK FAILED (1)`을 보고한다(`observations/mock-failures-now.txt`): 해당 스크립트의 싱크 스텁은 `to_regclass` 점검·확인 이전의 것이므로, 세 건의 소비자 위치 사례가 점검·확인하려던 대상에 도달하기 전에 cdc 싱크 스텁에서 실패한다. [관측]
- 해당 사례들은 `test_preflight.py`에 포함되어 있다(`test_cursor_table_present_reads_positions`, 정지된 protect 싱크의 경우 `test_stopped_protect_sink_refuses`). [관측]
- 해당 스크립트는 2026-11-14에 실행된 상태 그대로 유지하며(해당 묶음의 `MANIFEST.json`이 스크립트 및 출력을 해시함), 유지 관리되는 점검·확인은 `test_preflight.py`이다. [결정]

## 7. 한계

- `pom.xml`의 직접 의존성만 점검·확인한다: 빠진 전이 jar는 감지되지 않는다(본 작업에서 PR #68 관측 대상인 `mssql-jdbc-12.4.2.jre8.jar` 역시 빠져 있었으나 선언된 `debezium-connector-sqlserver` jar만 보고됨). [관측]
- `createdFiles.lst`는 마지막 maven 컴파일이 작성한 결과물이다: 증분 컴파일로 인해 필요한 것보다 목록이 짧게 남을 수 있는지 여부는 점검·확인되지 않았다. [근거 필요]
- 최신성 여부는 수정 시간을 비교한다: 다른 원천에서 빌드된 더 새로운 클래스(예: 다른 작업 트리에서 복사됨)는 감지되지 않으며, 트리 해시를 통해 사후 비교가 가능하다. [관측]
- 파서는 Java 25.0.2와만 비교되었으며, 다른 Java 버전과의 비교는 수행되지 않았다. [근거 필요]
- 점검·확인되지 않는 항목: Java 버전, `bin_dir`의 Go 바이너리, 자원 파일(`src/main/resources`), 트러스트스토어의 내용(읽기 가능 여부만 확인); 관리 의존성(managed dependency) 버전, classifier, jar가 아닌 type은 지원되지 않고 점검·확인 실패를 일으키며, 최상위 타입의 이름이 모두 다른 Java 파일은 "not built"로 거부된다(현재 원천에는 해당 사항 없음). [관측]
- 사전 점검은 실행 중 하네스와 `collector-supervise`가 작성하는 사본이 아니라 기본 설정(`src/intake-pg/mes*.properties`)을 읽는다; 사본이 트러스트스토어를 유지한다는 점은 하네스 실행이나 Go 코드를 통해 확인된 것이 아니라(본 변경을 위해 하네스와 `collector-supervise`를 실행하지는 않음), 커밋된 설정의 사본 및 무작위 텍스트를 하네스의 수정 방식(`columns=` 줄 제거)으로 편집하고 기준 경로를 재조정한 뒤 `intakeConfig`의 줄 규칙을 복제한 Python 코드로 다시 작성하여 Java로 읽는 방식으로 확인되었다. [관측]
- `intakeConfig`에 의한 줄 제거는 `supervise-continued-lines`의 `ssl_mode`처럼 연속된 `columns` 또는 `approval_version` 줄 뒤에 숨겨진 다른 키를 여전히 드러낼 수 있다; 다만 트러스트스토어는 점검·확인된 상태로 유지되며, `OracleMain`은 `ssl_mode`에 트러스트스토어가 필요하지만 지정되지 않은 경우 실행을 중단한다(`ssl_mode ... needs ssl_truststore`). [관측]
- `m2_oracle_tls.py`는 자체 설정에 직접 `ssl_` 줄을 작성하며 변경되지 않았다; MySQL 및 PostgreSQL 수집기는 `ssl_truststore`를 읽지 않는다. [관측]
- lib 점검·확인은 `pom.xml` 전체를 대상으로 하므로, SQL Server jar만 빠진 경우에도 MySQL 또는 PostgreSQL 하네스 실행이 거부된다; 이는 `mvn package`로 해결된다. [관측]
- sink_cursor가 없는 싱크는 위치를 유지하지 않는다는 사전 점검의 전제(이전 외부 검토에 따르면 현재 수집기에서는 안전함)는 변경되지 않았으며, 다른 소비자가 추가될 때 다시 점검·확인해야 한다. [근거 필요]

## 8. 결정

- 수집기가 빌드되지 않았거나, 최신이 아니거나, 선언된 jar가 빠졌거나, 읽기 가능한 트러스트스토어가 없는 경우는 경고가 아닌 사전 점검 결함(exit 78)으로 처리한다. [결정]
- 해당 점검·확인은 Oracle 아카이브 정리 이전에 실행한다. [결정]
- lib 점검·확인은 `pom.xml` 전체에 대해 엄격하게 유지한다. [결정]
- 설정은 Java가 읽는 방식 그대로 읽으며, `Properties.load`와의 차이는 점검·확인의 결함으로 취급한다. [결정]
- `mock-failures.py`는 변경하지 않고 유지하며, 해당 점검·확인 사례는 `test_preflight.py`가 담당한다. [결정]
- `docs/HOST-CALIBRATION-20261115.md`의 수동 절차를 유지하며, 해당 절차를 따르지 않은 경우 사전 점검이 시작을 거부한다. [결정]
