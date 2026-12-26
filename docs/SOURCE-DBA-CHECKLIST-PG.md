# PostgreSQL 원천 DBA 작업 목록

## 목적 및 수집 원리

Verdandi는 논리적 복제 슬롯을 통해 논리적 디코딩(pgoutput) 방식으로 PostgreSQL 원천의 커밋된 변경 내역을 읽는다. 수집 계정은 원천의 설정, 계정, 테이블을 직접 변경할 수 없다. 최소 권한 시험 S6에서 publication 생성, publication 확장, REPLICA IDENTITY 변경, 테이블 삭제, 설정 리로드 및 자체 롤 변경 시도가 모두 거부되었다 [검증됨]. 따라서 본 문서에 명시된 작업은 원천 DBA가 직접 수행해야 한다.

시험 환경은 PostgreSQL 16.15 버전이며, 1대의 프라이머리와 1대의 물리 스탠바이로 구성되었다 [설정]. 수집 방식은 원천 환경에 따라 L3 또는 L2 수준으로 구분한다.

| 수집 수준 | 수집 대상 노드 | 프라이머리 수집 연결 | 요구 버전 | 구분 |
| :--- | :--- | :--- | :--- | :--- |
| L3 | 스탠바이의 논리적 복제 슬롯 | 없음 | PostgreSQL 16 이상 | 옵션 (전제 조건 충족 시) |
| L2 | 프라이머리의 논리적 복제 슬롯 | 있음 | PostgreSQL 10 이상 | 기본 |

모든 현장은 기본 경로인 L2에서 동작해야 하며, 스탠바이 읽기(수집기의 L3 수집 및 대사기의 스탠바이 읽기)는 `docs/STANDBY-OPTION-20261111.md` §3의 수치 전제 조건을 충족하는 원천 환경에서만 활성화하는 Verdandi 옵션이다.

## 1. 인스턴스 재기동 필요 파라미터 (프라이머리)

다음 파라미터는 postmaster 파라미터이므로 값을 변경하려면 원천 인스턴스를 재기동해야 한다. 따라서 작업 창 확보가 필요하며, 전체 설치 일정에 가장 큰 영향을 미치는 항목이다.

1. `wal_level = logical`
2. `max_wal_senders`
3. `max_replication_slots`

시험 환경 설정값은 `wal_level=logical`, `max_wal_senders=10`, `max_replication_slots=10`이다 [설정].
L3 수집 방식에서는 스탠바이 노드 역시 `wal_level = logical` 설정이 필수적이다 (시험 환경에서는 두 노드 모두 동일하게 설정함 [설정]).

## 2. 리로드 적용 파라미터 (프라이머리 및 스탠바이)

`max_slot_wal_keep_size` 파라미터는 프라이머리와 스탠바이 양쪽 노드 모두에서 유한한 값으로 설정되어야 한다. 이 값은 복제 슬롯이 보관할 수 있는 WAL 용량을 제한하므로, 수집기가 중단되었을 때 원천 디스크가 가득 차는 장애를 방지한다. 시험 환경 설정값은 256MB이다 [설정]. 무제한을 의미하는 `-1`은 절대로 허용되지 않는다.

스탠바이 노드는 자체적인 설정값을 가져야 하며, 스탠바이의 논리적 복제 슬롯 무효화는 스탠바이의 restartpoint 시점에 반영된다 [검증됨]. 허용 용량을 초과한 복제 슬롯은 무효화되며, 수집기는 GAP을 기록하고 스냅샷을 통해 재동기화를 수행한다 [검증됨].

해당 파라미터가 서비스나 컨테이너의 `-c` 명령행 옵션으로 지정된 경우, `ALTER SYSTEM`을 실행해도 반영되지 않는다 (`pg_settings.source` 컬럼이 `command line`으로 유지됨) [검증됨]. 다음 SQL 문장으로 실제 적용 값을 반드시 확인해야 한다.

```sql
SELECT name, setting, source FROM pg_settings
WHERE name IN ('wal_level', 'max_wal_senders', 'max_replication_slots', 'max_slot_wal_keep_size', 'hot_standby', 'hot_standby_feedback');
```

## 3. 스탠바이 수집(L3) 관련 점검 사항

스탠바이 수집 환경에서는 `hot_standby = on` 설정이 요구된다. 스탠바이 옵션에서 `hot_standby_feedback`은 `on` 설정이 전제 조건이다. PostgreSQL 16 문서 §49.2.2에 따르면 스탠바이의 논리적 디코딩을 위해 해당 파라미터를 스탠바이에서 설정해야 하며, 기본값은 `off`다 [문서 확인]. 해당 설정을 `on`으로 지정하면 스탠바이의 장기 조회가 프라이머리의 vacuum을 지연시킬 수 있다 [문서 확인]. `on` 설정은 vacuum 정리에 의한 충돌만 방지하며, DDL을 포함한 프라이머리의 `AccessExclusive` 락으로 인한 충돌은 여전히 스탠바이 조회를 취소시킨다 [문서 확인]. 대사기는 취소된 청크만 재시도한다 (`docs/RECONCILIATION-DESIGN-20261030.md` §6). 시험 환경의 스탠바이에서는 `on`으로 설정하였다 [설정].

스탠바이 옵션의 다른 전제 조건:
- 프라이머리와 스탠바이 사이에 물리 복제 슬롯이 필요하다. PostgreSQL 16 문서에서는 강력히 권장하며 [문서 확인], Verdandi에서는 필수로 요구한다 [제안값].
- 스탠바이의 `max_connections`, `max_prepared_transactions`, `max_locks_per_transaction`, `max_wal_senders`, `max_worker_processes` 설정값은 프라이머리 이상이어야 한다 (그렇지 않으면 스탠바이가 복구를 멈춘다) [문서 확인].
- 16.15부터 `output_plugin_libraries`에 `pgoutput`이 포함되어야 한다 (기본값에 포함된다) [문서 확인].
- `UNLOGGED` 테이블은 내용이 스탠바이로 복제되지 않으므로 스탠바이에서 대사하지 않는다 [문서 확인].
- 재생 지연시간 임계치를 충족해야 한다 [제안값].

(상세: `docs/STANDBY-OPTION-20261111.md` §3)

스탠바이에서 논리적 복제 슬롯을 생성하는 작업은 프라이머리가 트랜잭션 실행 기록(running-xacts)을 작성할 때까지 대기한다. 쓰기 작업이 없는 유휴 프라이머리 환경에서 수동 복제 슬롯 생성은 60초 이내에 완료되지 못했으나, 프라이머리에서 `SELECT pg_log_standby_snapshot()`을 실행한 직후에는 3.6초 만에 완료되었다 [관측]. 프라이머리가 오직 WAL 활동이 발생할 때만 이 기록을 작성한다는 규칙은 확정되지 않았다 [근거 필요].

시험 환경에서 `pg_log_standby_snapshot()` 함수는 수집 계정이나 PUBLIC 역할로 실행할 수 없었으며, 기본적으로 슈퍼유저만 실행할 수 있다 [관측]. 시험 하네스 환경에서는 스탠바이 수집기가 시작되는 동안 프라이머리에서 슈퍼유저 계정으로 2초마다 해당 함수를 호출하도록 구성하였다 [설정]. 따라서 스탠바이에서 수집기가 처음 기동될 때 프라이머리가 유휴 상태일 가능성이 있다면, 원천 DBA가 프라이머리에서 해당 함수를 1회 직접 실행(1건의 WAL 레코드 기록)하거나 프라이머리에 다음 쓰기 작업이 발생할 때까지 대기해야 한다.

## 4. 수집, 감시, 대사 계정 생성

프라이머리에서 세 개의 로그인 롤을 생성한다. 스탠바이는 복제를 통해 해당 롤을 전달받는다 [검증됨].

1. `verdandi_capture` (수집 계정): LOGIN 및 REPLICATION 권한을 부여하고 SUPERUSER, CREATEDB, CREATEROLE, BYPASSRLS 권한은 부여하지 않는다. 연결 제한은 4개로 지정하고, 승인된 테이블 목록에 대해서만 SELECT 권한을 부여한다.
2. `verdandi_monitor` (감시 계정, Governor의 수집 지표 측정용): LOGIN 권한만 부여하고 REPLICATION 및 테이블 권한은 부여하지 않는다. 연결 제한은 2개로 지정하고 `statement_timeout`은 2초로 설정한다.
3. `verdandi_reconcile` (대사 계정, 대사기의 원천 읽기용): LOGIN 권한만 부여하고 REPLICATION, SUPERUSER, CREATEDB, CREATEROLE, BYPASSRLS 권한은 부여하지 않는다. 연결 제한은 1개로 지정하고, 승인 테이블(감사 테이블 제외)에 대해서만 SELECT 권한을 부여한다. [관측] 시험 환경의 프라이머리와 스탠바이 양쪽 노드에서 새 계정으로 실측한 결과, `REPEATABLE READ READ ONLY` 트랜잭션에서 승인된 컬럼을 읽고 `pg_current_snapshot()`, `pg_current_wal_insert_lsn()`(프라이머리) 또는 `pg_last_wal_replay_lsn()`/`pg_last_wal_receive_lsn()`(스탠바이)을 호출하는 데 추가 권한은 필요하지 않다.
4. 대상 테이블 외의 다른 테이블 권한을 회수하고, 대상 데이터베이스에 대한 PUBLIC의 TEMPORARY 권한을 회수한다.

스키마 승인 스냅샷 이후 싱크 커서가 스냅샷 직후 읽은 LSN에 도달할 때까지 시점 고정 사본 생성이 거부되므로, 커밋이 없는 원천에서 수집기는 1초 하트비트마다 자신의 walsender가 `pg_stat_replication`에 보고하는 `write_lsn`과 `reply_time`을 확인한다. 그러나 `pg_read_all_stats` 권한이 없으면 자신의 walsender 행이더라도 해당 컬럼이 NULL로 조회된다 [관측]. 과거(대장 I-36)에는 수집 계정 `verdandi_capture`에 `pg_read_all_stats`를 직접 부여하도록 원천 소유자에게 맡겼으나, 이는 다른 계정의 `pg_stat_activity.query`를 비롯한 모든 세션의 통계와 실행 문장까지 열람할 수 있는 과도한 권한을 허용하는 문제가 있었다. 현재 계정 SQL은 REPLICATION, SUPERUSER, CREATEDB, CREATEROLE, BYPASSRLS 권한이 없는 NOLOGIN 롤 `verdandi_ops_owner`를 생성하여 `pg_read_all_stats`를 부여하고, 스키마 `verdandi_ops`와 SECURITY DEFINER 함수 `verdandi_ops.walsender_reply(name)`의 소유권을 할당한다. 이 함수는 고정된 `search_path`를 사용하고 PUBLIC의 EXECUTE 권한을 회수하며, 호출 계정 소유(`r.usename = session_user`)이자 지정된 슬롯을 담당하는 walsender의 `write_lsn` 및 `reply_time`만 반환하며, 이 설정 전체가 한 트랜잭션으로 실행된다. 수집 계정은 해당 스키마에 대한 USAGE와 함수에 대한 EXECUTE 권한만 부여받고 `pg_read_all_stats` 멤버에서는 제외된다. 수집기는 확인용 연결마다 `to_regprocedure`로 함수의 존재 여부를 확인하여 `via`를 `function` 또는 `pg_stat_replication`으로 기록하는 `walsender_reply_source` 이벤트를 발생시키며, 함수가 없을 때만 기존처럼 `pg_stat_replication`을 직접 조회하므로 이 단계는 필수가 아닌 선택으로 유지되어 수집 작업이 중단되지 않고 유휴 원천의 시점 고정 사본 생성 거부만 다음 커밋까지 유지된다. 실험실에서 수집 계정으로 진행한 리허설 8 결과, `pg_read_all_stats` 멤버십이 f이고 다른 세션의 실행 문장 열람이 0행이며 스키마 `verdandi_ops`에 대한 CREATE가 거부된 상태에서, `pg_stat_replication`을 직접 읽으면 같은 행의 두 컬럼이 NULL이었지만 함수는 자신의 walsender 값을 반환했고, 수집기는 `walsender_reply_source via=function`을 보고한 뒤 함수를 통해 유휴 대기를 해소했다 [관측].

권한을 부여한 시험 환경에서는 원천에 커밋이 없는 상태에서 수집기가 승인 반영 직후 대기를 해소했고, 첫 시점 고정 사본 생성 시도가 거부 없이 완료되었다(프라이머리, 스탠바이 각 1회) [검증됨].

[관측] 시험 환경에서 운영자의 재수집 요청으로 시작된 blocking 스냅샷이 끝나는 시점에, 대사기가 수집 계정(`verdandi_capture`)으로 세션 하나를 유지한 상태에서 수집기가 세션 하나를 추가로 열자 수집기가 `FATAL: too many connections for role "verdandi_capture"` 오류로 비정상 종료되었다. 당시 수집기의 세션은 복제 연결, Debezium 일반 연결, blocking 스냅샷 연결, 원천 WAL 위치를 읽는 단기 연결로 구성되어 있었다. 이에 따라 수집기의 세션 예산을 온전히 유지하도록, 대사기에 자체 대사 계정인 `verdandi_reconcile`을 부여하기로 결정했다(소유자, 2026-10-30). 대사기는 방금 종료된 대사기 세션이 일시적으로 연결 제한에 산정될 수 있으므로 거부된 연결을 재시도한다.

```sql
CREATE ROLE verdandi_capture LOGIN REPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT 4 PASSWORD '<비밀번호>';
CREATE ROLE verdandi_monitor LOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT 2 PASSWORD '<비밀번호>';
ALTER ROLE verdandi_monitor SET statement_timeout = '2s';
CREATE ROLE verdandi_reconcile LOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
  CONNECTION LIMIT 1 PASSWORD '<비밀번호>';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM verdandi_capture, verdandi_monitor, verdandi_reconcile;
GRANT SELECT ON <승인 테이블 목록> TO verdandi_capture;
GRANT SELECT ON <승인 테이블 목록> TO verdandi_reconcile;
-- 선택: 유휴 원천 판정(수집 계정 자신의 walsender write_lsn·reply_time만, pg_read_all_stats 없이)
BEGIN;
CREATE ROLE verdandi_ops_owner NOLOGIN NOREPLICATION NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS INHERIT;
GRANT pg_read_all_stats TO verdandi_ops_owner;
CREATE SCHEMA verdandi_ops AUTHORIZATION verdandi_ops_owner;
REVOKE ALL ON SCHEMA verdandi_ops FROM PUBLIC;
CREATE FUNCTION verdandi_ops.walsender_reply(slot name) RETURNS TABLE (write_lsn pg_lsn, reply_time timestamptz)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
  AS $f$ SELECT r.write_lsn, r.reply_time FROM pg_catalog.pg_replication_slots s
         JOIN pg_catalog.pg_stat_replication r ON r.pid = s.active_pid
         WHERE s.slot_name = slot AND r.usename = session_user $f$;
ALTER FUNCTION verdandi_ops.walsender_reply(name) OWNER TO verdandi_ops_owner;
REVOKE ALL ON FUNCTION verdandi_ops.walsender_reply(name) FROM PUBLIC;
GRANT USAGE ON SCHEMA verdandi_ops TO verdandi_capture;
GRANT EXECUTE ON FUNCTION verdandi_ops.walsender_reply(name) TO verdandi_capture;
REVOKE pg_read_all_stats FROM verdandi_capture;  -- 이전 설치에서 부여한 경우
COMMIT;
REVOKE TEMPORARY ON DATABASE <대상 DB> FROM PUBLIC;
```

## 5. pg_hba.conf 접근 제어 설정

`pg_hba.conf` 파일은 상단에 먼저 일치하는 규칙이 우선 적용되므로, 다음 설정 문장을 기존 규칙보다 앞선 위치에 배치해야 한다 [검증됨]. 설정을 수정한 후에는 리로드를 수행한다.

접근 제어 정책은 대상 데이터베이스에 대한 수집기의 scram-sha-256 TCP 세션만 허용하고, 로컬 소켓, 타 데이터베이스 접근 및 물리적 복제(base backup) 요청을 차단한다 [검증됨]. 수집기의 논리적 복제 연결은 데이터베이스 레벨 연결(`replication=database`)이므로 `host <대상 DB>` 설정 문장으로 포괄된다 [검증됨].

```
local all verdandi_capture reject
local all verdandi_monitor reject
local all verdandi_reconcile reject
local replication verdandi_capture reject
host replication verdandi_capture all reject
host replication verdandi_monitor all reject
host replication verdandi_reconcile all reject
host <대상 DB> verdandi_capture <수집기 주소> scram-sha-256
host <대상 DB> verdandi_monitor <수집기 주소> scram-sha-256
host <대상 DB> verdandi_reconcile <수집기 주소> scram-sha-256
host all verdandi_capture all reject
host all verdandi_monitor all reject
host all verdandi_reconcile all reject
```
(시험 환경에서는 주소 항목에 `all`을 지정하여 검증하였으며 [설정], 실제 공장 환경에서는 수집기 호스트의 주소를 지정한다.)

## 6. Publication 생성

테이블 소유자 또는 슈퍼유저가 승인된 대상 테이블 목록을 지정하여 publication을 생성한다. 수집기는 publication을 직접 생성하지 않으며 (Debezium `publication.autocreate.mode=disabled` [설정]), 임의로 대상을 확장할 수도 없다 [검증됨]. 이후 수집 대상 테이블을 추가하는 작업 역시 소유자가 수행해야 한다.

```sql
CREATE PUBLICATION verdandi_pub FOR TABLE <승인 테이블 목록>;
```

## 7. 기본 키 및 REPLICA IDENTITY 사전 점검

본 점검은 publication 생성(6단계) 이전에 반드시 완료해야 하는 최고 위험 항목이다. 기본 키 또는 REPLICA IDENTITY가 설정되지 않은 테이블이 UPDATE 및 DELETE 이벤트를 발행하는 publication에 포함되면, 원천 데이터베이스에서 해당 테이블에 대한 모든 UPDATE 및 DELETE 트랜잭션이 `cannot update table "nopk" because it does not have a replica identity and publishes updates.` 오류와 함께 실패한다 (INSERT 트랜잭션은 정상 동작함) [검증됨].

이러한 수집 설정 오류는 공장 업무를 중단시킬 수 있으므로 후보 테이블을 사전에 철저히 검증해야 한다. 다음 SQL 문장은 오류를 유발할 대상 테이블을 조회하며, 실행 결과는 반드시 빈 결과(0건)여야 한다.

```sql
SELECT t AS tbl FROM unnest(ARRAY['public.lot', 'public.inspection']) t
WHERE NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = t::regclass AND i.indisprimary)
  AND (SELECT relreplident FROM pg_class WHERE oid = t::regclass) IN ('d', 'n');
```
(배열 내부의 테이블 목록은 실제 후보 목록으로 변경하여 실행한다. 조회 결과에 나타난 테이블은 해당 테이블 소유자가 기본 키를 추가하거나 `REPLICA IDENTITY USING INDEX` 또는 `REPLICA IDENTITY FULL`을 설정해야 한다.)

## 7.1 스냅샷 읽기 예산과 트랜잭션 지속 시간
- 수집기의 초기 동기화, 재동기화 및 승인 변경 스냅샷은 원천 프라이머리에서 단일 트랜잭션으로 실행되며, `VERDANDI_SOURCE_BUDGET` 또는 `source_read_rate` 예산에 맞춰 읽기 속도가 제한된다.
- 예산 제어는 원천 I/O 급증을 방지하지만 행 수에 비례하여 트랜잭션 지속 시간을 늘리며(예: 124만 행 기준 10,000 행/초에서 약 163초 소요), 트랜잭션이 활성 상태인 동안 원천의 `vacuum`은 해당 트랜잭션의 `xmin` 이전 불용 행만 정리할 수 있다.
- 짧은 트랜잭션으로 나누는 증분 스냅샷 방식은 원천에 신호 테이블 쓰기 권한을 요구하므로, 수집기 계정의 읽기 전용 최소 권한 원칙을 준수하기 위해 단일 트랜잭션 방식을 유지한다.
- 스냅샷 중 허가가 거부되면 `VERDANDI_SNAPSHOT_HOLD_S`(기본값 60초) 동안 대기한 뒤 종료 코드 75로 트랜잭션을 정리하고 재시작하므로, 원천 DBA는 테이블 팽창 허용치와 vacuum 일정에 맞춰 예산 속도를 검토해야 한다.
- 원천 대량 변경 작업과 초기 동기화 일정이 겹치는 경우, 대사기 및 수집기 실행 계획을 사전에 확인하여 장기 트랜잭션으로 인한 원천 영향을 최소화해야 한다.

## 8. DBA 작업 제외 항목

다음 항목은 수집기 및 Verdandi 내부 로직에 의해 자동으로 처리되므로 원천 DBA가 수행하지 않는다.

1. **논리적 복제 슬롯 생성 및 정리**: 논리적 복제 슬롯은 REPLICATION 속성을 보유한 수집 계정이 직접 생성한다. 또한 싱크 손실 등으로 인해 수집기가 재기동될 때 고아 복제 슬롯을 자체적으로 삭제하고 재동기화를 수행한다 [검증됨].
2. **기존 승인 테이블의 스키마 변경 관리**: 승인된 테이블의 컬럼 추가 등 스키마 변경은 Verdandi 내부의 스키마 승인 및 승인 버전 관리 체계를 통해 처리된다. publication에 신규 테이블을 추가하는 경우가 아니라면 DBA가 원천에서 별도 조치를 취할 필요가 없다.
3. **원천 데이터 쓰기 작업**: 수집기는 원천 데이터베이스에 어떠한 쓰기 작업도 수행하지 않는다. 최소 권한 시험 S6에서 수집 계정이 실행한 문장에는 INSERT, UPDATE, DELETE, DDL이 전혀 포함되지 않았으며, 복제 명령 역시 pgoutput과 지정된 publication만 사용하였다 [검증됨].

## 9. 수집 해제(Decommission) 작업
수집기를 영구히 해제할 때는 수집기가 사용하던 복제 슬롯, 퍼블리케이션, 3개 계정 및 프라이머리와 스탠바이 노드의 `pg_hba.conf` 설정을 모두 삭제하고 구성을 다시 적재(reload)해야 한다. 미사용 복제 슬롯이 잔류할 경우 `max_slot_wal_keep_size` 한도까지 WAL을 계속 보존하다가 무효화된다. 복제 슬롯을 누가 삭제할 것인지(수집기 또는 원천 DBA)는 설치 전에 원천 소유자와 합의한다.

```sql
SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = '<복제 슬롯 이름>';
DROP PUBLICATION verdandi_pub;
DROP OWNED BY verdandi_capture, verdandi_monitor, verdandi_reconcile;  -- 대상 DB에서: 테이블 권한 회수
DROP ROLE verdandi_capture, verdandi_monitor, verdandi_reconcile;
-- 대상 DB에서: 선택 단계(스키마 verdandi_ops와 함수)를 적용한 경우에만 지운다
DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'verdandi_ops_owner') THEN
  EXECUTE 'DROP OWNED BY verdandi_ops_owner'; EXECUTE 'DROP ROLE verdandi_ops_owner'; END IF; END $$;
```

- `DROP ROLE`만 단독으로 실행하면 계정에 부여된 테이블 권한 의존성으로 인해 `role "verdandi_capture" cannot be dropped because some objects depend on it` 오류가 발생하므로, 대상 데이터베이스에서 `DROP OWNED BY`를 먼저 실행하여 테이블 권한을 회수해야 한다.
- 철회 블록은 이제 `verdandi_ops_owner`와 그 소유 객체를 함께 제거하며, 대상 데이터베이스에서 `DROP OWNED BY verdandi_ops_owner`를 실행한 후 `DROP ROLE verdandi_ops_owner`를 수행하면 해당 롤에 부여되었던 `pg_read_all_stats` 멤버십도 함께 회수된다. 리허설 8 결과 롤, 스키마, 함수가 모두 0개로 정리되고 `pg_read_all_stats`에는 기본 내장 멤버인 `pg_monitor`만 남는 것을 확인하였다 [관측].
- 선택 단계의 정리는 `verdandi_ops_owner`가 있을 때만 실행되므로 선택 단계 적용 여부와 무관하게 철회가 동작하며, 실험실 프라이머리에서 `BEGIN … ROLLBACK`으로 실행한 결과(근거 폴더 `observations/pg-withdrawal-guarded.txt`) 두 번째 실행(롤 없음)에서도 오류가 없었다. [관측]
- 프라이머리와 스탠바이 모든 노드에서 3개 계정(`verdandi_capture`, `verdandi_monitor`, `verdandi_reconcile`)의 `pg_hba.conf` 설정 라인을 제거하고 데이터베이스 설정을 다시 적재(reload)한다.
- `wal_level`을 비롯하여 Verdandi 설치를 위해 변경했던 데이터베이스 파라미터는 현 상태로 유지한다(파라미터 원복 여부는 원천 DBA가 결정하며, `wal_level` 변경 시에는 데이터베이스 재시작이 필요하다).
- 2026-11-12 시험 클러스터 확인(`docs/CORE-CHECK-PG-20261112.md`): 상기 절차를 수행한 후 프라이머리와 스탠바이 양측 노드에 Verdandi 관련 롤, 복제 슬롯, 퍼블리케이션, 세션 및 `pg_hba.conf` 설정이 일체 남지 않음을 검증하였다.

## 10. 근거

| 문서 및 출처 | 참조 내용 |
| :--- | :--- |
| `docs/CDC-PG-OPERATIONS-GUIDE.md` §3, §4, §8 | 원천 파라미터, 기본 키 부재 위험, 금지 작업 |
| `docs/VERTICAL-SLICE-PG-INTAKE-RESULT-20261028.md` §7 | S6 최소 권한 계정 검증 내역 |
| `docs/ENGINE-ENVIRONMENT-NOTES.md` | 스탠바이 복제 슬롯 생성 절차, `pg_stat_replication` 가시성 |
| `docs/STANDBY-OPTION-20261111.md` §1, §3 | 스탠바이 옵션 정책, 버전별 전제 조건과 근거 |
| `experiments/vslice/mes_env.py` | 시험 환경에서 검증된 계정 및 pg_hba 설정 |
