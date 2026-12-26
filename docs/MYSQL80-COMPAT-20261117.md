# MySQL 8.0 원천 호환 확인 (R23, 2026-11-17)

## 1. 배경
- `2026-11-16`에 Verdandi는 Debezium `3.7.1.Final` 버전으로 전환하면서 MySQL Connector/J `26.10.0` 드라이버를 도입했다. [관측]
- 이전 `3.7.0` 환경에서는 `9.1.0` 버전을 사용했다. [관측]
- Connector/J 설명서에는 해당 버전이 MySQL `8.4` 이상을 지원한다고 적혀 있다. [문서 확인]
- Debezium `3.7` 설명서에는 `8.0.x` 버전이 동작 확인 대상 목록에 여전히 포함되어 있다. [문서 확인]
- 기존 MySQL core_check 수행 결과는 실험실 원천인 MySQL `8.4.11` 환경에서만 `7`/`7`을 달성했다. [관측]
- 이에 따라 MySQL `8.0` 원천 환경의 호환성을 점검하기로 결정했다. [결정]

## 2. 환경
- Docker Hub의 `mysql:8.0` 이미지(서버 버전 `8.0.46`, 식별값 `sha256:7dcddc01f13bab2f15cde676d44d01f61fc9f99fe7785e86196dfc07d358ae2b`)를 사용했다. [관측]
- 컨테이너 이름은 `8.4` 실험실과 동일하게 `verdandi-cdc-mysql`, `verdandi-cdc-mysql-replica`로 설정했다. [결정]
- 포트는 `58120`, `58121`로 지정하고 자원은 `1` CPU와 `768` MiB를 할당했으며 서버 옵션도 동일하게 구성했다. [결정]
- 실행 중에는 기존 `8.4` 컨테이너를 중지하고 이름을 변경하여 유지했으며, 작업 종료 후 복원했고 삭제하지 않았다. [관측]
- 하네스 파일 `experiments/cdc/engine_mysql.py`는 `VERDANDI_MYSQL_IMAGE` 환경 변수(기본값 `mysql:8.4`)에서 이미지를 가져오도록 수정했다. [결정]
- 하네스는 서버 버전에 따라 GTID 초기화 명령문을 분기하여 `8.4` 이상은 `RESET BINARY LOGS AND GTIDS`, `8.4` 미만은 `RESET MASTER`를 선택한다. [관측]
- `src` 디렉터리 아래 제품 코드에는 `8.4` 전용 SQL 문장이 없다. [관측]
- 데이터 적재는 `mes_env_mysql.py up` 명령을 변경 없이 사용해 `lot` `50,000`행, `inspection` `393,455`행, `defect` `44,505`행을 생성했다. [관측]

## 3. 결과
- `3.7.1` 회귀 확인과 동일한 바이너리를 사용하여 `core_check.py --engine mysqlmes` 명령을 실행했다. [결정]
- 실행 시각은 `2026-11-17 00:43-01:03 UTC`이며 출력 디렉터리는 `r23-mysql80-1`이다. [관측]
- 모든 `7`개 약속이 PASS 판정을 받았다. [관측]
- 각 파트별 소요 시간과 결과는 다음 표와 같다. [관측]

| 파트 | 소요 시간(초) | 결과 |
| :--- | :--- | :--- |
| `unit` | `16.2` | PASS |
| `budget` | `209.1` | PASS |
| `cut` | `406.4` | PASS |
| `recovery` | `378.2` | PASS |
| `inventory` | `204.9` | PASS |

## 4. 관측
- Debezium 로그에 "MySQL version 8.0.46 detected, falling back to 'SHOW MASTER STATUS'" 문구가 `33`회 기록되었다. [관측]
- binlog 클라이언트 로그에 "Database version: 8.0.46" 문구가 `11`회 기록되었다. [관측]
- `src/intake-pg/target/lib` 디렉터리에 `mysql-connector-j-26.10.0.jar`, `debezium-connector-mysql-3.7.1.Final.jar`, `mysql-binlog-connector-java-0.41.5.jar` 파일이 위치했다. [관측]
- 복구 파트는 MySQL 8.0.46 원천이 수집 계정 `verdandi_capture`로부터 수신한 문장들 가운데 드라이버 자체 주석 `mysql-connector-j-26.10.0 (Revision: fac9201148ebe3f84a5754cb86ebbacaf1cdce7f)`을 `recovery/details.json`, `recovery/steps.json`, `recovery.log`에 기록하였으며, 디스크 상의 jar뿐 아니라 실행 시점에 적재된 드라이버 또한 `26.10.0`이었고 `src/intake-pg/target/lib`에 위치한 jar의 `Implementation-Version: 26.10.0` 및 sha256 `cef70caf532833c9ab8f41f74773ce22c08bf503fad215c9c2ee1e9db87e759e` 둘 다 `observations/versions-and-warnings.txt`에 수록되어 있음을 확인하였다. [관측]
- 유일한 Debezium WARN 로그는 `performance_schema` 건너뜀 및 `verdandi_capture` 접근 거부로 `8`회 기록되었다. [관측]
- 이 WARN 로그는 `8.4.11` 실행인 `core371-mysqlmes-2`에서도 동일하게 `8`회 나타났으므로 `8.0` 고유 현상이 아니다. [관측]

## 5. 판정과 한계
- 본 실행 결과는 `8.0.46` 단일 마이너 버전 및 단일 실행에 한정된다. [관측]
- core_check만 수행했으며 `8.0`에 대한 용량-반응 측정은 하지 않았다. [관측]
- 이번 core_check 결과는 해당 조합이 본 환경에서 동작함을 보여주며, Connector/J 설명서가 `8.0`을 지원한다는 의미는 아니다. [결정]
- 향후 드라이버에서 `8.0` 동작 방식을 제거할 경우 본 기록은 이를 포괄하지 않는다. [근거 필요]
- R23 상태를 "확인 (시험 조합 한정)"으로 결정한다. [결정]
- Verdandi는 Connector/J `26.10.0` 드라이버와 MySQL `8.0.46` 조합에서 core_check `7`/`7`을 달성했음을 기술할 수 있다. [결정]
- 동시에 드라이버 설명서가 `8.4` 이상을 지원 버전으로 명시하고 있음을 함께 밝혀야 한다. [결정]

## 6. 근거
- 근거 디렉터리는 `experiments/vslice/evidence/mysql80-compat-20261117/`이다. [관측]
- `runs/r23-mysql80-1` 디렉터리에 core_check 출력, 파트 로그, 수집기 로그, `core-check.log`를 보관했다. [관측]
- `observations/versions-and-warnings.txt` 파일에 버전 정보와 경고 로그 관측 내용을 저장했다. [관측]
- 무결성 확인을 위해 `scripts/manifest.py` 스크립트와 `MANIFEST.json` 파일을 포함했다. [관측]
