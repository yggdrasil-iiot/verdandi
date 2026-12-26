# SQL Server 원천 DBA 작업 목록

## 목적 및 수집 원리

* 본 문서는 Verdandi 수집 체계가 SQL Server 원천 데이터베이스에 연결되어 변경 데이터를 수집하고 정합성을 검증하는 과정에서, 원천 데이터베이스 관리자(DBA)가 사전에 설정해야 하는 작업과 수집 해제 시 수행할 작업을 정리한 안내서이다.
* 수집기는 `src/intake-pg`의 `verdandi.intake.SqlServerMain`이며, Debezium SQL Server 커넥터 3.7.0.Final을 기반으로 동작한다. `[설정]`
* 수집기는 전용 수집 계정인 `verdandi_capture`를 사용하여 게이팅 역할(gating role)인 `verdandi_cdc_reader`에 부여된 변경 추적 함수 `cdc.fn_cdc_get_all_changes_*`(`data.query.mode=function`)를 호출함으로써, SQL Server CDC 변경 테이블에 기록된 커밋 완료 변경분을 읽어 들인다. `[설정]`
* SQL Server CDC는 원천 데이터베이스 서버 내부에 수집기별 세션 상태나 읽기 위치를 전혀 기록하지 않는다. PostgreSQL의 복제 슬롯(replication slot)이나 별도의 수집기 등록 메커니즘과 같은 서버 측 상태가 없으며, 수집기의 현재 읽기 위치(커밋 LSN)는 오직 Verdandi의 보존 싱크 내부에만 보관된다. `[설정]`
* Verdandi는 원천 데이터베이스에 어떠한 데이터 쓰기 작업도 수행하지 않는다. 신호 테이블(signal table)을 생성하지 않고, 하트비트 조작 질의를 발행하지 않으며, 증분 스냅샷 테이블을 원천에 두지 않는다. `[검증됨: 2026-11-16 원천 작업 목록 실행, 쓰기 문장 0건]`
* 본 문서의 절차와 수치는 시험 환경 기준이다. 시험 환경은 SQL Server 2022 컨테이너(이미지 `mcr.microsoft.com/mssql/server:2022-latest`, Developer edition, 2 CPU, 2,560 MB 메모리, SQL Server Agent 활성화) 기반으로 구성되었으며, 데이터베이스 `verdandimes` 내의 `dbo.lot`, `dbo.inspection`, `dbo.defect`(보존 싱크 반영 대상) 및 `dbo.mes_audit`(확인용 감사 테이블)을 대상으로 수행되었다. 단일 노드 환경에서 확인되었으며 Always On 복제본 구성은 점검 대상에 포함되지 않았다. `[설정]`

## 1. 데이터베이스 설정

* SQL Server CDC가 정상 작동하려면 SQL Server Agent 서비스가 반드시 실행 중이어야 한다. CDC의 `capture` 작업이 트랜잭션 로그를 읽어 `cdc.*` 변경 테이블로 내역을 기록하는 주체이기 때문이다. SQL Server Agent가 시작되는 도중에 CDC를 활성화하려고 시도하면 14258 오류가 발생하며 작업이 실패한다. `[설정]`
* 시험 환경에서 적용된 데이터베이스 수준 설정 절차는 다음과 같다.
  1. 게이팅 역할 생성: `CREATE ROLE verdandi_cdc_reader;`
  2. 데이터베이스 CDC 활성화: `EXEC sys.sp_cdc_enable_db;`
  3. 대상 4개 테이블 각각에 대한 CDC 활성화: `EXEC sys.sp_cdc_enable_table @source_schema = N'dbo', @source_name = N'<table>', @role_name = N'verdandi_cdc_reader';`
  4. `capture` 작업의 폴링 주기 조정: `EXEC sys.sp_cdc_change_job @job_type = N'capture', @pollinginterval = 1;` `[설정]`
* 게이팅 역할 `verdandi_cdc_reader`는 CDC 변경 추적 함수(`cdc.fn_cdc_get_all_changes_*`)를 호출하여 변경 데이터를 조회할 수 있는 계정을 엄격히 제한하는 역할을 한다. `[설정]`
* 시험 환경의 복구 모델은 `SIMPLE`(트랜잭션 로그 백업 없음)로 설정되었다. SQL Server CDC는 복구 모델과 무관하게 `capture` 작업이 변경 내역을 읽어 갈 때까지 로그의 절사(truncation)를 보류시킨다. `FULL` 복구 모델을 사용하는 운영 환경에서도 트랜잭션 로그 백업 정책 및 일정은 원천 DBA의 고유 권한으로 온전히 유지되며, Verdandi는 이에 개입하거나 변경하지 않는다. `[설정]`
* 시험 환경에서 관측된 기본 CDC 작업은 지속적으로 기동되는 `capture` 작업과, 보존 기간(retention)이 기본값인 4320분(3일)으로 구성된 `cleanup` 작업 2개이다. `[관측]`

## 2. 계정 생성

* Verdandi는 최소 권한 원칙과 역할 분리를 위해 기능별로 3개의 독립된 SQL 로그인을 생성하고 `verdandimes` 데이터베이스 내에 각각 대응하는 데이터베이스 사용자를 매핑한다. 세 로그인 모두 서버 수준 권한은 `CONNECT SQL`만 부여받는다. (시험 환경 생성 스크립트: `experiments/vslice/mes_env_mssql.py`, 확인 실행: 2026-11-16 원천 작업 목록 실행, `docs/CORE-CHECK-MSSQL-20261116.md`). `[검증됨]`
* 수집기 계정 (`verdandi_capture`):
  * 업무 및 감사 테이블 조회 권한: `dbo.lot`, `dbo.inspection`, `dbo.defect`, `dbo.mes_audit`에 대한 `SELECT`.
  * CDC 변경 함수 조회 권한: 데이터베이스 역할 `verdandi_cdc_reader`의 구성원 자격.
  * CDC 메타데이터 조회 권한: `cdc.change_tables` 및 `cdc.captured_columns`에 대한 `SELECT` (Debezium 커넥터가 `capture` 인스턴스 정보와 수집 대상 컬럼 메타데이터를 확인하는 데 사용).
  * 데이터베이스 성능 동적 뷰 조회 권한: 데이터베이스 범위의 `VIEW DATABASE PERFORMANCE STATE` 권한. Debezium이 `sys.dm_cdc_log_scan_sessions`를 조회하여 유휴 상태 진입 직전 마지막 트랜잭션이 완료되었는지 확인하는 데 사용된다. SQL Server 2022에서는 이 권한이 기존의 광범위한 `VIEW DATABASE STATE`에서 분리되어 최소 권한 구성이 가능하다.
  * Agent 기동 상태 확인 함수 실행 권한: `dbo.verdandi_agent_running`에 대한 `EXECUTE`.
  * 서버 수준의 `VIEW SERVER STATE` 권한은 부여되지 않는다. `[설정]`
* SQL Server Agent 상태 점검 대체 방식 (인증서 서명 모듈):
  * Debezium은 원천에 기록된 최대 LSN이 존재하지 않을 때 SQL Server Agent가 현재 실행 중인지 점검한다. 이를 위해 `verdandi_capture` 계정에 서버 전체를 감시할 수 있는 `VIEW SERVER STATE` 권한을 직접 부여하는 것은 보안상 과도하다.
  * 원천 DBA는 `sys.dm_server_services` 동적 관리 뷰를 조회하여 `'SQL Server Agent (%'` 서비스의 상태가 4(실행 중)인지 확인하는 스칼라 함수 `dbo.verdandi_agent_running`(`RETURNS int WITH INLINE = OFF;`)을 생성한다.
  * 이 함수를 `verdandimes` 데이터베이스에 생성된 자체 서명 인증서 `verdandi_agent_status_cert`(`EXPIRY_DATE = '2036-01-01'`)로 서명한다.
  * 과거(대장 I-37)에는 데이터베이스에 인증서 개인 키가 남아 있어 인증서 암호와 제어 권한을 가진 주체가 다른 모듈에 서명해 인증서 로그인의 `VIEW SERVER STATE`로 실행되게 할 수 있었으므로, 계정 SQL 실행 시 master의 기존 인증서 로그인과 인증서 및 데이터베이스 인증서를 먼저 삭제한 뒤 새 인증서를 생성하여 함수에 서명하고 `verdandi_capture`에 EXECUTE를 부여하며 master에 `VIEW SERVER STATE` 권한만 가진 `verdandi_agent_status_login`을 생성한 후 `ALTER CERTIFICATE verdandi_agent_status_cert REMOVE PRIVATE KEY`를 실행하여 개인 키를 제거한다.
  * 인증서의 공개 키를 `master` 데이터베이스로 복사하여 인증서 기반 로그인 `verdandi_agent_status_login`을 생성하고, 이 인증서 로그인에만 `VIEW SERVER STATE` 권한을 부여한다.
  * 함수 정의 시 `WITH INLINE = OFF` 옵션을 지정해야 한다. 스칼라 함수 인라인화가 허용되면 함수가 독립 모듈로 실행되지 않아 인증서 서명이 무효화되기 때문이다.
  * 함수를 변경할 경우 `CREATE OR ALTER`에 의해 서명이 삭제되지만 개인 키가 제거된 인증서로는 추가 서명이 불가능하므로, 단순한 `ADD SIGNATURE` 실행이 아니라 전체 블록을 다시 실행하여 새 인증서로 서명해야 한다.
  * 수집기 설정 항목 `agent_status_query=SELECT #db.dbo.verdandi_agent_running()`을 통해 호출되며, Debezium은 `#db` 부분을 대괄호로 묶인 데이터베이스 이름으로 치환하여 실행한다.
  * 2026-11-16 원천 작업 목록 실행에서 `agent_function_signed = 1`로 정상 서명 및 실행이 확인되었다. `[검증됨]`
  * 리허설 8 (2026-11-17)에서 계정 SQL을 2회 실행한 결과, 데이터베이스와 master 모두 인증서가 `NO_PRIVATE_KEY` 상태였고 함수는 그 인증서로 서명되어 있었으며 `verdandi_agent_status_login`은 `CONNECT SQL` 및 `VIEW SERVER STATE`를 보유하였으며, `verdandi_capture` 계정으로 함수 실행 시 1 반환 및 `sys.dm_server_services` 직접 조회가 차단된 상태에서 수집기가 `agent_status running=1`을 기록하고 정상 기동하였다 [관측].
* 대사기 계정 (`verdandi_reconcile`):
  * 원천과 싱크 간 정합성을 확인하는 대사기는 대상 업무 테이블인 `dbo.lot`, `dbo.inspection`, `dbo.defect`에 대한 `SELECT` 권한만 보유한다.
  * LSN 확인을 위해 호출하는 `sys.fn_cdc_get_max_lsn()` 및 `cdc.lsn_time_mapping` 테이블 조회는 기본 `public` 역할 권한만으로 충분하다.
  * 대사기는 청크 단위로 분할 조회할 때마다 `WITH (READCOMMITTEDLOCK)` 힌트를 지정하여 `READ COMMITTED` 수준에서 읽기를 수행하며, 이는 원천의 `READ_COMMITTED_SNAPSHOT` 설정 여부와 상관없이 잠금 기반 읽기를 적용한다. `[설정]`
* 감시 계정 (`verdandi_monitor`):
  * 제어기 내부의 지표 수집 모듈(`src/capture_metrics_mssql.go`)에서 사용된다.
  * `cdc.change_tables` 테이블의 `(capture_instance, start_lsn)` 두 컬럼에 대해서만 컬럼 수준의 `SELECT` 권한을 부여받는다. 이는 각 `capture` 인스턴스의 하한선(low-water mark)을 감시하기 위함이다 (`sys.fn_cdc_get_min_lsn` 함수는 대상 컬럼에 대한 `SELECT` 권한이 없으면 0을 반환하므로, 감시 계정은 메타데이터 테이블의 `start_lsn`을 직접 읽는다).
  * 일반 업무 테이블에 대한 조회 권한은 일체 부여되지 않는다. 원천 작업 목록 실행 중 업무 테이블 읽기는 0건이었으며, 초당 1회 실행된 유일한 문장은 `SELECT CONVERT(varchar(?), MAX(start_lsn), ?), COUNT(*) FROM cdc.change_tables`였다. `[검증됨]`
* 세션 수 및 동시 접속:
  * SQL Server는 MySQL의 `MAX_USER_CONNECTIONS`나 Oracle 프로파일의 `SESSIONS_PER_USER`와 같은 계정별 세션 수 제한 설정을 기본 제공하지 않으며, 시험 환경에서도 별도 제한을 두지 않았다.
  * 수집 가동 중 관측된 계정별 활성 세션 수는 `verdandi_capture` 3개(Debezium 데이터 세션 1개, 메타데이터 세션 1개, 수집기 자체 GAP 점검용 유지 연결 1개), `verdandi_monitor` 1개, `verdandi_reconcile` 1개였다. `[관측]`
  * 로그인 트리거 등을 통한 계정별 세션 상한 설정은 구성되거나 점검되지 않았다. `[근거 필요]`
* 자산 확인 결과:
  * 3개 계정 모두 원천 데이터베이스에 쓰기 문장을 1건도 실행하지 않았다.
  * 읽기 작업을 수행한 테이블은 `dbo.lot`, `dbo.inspection`, `dbo.defect` 3개뿐이었다(`verdandi_capture` 및 `verdandi_reconcile`).
  * Verdandi 계정이 소유자로 등록된 데이터베이스 영구 객체는 0개였다. `[검증됨: 2026-11-16 원천 작업 목록 실행]`
* 원천 DBA가 관측할 수 있는 엔진 내부 동작:
  * (a) `mssql-jdbc` 드라이버의 컬럼 메타데이터 조회 과정에서 세션 임시 테이블 변수 선언(`DECLARE @mssqljdbc_temp_sp_columns_result TABLE ...`) 및 데이터 삽입이 일어난다. 이는 세션 범위 내의 내부 동작으로 `session_temp_write`(3건)로 분리 집계되었으며 영구 객체를 남기지 않는다. `[관측]`
  * (b) 대사기와 수집기의 조회 작업으로 인해 원천 SQL Server 엔진이 `dbo` 및 `cdc` 테이블에 대해 자동으로 통계를 생성하거나 갱신한다(`AUTO_CREATE_STATISTICS`, `AUTO_UPDATE_STATISTICS` 활성화 상태). 이는 데이터베이스 엔진 고유의 내부 유지관리 동작이며 Verdandi의 데이터 쓰기가 아니다. `[관측]`
  * (c) Debezium 커넥터는 `EXEC sys.sp_cdc_help_jobs` 실행을 시도하나, 권한 부족(Msg 22904, "DBO privileges are required")으로 인해 거부된다. 수집기는 이를 무시하고 정상 동작을 지속한다. `[관측]`
  * (d) `selectMethod=cursor` 설정 환경에서 2건의 질의가 "'DECLARE'(및 'declare') 키워드 부근의 문법 오류"로 거부된 현상이 관측되었다. 이는 `selectMethod=direct`에서는 관측되지 않았던 현상이며, 거부된 문장과 실행 경로는 특정되지 않아 추가 확인이 필요하다. `[근거 필요]` 수집기는 중단 없이 작업을 이어갔으며 보존 싱크의 적재 결과는 원천과 정확히 일치하였다(1,150,302행). `[관측]`

```sql
CREATE LOGIN verdandi_capture WITH PASSWORD = '<비밀번호>', DEFAULT_DATABASE = verdandimes;
CREATE LOGIN verdandi_reconcile WITH PASSWORD = '<비밀번호>', DEFAULT_DATABASE = verdandimes;
CREATE LOGIN verdandi_monitor WITH PASSWORD = '<비밀번호>', DEFAULT_DATABASE = verdandimes;
USE verdandimes;
CREATE USER verdandi_capture FOR LOGIN verdandi_capture;
CREATE USER verdandi_reconcile FOR LOGIN verdandi_reconcile;
CREATE USER verdandi_monitor FOR LOGIN verdandi_monitor;
GRANT SELECT ON dbo.lot TO verdandi_capture;
GRANT SELECT ON dbo.inspection TO verdandi_capture;
GRANT SELECT ON dbo.defect TO verdandi_capture;
GRANT SELECT ON dbo.mes_audit TO verdandi_capture;  -- 감사 테이블(확인용)
ALTER ROLE verdandi_cdc_reader ADD MEMBER verdandi_capture;
GRANT SELECT ON cdc.change_tables TO verdandi_capture;
GRANT SELECT ON cdc.captured_columns TO verdandi_capture;
GRANT VIEW DATABASE PERFORMANCE STATE TO verdandi_capture;
GRANT SELECT ON dbo.lot TO verdandi_reconcile;
GRANT SELECT ON dbo.inspection TO verdandi_reconcile;
GRANT SELECT ON dbo.defect TO verdandi_reconcile;
GRANT SELECT ON cdc.change_tables (capture_instance, start_lsn) TO verdandi_monitor;
```

```sql
USE verdandimes;
GO
CREATE OR ALTER FUNCTION dbo.verdandi_agent_running() RETURNS int WITH INLINE = OFF AS
BEGIN
  RETURN (SELECT TOP (1) CASE WHEN status = 4 THEN 1 ELSE 0 END FROM sys.dm_server_services
          WHERE servicename LIKE N'SQL Server Agent (%');
END;
GO
-- 다시 실행할 때: 이전 인증서 로그인, master의 인증서, 데이터베이스의 인증서 순으로 삭제
EXEC(N'USE master; IF SUSER_ID(''verdandi_agent_status_login'') IS NOT NULL DROP LOGIN verdandi_agent_status_login;
  IF CERT_ID(''verdandi_agent_status_cert'') IS NOT NULL DROP CERTIFICATE verdandi_agent_status_cert;');
IF CERT_ID('verdandi_agent_status_cert') IS NOT NULL DROP CERTIFICATE verdandi_agent_status_cert;
CREATE CERTIFICATE verdandi_agent_status_cert ENCRYPTION BY PASSWORD = '<인증서 비밀번호>'
  WITH SUBJECT = 'Verdandi SQL Server Agent status check', EXPIRY_DATE = '2036-01-01';
ADD SIGNATURE TO dbo.verdandi_agent_running BY CERTIFICATE verdandi_agent_status_cert WITH PASSWORD = '<인증서 비밀번호>';
GRANT EXECUTE ON dbo.verdandi_agent_running TO verdandi_capture;
-- 인증서 공개 키를 master로 복사하고 인증서 로그인에 VIEW SERVER STATE 부여
DECLARE @pub nvarchar(max) = CONVERT(nvarchar(max), CERTENCODED(CERT_ID('verdandi_agent_status_cert')), 1);
EXEC(N'USE master; CREATE CERTIFICATE verdandi_agent_status_cert FROM BINARY = ' + @pub + N';
  CREATE LOGIN verdandi_agent_status_login FROM CERTIFICATE verdandi_agent_status_cert;
  GRANT VIEW SERVER STATE TO verdandi_agent_status_login;');
-- 서명 뒤 개인 키 제거: 이 인증서로는 더 서명할 수 없다
ALTER CERTIFICATE verdandi_agent_status_cert REMOVE PRIVATE KEY;
```

## 3. 접근 제어와 TLS

* 수집기의 TLS 기본 설정 모드는 `verify_identity`이다 (`encrypt=true` 또는 `ssl_encrypt=strict`, `trustServerCertificate=false`). 원천 서버의 인증서를 `ssl_truststore`에 등록된 인증기관으로 확인하고, 인증서의 이름이 DSN의 접속 호스트명과 일치하는지 확인한다. `ssl_mode=disabled` 설정은 로컬 컨테이너 환경을 위해 명시적으로 선택하는 경우에만 허용된다. `ssl_truststore`를 지정하지 않고 `verify_identity`를 활성화하면 수집기는 기동을 거부한다. `[설정]`
* 시험 환경 컨테이너에는 인증서가 구성되어 있지 않아 `ssl_mode=disabled`로 확인을 진행하였다. 실제 인증서를 적용한 `verify_identity` 확인 실행은 아직 수행되지 않았다(`docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`의 4단계 계획에 포함됨). `[근거 필요]`
* Go 기반 구성요소(대사기 및 제어기 감시 모듈)는 `go-mssqldb` 드라이버를 사용하며, 운영자가 지정한 DSN의 `encrypt` 매개변수 설정을 따른다. 시험 환경 DSN에서는 `encrypt=disable`로 구성되었다. `[설정]`
* SQL Server의 SQL 로그인은 접속 허용 호스트(IP)를 지정하는 내부 속성이 없다. 따라서 방화벽, 네트워크 보안 그룹(NSG), 혹은 엔드포인트 수준에서 Verdandi 구동 서버의 IP만 원천 데이터베이스 포트로 접속할 수 있도록 네트워크 접근 제어를 구성할 것을 권고한다. `[권고]`

## 4. 스냅샷 읽기 예산

* 초기 적재 및 GAP 복구를 위한 스냅샷 읽기는 `READ COMMITTED` 격리 수준(`snapshot.isolation.mode=read_committed`)에서 실행되므로 원천 데이터베이스에 `ALLOW_SNAPSHOT_ISOLATION`이 필요하지 않고, 행 읽기가 시작되기 직전에 `sys.fn_cdc_get_max_lsn()`으로 스냅샷의 기준 LSN을 가져오며, 해당 격리 수준에서 SQL Server가 어떤 잠금(행, 페이지 또는 테이블 잠금, 잠금 에스컬레이션)을 취하는지는 이번 확인에서 관측되지 않았으므로 여기에 기재하지 않는다. `[설정]`
* 스냅샷 읽기 속도는 원천 읽기 예산(`source_read_rate`, `mes-mssql.properties` 기준 20,000행/초)을 상한으로 제한되며, 제어기가 발급하는 허가증(permit)에 따라 더 낮은 속도로 감속될 수 있다. `[설정]`
* `mssql-jdbc` 드라이버의 기본값인 `selectMethod=direct`는 페치 크기(fetch size)를 무시하고 네트워크 대역폭이 허용하는 최대 속도로 결과를 원천 서버로부터 일괄 전송받는다. 이로 인해 테이블 읽기 시작 시점마다 원천에서 약 5 MB의 데이터가 일시에 전송되어, 수집기가 내부적으로는 예산 속도에 맞추어 행을 소비함에도 불구하고 원천 측 10초 피크 속도가 로컬 예산(10,000행/초) 대비 2.107배, 제어기 예산(8,000행/초) 대비 2.403배에 달하는 스파이크를 발생시켰다(2026-11-16 `full1` 실행). 수집기 기본 설정을 `driver.selectMethod=cursor`(환경 변수 `VERDANDI_MSSQL_SELECT_METHOD`로 재정의 가능)로 변경하여, 네트워크 왕복당 페치 크기(1,000행)만큼만 가져오는 서버 측 커서를 사용하도록 강제하였다. `[검증됨]`
* 커서 방식 적용 후 검증 결과 (`full2` 실행, 2026-11-16, `experiments/vslice/results/core-check-mssql.json`):
  * 읽기 예산 미설정 시: 원천 데이터베이스에 연결하기 전에 기동 거부 (`BUDGET_NOT_SET`, 종료 코드 2). `[검증됨]`
  * 로컬 예산 10,000행/초 설정 시: 원천 측 10초 피크 속도가 10,528행/초(예산의 1.053배)로 안정화. `[검증됨]`
  * 제어기 허가 8,000행/초 설정 시: 다른 작업자가 리스를 점유 중인 상태에서 28.3초간 대기(`SOURCE_READ_BUSY`, 대기 중 원천 수신량 2,855바이트)한 후 작업을 시작하였으며, 피크 속도는 8,422행/초(허가율의 1.053배) 기록. `[검증됨]`
  * 예산 제한 해제 시(측정 전용 설정): 피크 속도 43,867행/초 기록. `[검증됨]`
* 최대치인 `43,867`(예산 없음), `10,528`(로컬 `10,000` rows/s), `8,422` rows/s(제어기 `8,000` rows/s)는 계수된 행 수가 아닌 행 환산값으로, 원천 컨테이너에서 가장 전송량이 높았던 `10`초 동안 전송된 바이트를 행당 평균 바이트로 나눈 수치이며 비율 `1.053`은 이로부터 계산되었다. `[검증됨]`
* 대사기 또한 제어기의 허가를 받아 읽기 작업을 수행한다. 2026-11-16 원천 작업 목록 실행에서 20,000행/초의 허가를 받아 총 1,150,302행에 대해 1회 전수 조회를 수행하였으며, 144.4초 만에 완료되었다(예산 상한 기준 최소 소요 시간은 57.5초). 데이터 불일치는 0건이었다. `[검증됨]`

## 5. CDC 보존과 공백

* SQL Server CDC의 `cleanup` 작업은 보존 기간(시험 환경: 4320분/3일)을 초과한 변경 데이터를 삭제한다. 수집기가 해당 변경 내역을 실제로 읽어 갔는지 여부와 무관하게 삭제가 진행되며, CDC는 읽지 않은 수집기를 위해 데이터를 보류하지 않는다. `[설정]`
* 수집기는 기동 시점과 스트리밍 중 매 5초마다 각 대상 테이블의 하한선(`sys.fn_cdc_get_min_lsn`)을 수집기의 현재 커밋 LSN 위치와 비교한다. `cleanup` 작업이 수집기 위치를 지나쳐 데이터를 삭제한 경우 수집기는 `공백(GAP)`을 기록하고 신규 스냅샷을 통한 재동기화를 수행한다. 2026-11-16 반영된 수정 사항(`docs/MSSQL-GAP-WINDOW-20261116.md`)에 따라, 재개 위치를 직전 점검 통과가 확인한 LSN으로 엄격히 고정함으로써 점검 주기 사이의 틈으로 인한 데이터 유실을 방지하도록 개선되었다. `[검증됨]`
* 핵심 확인 절차에서 공백이 열려 있는 상태(`open_gap`)에서는 `cut` 실행이 거부된다. 확인 과정의 `cut` 단계에서는 중단된 수집기의 위치를 지나 3초간 `writer`를 구동한 후 `cleanup` 작업을 현재 최대 LSN까지 실행하여 변경 데이터를 강제 삭제함으로써 공백 상태를 유도하였다(유휴 상태의 원천에서는 정리를 실행해도 수집기가 읽지 않은 데이터가 없으므로 재기동 시 공백이 발생하지 않는 것이 정상 확인됨). `[검증됨]`
* 제어기는 감시 계정이 수집한 하한선 정보를 바탕으로 상태를 `wal_status`(`reserved` / `lost`)로 판정하여 보고한다. `[설정]`
* 원천 DBA는 CDC 정리 작업의 보존 기간(`retention`)을 계획된 최장 수집기 중단 시간보다 충분히 길게 설정할 것을 권고한다. `[권고]`

## 6. DBA 작업 제외 항목

1. 복제 슬롯 및 발행(publication) 생성/삭제 작업 불필요: SQL Server CDC는 개별 수집기별 세션 상태나 복제 슬롯을 데이터베이스 서버 내에 유지하지 않는다. 수집기가 자신의 데이터베이스 세션을 스스로 열고 닫으므로, 원천 DBA가 수집기를 위해 서버 측 등록 객체를 관리하거나 슬롯을 삭제할 필요가 없다.
2. 원천 데이터베이스 쓰기 작업 불필요: Verdandi는 원천 데이터베이스에 어떠한 변경도 가하지 않는다. 신호 테이블, 하트비트 질의, 증분 스냅샷 테이블을 원천에 생성하지 않는다. `[검증됨]`
3. 비정상 종료 시 자원 회수 동작: 프로세스 강제 종료(`kill`) 발생 시 원천 세션과 리스가 정해진 시간 안에 회수된다. `2026-11-16` 원천 작업 목록 실행에서는 각 프로세스가 `kill`된 후 대사기 세션은 프로세스 종료 반환 `0.21`초 뒤, 수집기 세션은 종료 반환 `0.22`초 뒤, 제어기 모니터링 세션은 제어기 닫힘 반환 `0.21`초 뒤의 첫 확인에서 없었고, 원천 읽기 리스는 `kill` 후 `10.03`초(제어기에서 리스 만료)에 해제되었으며 이후 `15`초 동안 원천에 어떠한 `Verdandi` 세션이나 이벤트도 남지 않았으며, `1`초 미만의 수치들은 서버 자체의 종료 소요 시간이 아니라 프로세스 종료 후 `1`회의 세션 목록 읽기에 해당한다. `[검증됨: 2026-11-16 원천 작업 목록 실행]`
4. 연결 쇄도(churn) 현상 해소 확인: 초기 수집기 GAP 점검 로직은 매 5초 주기마다 신규 연결을 맺고 끊어, 이전 실행에서는 6분 동안 119회의 로그인 이벤트(최대 5초당 3회 로그인 및 로그아웃)를 발생시키는 부하를 유발하였다. 이를 단일 연결을 유지하는 방식으로 개선하였으며, 40초간의 확인 관측 결과 신규 로그인은 0건이었고 3개의 연결 세션이 안정적으로 유지됨을 확인하였다. `[검증됨]`

## 7. 수집 해제(Decommission) 작업

* 본 수집 해제 절차는 2026-11-16 원천 작업 목록 실행을 통해 정상 동작이 검증되었다. `[검증됨]`
* 활성 세션이 남아 있는 로그인에 대해 `DROP LOGIN`을 실행하면 오류 Msg 15434("Could not drop login 'verdandi_monitor' as the user is currently logged in.")가 발생하며 삭제가 거부된다. 로그인과 활성 세션이 그대로 유지되므로, 반드시 활성 세션을 먼저 종료한 후 삭제 작업을 진행해야 한다. `[검증됨]`
* 확인 과정에서는 각 계정별로 `sqlcmd WAITFOR`를 실행하여 1개씩 세션을 유지한 상태에서 종료 절차를 점검하였다. 세션을 확인하여 각각 `KILL` 명령으로 종료(`KILL` 반환 0.22초 뒤의 첫 세션 목록 읽기에서 세션 없음)한 후, 데이터베이스 사용자와 객체, 로그인을 순차적으로 삭제하였다. `[검증됨]`
* 수집 해제 절차는 다음 명령을 순서대로 수행한다.

```sql
-- 남은 세션 확인 후 종료
SELECT session_id, login_name FROM sys.dm_exec_sessions
WHERE login_name IN ('verdandi_capture', 'verdandi_reconcile', 'verdandi_monitor');
KILL <session_id>;
USE verdandimes;
DROP USER IF EXISTS verdandi_capture;
DROP USER IF EXISTS verdandi_reconcile;
DROP USER IF EXISTS verdandi_monitor;
DROP FUNCTION IF EXISTS dbo.verdandi_agent_running;
DROP CERTIFICATE verdandi_agent_status_cert;
USE master;
DROP LOGIN verdandi_capture;
DROP LOGIN verdandi_reconcile;
DROP LOGIN verdandi_monitor;
DROP LOGIN verdandi_agent_status_login;
DROP CERTIFICATE verdandi_agent_status_cert;
```

* 위 13단계의 작업이 모두 성공하였으며, 작업 완료 후 원천 데이터베이스에는 Verdandi와 관련된 로그인, 사용자, 활성 세션, 소유 객체, Agent 상태 확인 함수 및 인증서가 단 하나도 남지 않았다. `[검증됨: 2026-11-16 원천 작업 목록 실행]`
* CDC 설정 유지 여부: 4개 테이블에 활성화된 CDC `capture` 인스턴스, `verdandi_cdc_reader` 역할, `capture` 및 `cleanup` 작업의 해제 여부는 원천 DBA의 재량에 맡긴다. 다른 CDC 소비자가 동일한 변경 내역을 사용 중일 수 있으므로 `sys.sp_cdc_disable_table` 및 `sys.sp_cdc_disable_db` 실행 여부는 원천 DBA가 판단하며, 검증 과정에서도 해당 CDC 설정은 변경 없이 유지되었다. `[검증됨]`
* 확인 작업 종료 후 시험 환경 계정은 `mes_env_mssql.py accounts` 스크립트를 통해 다시 복원되었다.

## 8. 근거

| 문서 및 출처 | 참조 내용 |
| :--- | :--- |
| `docs/CORE-CHECK-MSSQL-20261116.md` | 확인 묶음 결과, 원천 작업 목록, 중단과 철수 |
| `docs/MSSQL-COLLECTOR-20261114.md` | 수집기 설계, Agent 상태 함수 |
| `docs/MSSQL-GAP-WINDOW-20261116.md` | GAP 점검 사이 틈 수정 |
| `experiments/vslice/mes_env_mssql.py` | 시험 환경 CDC, 계정, 권한 |
| `experiments/cdc/engine_mssql.py` | 시험 환경 컨테이너 |
| `experiments/vslice/evidence/mssql-core-check-20261116/` | 원시 기록 |
| `docs/SOURCE-DBA-CHECKLIST-MYSQL.md` | 다른 엔진 대응 문서 |
| `docs/SOURCE-DBA-CHECKLIST-ORACLE.md` | 다른 엔진 대응 문서 |
