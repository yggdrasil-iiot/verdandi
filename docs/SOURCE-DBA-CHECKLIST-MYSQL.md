# MySQL 원천 DBA 작업 목록

## 목적 및 수집 원리
수집기(`src/intake-pg verdandi.intake.MySqlMain`, Debezium MySQL connector 3.7.0.Final)는 복제 프로토콜을 통해 binlog에서 커밋된 변경 사항을 수집 계정(`verdandi_capture`)으로 읽는다.
* 수집기당 하나의 Binlog Dump GTID 세션을 유지한다.
* 원천 서버 측에 슬롯 등의 상태를 남기지 않으며, 수집기의 읽기 위치는 자신이 적용한 GTID 집합으로 보존 싱크에 저장된다.
* 원천 데이터베이스에 어떠한 쓰기 작업도 수행하지 않는다.
* 시험 환경 구성: MySQL 8.4.11, 단일 원천(`server_id 1`) 및 GTID가 활성화된 단일 레플리카(`server_id 2`) [설정].
* 수집기는 원천 노드에서만 확인되었으며, 레플리카 노드에서의 읽기는 확인되지 않았다.

## 1. 서버 설정 (재시작 필요)
Verdandi 수집을 위해 원천 서버에 다음 설정이 필요하다:
* 필수 파라미터: `log_bin=ON`, `binlog_format=ROW`, `binlog_row_image=FULL`, `binlog_row_metadata=FULL`, `gtid_mode=ON`, `enforce_gtid_consistency=ON` [설정]. 시험 환경에서는 서버 시작 옵션으로 적용하였다(`experiments/cdc/engine_mysql.py`).
* 시험 환경에서는 `sync_binlog=1` 설정 또한 적용하였다 [설정].
* 수집기는 복제 클라이언트로 등록할 때 `server_id 5401`을 사용한다(`src/intake-pg/mes-mysql.properties`의 `server_id` 키). 이 값은 원천의 레플리카 및 binlog 리더들 사이에서 유일해야 하며, 사용할 값은 DBA가 지정한다.

## 2. 계정 생성
시험 환경(`experiments/vslice/mes_env_mysql.py`)을 기준으로 하며, 2026-11-13 인벤토리 실행(`docs/CORE-CHECK-MYSQL-20261113.md`)을 통해 확인되었다 [검증됨].

* `verdandi_capture` (수집 계정): `REPLICATION SLAVE`, `REPLICATION CLIENT` 권한 및 승인 테이블과 감사 테이블에 대한 `SELECT` 권한을 부여한다. 연결 제한은 `MAX_USER_CONNECTIONS 4`로 설정한다.
* `verdandi_monitor` (감시 계정): 제어기의 수집 지표를 확인하기 위한 계정이다. 별도 권한 없이도 `@@GLOBAL.gtid_executed` 및 `GTID_SUBSET(@@GLOBAL.gtid_purged, <재개 집합>)`을 읽을 수 있다. 주기 스키마 점검을 위해 승인된 각 테이블에 대해 `REFERENCES` 권한을 부여한다. 테이블 권한이 있으면 `information_schema`에 테이블 정보가 노출되어 `schema-approve`와 동일한 관측 문장이 변경 없이 동작한다. `REFERENCES`는 `SELECT`를 허용하지 않으므로 계정은 테이블 행을 읽지 않으며, 계정에 `CREATE` 권한이 없어 외래 키를 만들 수도 없다. DBA는 제어기에 `VERDANDI_SCHEMA_CATALOG`를 설정하기 전에 이 `REFERENCES` 권한을 부여해야 하며, 새로 승인되는 테이블마다 수집 계정의 `SELECT`와 동일한 단계에서 권한을 부여해야 한다. 권한이 부여되지 않았거나 취소되어 감시 계정이 테이블을 볼 수 없으면 `table_missing`으로 읽혀 해당 테이블이 fence되며, 권한을 다시 부여하더라도 다음 `schema-approve`가 실행되어 새 승인이 기록될 때까지 fence가 유지되어 cut이 새 복사본 제공을 거부한다(변경되지 않은 스키마를 다시 승인하면 fence가 해제됨) [검증됨: docs/ENGINE-SCHEMA-CHECK-20261114.md]. 연결 제한은 `MAX_USER_CONNECTIONS 1`로 설정한다. 이 계정은 기본 데이터베이스를 지정하지 않고 연결해야 한다. 계정에 기본 데이터베이스 선택 권한이 없으므로 데이터베이스를 지정하면 MySQL이 연결을 거부한다 [관측: 첫 복구 실행에서 감시 계정이 `verdandimes` 데이터베이스를 지정하여 접속을 시도했으나 모든 연결이 거부되었고, 이로 인해 제어기가 원천을 다운 상태로 판단함].
* `verdandi_reconcile` (대사 계정): 대사기가 사용하는 계정이다. 승인 테이블에 대해서만 `SELECT` 권한을 부여하며(감사 테이블 제외), 연결 제한은 `MAX_USER_CONNECTIONS 1`로 설정한다. `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY` 트랜잭션을 사용하여 읽기를 수행한다(인벤토리 실행에서 170회 수행) [검증됨].
* 모든 계정에 `CREATE TEMPORARY TABLES` 권한을 부여하지 않으므로 MySQL은 이들 계정에 임시 테이블을 생성하지 않는다.
* 2026-11-13 인벤토리 실행 결과 [검증됨]: 세 계정의 실행 SQL 문에는 어떠한 쓰기 문도 포함되지 않았다. 읽은 테이블은 승인 테이블뿐이었으며(감시 계정은 테이블을 읽지 않음), `verdandi_capture`에 의한 1개의 Binlog Dump GTID 세션만 확인되었다. 세 계정이 정의한 루틴, 뷰, 트리거, 이벤트는 존재하지 않았다.

아래 SQL 문을 원천 데이터베이스에 적용한다 (테이블 이름은 시험 환경 기준이며, 실제 운영 시 승인 테이블 목록으로 대체한다):

```sql
CREATE USER 'verdandi_capture'@'<Verdandi 호스트>' IDENTIFIED BY '<비밀번호>' WITH MAX_USER_CONNECTIONS 4;
CREATE USER 'verdandi_monitor'@'<Verdandi 호스트>' IDENTIFIED BY '<비밀번호>' WITH MAX_USER_CONNECTIONS 1;
CREATE USER 'verdandi_reconcile'@'<Verdandi 호스트>' IDENTIFIED BY '<비밀번호>' WITH MAX_USER_CONNECTIONS 1;
GRANT REPLICATION SLAVE, REPLICATION CLIENT ON *.* TO 'verdandi_capture'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.lot TO 'verdandi_capture'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.inspection TO 'verdandi_capture'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.defect TO 'verdandi_capture'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.mes_audit TO 'verdandi_capture'@'<Verdandi 호스트>';  -- 감사 테이블(확인용)
GRANT SELECT ON verdandimes.lot TO 'verdandi_reconcile'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.inspection TO 'verdandi_reconcile'@'<Verdandi 호스트>';
GRANT SELECT ON verdandimes.defect TO 'verdandi_reconcile'@'<Verdandi 호스트>';
-- verdandi_monitor: 주기 스키마 점검을 위한 승인 테이블 REFERENCES 권한(SELECT 없음)
GRANT REFERENCES ON verdandimes.lot TO 'verdandi_monitor'@'<Verdandi 호스트>';
GRANT REFERENCES ON verdandimes.inspection TO 'verdandi_monitor'@'<Verdandi 호스트>';
GRANT REFERENCES ON verdandimes.defect TO 'verdandi_monitor'@'<Verdandi 호스트>';
```

## 3. 접근 제어와 TLS
* 시험 환경에서는 호스트를 `'%'`로 지정하여 계정을 생성하였다 [설정]. 보안을 위해 호스트 부분을 실제 `<Verdandi 호스트>`로 제한하는 것을 권고한다 [권고].
* 수집기의 원천 연결은 기본적으로 TLS를 사용한다. 기본 설정은 `ssl_mode required`이며, 트러스트 스토어가 구성된 경우 `verify_ca` 및 `verify_identity`를 지원한다(`preferred` 및 `disabled`는 로컬 컨테이너 전용 명시적 선택으로만 허용). 또한 `allow_public_key_retrieval`의 기본값은 `false`이다(`src/intake-pg MySqlMain`, `docs/MYSQL-COLLECTOR-20261113.md`).
* 원천 서버는 TLS 연결을 허용해야 한다. 시험 환경의 MySQL 8.4 컨테이너는 자체 서명 인증서를 갖추고 있으며, `required` 모드는 이를 허용한다 [설정].
* Go 언어로 작성된 구성 요소(대사기, 제어기 감시 기능)는 운영자가 제공하는 DSN 설정을 따르며, `go-sql-driver`의 `tls` 파라미터를 통해 TLS를 구성한다.

## 4. 기본 키 사전 점검
* 대사기는 단일 열 기본 키를 기준으로 테이블을 비교한다. PRIMARY KEY가 없거나 복합 기본 키를 가진 테이블은 `reconcile_unsupported_key` 이벤트를 남기고 대사 대상에서 건너뛴다(`src/cdc/reconcile_mysql.go`). 지원되지 않는 데이터 타입의 키 열을 가진 테이블도 건너뛴다.
* 다음 SQL 문으로 기본 키가 없는 후보 테이블을 사전에 확인하며, 질의 결과는 0행이어야 한다:

```sql
SELECT t.TABLE_SCHEMA, t.TABLE_NAME FROM information_schema.TABLES t
WHERE t.TABLE_SCHEMA = 'verdandimes' AND t.TABLE_NAME IN ('lot', 'inspection', 'defect')
  AND NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS c
                  WHERE c.TABLE_SCHEMA = t.TABLE_SCHEMA AND c.TABLE_NAME = t.TABLE_NAME AND c.CONSTRAINT_TYPE = 'PRIMARY KEY');
```

* PostgreSQL과 달리 MySQL에서는 기본 키가 누락되어도 원천의 UPDATE나 DELETE 실행이 실패하지 않는다(MySQL에는 replica identity 개념이 없음). 기본 키 부재에 따른 영향은 전적으로 Verdandi 측에만 한정된다.

## 5. 스냅샷 읽기 예산
* 초기 동기화 및 공백(GAP) 발생 후 재동기화 시 `snapshot.locking.mode none`으로 동작한다(수집 계정에 `RELOAD` 권한이 없으므로 테이블 락을 획득하지 않음).
* 읽기 속도는 원천 읽기 예산(`source_read_rate`, `mes-mysql.properties` 기준 초당 20,000행)에 의해 조절되며 [설정], 제어기의 허가를 통해 이 속도를 추가로 낮출 수 있다.
* 2026-11-13 예산 확인 결과 [검증됨: experiments/vslice/results/v2-budget-mysql.json]:
  * 예산이 설정되지 않으면 원천 연결이 수립되기 전에 시작이 거부된다(`BUDGET_NOT_SET`).
  * 로컬 예산을 초당 10,000행으로 설정했을 때 10초 원천 피크 속도는 초당 10,541행이었다.
  * 제어기에서 초당 8,000행으로 허가했을 때 10초 원천 피크 속도는 초당 8,503행이었다.
  * 예산 없이(측정용 설정) 실행했을 때 10초 원천 피크 속도는 초당 39,452행이었다.
* 대사기 또한 제어기의 허가에 따라 읽기를 수행한다. 2026-11-13 인벤토리 실행에서 대사기는 초당 20,000행의 허가를 받았으며, 835,106행에 대한 전체 1회 순회에 88.6초가 소요되었다 [검증됨].

## 6. binlog 보존과 공백
* MySQL은 아직 읽지 않은 리더가 있어도 binlog를 더 오래 보존하지 않는다. 수집기의 읽기 완료 여부와 무관하게 `binlog_expire_logs_seconds`(시험 환경: 2592000, 30일) 만료 또는 `PURGE BINARY LOGS` 실행 시 파일이 삭제된다.
* 수집기가 중지된 동안 필요한 binlog가 삭제되면, 다음 시작 시 공백(GAP)을 기록하고 원천에 더 이상 존재하지 않는 행을 삭제 표기(tombstone)하는 새 스냅샷을 생성하여 보존 싱크를 재구축한다 [검증됨: docs/MYSQL-COLLECTOR-20261113.md purge 단계; 검증 묶음의 cut은 공백(GAP)이 열려 있는 동안 거부됨(`open_gap`)].
* DBA는 계획된 최장 수집기 중지 시간보다 길게 binlog 보존 기간을 유지할 것을 권고한다 [권고]. 제어기는 이 상태를 `wal_status` 지표(`reserved` 또는 `lost`)로 보고한다(`src/capture_metrics_mysql.go`).

## 7. DBA 작업 제외 항목
1. 복제 슬롯이나 발행(publication)의 생성 및 삭제 작업이 필요 없다. MySQL에는 해당 개념이 없으며, 수집기의 binlog 세션은 수집기가 직접 열고 닫는다.
2. Verdandi는 원천에 쓰기 작업을 일체 수행하지 않는다 [검증됨: 인벤토리 실행].
3. 중지 시 동작 특성 [검증됨: 인벤토리 실행]: 강제 종료(kill) 후 대사기의 세션은 0.21초 만에 종료되었고 원천 읽기 허가는 9.5초 만에 해제되었다. 제어기의 감시 세션은 0.19초 만에 종료되었으며, 수집기의 세션들은 14.7초 만에 종료되었다. 수집기는 덤프 스레드가 수집기 연결 종료를 신속히 인지하도록 수 초 간격(`connect.keep.alive.interval.ms 5000`)으로 서버에 binlog 하트비트를 요청한다. 이 설정이 없었을 때는 강제 종료된 수집기의 Binlog Dump GTID 스레드가 새로운 binlog 이벤트가 없을 때 원천에 80초 이상 잔류하는 현상이 발생했다 [관측].

## 8. 수집 해제(Decommission) 작업
2026-11-13 인벤토리 실행을 통해 작업 절차가 확인되었다 [검증됨].

```sql
DROP USER 'verdandi_capture'@'<Verdandi 호스트>', 'verdandi_monitor'@'<Verdandi 호스트>', 'verdandi_reconcile'@'<Verdandi 호스트>';
-- 남은 세션 확인 후 종료
SELECT id, user, command FROM information_schema.PROCESSLIST
WHERE user IN ('verdandi_capture', 'verdandi_monitor', 'verdandi_reconcile');
KILL <id>;
```

* `DROP USER` 명령은 대상 계정의 열려 있는 활성 세션을 즉시 종료하지 않는다. 확인 과정에서 각 계정의 세션을 유지한 채 `DROP USER`를 실행했을 때 명령은 성공했으나 세 세션이 그대로 유지되었다. 이후 `KILL` 명령으로 세션을 종료하였으며, 종료 후 원천에는 해당 계정, 세션 또는 계정에 의해 정의된 객체가 전혀 남지 않았다 [검증됨].
* 레플리카는 복제를 통해 계정 변경 사항을 전달받는다 [설정: 시험 환경에서는 원천에서만 계정을 생성함]. 이번 실행에서 `DROP USER`가 레플리카까지 전달되었는지는 확인하지 않았다.
* Verdandi를 위해 변경된 원천의 binlog 및 GTID 설정은 그대로 유지된다. 이를 복구할지 여부는 DBA가 결정한다(`gtid_mode` 변경 시에는 문서화된 단계별 절차를 따라야 함).

## 9. 근거
| 문서 및 출처 | 참조 내용 |
| :--- | :--- |
| docs/CORE-CHECK-MYSQL-20261113.md | 검증 묶음 결과, 인벤토리, 중지 및 수집 해제 |
| docs/MYSQL-COLLECTOR-20261113.md | 수집기 설계, 공백(GAP) 및 재동기화 확인, TLS |
| experiments/vslice/mes_env_mysql.py | 시험 환경 계정 및 권한 설정 |
| experiments/cdc/engine_mysql.py | 시험 환경 서버 옵션 설정 |
| docs/ENGINE-ENVIRONMENT-NOTES.md §3 | MySQL 관측 사항 |
| docs/SOURCE-DBA-CHECKLIST-PG.md | PostgreSQL 대응 문서 |
