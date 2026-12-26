# Oracle 원천 DBA 작업 목록

## 목적 및 수집 원리

- 본 문서는 Oracle 원천 데이터베이스 관리자(DBA)가 Verdandi의 CDC 수집, 대사기(reconciler), 제어기 감시를 안전하게 구성하고 운영할 수 있도록 요구되는 데이터베이스 설정, 계정 및 권한, 네트워크 접근 제어, 수집 해제 절차를 정의한다.
- `[설정]` 수집 원리: Verdandi 수집기(`verdandi.intake.OracleMain`, Debezium Oracle connector 3.7.0.Final 기반)는 Oracle LogMiner 엔진(`log.mining.read.only=true`, `online_catalog`, `snapshot.locking.mode=none`)을 활용하여 리두 로그(Redo Log) 및 아카이브 로그(Archived Log)로부터 변경 트랜잭션을 판독한다.
- `[검증됨]` 무잠금 수집: 초기 스냅샷과 변경 수집 과정에서 대상 테이블에 잠금(Lock)을 점유하지 않으며(`snapshot.locking.mode=none`), 원천 데이터베이스의 영구 객체에 데이터를 기록하지 않는다.
- `[설정]` 그 밖의 구성 요소: 원천과 싱크를 비교하는 대사기(`verdandi_reconcile`)와 제어기의 수집 지표(현재 SCN, redo 보존 상태)를 조회하는 감시 계정(`verdandi_monitor`)이 최소 권한의 분리된 계정으로 접속한다.

## 1. 데이터베이스 설정

- `[설정]` `ARCHIVELOG` 모드: LogMiner가 과거 트랜잭션을 판독할 수 있도록 데이터베이스는 반드시 아카이브 모드로 가동되어야 한다 (`log_mode ARCHIVELOG`).
- `[설정]` 데이터베이스 단위 최소 supplemental logging: 데이터베이스 수준에서 최소 supplemental logging(`supplemental_log_data_min YES`)을 활성화해야 한다 (`ALTER DATABASE ADD SUPPLEMENTAL LOG DATA`).
- `[설정]` 테이블 단위 ALL COLUMNS supplemental logging: 트랜잭션 갱신 전후의 전체 행 데이터를 정확히 추출하기 위해 수집 대상 테이블인 `VERDANDIMES.LOT`, `INSPECTION`, `DEFECT` 및 확인 보조 테이블 `MES_AUDIT`에 대해 ALL COLUMNS supplemental logging(`ALTER TABLE ... ADD SUPPLEMENTAL LOG DATA (ALL) COLUMNS`)을 설정한다.
- `[설정]` 리두 로그 및 고속 복구 영역(FRA): 확인 환경 기준 200 MB 크기의 온라인 리두 로그 그룹 4개(`redo groups 4 x 200 MB`), 8 GB 크기의 고속 복구 영역(`db_recovery_file_dest_size 8 GB`)으로 구성되었으며 RMAN으로 관리된다(`experiments/protect/protect_oracle.py`).
- `[권고]` `undo_retention`과 속도 조절 스냅샷(ORA-01555 위험): 확인 환경의 `undo_retention`은 900초로 설정되었다. 초기 스냅샷 및 대사기 조회는 원천 부하를 제어하기 위해 속도 조절(paced) 방식으로 수행된다. 읽기 작업 소요 시간이 `undo_retention`을 초과하거나 빈번한 트랜잭션으로 UNDO 블록이 덮어쓰여질 경우 `ORA-01555 (snapshot too old)` 오류가 발생할 위험이 있다. DBA는 전체 데이터 볼륨과 읽기 속도 예산을 감안하여 `undo_retention` 값과 UNDO 테이블스페이스 공간을 충분히 확보해야 한다.
- `[설정]` 강제 로깅: 확인 환경은 `force_logging NO`였다.

## 2. 계정 생성

- 역할별 계정 분리 원칙:
  - `C##VERDANDI_CAPTURE`: CDC 수집기(`verdandi.intake.OracleMain`) 전용 공통 사용자(Common User). LogMiner가 CDB 루트에서 실행되므로 `CDB$ROOT`에서 생성하며 `CONTAINER = ALL`로 권한을 부여한다.
  - `VERDANDI_RECONCILE`: 대사기 전용 로컬 사용자(Local User). PDB(`FREEPDB1`)에 생성된다.
  - `VERDANDI_MONITOR`: 제어기 수집 지표 전용 로컬 사용자(Local User). PDB(`FREEPDB1`)에 생성된다.
- 프로파일을 통한 동시 세션 제어:
  - `C##VERDANDI_CAPTURE_P`: `SESSIONS_PER_USER 4` (수집기 동시 세션 상한 제한)
  - `VERDANDI_RECONCILE_P`: `SESSIONS_PER_USER 1`
  - `VERDANDI_MONITOR_P`: `SESSIONS_PER_USER 1`
- `[검증됨]` 감시 계정의 주기 스키마 점검:
  - 승인된 각 테이블에 `REFERENCES` 권한을 부여하면 `ALL_OBJECTS`, `ALL_TAB_COLUMNS`, `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS`, `ALL_LOG_GROUPS`를 통해 감시 계정에서도 스키마 정보를 조회할 수 있다.
  - `REFERENCES` 권한은 `SELECT`를 허용하지 않으며(`ORA-41900` 확인), 계정에 `CREATE` 권한이 없어 외래 키를 생성할 수도 없다. 다만 Oracle의 `ALL_TAB_COLUMNS`는 컬럼 통계(`LOW_VALUE`, `HIGH_VALUE`)를 노출하므로 데이터 유도 값을 포함한 딕셔너리 행을 읽을 수 있으나 테이블 행 자체는 읽지 않는다.
  - 제어기에 `VERDANDI_SCHEMA_CATALOG`를 설정하기 전에 권한을 부여해야 하며, 신규 승인 테이블마다 수집 계정의 `SELECT` 및 `FLASHBACK` 권한과 동일한 단계에서 함께 부여한다.
  - 테이블 삭제 시 `REFERENCES` 권한도 함께 소멸하며, 권한이 누락되거나 부여되지 않은 테이블은 다음 승인(`schema-approve`) 전까지 fence되어 `cut`이 거부된다. 상세 내용은 `docs/ENGINE-SCHEMA-CHECK-20261114.md`를 참조한다.
- `[검증됨]` 최소 권한 부여 및 배제 항목:
  - 쓰기 권한 배제: `CREATE TABLE`, `CREATE SEQUENCE`, 테이블스페이스 `QUOTA` 미부여.
  - Debezium 문서 목록에서 제외한 권한(수집기는 이 권한 없이 동작함, `docs/ORACLE-COLLECTOR-20261113.md`): `LOCK ANY TABLE`, `EXECUTE_CATALOG_ROLE`, `EXECUTE ON DBMS_LOGMNR_D`, `SELECT ANY TABLE`, `FLASHBACK ANY TABLE` 미부여.
  - 감시 계정 격리: `VERDANDI_MONITOR` 계정으로 업무 테이블 `VERDANDIMES.LOT` 조회를 시도하면 `ORA-00942`가 발생하여 불필요한 테이블 접근이 차단됨을 확인하였다.

```sql
-- ============================================================================
-- 1. CDB$ROOT: 공통 프로파일 및 수집 공통 사용자 생성 (C##VERDANDI_CAPTURE)
-- ============================================================================
ALTER SESSION SET CONTAINER = CDB$ROOT;

CREATE PROFILE C##VERDANDI_CAPTURE_P LIMIT
    SESSIONS_PER_USER 4
    CONTAINER = ALL;

CREATE USER C##VERDANDI_CAPTURE IDENTIFIED BY "<비밀번호>"
    PROFILE C##VERDANDI_CAPTURE_P
    CONTAINER = ALL;

-- 기본 세션 및 LogMiner 권한 부여 (CONTAINER = ALL)
GRANT CREATE SESSION TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SET CONTAINER TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT LOGMINING TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ANY TRANSACTION TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT_CATALOG_ROLE TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT EXECUTE ON SYS.DBMS_LOGMNR TO C##VERDANDI_CAPTURE CONTAINER = ALL;

-- V$ 뷰 조회 권한 부여 (CONTAINER = ALL)
GRANT SELECT ON SYS.V_$DATABASE TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOG TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOG_HISTORY TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOGMNR_LOGS TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOGMNR_CONTENTS TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOGMNR_PARAMETERS TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$LOGFILE TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$ARCHIVED_LOG TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$ARCHIVE_DEST_STATUS TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$TRANSACTION TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$MYSTAT TO C##VERDANDI_CAPTURE CONTAINER = ALL;
GRANT SELECT ON SYS.V_$STATNAME TO C##VERDANDI_CAPTURE CONTAINER = ALL;

-- 공통 사용자가 V$TRANSACTION 등에서 PDB의 행도 보도록 설정 (없으면 CDB$ROOT 행만 보임)
ALTER USER C##VERDANDI_CAPTURE SET CONTAINER_DATA = ALL CONTAINER = CURRENT;

-- ============================================================================
-- 2. PDB (FREEPDB1): 로컬 사용자 생성 및 테이블 권한 부여
-- ※ 테이블명 LOT, INSPECTION, DEFECT, MES_AUDIT는 승인된 테이블로 대체하여 적용한다.
-- ============================================================================
ALTER SESSION SET CONTAINER = FREEPDB1;

-- 수집 계정에 대한 수집 대상 테이블 권한 부여
GRANT SELECT, FLASHBACK ON VERDANDIMES.LOT TO C##VERDANDI_CAPTURE;
GRANT SELECT, FLASHBACK ON VERDANDIMES.INSPECTION TO C##VERDANDI_CAPTURE;
GRANT SELECT, FLASHBACK ON VERDANDIMES.DEFECT TO C##VERDANDI_CAPTURE;
GRANT SELECT, FLASHBACK ON VERDANDIMES.MES_AUDIT TO C##VERDANDI_CAPTURE;

-- 대사기 프로파일 및 로컬 계정 생성 (VERDANDI_RECONCILE)
CREATE PROFILE verdandi_reconcile_p LIMIT
    SESSIONS_PER_USER 1;

CREATE USER verdandi_reconcile IDENTIFIED BY "<비밀번호>"
    PROFILE verdandi_reconcile_p;

GRANT CREATE SESSION TO verdandi_reconcile;
GRANT SELECT ON SYS.V_$DATABASE TO verdandi_reconcile;
GRANT SELECT, FLASHBACK ON VERDANDIMES.LOT TO verdandi_reconcile;
GRANT SELECT, FLASHBACK ON VERDANDIMES.INSPECTION TO verdandi_reconcile;
GRANT SELECT, FLASHBACK ON VERDANDIMES.DEFECT TO verdandi_reconcile;

-- 감시 프로파일 및 로컬 계정 생성 (VERDANDI_MONITOR)
CREATE PROFILE verdandi_monitor_p LIMIT
    SESSIONS_PER_USER 1;

CREATE USER verdandi_monitor IDENTIFIED BY "<비밀번호>"
    PROFILE verdandi_monitor_p;

GRANT CREATE SESSION TO verdandi_monitor;
GRANT SELECT ON SYS.V_$DATABASE TO verdandi_monitor;
GRANT SELECT ON SYS.V_$LOG TO verdandi_monitor;
GRANT SELECT ON SYS.V_$ARCHIVED_LOG TO verdandi_monitor;

-- 주기 스키마 점검을 위한 승인 테이블 REFERENCES 권한 부여
GRANT REFERENCES ON VERDANDIMES.LOT TO verdandi_monitor;
GRANT REFERENCES ON VERDANDIMES.INSPECTION TO verdandi_monitor;
GRANT REFERENCES ON VERDANDIMES.DEFECT TO verdandi_monitor;
```

## 3. 접근 제어와 TLS

- `[설정]` TCPS 리스너와 자동 로그인 지갑(auto-login wallet):
  - 수집기(`verdandi.intake.OracleMain`)는 보안 통신을 위해 TCPS 전용 포트(확인 환경 중계 컨테이너 `verdandi-prot-oracle-tcps` 포트 `127.0.0.1:58241 -> 2484`)를 통해 접속한다.
  - Oracle 리스너는 자동 로그인 지갑(`cwallet.sso`)을 사용하도록 구성된다.
  - `SSL_CLIENT_AUTHENTICATION = FALSE`: 클라이언트 인증서를 요구하지 않는 서버 TLS 방식으로 통신을 암호화한다.
- `[설정]` 수집기 TLS 검증 모드:
  - 수집기의 기본 `ssl_mode`는 `verify_identity`이며, 신뢰 저장소(trust store)를 통해 원천 인증서의 유효성과 신원을 검증한다.
- `[관측]` 컨테이너 재시작 시 TCPS 설정 유실:
  - 해당 Oracle 컨테이너 이미지 환경에서 `listener.ora`와 `sqlnet.ora`는 `oradata/dbconfig` 디렉터리의 실제 파일을 가리키는 심볼릭 링크로 관리되며, 컨테이너 기동 진입점(entrypoint)에서 이를 매번 재연결한다.
  - `sed -i`를 옵션 없이 직접 실행하여 설정을 변경할 경우 심볼릭 링크가 일반 파일로 치환되어, 컨테이너 재시작 시 진입점 스크립트에 의해 해당 파일이 삭제되는 현상이 관측되었다.
  - 따라서 DBA가 해당 환경의 설정을 수정할 때는 반드시 `sed -i --follow-symlinks` 옵션을 사용하거나 심볼릭 링크의 대상을 직접 수정해야 하며, `WALLET_LOCATION` 설정이 파일에 중복 추가되지 않도록 유의해야 한다.
- `[설정]` Go 구성 요소의 일반 리스너 접속:
  - 대사기(`verdandi_reconcile`)와 제어기 감시(`verdandi_monitor`) 등 Go 구성 요소는 확인 환경에서 일반 평문 리스너(`127.0.0.1:58240`)를 통해 접속하였다 (Go 드라이버 `go-ora`의 DSN을 통한 TLS 접속은 후속 항목이다).

## 4. 스냅샷 읽기 예산

- `[검증됨]` 읽기 예산 기반 원천 부하 제어:
  - 초기 스냅샷 및 대사 조회 시 원천 자원 고갈을 방지하기 위해 초당 읽기 행 수를 제한하는 예산 메커니즘을 적용한다.
  - 3개 테이블(총 807,876행) 기준 원천 실행 속도 계측 결과 (`v$sql rows_processed` 기반):
    - `U` (측정 전용 무예산 실행): 최대 40,400 행/초 기록
    - `N` (예산 미설정, `BUDGET_NOT_SET`): 종료 코드 2를 반환하며 수집 세션을 개방하지 않고 즉시 종료
    - `L` (로컬 예산 10,000 행/초): 최대 10,102 행/초 기록 (1.01배 수준으로 준수)
    - `C` (제어기 예산 8,000 행/초): `SOURCE_READ_BUSY` 대기 29.1초 후 최대 8,079 행/초 기록 (1.01배 수준으로 준수, 대기 중 전송 데이터 0 바이트)
    - 원천 10초 최고 속도 순서: U > L > C
- `[검증됨]` 대사기 1회 순회(pass) 특성 및 지연 원인:
  - 총 846,279행에 대해 20,000 행/초 예산을 부여한 대사기 검증에서 1회 전체 순회 소요 시간은 621.3초를 기록하였다 (예산상 최단 소요 시간 42.3초).
  - 이는 분할 단위(5,000행 단위)마다 싱크가 원천의 해당 위치까지 유휴 상태임을 증명(idle proof via quiet)하기 위해 3~5초씩 대기하기 때문이다.
  - `verdandi.intake.OracleMain`의 유휴 증명은 하트비트 오프셋 SCN에 의존하며, 이는 마이닝된 커밋(어느 트랜잭션이든)으로만 전진한다. 쓰기 부하가 멈춘 유휴 원천에서는 다음 커밋까지 수 초가 걸려 대사기 순회가 느려지지만, 읽기 속도는 예산 안에 머문다.
- `[권고]` DBA는 운영 환경에서 대규모 테이블의 초기 수집 및 대사 작업이 수행될 때 원천 데이터베이스의 부하 상황에 맞추어 적절한 행/초 예산을 책정해야 한다.

## 5. redo 보존과 공백

- `[검증됨]` SCN 기반 감시:
  - Oracle에서는 바이트 거리를 쓰지 않으므로 제어기 수집 지표의 `sink_lag_bytes`는 -1이며, 대신 `sink_lag_scn = current SCN - sink SCN`으로 SCN 거리를 보고한다 (실행 중 값 예: 13,656, 4,103).
  - 감시 계정(`verdandi_monitor`)은 1초마다 `V$DATABASE`의 `current_scn`과 삭제되지 않고 유효한(`status = 'A'`) `V$ARCHIVED_LOG` 및 `V$LOG`의 최소 SCN(`MIN first_change#`)을 조회한다.
  - 싱크의 재시작 SCN 위치에 따른 리두 보존 상태(`wal_status`):
    - `reserved`: 재시작 SCN이 보존된 최소 SCN 이상으로 유지되는 정상 상태
    - `lost`: 재시작 SCN이 이미 삭제된 리두 범위 아래로 떨어져 LogMiner 수집이 불가능한 상태
    - `missing`: 재시작 SCN을 파악할 수 없는 상태
- `[권고]` 아카이브 로그 보존 정책:
  - Oracle은 아직 읽지 않은 리더가 있어도 redo를 더 오래 보존하지 않는다. 수집기가 중지된 동안 재시작 SCN 이후의 아카이브 redo가 삭제되면 `wal_status`가 `lost`가 되고, 수집기는 다음 시작 시 `GAP`을 기록한 뒤 새 스냅샷으로 보존 싱크를 재동기화한다 `[검증됨: docs/ORACLE-COLLECTOR-20261113.md redo 단계; 검증 묶음의 cut은 공백이 열려 있는 동안 거부됨(open_gap)]`.
  - DBA는 계획된 최장 수집기 중지 시간보다 길게 아카이브 redo를 보존하고, 이에 맞추어 FRA 용량(확인 환경 `db_recovery_file_dest_size 8 GB`)과 RMAN 삭제 정책을 정할 것을 권고한다.

## 6. DBA 작업 제외 항목

1. 복제 슬롯 및 발행(Publication) 관리 제외: PostgreSQL과 달리 Oracle LogMiner 기반 수집 방식은 데이터베이스 내에 복제 슬롯이나 발행 객체를 만들지 않는다. 수집기의 LogMiner 세션은 수집기가 직접 열고 닫는다.
2. `[검증됨: 인벤토리 실행]` 영구 객체 쓰기 없음: Verdandi의 모든 계정은 원천 데이터베이스의 영구 객체(사용자 테이블, 시퀀스 등)에 대해 DML 및 DDL 쓰기 작업을 수행하지 않았고, Verdandi 계정이 소유한 객체는 0개였다.
   - 단, LogMiner 구동 과정에서 SYS 소유의 세션 전용 전역 임시 테이블인 `SYS.LOGMNR_GT_TAB_INCLUDE$`, `SYS.LOGMNR_GT_USER_INCLUDE$`, `SYS.LOGMNR_GT_XID_INCLUDE$`에 대해 `DBMS_LOGMNR` 내부 재귀 SQL(recursive SQL)에 의한 DELETE 문장 12건이 실행된다 (`TEMPORARY = Y`, `DURATION = SYS$SESSION`). 이는 세션 종료 시 자동으로 소멸하는 세션 전용 임시 데이터이며 영구 객체 변경이 아님을 확인하였다 (`inventory_temp_writes_logminer_only` 검증 통과).
3. `[검증됨: 인벤토리 실행]` 중지 시 동작: 각 구성 요소를 강제 종료(kill)한 뒤 다음 시간 안에 세션과 허가가 해제되었다.
   - 대사기 종료 시: 대사기 세션 소멸까지 0.23초, 원천 읽기 임대(lease) 반환까지 8.98초 소요
   - 수집기 종료 시: 수집기 세션(2개) 소멸까지 0.22초, LogMiner 세션(`v$logmnr_session`) 소멸까지 0.22초 소요
   - 감시 프로세스 종료 시: 감시 세션(1개) 소멸까지 0.22초 소요
   - 종료 후 15초간 감사 추적 결과 잔존 세션 및 실행 작업 0건 확인

## 7. 수집 해제(Decommission) 작업

- 세션 종료 선행 원칙: Oracle 문서상 연결된 사용자에 대한 `DROP USER`는 `ORA-01940`으로 거부되므로(이번 실행에서는 시도하지 않음), 먼저 `v$session`에서 대상 계정의 세션을 조회하여 강제 종료(`ALTER SYSTEM KILL SESSION`)한 후 삭제를 진행한다.
- `[관측]` 강제 종료 시 응답: 확인 환경에서 `ALTER SYSTEM KILL SESSION ... IMMEDIATE` 실행 시 `ORA-00031 (session marked for kill)` 메시지가 반환되었으나 세션은 0.22초 이내에 정상 종료되었다.
- 컨테이너별 삭제 순서: PDB(`FREEPDB1`)에서 로컬 사용자 및 프로파일을 먼저 삭제하고, CDB(`CDB$ROOT`)에서 공통 사용자 및 프로파일을 삭제한다.

```sql
-- 1. 활성 세션 조회
SELECT sid, serial#, username, con_id
FROM v$session
WHERE username IN ('C##VERDANDI_CAPTURE', 'VERDANDI_RECONCILE', 'VERDANDI_MONITOR');

-- 2. 활성 세션 강제 종료 (조회된 sid, serial# 적용)
-- ALTER SYSTEM KILL SESSION '<sid>,<serial#>' IMMEDIATE;

-- 3. PDB(FREEPDB1): 로컬 사용자 및 프로파일 삭제
ALTER SESSION SET CONTAINER = FREEPDB1;
DROP USER verdandi_reconcile CASCADE;
DROP USER verdandi_monitor CASCADE;
DROP PROFILE verdandi_reconcile_p;
DROP PROFILE verdandi_monitor_p;

-- 4. CDB$ROOT: 공통 사용자 및 프로파일 삭제
ALTER SESSION SET CONTAINER = CDB$ROOT;
DROP USER C##VERDANDI_CAPTURE CASCADE;
DROP PROFILE C##VERDANDI_CAPTURE_P;
```

- `[검증됨]` 완전 해제 확인:
  - 각 계정의 세션을 하나씩 연 채로 위 단계를 수행한 후 원천 데이터베이스에 Verdandi 관련 계정, 프로파일, 세션 및 소유 객체가 잔존하지 않음(0건)을 확인하였다.
- `[권고]` ARCHIVELOG 및 supplemental logging 설정 잔류:
  - `ARCHIVELOG` 모드와 데이터베이스·테이블 단위의 supplemental logging 설정은 수집 해제 작업으로 자동 취소되지 않고 원천에 유지된다.
  - 해당 설정을 유지할지 복구할지 여부는 원천 데이터베이스의 타 시스템 영향도와 백업 복구 정책을 감안하여 DBA가 직접 판단하여 결정한다.

## 8. 근거

| 문서 및 출처 | 참조 내용 |
| :--- | :--- |
| `docs/CORE-CHECK-ORACLE-20261113.md` | Oracle 검증 묶음 결과, 인벤토리, 중단 및 철수 |
| `docs/ORACLE-COLLECTOR-20261113.md` | 수집기 설계, 축소한 권한 목록, redo 제거 후 `GAP` 및 재동기화 확인 |
| `docs/ORACLE-COLLECTOR-TLS-20261113.md` | TCPS 리스너, 자동 로그인 지갑, `ssl_mode` 확인 |
| `docs/ORACLE-CUT-BUDGET-20261113.md` | cut 및 예산(U·N·L·C) 확인 |
| `experiments/vslice/mes_env_oracle.py` | 시험 환경 계정·권한, TLS 구성 |
| `experiments/protect/protect_oracle.py` | ARCHIVELOG, FRA, redo 그룹 설정 |
| `docs/SOURCE-DBA-CHECKLIST-MYSQL.md` | MySQL 대응 문서 |
