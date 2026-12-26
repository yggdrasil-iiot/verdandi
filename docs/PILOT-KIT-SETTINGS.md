# 파일럿 리허설 키트 설정 참조

## 0. 문서 정보
- 날짜는 `2026-11-17`이다. 키트의 실행 스크립트 `verdandi.ps1`이 읽어서 넘기는 설정을 다루며, 안내서는 `docs/PILOT-KIT-GUIDE.md`이다.
- 우선순위: 실행 스크립트는 `pilot.json`과 비밀 파일만 읽는다. 실행 스크립트는 구성 요소에 넘겨주는 환경에서 모든 `VERDANDI_*` 변수와 `GOMAXPROCS`, `GOMEMLIMIT`를 제거하고 4절의 변수만 설정하므로, 운영자의 셸에 있는 값은 구성 요소에 도달하지 않는다.

## 1. pilot.json
| 키 | 기본값 | 단위·형식 | 뜻 | 엔진 |
| --- | --- | --- | --- | --- |
| `engine` | (필수) | `postgresql`, `mysql`, `sqlserver`, `oracle` | 원천 엔진; 수집기 클래스와 대사기 노드 역할을 정한다 | 전체 |
| `state_dir` | (필수) | 절대 경로 | 상태 폴더: `catalog.sqlite`, `dbz-state`, `control`, `run`, `logs` | 전체 |
| `secrets_file` | (필수) | 절대 경로 | 연결 문자열 파일 (2절) | 전체 |
| `java` | (필수) | java.exe 절대 경로 | Java 21 이상 | 전체 |
| `collector_config` | (필수) | 키트 기준 상대 경로 또는 절대 경로 | 수집기 기준 설정 (3절) | 전체 |
| `slot` | (필수) | 소문자, 숫자, `_`, 최대 `63`자 | 복제 슬롯 이름이자 싱크에서 이 수집의 식별자 | 전체 |
| `tables` | (필수) | `schema.table` 목록 | 승인하고 수집할 테이블; 수집기 기준 설정의 `tables`와 같아야 한다 | 전체 |
| `publication` | `-` | 이름 | 승인 시 확인하는 publication; PostgreSQL 외에는 `-` | PostgreSQL |
| `approver` | `pilot` | 문자열 | 승인 기록에 남는 승인자 | 전체 |
| `source_budget_rows_per_s` | `20000` | 행/초 | 제어기가 원천 읽기 허가와 함께 주는 읽기 예산 (`VERDANDI_SOURCE_BUDGET`); 없으면 제어기는 모든 원천 읽기 허가를 거절한다 | 전체 |
| `sqlserver_capture_instances` | 빈 목록 | capture instance 이름 목록 | 제어기의 수집 지표가 세는 capture instance (`VERDANDI_CAPTURE_INSTANCES`) | SQL Server (필수) |
| `controller.listen` | `127.0.0.1:58102` | 루프백 IP 주소:포트 | 제어기의 HTTP 주소(`VERDANDI_CONTROL_LISTEN`)다. 수집기와 대사기는 `http://<controller.listen>`을 전달받으며, 동일 호스트의 두 번째 키트는 다른 포트가 필요하다. | 전체 |
| `controller.worker_limit` | `3` | 개수 | 제어기의 계산 작업 슬롯 수 (`VERDANDI_WORKER_LIMIT`) | 전체 |
| `controller.gomaxprocs` | `2` | 개수 | 제어기의 Go 실행 스레드 수 (`GOMAXPROCS`) | 전체 |
| `controller.gomemlimit` | `128MiB` | Go 메모리 한도 형식 | 제어기의 Go 메모리 연성 한도 (`GOMEMLIMIT`) | 전체 |
| `collector.job_mib` | `768` | MiB | `collector-supervise`가 수집기 JVM에 거는 Windows Job 메모리 한도 | 전체 |
| `collector.java_options` | `["-Xmx256m"]` | JVM 옵션 목록 | 수집기 JVM 옵션 | 전체 |
| `collector.poll_s` | `5` | 초 | `collector-supervise`가 승인 버전을 다시 읽는 주기 | 전체 |
| `collector.start_wait_s` | `900` | 초 | `start`가 `capture_started`를 기다리는 최대 시간 (초기 동기화 포함) | 전체 |
| `reconcile.enabled` | `true` | 참·거짓 | 대사기 실행 여부 | 전체 |
| `reconcile.node_role` | 엔진별 (`postgresql`·`sqlserver`: `primary`, `mysql`·`oracle`: `source`) | 문자열 | 대사기 인자 | 전체 |
| `reconcile.chunk_rows` | `5000` | 행 | 대사기 한 번 읽기의 행 수 (`VERDANDI_RECONCILE_CHUNK`, 코드 기본값 `2000`) | 전체 |
| `reconcile.gap_ms` | `200` | 밀리초 | 대사기 읽기 사이 쉬는 시간 (`VERDANDI_RECONCILE_GAP_MS`, 코드 기본값 `1000`) | 전체 |
| `log_keep` | `5` | 개수 | 이전 기동의 로그 묶음을 남기는 수 | 전체 |

- 기본값은 하네스 값(`experiments/vslice/vslice.py`, `v2_inventory_withdraw.py`)이며, 현장에 맞추어 조정한 값이 아니다.
- 대사기의 싱크 대기 시간 기본값은 일반 엔진의 경우 `60` s(1회 대기당 1개 청크)이나 Oracle 어댑터는 유휴 원천의 백그라운드 커밋 지연을 수용하기 위해 `900` s 및 1회 대기당 `16`개 청크 묶음 처리를 적용하고 실행 스크립트는 `VERDANDI_RECONCILE_WAIT_S`를 별도로 설정하지 않으며, 이는 리허설 7의 대기 시간 초과(대장 `I-39`)를 개선하고 리허설 9에서 정상 순회를 확인한 결정에 따른 것이다. [결정]

## 2. 비밀 파일 (secrets_file)
| 키 | 쓰는 곳 | 전달 방식 |
|---|---|---|
| `approve_dsn` | `approve`(`verdandi-fanout schema-approve`) | 파일 참조 `@<state_dir>\secrets-approve\approve.dsn` |
| `capture_dsns` | 수집기(PostgreSQL은 `?replication=database` 연결 및 일반 연결의 2개 항목, 기타 엔진은 1개 항목) | 파일 참조 `@<state_dir>\secrets\capture-<n>.dsn` |
| `monitor_dsn` | 제어기의 수집 지표(`VERDANDI_CAPTURE_SOURCE`) | 파일 참조 `@<state_dir>\secrets\monitor.dsn` |
| `reconcile_dsn` | 대사기 | 파일 참조 `@<state_dir>\secrets\reconcile.dsn` |
| `sink_dsn` | 수집기, 대사기, 제어기(`VERDANDI_CAPTURE_SINK`) | 파일 참조 `@<state_dir>\secrets\sink.dsn` |

- `approve_dsn`: 수집 계정의 일반 연결(PostgreSQL의 경우 `?replication=database`가 없는 연결)을 지정하며, MySQL에서 `schema-approve`는 수집기의 `mysql://` 형식이 아닌 go-sql-driver 형식(`user:password@tcp(host:port)/db`)을 사용해야 하고, 리허설 7(SQL Server)과 리허설 8(PostgreSQL)에서 수집 계정 연결로 수행된 확인 근거가 있다.
- `@<absolute path>` 형식의 인자나 변수는 해당 파일의 앞뒤 공백을 제거한 UTF-8 내용을 나타낸다(`verdandi-fanout`, `verdandi-cdc`, 수집기에서 동일한 규칙 적용). 상대 경로나 빈 파일은 프로그램을 중단시키며, 그 오류에는 내용이 아닌 경로가 명시되고 내용은 다시 확장되지 않는다.
- 연결 문자열 형식은 하네스를 따른다: PostgreSQL `postgres://user:password@host:port/db`, MySQL 수집기 `mysql://user:password@host:port/db`, MySQL 대사기는 go-sql-driver DSN `user:password@tcp(host:port)/db`, SQL Server `sqlserver://user:password@host:port?database=db`, Oracle `oracle://user:password@host:port/service`이다(하네스 수집기는 TCPS `?pdb=FREEPDB1`을 사용한다).

## 3. 수집기 기준 설정 (collector_config)
- Java properties 파일이다. `collector-supervise`가 승인된 `columns`와 `approval_version`을 반영하여 `<state_dir>\run\intake.properties`로 복사하므로 기준 설정은 `columns=*`를 유지한다. 역슬래시는 이스케이프 문자이므로 경로는 슬래시를 사용한다.

| 키 | 뜻 | 엔진 |
| --- | --- | --- |
| `tables` | 수집할 테이블, `pilot.json`의 `tables`와 같아야 한다 | 전체 |
| `audit_table` | 하네스의 확인용 테이블; 현장에 없으면 비운다 | 전체 |
| `columns` | 기준 설정에서는 `*`; 승인된 열은 `collector-supervise`가 쓴다 | 전체 |
| `source_read_rate` | 스냅샷의 원천 읽기 예산 (행/초); 제어기의 허가가 더 낮출 수 있다 | 전체 |
| `publication` | PostgreSQL publication 이름 | PostgreSQL |
| `server_id` | 복제 클라이언트 id; 원천의 복제본·binlog 독자 사이에서 고유 | MySQL |
| `agent_status_query` | SQL Server Agent 상태 함수 (`sql/sqlserver/accounts.sql`) | SQL Server |
| `ssl_mode` | 원천 연결 TLS, 기본 `verify_identity` | SQL Server, Oracle |
| `ssl_truststore`, `ssl_truststore_password` | 트러스트 저장소 절대 경로와 비밀번호 | Oracle |

- 복사의 줄 단위 처리는 `docs/INTAKE-CONFIG-PROPERTIES-20261116.md`에 설명되어 있다.

## 4. 실행 스크립트가 넘기는 환경 변수
| 구성 요소 | 변수 |
| --- | --- |
| 제어기 | `VERDANDI_SOURCE_BUDGET`, `VERDANDI_WORKER_LIMIT`, `GOMAXPROCS`, `GOMEMLIMIT`, `VERDANDI_CAPTURE_SLOT`, `VERDANDI_CAPTURE_SINK`, `VERDANDI_CAPTURE_SOURCE`, `VERDANDI_CAPTURE_INSTANCES` (SQL Server), `VERDANDI_CONTROL_LISTEN` |
| 수집기 | `VERDANDI_DBZ_STATE` (`<state_dir>\dbz-state`), `VERDANDI_INTAKE_CONFIG` (`<state_dir>\run\intake.properties`), `VERDANDI_CONTROL_URL` (`http://<controller.listen>`) |
| 대사기 | `VERDANDI_RECONCILE_CHUNK`, `VERDANDI_RECONCILE_GAP_MS`, `VERDANDI_CONTROL_URL` |

## 5. 키트가 넘기지 않는 변수
- 코드는 훨씬 많은 `VERDANDI_*` 변수를 읽으며, 그중에는 하네스의 결함 주입 및 시험 훅(예: `VERDANDI_CDC_FAULT`, `VERDANDI_ALLOW_UNBUDGETED`, `VERDANDI_RECONCILE_RATE`, `VERDANDI_SOURCE_LEASE_S`)이 포함된다. 이들은 키트 설정의 일부가 아니며 실행 스크립트가 이를 제거한다.
- 코드의 모든 변수를 정리한 전체 참조 문서는 작성되지 않았다. 이 문서는 키트가 넘기는 설정만 다룬다.

## 6. 고정값
- 제어기 포트는 더 이상 코드에 고정되지 않으며, `VERDANDI_CONTROL_LISTEN`으로 설정하고 기본값은 `127.0.0.1:58102`이며 루프백 전용이다(`src/control_integration.go`).
- `verdandi-fanout.exe` 옆의 `frozen-limits.json`은 제어기의 고정된 자원 한도를 담고 있다. 이는 빌드의 일부이며 설정이 아니다.
