# SQL Server 스키마 승인과 키트 리허설 7 (2026-11-17)

## 0. 문서 성격
- 본 문서는 대장 항목 I-38(파일럿 차단 항목 작업의 PR B)인 `schema-approve`의 SQL Server 분기 및 SQL Server와 Oracle 대상 키트 리허설 7에 대한 기록이다. [관측]
- 일자는 2026-11-17이다. 실험실 환경은 SQL Server 컨테이너 `verdandi-cdc-mssql`(`127.0.0.1:58130`, 데이터베이스 `verdandimes`), Oracle `verdandi-prot-oracle`(`127.0.0.1:58240`, PDB `FREEPDB1`; 수집기는 TCPS `localhost:58241` 경유), 싱크 PostgreSQL `127.0.0.1:58112`이다. 측정 잠금 `D:/vs/measure.lock`은 실행 중 유지되었고 완료 후 해제되었다. 근거 폴더는 `experiments/vslice/evidence/mssql-schema-approve-20261117/`이다. [관측]

## 1. 요약
- 대장 I-38에 따라 `schema-approve`는 이제 `sqlserver://` DSN에 대한 승인을 기록하며, 이전에는 이러한 DSN이 PostgreSQL 분기로 전달되어 `localhost:5432` 연결을 시도하였다. [관측]
- 키트 `dc71c4f`를 통해 SQL Server 키트는 `check`, `approve`(수집 계정), `start`를 실행하였고, 대사는 다른 대사기 결과 이벤트 없이 `reconcile_pass`에 11회 도달하였으며, `stop`/`start` 재기동은 스냅샷 없이 저장된 위치에서 재개되었다. [관측]
- 동일한 키트로 Oracle 키트의 `approve` 및 `start`를 실행하였으나, 해당 대사기는 약 `1400` s 동안 첫 순회를 완료하지 못하여 신규 대장 항목 I-39로 기록되었다. [관측]
- 수집기가 이미 중지되었음에도 900 s 대기를 명시하던 실행 스크립트 실패 메시지가 수정되었으며(커밋 `0252943`), 키트 `0252943`으로 확인되었다. [관측]

## 2. 변경 전
- `sourceIdentity` 및 `schemaApprove`(`src/schema_observe_engines.go`, `src/schema_check.go`)에는 PostgreSQL, MySQL, Oracle 분기만 존재하였고, `sqlserver://` DSN은 pgx 분기로 전달되어 `localhost:5432` 연결을 시도하는 현상이 리허설 4(`<rehearsal4>/i38/schema-approve-sqlserver.txt`)에서 관찰되었다. [관측]
- 이에 따라 SQL Server에서는 키트의 `approve`와 그에 따른 `start`가 진행될 수 없었으며, SQL Server 실험실 하네스가 수집기 설정에 `approval_version=1`을 직접 기록하였다. [관측]

## 3. SQL Server 관찰
- `sourceIdentity`: `sqlserver://user:password@host:port?database=db` DSN은 엔진 `sqlserver` 및 원천 `host:port/database`를 부여하며, 호스트, 포트 또는 데이터베이스가 누락된 DSN은 거부되고 오류에는 자격 증명이 노출되지 않음이 단위 사례에서 확인되었다. [관측]
- `observeSchemaMSSQL`(`src/schema_observe_mssql.go`)은 DSN 내 계정 권한으로 단일 연결에서 실행되며 카탈로그 뷰만 읽는다. [관측]

| 항목 | 읽는 곳 | 기록 필드 |
| --- | --- | --- |
| 테이블 식별 | `sys.tables`, `sys.schemas` (`object_id`) | `oid`(동일한 이름으로 재생성된 테이블은 새로운 식별자를 받음) |
| 열 | `sys.columns`, `sys.types` | 이름, 위치, 타입 텍스트(`varchar(16)`, `datetime2(6)`, 문자 단위의 `nvarchar` 길이, `max`; `dbo.code`와 같은 스키마 포함 별칭 타입), `not_null` |
| 기본 키 | `sys.indexes`, `sys.index_columns` | `pk` |
| CDC 수집 | `cdc.change_tables`, `cdc.captured_columns` | `replica_identity` = `cdc=` + 수집 대상 열을 포함한 각 capture instance(예: `cdc=dbo_lot(lot_id,product,line,started_at,state)`) |
| `head` | `sys.fn_cdc_get_max_lsn()` | `schema_approved` 이벤트의 `head` |
| 접근 범위 | `HAS_PERMS_BY_NAME(..., 'SELECT')`를 적용한 `sys.tables` (`cdc` 스키마 및 `is_ms_shipped` 테이블 제외) | `unapproved_readable`(이름 목록이 아닌 수량) |

- 테이블에 열이 추가되어도 DBA가 새로운 capture instance를 생성하기 전까지는 수집되지 않으며, `replica_identity`에 수집 대상 열을 기록함으로써 이를 승인 내역에서 확인할 수 있게 된다. [추론]
- PR #89의 1차 외부 검토에 따라 capture instance 이름과 열 이름을 `nvarchar(max)`로 바꾼 뒤 브랜치에서 빌드한 `schema-approve`를 수집 계정으로 새 카탈로그에서 실행하여 `observations/r7-recheck.txt` 및 `scripts/recheck.ps1`에 키트의 버전 1과 동일한 지문 `dfc37b2177f24a62e00fa0bd867dada3924bb030ac0b14b8acfccd4280944e2a`을 기록하였다. [관측]

## 4. 승인 기록과 거부 조건
- 승인된 열이 이전 버전과 다른 승인은 `sqlserver`에 대해 거부 상태를 유지하며, 이는 `collectorAppliesColumnChange`에 `sqlserver` 항목이 없기 때문이다. [결정]
- `SqlServerMain`에는 승인된 열이 변경된 테이블을 다시 읽는 코드(`approval_resync_requested`)가 이미 포함되어 있으나 SQL Server 상에서 이를 확인한 실행은 아직 없으므로, 해당 근거가 확보되어야만 거부가 해제된다. [결정]
- SQL Server 카탈로그 복제본을 대상으로 한 리허설 7에서 테이블이 하나 적은 상태의 `schema-approve`는 종료 코드 `2` 및 `the approved columns of dbo.defect differ from version 1; the sqlserver collector does not read changed tables again yet, so it would refuse to start`와 함께 종료되었고, 해당 복제본은 버전 `1`을 유지하였음이 `observations/r7-refusal.txt`에 기록되었다. [관측]
- 동일한 복제본에 대해 데이터베이스 `verdandicdc` 대상 DSN을 지정한 실행은 수집 계정의 접근 권한 부재로 로그인 단계에서 이미 종료 코드 `2`(`Cannot open database "verdandicdc"`)로 끝났으며, 따라서 단일 카탈로그 내 다른 원천에 대한 확인은 이번 실행에서 도달하지 못했고 엔진 독립적인 코드 경로에 의존한다. [관측]

## 5. 단위 사례
- `TestMSSQLType`(int, varchar(n), varchar(max), 문자 단위 nvarchar, nchar(max), decimal(p,s), datetime2(s), 별칭 타입의 타입 텍스트) 및 `TestMSSQLSourceIdentity`(실험실 DSN 식별 정보; 데이터베이스나 호스트가 누락된 DSN이 오류 내 자격 증명 노출 없이 거부됨)를 수행하였으며, `src` 모듈의 `go test`를 통과하였다. [관측]

## 6. 리허설 7: SQL Server
- `<rehearsal7>` 환경에서 키트 `verdandi-0.1.0-pilot.dc71c4f-windows-amd64.zip`(SHA-256 `314c3f3018c8a43e11ffaa7ab84209b166ad460f693a33c5830a61557e91a25c`, 파일 `197`개)을 사용하였고, 설정은 `scripts/setup.py`로 작성되었으며 명령은 구동기 `scripts/step.ps1`을 통해 수행되었음이 `runs/r7-sqlserver/procedure.log`에 기록되어 있고, `approve_dsn`은 수집 계정 `verdandi_capture`로서 대장 I-35의 방향과 일치한다. [관측]
- `check`에 `1.2` s, `approve`에 `2.4` s가 소요되었고, 엔진 `sqlserver`, 원천 `127.0.0.1:58130/verdandimes`, 3개 테이블, `unapproved_readable` `1`, `head` `0x0000011600003EE00003`이 기록된 승인 결과가 `observations/r7-approvals.txt`에 보관되었다. [관측]
- `unapproved_readable` `1`은 실험실 권한 부여 내역과 일치하며, 수집 계정은 승인된 3개 테이블과 감사 테이블 `dbo.mes_audit`에 대해 SELECT 권한을 보유함이 `experiments/vslice/mes_env_mssql.py`에 명시되어 있다. [관측]
- `start`는 초당 `20000`행 예산 하의 약 `120`만 행 스냅샷을 포함하여 `113.5` s가 소요되었으며, 수집기 로그에는 `sys.sp_cdc_help_jobs`에 DBO 권한이 필요하다는 Debezium 경고가 발생한 후 스트리밍이 시작되었다. [관측]
- 대사기는 `2869`개 청크와 함께 다른 대사기 결과 이벤트 없이 `reconcile_pass`에 `11`회 도달하였으며, 첫 도달은 `start` 시작 후 약 `293` s 시점이었다. [관측]
- `stop`은 `2.4` s 소요되었고 이후 상태 폴더 내 `state_dir\secrets`는 존재하지 않았으며, 뒤이은 `start`는 `8.5` s 소요되었고 수집기는 스냅샷 없이 저장된 위치 `00000117:000002f0:0003`에서 `capture_started`를 보고하였으며 대사기는 `dbo.inspection`의 키 `630000` 이후부터 12번째 순회를 재개하였다. [관측]

## 7. 리허설 7: Oracle
- 동일 키트를 사용하여 `FREEPDB1` 상에서 수집 계정 `C##VERDANDI_CAPTURE`로 수행된 `approve`는 `2.2` s 소요되었고, `unapproved_readable` `1`(감사 테이블) 및 `head` SCN `25518235`를 기록하였다. [관측]
- 첫 번째 `check`에서는 이번 리허설의 설정 오류로 인해 수집기 설정 내 상대 경로 `ssl_truststore`가 거부되었으나(`ssl_truststore must be an absolute path`), 절대 경로로 지정한 후 통과하였다. [관측]
- 첫 번째 `start`는 `15.4` s 후 실패하였는데, TCPS 주소 `127.0.0.1`이 인증서의 CN `localhost`와 일치하지 않은 이번 리허설의 설정 오류 때문이었으며(`ORA-17965`), 실행 스크립트는 시작했던 대상을 중지하였고 `localhost:58241`을 적용한 두 번째 `start`는 `181.7` s가 소요되었다. [관측]
- 대사기는 약 `1400` s 동안 첫 순회를 완료하지 못하였고, 청크 `35`개 및 각각 약 `60` s인 `reconcile_wait_timeout` 이벤트가 `17`회 발생하였다. 실행 중 원천에는 쓰기가 없었으며(SCN이 증가하는 동안 `30` s간 행 수 변화 없음), 수집기는 `heartbeat.interval.ms=1000` 설정임에도 `10` s에서 `293` s 사이의 불규칙한 간격으로 `heartbeat_scn` 위치를 보고하였다. [관측]
- 유휴 상태의 Oracle 원천에서 하트비트 위치가 왜 이처럼 불규칙하게 보고되는지는 여기서 규명되지 않았으며, 신규 대장 항목 I-39로 기록되었다. [근거 필요]

## 8. 실행 스크립트 메시지
- 첫 번째 Oracle `start`에서 수집기가 약 `15` s 후 중지되었음에도 실패 메시지는 `collector did not report capture_started in 900 s`로 출력되었으며, 커밋 `0252943`은 수집기 프로세스가 종료되었을 때 `collector stopped before capture_started`를 출력하도록 수정하였다. [관측]
- 동일한 인증서 불일치 상황에서 키트 `0252943`(SHA-256 `3bd62e208ace58518526d1e61186fa7049bb361d4df0649895b3009b087541af`, 파일 `197`개)은 새로운 메시지를 출력하고 제어기를 중지시켰음이 `runs/r7-oracle-badhost`에서 확인되었다. [관측]

## 9. 한계와 다음 단계
- 주기적인 스키마 확인은 SQL Server에서 아직 실행되지 않는다(`src/capture_metrics_mssql.go`). 승인은 기록되어 수집기 설정에 사용되지만, 승인 이후의 드리프트는 SQL Server에서 보고되지 않는다. [관측]
- `sys.fn_cdc_get_max_lsn()`에서 추출한 승인 `head`에는 수집기가 변경 사항으로 취급하지 않는 LSN이 포함될 수 있으며, 이는 정보 제공용이고 어떠한 확인 로직도 이를 비교하지 않는다. [추론]
- SQL Server에서 열이 변경된 승인은 `SqlServerMain`이 변경된 테이블을 다시 읽는 동작이 실행을 통해 확인될 때까지 거부 상태를 유지한다. [결정]
- 유휴 원천 환경에서 키트를 통한 Oracle 대사를 다루는 I-39가 Oracle 파일럿 이전에 살펴볼 다음 항목이며, I-35부터 I-37은 계획대로 진행된다. [결정]
