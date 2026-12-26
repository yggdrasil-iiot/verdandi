# SQL Server 스키마 이력 복원 결함 근거 (2026-11-16)

## 구성
- `runs/mssql-i18-1`부터 `runs/mssql-i18-11`: 판정 하네스 실행 결과(`result.json`, `collector.jsonl`, `collector.err`, `i18.properties`, 수집기의 스키마 이력 파일에서 복사한 `schema-history.jsonl`; 실행 `6`-`11`은 `stdout.log`도 포함함)를 담고 있으며, 실행 `2`, `4`, `6`, `8`, `10`은 Debezium `3.7.0.Final`에서 열 값이 유실되었고, 실행 `3`, `5`, `7`, `9`, `11`은 `3.7.1.Final`에서 보존되었으며, 실행 `1`은 첫 번째 하네스 버전을 사용한 `3.7.0.Final`로 조건을 충족하지 못했다 [관측]
- `observations/comparator-3.7.0-vs-3.7.1.txt`: 두 태그 간의 비교기 diff와 해당 기록이 인용한 Debezium 원본 코드 행(Apache License `2.0`)을 담고 있다 [관측]
- `observations/target-lib-diff.txt`: `3.7.0` 및 `3.7.1` 환경에서 `src/intake-pg/target/lib`의 jar 목록을 담고 있다 [관측]
- `observations/mysql-first-run.txt`: 동일 폴더 재실행으로 인해 부문 파일이 덮어쓰인 첫 번째 MySQL 핵심 점검의 값들을 담고 있다 [관측]
- `core371/`: `3.7.1`을 적용한 `4`개 엔진의 핵심 점검 폴더(`core371-mssqlmes`, `core371-pgmes`, 첫 실행 및 덮어쓰인 재실행을 포함한 `core371-mysqlmes`, `core371-mysqlmes-2`, `core371-oraclemes`), 해당 콘솔 로그, 실행 로그 `core371.log`, 재실행 로그를 담고 있다 [관측]
- `scripts/manifest.py` 및 `MANIFEST.json`: SHA-`256`이 포함된 파일 목록이며, 로컬 경로는 `<repo>`, `<runs>`, `<bin>`, `<home>`으로 기록되고, 수집기 상태 파일(`dbz-state`), 바이너리, `20` MB를 초과하는 파일은 복사하지 않는다 [결정]

## 실행 순서
1. `src/intake-pg`에서 `target/lib`를 지운 뒤 `mvn -o -DskipTests package`를 실행한다(하네스는 Debezium 버전이 하나가 아니면 판정하지 않는다. Debezium 버전은 `pom.xml`에서 가져오며, `3.7.0`의 경우 `debezium.version`을 `3.7.0.Final`로 설정하고 다시 빌드한다).
2. `experiments/cdc/engine_mssql.py`의 SQL Server 컨테이너와 싱크 컨테이너를 시작한다.
3. `experiments/vslice`에서 `python v1_schema_restart_mssql.py <out-dir> --joined --other-table`을 실행한다.
4. 회귀 점검을 위해 각 엔진의 MES 원천을 구동한 상태에서(`mes_env*.py up`), 실행당 하나의 새로운 out-dir을 지정하여 `python core_check.py <out-dir> --bin-dir <bin-dir> --engine mssqlmes|pgmes|mysqlmes|oraclemes`를 실행한다.
5. 실행 폴더들을 여기로 복사하고 `scripts/manifest.py`를 실행한다.
