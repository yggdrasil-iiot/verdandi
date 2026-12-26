# 엔진별 시험 환경 기록

## 0. 목적
본 문서는 데이터베이스 벤더별로 원천 보호 시험 환경이 어떻게 다른지, 각 엔진에 대해 무엇을 수행했는지, 무엇을 관측했는지를 기록한다. 추후 `[근거 필요]`로 표기된 각 진술을 벤더 공식 문서나 측정을 통해 조사하여 시험 설계의 타당성을 입증하는 것이 목적이다.

| 표기 | 뜻 |
| --- | --- |
| `[관측]` | 직접 측정한 값이다. |
| `[설정]` | 시험을 위해 정한 설정이다. |
| `[근거 필요]` | 공식 출처를 통해 아직 확인하지 않은 벤더 제품의 동작에 관한 진술이다. |

진술이 확인되면 `[근거 필요]`를 출처(문서명, 버전, URL) 및 확인 일자로 대체한다. 사실이 아닌 것으로 밝혀지면 수정 내용과 그로 인해 영향을 받는 시험 결정을 기록한다.

자가 시험의 [관측]값은 비통제 호스트(다른 프로그램이 약 1.1–1.3 CPU 코어를 사용하여 모든 블록이 `host_ok`에 실패함)에서 짧은 블록(최소 120 s 및 600 s 대신 30 s 웜업, 40 s 측정 윈도우)으로 측정되었다. 다른 프로그램은 쓰기를 느리게 하므로 이러한 지연시간 값은 더 느린 엔진과 더 낮은 처리 용량 쪽으로 치우친다. 이 값은 어떠한 판정, 마진, 부하율, 설정의 근거로도 사용하지 않는다. 이들은 통제된 호스트에서의 처리 용량 측정과 파일럿에서만 정한다. 자가 시험 값은 하네스가 동작함을 보여주고 파일럿에서 확인할 사항을 안내할 뿐이다. 쓰기당 리두 양은 CPU 경합보다 쓰기 자체에 좌우되어 영향이 가장 적으나 여전히 측정을 통해 확인해야 하는 추정치이다.

관련 문서: `PROTECTION-TEST-PLAN-v2.1-20261021.md` §6(보존) 및 §7(조건 전환), `CDC-MULTIDB-VERIFICATION-20261021.md` §3(DB별 수집 방식), `PROTECTION-TEST-PLAN-v4-DRAFT-20261027.md` §4(엔진별 조건).

## 1. 공통 환경
- Windows 11 PC 1대에서 모든 데이터베이스를 Docker Desktop 컨테이너로 실행한다. [설정]
- CPU 배치는 `--cpuset-cpus`만을 사용한다: 원천 2,3; 레플리카 4,5; 수집기 6; 싱크 7; 부하 발생기 8,9; 샘플러 10. 모든 엔진이 동일한 원천 코어를 사용하므로 한 번에 한 엔진의 원천만 실행한다. [설정]
- 싱크: 모든 엔진이 공유하는 단일 PostgreSQL 컨테이너(`verdandi-prot-sink`) 1개이다. [설정]
- 데이터: 약 200바이트 크기의 1,000,000행이 사전 적재된 `cdc_src` 테이블 및 `cdc_audit`(원천 대사에 사용되며 쓰기 요청당 1행) 테이블이다. [설정]
- 부하율(2026-10-27 결정, 1안): 각 엔진의 시험 부하율은 `v4_capacity.py`로 측정한 자체 C0 처리 용량의 절반이며, 50의 배수로 내림하여 적용한다. PostgreSQL: 처리 용량 800/s, 시험 부하율 400/s이다. [설정]
- 1안 채택 이유: 실제 OT 현장은 대개 이보다 훨씬 적게 쓰기 작업을 수행한다. 보호 조건의 오버헤드가 명확히 드러나도록 시험 부하율을 의도적으로 높게 설정하였다. [설정]
- "이 부하율에서 PASS이면 더 낮은 현장 부하율에서도 보호된다"는 주장은 부하가 증가함에 따라 오버헤드가 줄어들지 않는다는 가정을 전제로 한다. [근거 필요]
- 이 부하율에서 NOT_PROTECTED 결과가 나오더라도 그 자체로 현장 부하가 안전하지 않음을 뜻하지는 않는다. 보고서에는 측정된 처리 용량과 시험 부하율을 명시한다. [설정]
- 공통 (제어기): 대사기 리스(TTL 10초) 연속 갱신으로 재동기화 스냅샷 허가가 3,600초 동안 6,467개 청크에 걸쳐 SOURCE_READ_BUSY로 계속 밀리는 현상을 확인하고, SnapshotPriorityWindow(3초) 내 대사기 요청을 SNAPSHOT_WAITING으로 거부하여 리스를 즉시 회수하고 스냅샷에 허가 우선권을 부여하도록 개선함 [관측]
- 공통 (제어기): PR #50 스냅샷 우선권 적용 후 PostgreSQL(9개 점검 항목) 및 Oracle(11개 점검 항목) R2·R3를 재실행하여 기능 퇴행 없이 전 항목 통과를 확인하였으며, 상세 허가 기록과 분석은 `docs/R3-RERUN-PG-ORACLE-20261114.md` 참조 [관측]
- 공통 (대사기·제어기): 원천 읽기 직전 리스 획득으로 결함 수정, 제어기 실제 바이너리 점검(S1~S3), PostgreSQL 하네스 수집기 연결 및 R3 리스 순서 점검(permit_order) 도입으로 SNAPSHOT_WAITING 분기 촉발 확인 (`docs/RECONCILE-READ-LEASE-20261114.md` 참조) [관측]
- 공통 (대사기·제어기): 재빌드 바이너리와 permit_order를 적용한 재실행에서 MySQL(18/18 점검 통과, R2 152.7초, R3 441.0초, 원본·싱크 979,794행 확인, 352 청크, R3 스냅샷 대기 지연시간 1.027초, fired) 및 Oracle(17/17 점검 통과, R2 952.5초, R3 1,826.1초, 원본·싱크 1,117,733행 확인, 401 청크, R3 스냅샷 대기 지연시간 6.05초, lease_lapsed)의 전 항목 통과 및 리스 순서 제어 확인 완료 (`docs/RECONCILE-READ-LEASE-20261114.md` §10 참조) [관측]

## 2. PostgreSQL (기준 엔진)
| 항목 | 내용 |
| --- | --- |
| 이미지 | `postgres:16` (다이제스트 고정) [설정] |
| 노드 | 프라이머리 + 스탠바이, 각각 메모리 2 GB [설정] |
| 수집 방식 | 복제 슬롯을 통한 logical decoding (`pgoutput`) [설정] |
| 조건 | C0 `wal_level=replica`, C1 `wal_level=logical` (재시작 필요), C2 프라이머리에서 읽는 수집기, C3 스탠바이에서 읽는 수집기 [설정] |
| 보존 | `max_slot_wal_keep_size` 고정 [설정] |
| 결과 | 본시험 완료 (`PROTECTION-MAIN-RESULT-PG-20261027.md`); 400/s에서 쓰기 p50 약 4 ms [관측] |
| 스탠바이 논리 복제 슬롯 생성 | 스탠바이에서 논리 복제 슬롯을 생성할 때 프라이머리가 실행 중 트랜잭션 기록(running-xacts)을 남길 때까지 대기한다. 프라이머리가 유휴 상태일 때 수동 생성은 60초 이내에 완료되지 않았고, 프라이머리에서 `SELECT pg_log_standby_snapshot()`을 실행한 후 3.6초 만에 완료되었다 [관측]. Debezium Engine 3.7.0.Final은 유휴 프라이머리에서 시도를 중단했고(취소된 생성 시도 6회, 약 11분), Go 수집기는 한도 없이 대기했다 [관측]. 스탠바이 수집기가 시작되는 동안 CDC 하네스는 프라이머리에서 2초마다 `pg_log_standby_snapshot()`을 호출한다 [설정]. R16 참조. |
| 수집기 Job 메모리 | 수직 기능에서 Debezium Engine 3.7.0.Final 수집기(JVM 힙 `-Xmx256m`, JDK 25.0.2)는 Windows Local Executor Job(`verdandi-fanout collector-job`) 내부에서 실행된다 [설정]. 512 MiB Job 제한에서 약 290,000행의 초기 동기화 중 JVM이 제한을 초과했다: 최대 522.7 MiB, Out of Memory, exit 1 [관측]. 768 MiB에서는 모든 실행이 완료되었다; 안정 상태 메모리(RSS) 최대 354.4 MiB, 최대 작업 집합 401.0 MiB [관측]. Job 제한은 안정 상태 메모리(RSS)가 아닌 커밋 메모리를 계산한다 [Microsoft Learn `JOBOBJECT_EXTENDED_LIMIT_INFORMATION` (winnt.h, 2024-02-22 갱신, https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information): `JobMemoryLimit`은 Job에 커밋될 수 있는 가상 메모리의 한도이다. 2026-10-28 확인]. R17 참조. |
| 초기 동기화 싱크 사용량 | 수직 기능 수집기 연결 코드 `src/intake-pg`는 초기 동기화(및 GAP 재동기화)를 하나의 싱크 트랜잭션으로 적용한다: 스냅샷 행은 임시 테이블 `snap`(커밋 시 삭제)으로 스트리밍된 후 `state_rows`에 기록되며, 커밋 전에 스냅샷 행과 툼스톤도 `snapshot:<point>` 키 아래의 변경 이력 `raw_changes`에 기록된다 [설정]. Debezium 보호 비교 스모크 시험에서 원천 테이블은 1,000,000행이었고 싱크는 2 GB tmpfs였으며, 초기 동기화가 싱크의 `No space left on device`로 중단되어 해당 실행은 `dbz-smoke1-intake-sink-full`로 보관되었다 [관측]. 수직 기능 실행 자체(S1-S5)는 자체 싱크에서 완료되었다 [관측]. 따라서 보호 비교에서는 v3.5 싱크를 변경 없이 유지하는 비교 연결 코드 `experiments/cdc/dbz`를 사용한다 [설정]. |
| REPLICATION 속성 범위 | PostgreSQL 역할이 복제 모드로 연결하고 복제 슬롯을 생성하거나 삭제하려면 REPLICATION 속성이 필요하며, 문서는 이러한 역할을 "매우 높은 권한을 가진 역할"로 규정한다 [PostgreSQL 16 문서 CREATE ROLE, https://www.postgresql.org/docs/16/sql-createrole.html, 2026-10-28 확인]. 수직 기능 S6에서 수집기 계정 `verdandi_capture`(REPLICATION, 4개 MES 테이블에만 `SELECT`)는 출력 플러그인 `test_decoding`으로 복제 슬롯을 생성하고, 자신에게 `SELECT` 권한이 없는 테이블(`mes_recipe`)의 변경 사항을 이를 통해 읽었으며, 자신이 생성하지 않은 복제 슬롯을 삭제했다 [관측]. `pg_hba`는 해당 계정의 물리 복제 및 `verdandimes` 이외의 모든 데이터베이스를 거부한다 [설정]. 수직 기능 결과 보고서 §7을 참조한다. |
| SQL 함수로 만든 물리 복제 슬롯 | 수직 기능에서 수집기 계정 `verdandi_capture`는 `verdandimes`로의 일반 세션을 통해 SQL 함수 `pg_create_physical_replication_slot`으로 물리 복제 슬롯을 생성했다 [관측]. `pg_hba`는 해당 계정의 물리 복제 연결을 거부하지만 [설정], 함수 호출은 일반 세션이며 슬롯은 `immediately_reserve` 없이 생성되었다 [관측]. Governor는 이러한 슬롯을 보고한다(수직 기능 결과 보고서 §7.5) [관측]. |
| 프라이머리 카탈로그 잠금과 스탠바이 읽기 | 프라이머리 트랜잭션에서 `pg_catalog.pg_publication_rel`에 `ACCESS EXCLUSIVE` 잠금을 걸고 `pg_log_standby_snapshot()`을 호출한 경우, 스탠바이 `pg_locks`에 startup 프로세스의 `AccessExclusiveLock`이 나타났고 스탠바이의 `SELECT count(*) FROM pg_publication_tables`는 3초 `statement_timeout`으로 취소되었다(`txid_current()` 유무 무관) [관측]. `pg_log_standby_snapshot()`을 호출하지 않은 경우에는 `txid_current()`를 잠금 앞뒤 어디에서 호출해도 약 2초 안에 스탠바이에 잠금이 반영되지 않았고 읽기는 즉시 반환되었다 [관측]. 이 실측에서 실행 중 트랜잭션 레코드가 기록되어야만 잠금이 스탠바이에 도달한 구체적 이유(잠금 WAL 레코드의 전송 시점 등)는 확인되지 않았다 [근거 필요]. |
| Debezium blocking 스냅샷과 in-process 신호 | blocking 스냅샷을 위해 in-process 신호 채널(`signal.enabled.channels=in-process`)을 활성화하고 테이블 잠금을 피하기 위해 `snapshot.locking.mode=none`으로 지정한다 [설정]. 스트리밍 중 `execute-snapshot` blocking 신호를 전달했을 때 `public.lot` 54,740건을 약 3초 만에 읽었으며, `verdandi_capture` 문장 로그에 쓰기나 잠금 없이 원천 읽기(`SELECT`)만 발생하고 스트림 재개 후 40초간 2,001 커밋 부하 뒤 싱크가 원천과 일치했다 [관측]. |
| 유휴 원천의 Debezium heartbeat 위치 | 시험 실행에서 `heartbeat.interval.ms=1000`으로 구성하고 동작 쿼리는 지정하지 않았다 [설정]. 유휴 프라이머리에서 원천 WAL 헤드가 `3/B25ABF88`로 진행하는 동안 heartbeat 레코드 오프셋 `lsn`이 40초 동안 `3/B25AAEC0`에 머무르는 현상이 확인되어 heartbeat 위치를 커서 판단에 사용하지 않았다 [관측]. |
| 재기동 후 WAL 재개 위치 탐색과 blocking 스냅샷 | 저장된 오프셋에 마지막 커밋 LSN이 존재하는 상태에서 수집기를 재기동하면 Debezium은 메시지 루프("Processing messages")에 앞서 WAL 재개 위치 탐색("Searching for WAL resume position")을 먼저 수행한다 [관측]. Debezium 3.7.0.Final 바이트코드 상 blocking 스냅샷을 위한 스트림 일시 정지 검사(`isPaused`)는 메시지 루프에만 위치하며, 탐색 루프는 메시지를 읽고 heartbeat를 보내지만 일시 정지 검사를 수행하지 않는다 [관측]. Debezium이 해당 검사를 메시지 루프에만 배치한 원인은 확인하지 못했다 [근거 필요]. `spike-idle-20261030-r2` 실측에서 DDL 변경 후 1건의 커밋으로 커서가 전진한 뒤 15초 유휴 후 승인 버전 2를 등록했을 때, 재기동된 수집기는 heartbeat 없이 60초, `heartbeat.interval.ms=1000` 재기동 후 90초간 탐색 루프에 머물렀으며 두 경우 모두 blocking 스냅샷이 개시되지 않았다 [관측]. writer 커밋(2초) 유입으로 탐색이 종료("WAL resume position ... discovered", "Streaming will now pause")된 후 13.8초 만에 승인 버전 2(69,316건)가 적용되었다 [관측]. 초기 동기화만 수행되어 오프셋에 커밋 LSN이 없던 `spike-idle-20261030` 실측에서는 탐색 루프가 생략되어 유휴 원천의 in-process 신호 직후 blocking 스냅샷이 시작되고 승인 25.9초 후 버전 2가 적용되었으므로(이전 r4 로그도 동일), 유휴 대기 원인은 신호 자체가 아니라 재기동 후 WAL 재개 위치 탐색이며 유휴 원천에서 heartbeat는 스냅샷을 개시하지 못한다 [관측]. 승인 버전의 blocking 스냅샷을 요청하는 재기동 시 수집기가 Debezium 오프셋 파일을 삭제해 WAL 재개 위치 탐색 없이 복제 슬롯 위치(`confirmed_flush_lsn`)에서 스트림을 시작하도록 변경했다 [설정]. `spike-idle-20261030-r3` 실측에서는 150초간 미기동하던 `-r2`와 달리 writer와 추가 원천 커밋이 없는 유휴 프라이머리에서도 신호 직후 스냅샷이 시작되어 승인 19.3초 만에 승인 버전 2(69,319건) 적용을 완료했다 [관측]. |
| `pg_logical_emit_message` 실행 권한 | PostgreSQL에서 `pg_logical_emit_message(boolean,text,text)` 및 `(boolean,text,bytea)`의 `proacl`은 null이며 기본값에 따라 PUBLIC에 `EXECUTE` 권한이 부여되어 있었다 [관측]. 프라이머리와 스탠바이 모두에서 `has_function_privilege('verdandi_capture', …, 'EXECUTE')`가 참(true)으로 확인되어 수집기 계정(`verdandi_capture`)은 추가 권한 부여 없이 해당 함수를 호출할 수 있으며, 이번 실측에서는 호출하지 않고 읽기 전용 검사만 수행했다 [관측]. 스탠바이에서는 쓰기 가능한 노드가 아니어서 호출이 실패할 것으로 보이나 시험하지 않았다 [근거 필요]. |
| `pg_stat_replication` 가시성 | `pg_read_all_stats` 역할이 없는 계정은 자신의 복제 슬롯의 walsender에 대해서도 `pg_stat_replication`의 pid 및 usename 이외 컬럼(`write_lsn`, `reply_time`)이 NULL로 조회된다. `SET ROLE verdandi_capture` 확인 결과 프라이머리와 스탠바이 모두에서 `verdandi_capture` 및 `verdandi_monitor`에 `pg_read_all_stats`나 `pg_monitor` 권한이 없었다[관측]. 2026-10-30 소유자 결정에 따라 `verdandi_capture`에 `pg_read_all_stats`를 부여하기로 하였으며(`experiments/vslice/mes_env.py`에서 `GRANT pg_read_all_stats TO verdandi_capture` 실행)[설정], 테이블 데이터를 읽지 않고 쓰기도 수행하지 않는다. 해당 역할을 부여하지 않더라도 기능 장애는 발생하지 않으며 다음 원천 커밋까지 시점 고정 사본 대기가 유지된다. |
| `pg_log_standby_snapshot()` 실행 권한 | 시험 환경에서 `pg_log_standby_snapshot()`은 기본적으로 슈퍼유저만 실행 가능하므로 `verdandi_capture`나 PUBLIC 계정으로 실행할 수 없다[관측]. 시험 하네스에서는 슈퍼유저 계정으로 이를 호출하며[설정], 공장 현장에서는 원천 DBA가 실행하도록 `docs/SOURCE-DBA-CHECKLIST-PG.md`에 안내되어 있다. |
| 수집 계정 연결 제한과 대사기 | 운영자 재수집 blocking 스냅샷이 끝날 때 수집기가 세션 하나를 더 열었고, 대사기가 같은 계정 `verdandi_capture`(연결 제한 4)의 세션을 하나 쓰고 있어 수집기가 `FATAL: too many connections for role "verdandi_capture"`로 종료되었다 [관측]. 소유자 결정(2026-10-30): 대사기 전용 계정 `verdandi_reconcile`(LOGIN, NOREPLICATION, 연결 제한 1, 승인 테이블 `SELECT` 권한)을 따로 두고 연결 거부 시 2초 간격으로 10회 재시도하도록 설정했다 [설정]. 수집기는 첫 blocking 스냅샷 기록 시 유휴 판정용 프로브 세션을 닫는다 [설정]. `docs/SOURCE-DBA-CHECKLIST-PG.md` §4 및 `docs/RECONCILIATION-RESULT-PG-20261030.md` §2 참고. |
| 스탠바이 대사의 청크 대기 | Debezium 3.7.0.Final의 상태 갱신 주기(`status.update.interval.ms`)는 기본 10초이며 [관측], 수집기는 환경 변수 `VERDANDI_DBZ_STATUS_MS`가 있을 때만 이를 지정한다 [설정]. 유휴 원천에서 스탠바이 청크 대기는 상태 갱신 주기를 따랐다(청크 대기 중앙값: 10초 설정 8.1초, 1초 설정 0.81초) [관측]. 부하에서는 대기가 커서로 끝나 주기와 무관했다(중앙값 0.40초) [관측]. 약 70커밋/s 집중 갱신 시 대기 중앙값은 41.3초로 수집기의 수신 위치 대비 지연을 따랐다 [관측]. 50 tx/s writer와 집중 갱신 조건에서 §4의 대기 시간 초과는 재현되지 않았고, 당시 원인은 기록되지 않았다 [근거 필요]. `docs/RECONCILIATION-RESULT-PG-20261030.md` §4, §8.2 참고. |

PostgreSQL은 수집기가 유휴 상태일 때 지연 로그를 항상 플러시해 온 유일한 엔진이며, 나머지 세 엔진은 2026-10-27에 이 수정을 적용했다(§6 참조).
- PostgreSQL cut(inspection 1,368,903행, lot 230,318행)에 대한 소비자 yield 수행 시 작업자의 DuckDB 메모리 한도 32 MB 아래에서 스필이 발생하지만, 규모가 더 작은 MySQL cut은 스필이 발생하지 않았다 [관측]

## 3. MySQL 8.4
| 항목 | 내용 |
| --- | --- |
| 이미지 | `mysql:8.4` (다이제스트 고정) [설정] |
| 노드 | GTID 적용 원본 + 레플리카, 각각 메모리 2 GB, `innodb_buffer_pool_size=1G`, `innodb_redo_log_capacity=1G` [설정] |
| 내구성 | `innodb_flush_log_at_trx_commit=1`, `sync_binlog=1` [설정] |
| binlog | 모든 조건에서 켬(레플리카에 필요함), `binlog_format=ROW`, `binlog_row_image=FULL`, `log_replica_updates=ON`, `binlog_expire_logs_seconds=14400` (4시간) [설정] |
| 조건 | C0 `binlog_row_metadata=MINIMAL`, C1 `FULL`, C2 원본에서 binlog를 읽는 수집기, C3 레플리카에서 binlog를 읽는 수집기 [설정] |
| 조건 전환 | 두 노드 모두에서 재시작 없이 `SET PERSIST` 및 binlog 로테이션을 통해 런타임에 `binlog_row_metadata` 변경 [설정] |
| 수집 방식 | binlog 구독; 수집기는 서버 측 보존을 유지하지 않으므로(컨슈머 주도 로그 보존 없음), 유일한 자원 상한은 Docker 드라이브의 여유 디스크 공간(최소 20 × 10^9 바이트)이다 [설정] |

**근거 필요**
- `binlog_row_metadata`는 재시작 없이 런타임에 변경할 수 있으며 다음 binlog 파일부터 적용된다. [근거 필요]
- 모든 조건에서 binlog가 켜져 있으므로 C1−C0은 바이너리 로깅 자체가 아니라 추가 행 메타데이터의 비용만을 측정한다. [근거 필요]
- binlog 리더(복제 프로토콜 클라이언트)가 존재하더라도 서버가 `binlog_expire_logs_seconds`를 초과하여 binlog를 유지하도록 강제하지 않는다. [근거 필요]

**관측**
- 2026-10-27 자가 시험(통제되지 않은 호스트, 짧은 블록)에서 400/s 시 쓰기 p50은 약 40 ms로 PostgreSQL의 4 ms 대비 10배였다. 16개 연결 기준 이는 400/s가 해당 호스트에서 이 엔진의 한계에 근접했음을 시사한다. 측정된 처리 용량은 아니다. [관측]
- `START TRANSACTION WITH CONSISTENT SNAPSHOT` 직전 읽은 `gtid_executed`의 gno <= G0인 트랜잭션은 모두 스냅샷에 보였다(M1, `M1-MYSQL-GTID-SNAPSHOT-20261113.md`) [관측]
- 원천의 동시 쓰기 환경에서 스냅샷 가시 트랜잭션의 gno가 스냅샷 생성 직후 읽은 `gtid_executed`(G1) 및 조회 후 읽은 G2를 초과하는 경우가 있었다(M1) [관측]
- InnoDB 스냅샷 가시화 시점과 서버의 `gtid_executed` 갱신 시점 간 선후 관계 및 지연 상한은 MySQL 공식 문서에 기술되지 않는다 [근거 필요]
- 트랜잭션 메타데이터를 포함한 Debezium MySQL 수집기가 수집 대상 외 데이터베이스의 수집 대상 변경이 없는 트랜잭션에 대해 BEGIN/END를 발행하여 커서가 대기 위치에 도달했다(docs/MYSQL-COLLECTOR-20261113.md) [관측]
- 강제 종료 후 Debezium이 마지막으로 커밋된 오프셋의 트랜잭션 내부에서 재개되어 해당 END만을 발행했다 [관측]
- 원천 컨테이너(1 CPU, 768 MB)가 purge 단계의 재동기화 후 idle 단계에서 OOM으로 한 번 강제 종료되었다; 통과한 실행에서 768 MiB 중 피크 639 MiB였으며, 더 긴 실행에서도 768 MB로 충분한지는 미결이다 [근거 필요]
- 원천 컨테이너(1 CPU, 768 MB)가 2026-11-13 검증 묶음 cut·예산 실행에서 cut 실행 4 시작 시점과 예산 실행 2 종료 후 768 MiB 중 701 MiB를 사용했으며 OOM 강제 종료는 없었다 [관측]
- 수집기 강제 종료 후 새 binlog 이벤트가 발생하지 않는 동안 원천의 Binlog Dump GTID 스레드가 80초 넘게 유지되었다. MySQL은 클라이언트에 쓸 때에만 연결 종료를 감지하며, Debezium이 요청하는 서버 하트비트는 연결 유지 간격인 connect.keep.alive.interval.ms(기본값 60초)를 따른다 [관측]
- DROP USER는 삭제된 계정의 열려 있는 세션을 종료하지 않으며, 검증 묶음의 인벤토리 실행에서 3개 세션이 KILL 전까지 유지되었다 [관측]
- 아무런 권한이 없는 계정은 기본 데이터베이스를 지정하여 연결할 때 접속이 거부된다 [관측]
- 실제 `collector-supervise` 하에서 MySQL 수집기가 운영자 재수집 요청을 수용(`exit 75` 재시작, `lot` blocking 스냅샷 `100,922`행)하고 트래픽 중단 상태에서 신호 후 `7.1 s` 만에 `defect` blocking 스냅샷을 적용하였으며 승인 버전 `2` 및 `3`을 적용함(`23`개 점검 통과)을 확인하였으며 상세 내용은 `docs/MYSQL-RESYNC-APPROVAL-20261114.md`를 참조함 [관측]
- MySQL 대상 하네스 수행 결과 `REFERENCES` 권한만 가진 `verdandi_monitor` 계정으로 주기 스키마 점검을 실행하여 각 변경 및 권한 취소가 점검 간격(`10 s`) 1회 안에 fence되고 재승인 시 fence가 해제되며 감시 계정의 `SELECT`가 `ERROR 1142`로 거부되는 등 `16`개 확인 항목을 통과함을 확인하였으며 상세 내용은 `docs/ENGINE-SCHEMA-CHECK-20261114.md`를 참조함 [관측]
- MySQL 원천 노드(22개 확인 항목 통과, R1 220.9초 193개 청크, GAP 0) 및 복제 노드(23개 확인 항목 통과, R1 208.8초 197개 청크, GAP 0)에서 R1–R9 확인을 완료하였으며 상세 수치는 docs/MYSQL-RECONCILER-R1-R9-20261114.md에 기록함 [관측]
- MySQL 후행 DDL 한계: Debezium 3.7.0 DDL 경로에서 commitTransaction을 호출하지 않아 하트비트 재시작 GTID 세트가 DDL gno를 제외하므로, 원천 최종 트랜잭션이 DDL인 경우 대사기가 150.8~151.4초간 대기(reconcile_wait_timeout 2) 후 후속 DML 1건 인가 시 1.2초 만에 해제됨을 확인하고 이를 문서화된 한계로 유지함 [관측]
- MySQL 원천 컨테이너 `verdandi-cdc-mysql`(`mysql:8.4`, 768 MiB 제한, `docker stats`로 10 s마다 표본 추출): `mysql-reconcile-r3-lease-3` 실행에서 최대 641.2 MiB, `mysql-reconcile-r3-final-1` 실행(R2+R3)에서 최대 707.3 MiB가 관측되었다 [관측]. `mysql-reconcile-r3-lease-2` 실행은 실행 도중 원천 컨테이너가 중단("container ... is not running")되어 실패하였으며, 제한에 근접한 메모리로 미루어 OOM kill이 유력한 원인으로 추정되나 컨테이너 상태에서 확인되지는 않았다 [추론]. 관측된 최대치 기준 R2+R3 실행에서 768 MiB 미만으로 남은 여유 공간은 60.7 MiB이며, 더 긴 실행에 768 MiB가 충분한지는 미결 상태로 남아 있다 [근거 필요].

## 4. SQL Server 2022
| 항목 | 내용 |
| --- | --- |
| 이미지 | `mcr.microsoft.com/mssql/server` 2022 Developer edition (다이제스트 고정), 시험을 위해 EULA 동의 [설정] |
| 메모리 | 컨테이너 2.5 GB, `max server memory` 1,536 MB [설정] |
| 파일 | 데이터 2 GB, 로그 4 GB를 사전 할당하여 자동 증가가 블록 내부에서 발생하지 않도록 함; 복구 모델 SIMPLE [설정] |
| 조건 | C0 CDC 미사용; C1b 데이터베이스 및 두 테이블에 CDC 활성화(수집 및 정리 Agent 작업 포함); C2 변경 테이블을 폴링하는 수집기 추가; C3 없음(컨테이너 내 읽기 가능한 보조 복제본 없음) [설정] |
| CDC 보존 | 보존 기간 60분, 정리 주기 15분; 시험 규모 설정 [설정] |
| 블록 준비 | 부하 시작 전 `settle` 단계에서 준비 상태 마커를 삭제하고 수집 작업이 해당 삭제를 기록할 때까지 대기하여, 부하 시작 시점에 `cdc_audit`이 비어 있도록 함 [설정] |
| 수집 작업 폴링 주기 | SQL Server 기본값인 5 s이다. 우리가 변경하지 않았다(`msdb.dbo.cdc_jobs` `pollinginterval` = 5). 이전 다중 DB 수집 검증에서는 1 s를 사용했다. [설정] |

**근거 필요**
- CDC 수집 작업과 변경 테이블은 원천 엔진 내부에서 실행되므로 C1b 및 C2는 원천 자체에 부하를 준다. [근거 필요]
- 기본 CDC 보존 기간은 4,320분이며 정리는 하루에 한 번 실행된다. [근거 필요]
- SIMPLE 복구 모델에서는 CDC가 아직 수집하지 않은 변경 사항을 지나쳐 로그를 자를 수 없으므로, CDC로 인해 로그가 증가할 수 있다. [근거 필요]
- Developer edition은 프로덕션에서 사용되는 에디션과 동일한 CDC 동작을 가진다. [근거 필요]
- 공식 arm64 이미지가 없으며, Apple Silicon에서는 x86 에뮬레이션으로만 실행되므로 해당 환경의 지연시간 측정값은 활용할 수 없다. [근거 필요]
- CDC 수집 작업의 기본 폴링 주기는 5 s이다. 수집 작업이 해당 주기로 로그를 읽으므로 수집 지연은 해당 주기보다 크게 낮아질 수 없다. [근거 필요]

**관측**
- 2026-10-27 자가 시험(200/s, 비통제 호스트, 짧은 블록) 결과이다.
- 하네스는 끝까지 실행되었다(21개 블록, C4 강제 재동기화 및 C5 수집기 일시 정지 포함). 유일하게 실패한 검사는 `host_ok`였다. `settle`이 동작하여 원천 대사에서 수집 누락으로 잘못 보인 블록은 없었다. [관측]
- 쓰기 p50은 약 6–19 ms였다. 쓰기 p99는 단일 블록에서 약 28 ms부터 약 4 s까지 크게 변동했다. 실행 중 PC에서 다른 AI 리뷰 프로그램 2개가 동작 중이었으므로 이 값들은 어떤 판단에도 사용할 수 없다. [관측]
- C2 수집 지연 p99는 다중 조건 세트에서 약 5–10 s였고, C4/C5 이벤트 블록에서는 약 16–26 s였다. [관측]
- C4는 블록당 646–679개의 불일치 토큰을 남겼다(예상대로 재동기화 중 커밋된 쓰기). C5는 0개를 남겼다. [관측]
- 실행 후 로그 파일 사용률은 4.9%였으며 `log_reuse_wait_desc`는 `NOTHING`이었다. 따라서 CDC는 200/s의 짧은 블록에서 로그를 붙잡지 않았다. [관측]
- 2026-11-13 S1 확인 시험(docs/S1-MSSQL-LSN-VISIBILITY-20261113.md): 잠금 기반 READ COMMITTED에서 문장 실행 전에 읽은 `sys.fn_cdc_get_max_lsn()`은 하한으로 작용했으나(6회 실행 중 누락 0건), 수집 지연으로 인해 문장 실행 후 값을 초과하는 가시 마커이 최대 4,039개 나타나 상한으로 기능하지는 못했고, `sys.dm_db_log_stats(DB_ID()).log_end_lsn`은 RCSI가 켜지고 `WITH (READCOMMITTEDLOCK)` 힌트가 없는 경우 907개의 마커을 누락한 것을 제외하면 양쪽 경계를 모두 만족했다 [관측]
- verdandi-cdc-mssql 컨테이너의 S1 데이터베이스 verdandicdc는 본 절의 파일 행에 기재된 SIMPLE이 아니라 복구 모델 FULL을 보고했으며, 해당 행은 `experiments/protect/protect_mssql.py` 구성을 설명한다 [관측]
- 2026-11-13 원천 전용 용량-반응 측정(docs/DOSE-RESPONSE-MSSQL-20261113.md): 예산 D1–D10은 p50을 D0의 잡음 범위 내로 유지했으나, DU(약 54,000행/초)는 모든 국면에서 p50을 대략 2배로 늘렸고, D10은 두 번의 반복 모두에서 읽기 p99를 수 ms 높였으며, 첫 실행은 병행된 Oracle 측정의 방해를 받아 제외되었다 [관측]
- verdandi-cdc-mssql에서 `max server memory`는 본 절의 메모리 행에 기재된 1,536 MB가 아니라 기본값 2147483647 MB이며, 해당 행 또한 `experiments/protect/protect_mssql.py` 구성을 설명한다 [관측]
- `FOR JSON`은 datetime2를 시간대 접미사 없이(예: "2026-10-14T00:06:36.853855"), float를 지수 형식(예: 1.228500000000000e+001)으로 렌더링하고 nvarchar를 반환한다. 청크 문 읽기는 행당 약 313–334바이트를 전송하여 MySQL의 약 159바이트 대비 약 2배였으며, 이 형식이 원인 후보이다 [추론]. 전체 대사기는 싱크를 기준으로 이 값들을 정규화한다 [관측]
- SQL Server에는 MySQL의 MAX_USER_CONNECTIONS와 같은 로그인당 연결 수 제한이 없으며, Verdandi 계정들의 세션을 제한하는 방법은 최소 권한 확인(6단계)에서 결정된다 [설정]
- `docs/MSSQL-COLLECTOR-20261114.md` §5에 기록된 바와 같이, dbo 없이는 Debezium 3.7.0이 `sys.sp_cdc_help_jobs`를 실행할 수 없어 수집 작업의 폴링 주기를 읽지 못하고 5 s 기본값을 가정하며, Debezium 3.7.0에는 이를 설정하는 커넥터 속성이 없다. 외부 검토 의견으로 커넥터 자체의 폴링(`poll.interval.ms`)과 수집 작업의 폴링(`msdb.dbo.cdc_jobs pollinginterval`)은 서로 다른 설정이며, `poll.interval.ms`를 설정해도 작업 주기 조회가 해결되지 않는다. 더 넓은 권한을 부여하기보다 지원되는 설정을 선호하므로 당분간 문서화된 한계로 유지하기로 결정하였으며, 지금까지 측정된 catch-up 시간은 이 폴백에 기인한 것으로 보지 않는다. [결정]

## 5. Oracle Database Free 23.26.3 (Oracle AI Database 26ai)
시험 이미지 `gvenzl/oracle-free:23`은 23.26.3.0.0 릴리스이며 [관측], Oracle 문서에서는 23.26.x를 "Oracle AI Database 26ai"(23은 주 버전, 26은 릴리스 업데이트 연도)로 명명하므로(Oracle 26ai Upgrade Guide, release numbers; 2026-11-11 확인) 본 저장소에서 기존에 "23ai Free"로 표기한 기록은 이 릴리스를 가리킨다.
| 항목 | 내용 |
| --- | --- |
| 이미지 | RMAN이 포함된 non-slim `gvenzl/oracle-free:23` (다이제스트 고정); slim 이미지에는 RMAN이 없음 [설정] |
| 메모리 | 컨테이너 3 GB [설정] |
| 로그 | ARCHIVELOG 모드, 200 MB 온라인 리두 그룹 4개, FRA 8 GB [설정] |
| 조건 | C0 supplemental logging 없음; C1b 데이터베이스 minimal 및 테이블 ALL COLUMNS supplemental logging; C2 LogMiner 수집기(루트의 공통 사용자 `C##CDC`, 스키마는 `FREEPDB1`); C3 없음(Free에 스탠바이 없음) [설정] |
| 아카이브 정리 | 모든 조건의 모든 블록 직전에 `archive_cleanup` 실행: RMAN이 수집기 위치에서 더 이상 필요하지 않은 60분(`ARCHIVE_KEEP_MIN`) 초과된 아카이브 리두를 삭제 [설정] |

**근거 필요**
- LogMiner는 원천 인스턴스 내부에서 실행되므로 C2는 원천 자체에 부하를 준다. [근거 필요]
- 전체 행 변경에 대한 LogMiner 수집에는 데이터베이스 minimal 및 테이블 수준 supplemental logging이 필요하다. [근거 필요]
- FRA가 8,192 MB 중 8,073.6 MB(재확보 가능 0 MB)에 도달했을 때 redo sequence 181이 ACTIVE 상태로 아카이브되지 못하고 V$ARCHIVED_LOG에 누락되어 수집기가 LogFileNotFoundException 오류로 중단(oracle-afterkill-prE2)되었으나, RMAN 아카이브 삭제 후 약 20초 만에 sequence 181이 아카이브 완료(12:19:51Z)되고 V$ARCHIVE_DEST 1이 오류 없이 VALID 상태로 복구되었다. [관측] 따라서 FRA가 가득 차면 아카이버가 중지된다. [추론]
- FRA가 가득 찬 상태에서도 CURRENT redo 그룹이 여전히 사용 가능했던 상황에서, 데이터베이스가 신규 쓰기 수용을 실제로 중단하는지는 관측되지 않았다. [근거 필요]
- OS 레벨에서 아카이브 파일을 삭제하면 `V$ARCHIVED_LOG`에 레코드가 남으므로, RMAN 삭제만이 정상적으로 정리된다(이전 점검에서 확인됨, v2.1 §6 참조). [근거 필요]
- Oracle Free의 리소스 및 설치 제한은 다음과 같다 (Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11 확인):
  - 사용 가능한 코어가 더 많더라도 데이터베이스 처리는 CPU 코어 2개로 제한된다.
  - RAM은 최대 2 GB까지만 사용한다.
  - 사용자 데이터는 최대 12 GB이며, 초과 시 `ORA-12954`가 발생한다.
  - 논리적 환경(물리 호스트, VM 또는 컨테이너)당 설치는 1개만 허용되며, 추가 설치를 시작하면 `ORA-00442`가 발생한다.
- 이러한 제한 아래에서 측정한 처리량이 Enterprise Edition을 대변하는지는 아직 확정되지 않았다 [근거 필요].
- Oracle Free에서는 Data Guard Redo Apply 및 Active Data Guard를 지원하지 않는다 (Oracle 26ai Database Licensing Information, Table 1-5; 2026-11-11 확인). 따라서 이 환경에서 Oracle에 대한 조건 C3(스탠바이)은 존재하지 않으며, 스탠바이 옵션을 여기서 시험할 수 없다.

**관측**
- 하네스가 처음부터 끝까지 정상 실행되었다(21개 블록, C4 강제 재동기화 및 C5 수집기 일시 정지 포함). 유일하게 무효였던 검증 항목은 PC의 다른 프로그램들로 인한 `host_ok`였다. [관측]
- 대부분의 블록에서 쓰기 p50은 약 5–7 ms였다. [관측]
- C2 수집 지연 p99는 약 4–5 s였으며, 호스트가 바빴던 블록에서는 최대 72 s였다. [관측]
- 리두는 쓰기 요청당 약 4 KB였다(약 264,000건의 쓰기에 대해 아카이브 1,040 MB 발생; 블록 사이의 정리 삭제가 포함되어 상한 추정치임). [관측]
- 60분 보존 기준 보관되는 아카이브 용량은 ≈ 시험 부하율 × 14 MB이므로, 약 550/s 이상의 시험 부하율(처리 용량 약 1,100/s 이상)에서는 파일럿 동안 8 GB FRA가 가득 찰 수 있다. 처리 용량 램프 측정 후 FRA 크기를 늘리거나 `ARCHIVE_KEEP_MIN`을 단축할지 결정하고 동결 기록에 반영한다. [관측]
- RMAN 삭제 경로를 수동으로 1회 검증하였다(보존 시간 0): 아카이브 21개, 1,040 MB가 삭제되었으며, FRA 사용량이 18 MB로 복귀하였다. [관측]
- Oracle O1 확인 시험(experiments/sec8/o1/main.go, verdandi-prot-oracle)에서 `AS OF SCN s` 문장(asof, back 모드)은 4번의 시험 동안 총 217,036건 마커에 대해 누락 0건, s 초과 가시 0건, 커밋 SCN = s 마커 3,796건 모두 가시를 기록하여 판정 불가 없는 정확 규칙(커밋 SCN ≤ s 가시, > s 은닉)을 확인함. 반면 AS OF 없는 일반 문장(plain)은 직전 L0·직후 L1 사이에 문장당 평균 22.8~84.0건의 판정 불가 마커가 발생함(docs/O1-ORACLE-SCN-VISIBILITY-20261113.md) [관측].
- Oracle 2단계: 원천 전용 모드 용량-반응 10개 블록(D0, D1 1,000, D3 3,000, D10 10,000 행/초, DU 예산 없음, 2회 반복 순서 반전), 실패·누락 요청 0, 예산 준수 99% 이상, DU 약 73,000 행/초에서 두 반복 모두 모든 국면 p50 상승(쓰기 8.6~10.1 ms 대 D0 5.2~7.3 ms), 예산 블록은 D0와 구분되지 않음, 가장 큰 p99는 대사기 없는 D0(118.53 ms)와 D1(121.82 ms) 블록에서 나옴(docs/DOSE-RESPONSE-ORACLE-20261113.md) [관측]
- Oracle 3단계(`docs/ORACLE-COLLECTOR-20261113.md`): `verdandi-prot-oracle`에서 `OracleMain`(Debezium Oracle 커넥터 3.7.0.Final, LogMiner, `log.mining.read.only=true`, `online_catalog`)이 `initial`, `kill`, `redo`(RMAN 아카이브 삭제 후 GAP, 746,188행 재동기화) 및 `idle`을 통과함. 수집 계정은 실행 전후 CDB 루트 및 PDB에서 0개의 객체를 소유함 [관측]
- `log.mining.query.filter.mode=in` 설정 시 Debezium은 포함 목록을 LogMiner 쿼리의 `IN` 목록에 리터럴 이름으로 반영함. 정규식 인용 이름(`\Q..\E`)은 일치하는 항목이 없어 스냅샷 성공 중에도 스트림은 비어 있는 상태를 유지함 [관측]
- 하트비트 오프셋 `scn`은 마이닝된 커밋(임의의 트랜잭션)을 통해서만 전진함. 수집 대상 테이블 외부의 커밋은 1.8초 후에 나타났으며, 조용한 원천에서 다음 전진은 약 107초 후에 발생함. 커넥터는 `SELECT_CATALOG_ROLE` 없이는 시작 시 `V$PARAMETER`를 읽다가 실패(`ORA-00942`)하였으나, `EXECUTE_CATALOG_ROLE` 없이는 정상 실행함 [관측]
- `docs/ORACLE-COLLECTOR-TLS-20261113.md`에 정리된 TLS 연결 확인 결과, 기본 모드(`verify_identity`)에서 `ssl_truststore` 미지정 시 실행 전 즉시 거부(종료 코드 2)되고 일반 TCP 리스너 대상 접속(`plain_port`), 호스트명 불일치(`name_mismatch`), 타 CA 인증서(`other_ca`) 연결 시도가 모두 0건의 세션 수립으로 차단되었으며, 평문 TCP 대체 없이 `verify_ca` 및 `verify_identity` 설정에서만 각각 4건의 TCPS 세션이 정상 연결됨을 확인함 [관측]
- Oracle Free 컨테이너 이미지 내부에는 Java 및 PKI jar 파일이 없어 `orapki`를 실행할 수 없으므로 호스트에서 Maven Central의 `com.oracle.database.security:oraclepki` 23.26.1.0.0 라이브러리로 서버 지갑을 생성하여 컨테이너(`/opt/oracle/oradata/verdandi-wallet`)에 복사하였고, 데이터베이스 컨테이너가 1521 포트만 외부에 공개하므로 TCP 중계 컨테이너 `verdandi-prot-oracle-tcps`를 통해 127.0.0.1:58241을 2484 포트로 전달하여 수집기와 리스너 간 TCPS 통신을 연결함 [관측]
- Oracle 환경의 cut 및 budget 검증 결과(`docs/ORACLE-CUT-BUDGET-20261113.md` 참조), 7개의 cut 확인과 U·N·L·C 4개 budget 항목 확인이 기준을 충족하며 모두 정상 통과함 [관측]
- Oracle 환경에서는 테이블 간 및 `INSPECTION` 내부에서 행당 전송 바이트 수가 일정하지 않으므로, 원천 측 처리율 지표로 fetch마다 증가하며 총합이 원천 행 수와 일치하는 `v$sql`의 `rows_processed`를 사용함 [관측]
- 등록 외 단기 확인으로 진행된 핵심 확인 실행(단위 5.3초, 예산 340.0초, cut 639.7초, 복구 482.5초, `inventory` 재실행 811.0초)에서 7개 약속을 모두 통과(PASS)하였으며, 세부 결과는 `docs/CORE-CHECK-ORACLE-20261113.md`에 정리함 [관측]
- 유휴 상태인 Oracle 원천 대상의 대사기 1회 전체 실행은 621.3초가 소요되어 예산 기준 최단 시간인 42.3초보다 길었음. 5,000행 청크마다 싱크가 원천 유휴를 증명할 때까지 3~5초를 기다렸으며, 유휴 증명인 하트비트 오프셋 SCN은 마이닝된 커밋을 통해서만 전진함 [관측]
- Oracle 대상 하네스 단계 R1–R8 수행 결과 Data Guard 미지원으로 해당 없는 R7을 제외한 전 단계가 정상 통과함을 확인하였으며 상세 내용은 `docs/ORACLE-RECONCILER-R1-R8-20261113.md`를 참조함 [관측]
- Oracle 대상 운영자 재수집 수명 주기 확인 결과, 비정상 종료 시 혼합 요청이 미완료(pending) 상태로 유지되고 멈춘 blocking 스냅샷이 감시 스레드(`Main.snapshotWatchdog`)에 의해 재시작되어 `13`개 확인 항목이 모두 통과하였음을 확인하였으며 상세 내용은 `docs/RESYNC-LIFECYCLE-20261113.md`를 참조함 [관측]
- Oracle 대상 등록 외 하네스(`experiments/vslice/v1_supervise_oracle.py`) 수행 결과, 실제 `collector-supervise` 하에서 수집 계정(`C##VERDANDI_CAPTURE`)의 Oracle 승인(`schema-approve`)으로 작성된 설정을 바탕으로 Oracle 수집기가 실행되어 `exit 75` 백오프 재시작, 버전 `2` 적용, 변경된 열 승인 거부 및 MySQL 관찰기를 포함한 `16`개 항목이 모두 통과함을 확인하였으며 상세 내용은 `docs/ENGINE-SCHEMA-APPROVE-20261113.md`를 참조함 [관측]
- Oracle 대상 `collector-supervise` 환경에서 `hybrid` 전략을 통해 `ALTER TABLE ADD` 이후에도 수집기가 스트리밍을 유지하고 `LOT` blocking 스냅샷으로 승인 버전 `2`와 `3`을 적용(`16`개 확인 항목 통과)하였으나, `online_catalog`에서는 `LogMiner`가 재구성하지 못한 `UPDATE`에서 중단되었고 단일 `126,785`행 트랜잭션이 `-Xmx256m` 힙 메모리를 고갈시키는 현상(`R22`)을 확인하였으며 상세 내용은 `docs/ORACLE-APPROVAL-APPLY-20261113.md`를 참조함 [관측]
- `log.mining.strategy=hybrid` 수집기로 다시 실행한 핵심 확인에서 7개 약속이 모두 `PASS`였고, `START_LOGMNR` 옵션(`DICT_FROM_ONLINE_CATALOG`)과 카탈로그(계정·권한·원천 설정)는 `online_catalog` 실행과 같았으며, 수집 계정 문장 형태만 `KU$_TABPROP_VIEW`·`DBMS_METADATA` 조회가 사라지고 `END_LOGMNR`·`COMMIT`이 생겼다(원인 미확인); 상세 내용은 `docs/CORE-CHECK-ORACLE-20261113.md` 10절을 참조함 [관측]
- 유휴 상태의 Oracle 원천에서 청크 대기는 `quiet_pos`를 통해 약 3초 후 종료되어 대기 지연시간이 길어지지 않으며, `writer` 실행 중에는 커서를 통해 종료됨을 확인함 [관측]
- `NOLOGGING` `direct-path insert`는 `LogMiner`를 우회하지만 대사기가 이를 누락 행으로 탐지하였으며 운영자 재수집을 통해 복구됨을 확인함 [관측]
- `DBMS_LOGMNR`이 세션 전용 임시 테이블인 `SYS.LOGMNR_GT_*$`에 수행한 재귀 DML 문장이 수집 계정의 감사 추적 내역에서 나타남을 확인함 [관측]
- 테이블 생성 직후 SCN으로 AS OF 읽기 수행 시 ORA-01466이 발생하였으며, SYSTEM 계정은 SYS.V_$DATABASE 객체 권한을 부여하지 못하고 ORA-01031이 발생하므로 대사기 계정의 SELECT ON V_$DATABASE 권한은 SYS가 부여해야 함 [관측].
- 컨테이너 eidos-prot-oracle을 docker rename으로 verdandi-prot-oracle로 변경하였고, 컨테이너 내부의 SYSTEM 및 C##CDC 비밀번호에 이전 이름 시절 값이 남아 있어 protect_env.py 고정값으로 정렬함 [관측].
- Oracle 대상 하네스 수행 결과 `REFERENCES` 권한만 가진 `verdandi_monitor` 계정으로 주기 스키마 점검을 실행하여 `REFERENCES` 권한을 통한 `ALL_LOG_GROUPS`의 supplemental log group 조회를 포함해 각 변경 및 권한 취소가 점검 간격(`10 s`) 1회 안에 fence되고 재생성된 테이블이 권한 재부여 전까지 누락으로 인식된 후 재생성으로 확인되며 재승인 시 fence가 해제되고 감시 계정의 `SELECT`가 `ORA-41900`으로 거부되는 등 `17`개 확인 항목을 통과함을 확인하였으며 상세 내용은 `docs/ENGINE-SCHEMA-CHECK-20261114.md`를 참조함 [관측]
- Oracle 대상 갱신·삭제·다중 문장 트랜잭션 및 롤백에 대해 AS OF SCN 가시성 규칙이 성립함을 확인하였으며 상세 내용은 `docs/R21-ORACLE-SCN-DML-20261114.md`를 참조함 [관측]
- Oracle Free 환경에서 확인된 결과의 적용 범위와 Enterprise Edition 확인 요건을 명시한 `docs/ORACLE-FREE-SCOPE-20261114.md`를 참조함 [결정].

## 6. 하네스 수정 이력
| 날짜 | 엔진 | 문제 | 조치 |
| --- | --- | --- | --- |
| 2026-10-27 | MySQL, SQL Server, Oracle | 수집기가 유휴 상태일 때 지연 로그를 플러시하지 않아 블록 끝의 지연 기록이 누락되었다(`lag_log_complete` 실패). | PostgreSQL 수집기에 이미 적용되어 있던 유휴 플러시를 추가하였다(`src/cdc/mysql.go`, `mssql.go`, `oracle.go`). MySQL 재시험 결과 불일치 지연 기록이 0건이었다. |
| 2026-10-27 | MySQL, SQL Server, Oracle | `up()`이 정지된 컨테이너를 재시작하지 않았다. | `up()`이 기존 컨테이너에 대해 `docker start`를 실행하도록 수정하였다. |
| 2026-10-27 | SQL Server | 준비 상태 마커 토큰이 `cdc_audit`에 남아 있어 정상 블록이 수집 누락처럼 보였다. | `settle`을 추가하였다(§4 참조). |
| 2026-10-27 | Oracle | v4 러너에서 `archive_cleanup`이 호출되지 않았다. | 모든 블록 직전 `between_blocks`에서 호출하도록 수정하였다. |
| 2026-11-13 | MySQL | `snapshot.include.collection.list`로 인해 스키마 히스토리가 데이터 테이블로 제한되어 감사 테이블이 누락되었고, 첫 번째 감사 테이블 이벤트에서 수집기 스트림이 중단됨 | `MySqlMain`에서 `schema.history.internal.store.only.captured.tables.ddl=false` 설정 |
| 2026-11-13 | MySQL | 강제 종료 후 재시작 시 BEGIN 없는 END에서 중단됨 | 변경 사항이 없는 해당 END를 건너뛰고(`resume_end_skipped`), 각 END 이후 트랜잭션 id 재설정 |
| 2026-11-13 | MySQL | 수집기 시작 확인에서 `gtid_purged`를 커서 집합과 비교했으나, Debezium은 마지막 gno를 제외한 집합에서 재개하므로 `gtid_purged`가 머리 위치에 있을 때 확인이 통과되어 공백(GAP)이 기록되는 대신 커넥터가 중단됨 | `MySqlMain`이 해당 재개 집합을 기준으로 확인하도록 변경 |
| 2026-11-13 | MySQL | cut 단계에서 새 트랜잭션이 없는 재동기화가 쓰기 정지 후 cut 위치에서 종료되어 해당 cut에서 등록된 스냅샷(cut_exists)이 반환됨 | `s2_cut.py`에서 재동기화 후 작성기(writer)를 3 s 실행하도록 추가 |
| 2026-11-13 | MySQL | 예산 단계 case N에서 이전 case 수집기의 아직 종료 중이던 세션이 연결로 집계됨 | case N 이전에 열려 있지 않았던 수집 계정 세션만 집계하도록 변경 |
| 2026-11-13 | PostgreSQL, MySQL | 예산 단계 case C에서 제어기의 첫 지표 수신 전에 blocker 허가를 요청하여 METRICS_STALE로 거부됨 | 먼저 NORMAL 모드를 대기하도록 변경 |
| 2026-11-13 | MySQL | 강제 종료된 수집기의 Binlog Dump GTID 스레드가 원천에 80초 넘게 남아 정지 확인에 실패함 | MySqlMain에서 connect.keep.alive.interval.ms(연결 유지 간격)를 5000(VERDANDI_DBZ_KEEPALIVE_MS)으로 설정하여 직접 확인 시 15.2초, 검증 묶음에서 13.88초 만에 세션이 종료되도록 변경 |
| 2026-11-13 | MySQL | 복구 단계에서 감시 계정이 기본 데이터베이스 verdandimes로 연결하여 모든 연결이 거부되었고 제어기가 실행 내내 원천을 중단 상태로 판단함 | 감시 계정 DSN에 데이터베이스를 지정하지 않도록 변경(engine_mysqlmes.py monitor_dsn) |
| 2026-11-13 | MySQL | general_log의 Connect 행에 user_host가 '[user] @ host' 형태로 나타나 계정을 읽지 못했고 레플리카의 repl Binlog Dump GTID 스레드가 수집 송신자로 집계됨 | vslice.py의 MySqlSourceLog에서 해당 형식을 파싱하도록 수정하고 수집 송신자 집계 시 Verdandi 계정만 포함하도록 변경 |
| 2026-11-13 | MySQL | 인벤토리 단계에서 columns=*일 때 승인 버전이 0이 되어 대사기가 대기함(reconcile_no_approval) | MySQL 인벤토리 단계에서 3개 테이블의 모든 열이 승인된 상태(approval_version 1)로 수집기를 시작하도록 변경 |
| 2026-11-13 | MySQL | user LIKE 'verdandi%' 필터가 환경 자체 계정인 verdandi까지 일치시킴 | 필터에서 3개 계정의 이름을 정확히 지정하도록 변경 |
| 2026-11-13 | PostgreSQL | DuckDB 스필 경로의 Windows MAX_PATH 초과 및 C1_same_sources_for_1_3_6 확인의 문장 0건 원천 키 비교 결함으로 약속 1 실패됨 | 단축된 출력 경로(D:/vs/pg-r) 적용 및 experiments/vslice/s5_recovery.py에서 문장 발행 원천만 비교하도록 변경 |
| 2026-10-27 | Oracle | 재시작 후 `up()`이 이전 컨테이너 로그의 준비 완료 배너를 인식하여 데이터베이스가 열리기 전에 다음 단계로 진행하였다(ORA-01034). | 이번 시작 이후에 기록된 로그만 읽도록 수정하였다(`docker logs --since`). |
| 2026-10-27 | 공통 | `v4_capacity.py`가 단계별로 `host_ok`를 기록만 하고 사용하지 않아, 다른 프로그램의 방해를 받은 단계가 처리 용량 초과로 판정되어 부하율을 낮출 수 있었다. | `host_ok`가 false인 기준 블록이나 단계는 최대 3회까지 다시 실행하며, 계속 실패하면 램프는 처리 용량 없이 중단된다(`capacity.json`의 `host_retries`, `aborted`). 단위 테스트 4개를 추가했다. |
| 2026-10-27 | PostgreSQL (CDC 비교) | `cdc_matrix.py`에서 시작 실패 시 수집기를 중지하지 않고 오류를 발생시켰으며, 남아 있는 Go 수집기가 공유 싱크에 계속 쓰기를 수행하여 첫 번째 비교 실행을 무효화했다. | 시작 실패 시 수집기를 중지하고, 제한 시간을 900초로 설정하며, 논리 복제 슬롯이 여전히 사용 중이면 실행을 중지한다(`cdc_matrix.py`, `collector_resources.py`) [설정] |
| 2026-10-27 | PostgreSQL (CDC 비교) | 프라이머리가 유휴 상태일 때 스탠바이 수집기가 복제 슬롯을 생성하지 못했다. | 시작 대기 중 프라이머리에서 2초마다 `pg_log_standby_snapshot()`을 호출한다(`PG.nudge`) [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | writer가 중지된 상태에서 재동기화 후 싱크가 이미 원천과 일치하여, S2 하네스의 따라잡기가 재동기화 커밋을 기다리지 않고 GAP이 열려 있는 동안 시점 고정 사본을 요청했다. | 따라잡기가 닫힌 GAP도 기다린다(`catch_up(resyncs=1)`) [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | Admission이 함께 제출된 3개의 소비자 중 두 번째와 세 번째를 `START_RATE_LIMIT`(시작 간격 750 ms)으로 거부했고 S3 하네스에 재시도가 없었다. | 컨트롤러의 내부 예약 경로와 마찬가지로 하네스가 일시적 거부인 `START_RATE_LIMIT` 및 `RESOURCE_EXHAUSTED`를 재시도한다 [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | S5 원천 문장 로그의 테이블 읽기 패턴에 정규식 단어 경계 대신 리터럴 백스페이스 문자가 들어가 전혀 일치하지 않았으며, 첫 번째 S5 실행(`s5-recovery-20261028`)은 두 개의 테이블 읽기 검사를 실효 없이 판정했다. | 패턴을 수정하여 실제 로그와 대조 확인했고(초기 동기화 중 수집기의 37개 스냅샷 읽기 문장이 이제 집계된다), S5를 `s5-recovery-20261028-r2`로 재실행했다 [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | 로그 리더가 여전히 파일을 잡고 있는 동안 이름 변경에 실패하여 재실행이 기존 실행 폴더(`s5-recovery-20261028`)를 재사용했고, 그 일부를 덮어썼다. | 실행 스크립트가 기존 폴더를 거부하며, 해당 폴더는 `s5-recovery-20261028-r2`로 대체되었고 `s5-recovery-20261028-superseded`로 이름을 바꾸었다 [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | 최초 등록된 S6 실행(`s6-least-privilege-20261028`)이 하네스 결함으로 13개 점검 중 4개에서 실패했다: 계정의 이전 세션들이 여전히 종료 중인 동안 세션 한도 점검이 시작되었고, 수집기 계정 점검이 싱크 연결 문자열까지 집계했으며, 고아 복제 슬롯 경로가 의도적으로 싱크를 비우는 동안 원천 수집 지표 점검이 싱크 측 오류까지 집계했고, 인증 전 로그 라인이 세션으로 집계되었다. | 세션 한도 점검이 계정에 세션이 없을 때까지 대기하고, 원천 연결 문자열과 수집 지표의 원천 측만 점검하며, 사용자가 없는 라인은 제외하고 문장이 0개인지 점검한다. `s6-least-privilege-20261028-r2`를 실행했다 [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | 하네스가 `vslice.healthy_stats`에서 고정 한계치를 위해 읽는 `VERDANDI_VS_BIN`을 설정하지 않아 첫 번째 복제 슬롯 감시 실행(`slot-watch-20261028-env-missing`)이 컨트롤러 시작 전에 중단되었고, 정리 단계에서 수집기 슬롯을 삭제하여 원천에 슬롯을 남기지 않았다. | 하네스가 `--bin-dir`로부터 `VERDANDI_VS_BIN`을 설정하고 `slot-watch-20261028`을 실행했다 [설정] |
| 2026-10-28 | PostgreSQL (수직 기능) | 커밋 `511f222`의 자동 보안 검토에서 복제 슬롯 감시가 선언된 슬롯을 이름으로만 비교하고 Verdandi 자체 슬롯의 데이터베이스를 확인하지 않는 점이 발견되었다. `slot-watch-20261028`은 해당 규칙에 따라 통과했다. | 기대 슬롯을 이름, 유형, 출력 플러그인, 데이터베이스로 비교하고, 선언은 `name:physical` 또는 `name:logical:plugin:database` 형식을 취하도록 변경했다. 하네스에 선언된 이름을 재사용하는 단계를 추가하고 `slot-watch-20261028-r2`를 실행했다 [설정]. |
| 2026-10-28 | PostgreSQL (수직 기능) | 1차 시도(`v1-schema-20261028`)에서 13개 점검 중 11개 통과. 하네스가 표본 추출기 문장을 첫 줄에 없는 텍스트로 분류했으나 문장 로그 판독기는 첫 줄만 유지하므로 표본 추출기 문장이 기타로 집계되었고, 승인 직후 점검이 "점검 중 승인 변경됨"으로 폐기되어 `publication_columns` 감지에 19.8초가 소요됨. | 하네스가 첫 줄 접두어로 분류하도록 수정하고, 버전이 변경되어도 승인된 테이블 이름 집합이 유지되면 관측을 비교하도록 `schema_check.go`를 수정한 후 `v1-schema-20261028-r2`를 실행함 [설정] |
| 2026-10-30 | PostgreSQL (대사) | 첫 실행에서 이미 동일한 값(`'R2-' \|\| defect_id`)을 기록하여 재실행(`-r2`) 시 R2 `defect` 주입이 값을 변경하지 못함. | `-r2` 실행 중 고유한 값으로 3개 키 수동 재주입, 하네스가 주입 값에 현재 시간을 포함하도록 수정함 [설정]. 스탠바이 실행은 수정된 하네스를 사용함. |
| 2026-10-30 | PostgreSQL (대사) | 첫 스탠바이 대기 실측에서 약 70커밋/s의 집중 갱신이 부하를 가중시켜 대기 실측에 혼입되었다. 실측을 수동으로 중단하였으며 폴더에 NOTE를 병기하여 보존하였다. | 집중 갱신 빈도를 약 10커밋/s로 낮추고 `reconcile-standby-wait-20261030-default` 및 `-status1s` 재실측을 수행하였다 [설정]. |
| 2026-11-13 | 공통 (수집기) | `Main.event`가 큰따옴표만 처리하여 Windows trust store 경로의 역슬래시가 포함된 `source_tls` 이벤트 발생 시 잘못된 JSON이 생성되고 하네스가 이벤트 읽기를 중단함 | `Main.text`가 역슬래시 및 제어 문자를 이스케이프하도록 수정함 |
| 2026-11-13 | Oracle | 실행 1에서 `online_catalog`의 재구성 실패로 수집기가 매 시작 `exit 1`로 멈췄으나 하네스의 `added` 단계가 수집기 종료 여부를 확인하지 않아 놓침 | `added` 단계에서 수집기가 종료되지 않았는지 확인하도록 수정함 |
| 2026-11-13 | Oracle | 실행 2에서 단일 `126,785`행 `UPDATE` 트랜잭션이 blocking 스냅샷과 함께 다시 마이닝되며 `-Xmx256m` 환경에서 힙 메모리 부족(`OutOfMemoryError`) 발생 | `V1NEW` 컬럼 값을 `10,000`행 단위 트랜잭션으로 분할하여 채우도록 하네스 수정 |
| 2026-11-13 | Oracle | 실행 5에서 유휴 경로에서만 발행되는 `approval_consistent` 이벤트를 대기하여 트래픽 환경에서 `900 s` 후 하네스 대기 중단됨 | 싱크 커서가 해당 버전의 `sink_approval.consistent_pos`에 도달할 때까지 대기하도록 하네스 수정 |
| 2026-11-13 | Oracle | 원천 전송 바이트 기반 행 변환 시 테이블 간 및 `INSPECTION` 내부의 행당 전송 바이트 불일치로 인해 원천 측 처리율이 예산 대비 1.17배로 과다 산정됨 | 스냅샷 문장의 fetch마다 증가하는 `v$sql`의 `rows_processed`를 원천 측 10초 피크 처리율 지표로 전환하고 기존 바이트 기반 변환값은 병행 표기함 |
| 2026-11-13 | Oracle | 원천 컨테이너 재시작 시 `listener.ora` 링크가 일반 파일로 치환 및 삭제되어 TCPS 연결을 상실하는 문제 | `sed -i --follow-symlinks` 적용 및 파일당 `WALLET_LOCATION`을 한 번만 추가하여 재시작 후에도 TCPS 2484 포트를 유지하도록 조치 |
| 2026-11-13 | Oracle | 원천 기동 중(`ORA-01034`) `wait_source` 실행 시 `oracle_rows`가 `sys.exit`로 프로세스를 종료하여 재시도를 중단하는 문제 | `oracle_rows`에서 프로세스 종료 대신 예외를 발생시키도록 수정하여 재시도 루프가 정상 동작하도록 조치 |
| 2026-11-13 | Oracle | `SYS.LOGMNR_GT_*$` 세션 전용 임시 테이블에 발생한 DML 문장으로 인해 `inventory_no_write_statement` 확인에 실패하는 문제 | SYS 소유의 세션 전용 임시 테이블 쓰기를 별도 유형으로 분류하여 영구 객체 쓰기 없음을 검증하고 재귀 문장을 텍스트별로 집계하도록 조치 |
| 2026-11-13 | Oracle | `R8`의 `CREATE TABLE` 및 `DROP TABLE` 문장에 종료자(`;`)가 누락되어 DDL이 실행되지 않고 별도 스레드의 스크래치 커밋 실패(`ORA-00942`)가 발생함 | 문장 종료자(`;`)를 추가하고 최소 3회 커밋을 검증하는 `R8_scratch_commits` 확인 로직을 추가하여 재실행함 |
| 2026-11-13 | Oracle | 제어기의 수집 지표 활성화 시 대사기 허가가 지표 노후화가 아닌 수집 판정을 따르게 되어 `R5` 일시 중지 중에도 대사기 문장이 실행됨 | `v1_reconcile.py`와 동일하게 제어기를 수집 지표 없이 실행하도록 변경하여 재실행함 |
| 2026-11-13 | Oracle (재수집 수명 주기) | 첫 실행(`oracle-resync-life-1`)에서 `RESYNC_PROBE`의 열을 승인했으나 수집기의 `tables=` 목록에서 누락하여 수집하지 못함. 이로 인해 A 단계에서 `LOT`만 실행되어(`resync_empty` 미발생) 혼합 요청을 확인하지 못했고, B 단계는 싱크에서 프로브 행을 대기하다가 중단됨(`300`초). | 수집기의 `tables=` 목록에 `RESYNC_PROBE`를 추가함(기록 실행 `oracle-resync-life-2`) [설정] |
| 2026-11-14 | Oracle | 실행 1(`schema-engines-oracle-1`)에서 거부된 `SELECT`를 판정하는 하네스 패턴이 Oracle 26ai의 `ORA-41900`을 포함하지 않아 확인 1건이 실패함(`SELECT` 자체는 거부됨) | 패턴에 `ORA-41900`을 추가하고 실행 2(`schema-engines-oracle-2`)를 수행함 [설정] |
| 2026-11-14 | MySQL | 수집기 유휴 증명의 후행 DDL gno 누락으로 R5 대사 진행 정지 (900초 지체) | 문서화된 한계로 규정하고 R8 끝에 수집 대상 외 DML 추가 및 대기 확인용 R9 신설 |
| 2026-11-14 | 공통 (제어기) | 대사기 연속 실행으로 스냅샷 허가가 3,600초 동안 계속 밀려 R3 실패 | SnapshotPriorityWindow 도입으로 대사기에 SNAPSHOT_WAITING 반환 및 리스 회수 |
| 2026-11-14 | 공통 (대사기) | 싱크 대기 또는 페이스 대기 초과 시 만료된 리스 상태에서 원천 재확인/청크 읽기가 수행될 수 있는 결함 | 청크당 1회 요청 로직을 제거하고 pacedSource.read 내부의 원천 읽기 직전에 리스를 획득하도록 수정 |
| 2026-11-14 | MySQL | 수집 대상 외 트랜잭션에서 커서 정지를 가정한 R8_cursor_still 확인 항목 실패 | Debezium 동작에 맞춰 커서 전진을 점검하는 R8_cursor_follows로 확인 항목 변경 |
| 2026-11-14 | MySQL | 일반 로그 테이블 비우기 중 복제 노드 UUID 트랜잭션 생성으로 errant GTID 발생 | `v1_reconcile_mysql.py` 및 `vslice.MySqlSourceLog`의 비우기 앞에 `SET SESSION sql_log_bin = 0` 적용, 복제 노드 GTID 상태를 원천 UUID 부분으로 재설정 |

## 7. 리서치 목록
상기 `[근거 필요]` 항목들을 추적하기 위해 하나의 테이블로 정리한다.

| 번호 | 엔진 | 확인할 내용 | 영향을 받는 시험 결정 | 상태 |
| --- | --- | --- | --- | --- |
| R1 | 공통 | 부하 증가 시 오버헤드가 줄어들지 않는다는 가정 | 부하율 1안의 해석 | 미확인 |
| R2 | MySQL | `binlog_row_metadata`의 재시작 없는 런타임 변경 및 다음 binlog 파일 적용 | C0↔C1 조건 전환 | 미확인 |
| R3 | MySQL | C1−C0이 로깅 자체가 아닌 추가 행 메타데이터 비용만 측정한다는 점 | C1−C0 해석 | 미확인 |
| R4 | MySQL | binlog 리더가 `binlog_expire_logs_seconds` 초과 보존을 강제하지 않음 | 자원 상한 | 미확인 |
| R5 | SQL Server | CDC 수집 작업 및 변경 테이블의 원천 엔진 내부 실행 부하 | C1b·C2 해석 | 미확인 |
| R6 | SQL Server | 기본 CDC 보존 기간(4,320분) 및 일일 1회 정리 주기 | 보존 설정의 대표성 | 일부 확인: 기본 4,320분 (`sys.sp_cdc_add_job`, SQL Server 2017 이상 공통 문서; 2026-11-11 확인), 정리 주기 미확인 |
| R7 | SQL Server | SIMPLE 복구 모델에서 미수집 변경으로 인한 로그 비절삭 및 로그 증가 | 자원 상한 [파일럿 후 확정] | 미확인 |
| R8 | SQL Server | Developer edition과 프로덕션 에디션의 CDC 동작 일치 | 결과의 일반화 범위 | 미확인 |
| R9 | SQL Server | 공식 arm64 이미지 부재 및 x86 에뮬레이션 시 지연시간 측정 불가 | 시험 호스트 선택 | 미확인 |
| R10 | Oracle | LogMiner 인스턴스 내부 실행에 따른 원천 부하 | C2 해석 | 미확인 |
| R11 | Oracle | 전체 행 수집을 위한 minimal 및 테이블 수준 supplemental logging 필요 | C1b 정의 | 미확인 |
| R12 | Oracle | FRA 가득 참 발생 시 아카이버 중지 및 쓰기 수용 중단 | FRA 크기·아카이브 정리 주기 | 부분 확인: FRA 가득 참 동안 아카이브 미기록 관측, 쓰기 수용 중단 미관측(docs/RECONCILE-SLOWDOWN-CAUSE-20261114.md) |
| R13 | Oracle | OS 레벨 삭제 시 `V$ARCHIVED_LOG` 잔여 및 RMAN 삭제의 정상 정리 | 아카이브 정리 방식 | 미확인 |
| R14 | Oracle | Oracle Free의 CPU·메모리·데이터 크기 제한과 Enterprise Edition 대변 여부 | 처리 용량과 결과의 일반화 범위 | 일부 확인: 제한치 확인 (Oracle AI Database Free Installation Guide for Linux, Licensing Restrictions, 26ai; 2026-11-11 확인), Enterprise Edition 대변 여부 미확인. 범위 정리: `docs/ORACLE-FREE-SCOPE-20261114.md` 참조. |
| R15 | SQL Server | 수집 작업의 기본 폴링 주기(5 s) 및 수집 지연에 미치는 영향 | 웜업 백로그 한도와 수집 지연 해석 | 일부 확인: 기본 `@pollinginterval` 5 s (범위 0–86399) 확인 (`sys.sp_cdc_add_job`; 2026-11-11 확인), 수집 지연 영향 미측정 |
| R16 | PostgreSQL | 스탠바이의 논리 복제 슬롯은 프라이머리의 실행 중 트랜잭션 기록(running-xacts)이 필요하며, 프라이머리는 WAL 활동이 있을 때만 이를 남긴다 [근거 필요] | 스탠바이 수집기 시작 및 스탠바이에서의 Debezium 운영 절차 | 일부 확인: 스탠바이 복제 슬롯 생성 시 running-xacts 기록 대기 (PostgreSQL 16 문서 §49.2.2; 2026-11-11 확인), WAL 활동이 있을 때만 기록하는지는 미확인 |
| R17 | PostgreSQL | Windows Job 메모리 제한(`JOB_OBJECT_LIMIT_JOB_MEMORY`)은 Job 내 모든 프로세스의 안정 상태 메모리(RSS)가 아닌 커밋 메모리를 계산한다 | 수직 기능의 수집기 Job 메모리 제한(768 MiB) | 확인 (2026-10-28, §2 수집기 Job 메모리) |
| R18 | MySQL | InnoDB 커밋이 `gtid_executed` 반영 전 새 스냅샷에 먼저 가시화되는지 여부 및 지연 상한 존재 여부 | MySQL 가시성 규칙의 상한 설정(현재 상한 미지정, G0 초과 변경은 판정 불가 처리) | 미확인 |
| R19 | SQL Server | S1 가시 규칙(커밋 LSN <= 문장 실행 전 읽은 cdcmax이면 가시)이 갱신, 삭제, 키 이동 갱신, 다중 문장 트랜잭션 및 롤백에서도 유지되는지 여부다. 잠금 기반 READ COMMITTED는 문장 스냅샷이 아니며 스캔 시 행을 누락하거나 두 번 읽을 수 있다. 대사기 7단계(R1~R8)에서 확인한다. | SQL Server 대사기 규칙 (S1은 삽입만 시험함) | 미확인 |
| R20 | SQL Server | AG 장애 조치, 지연된 내구성 및 최적화된 잠금(SQL Server 2025, Azure SQL)이 log_end_lsn 모드가 의존하는 잠금 동작을 변경하는지, 그리고 유휴 원천에서 `sys.fn_cdc_get_max_lsn()`이 전진하는지 여부다. | 선택적 log_end_lsn 모드 및 싱크 대기 대상 | 미확인 |
| R21 | Oracle | O1 규칙 유지 여부(갱신·삭제·다중 문장 트랜잭션·롤백, O1은 삽입만 시험) | Oracle 대사기 정확 규칙 (대사기 7단계 R1~R8에서 확인) | 확인: 갱신·삭제·다중 문장 트랜잭션·롤백에 대한 AS OF SCN 가시성 규칙을 확인하였으며(`docs/R21-ORACLE-SCN-DML-20261114.md`), 대규모 트랜잭션 및 RAC 등은 R22 항목으로 남겨둠. 이전 부분 확인: `R1` 실행에서 단일 문장 갱신, 다중 문장 트랜잭션, 롤백, 삭제가 포함된 8,720건의 커밋과 2,180건의 롤백 아래 214개 청크에서 불일치 및 미결정 청크 없이 O1 규칙의 반례가 나타나지 않았으나 대규모 트랜잭션과 지연 블록 클린아웃 등은 R22 과제로 남음(docs/ORACLE-RECONCILER-R1-R8-20261113.md). MySQL에서도 원천 노드와 복제 노드의 `R1`(커밋 2,160건·롤백 540건, 커밋 2,040건·롤백 510건)에서 불일치가 없었으며 미결정 키 10건씩은 다음 순회로 넘어감(docs/MYSQL-RECONCILER-R1-R9-20261114.md) |
| R22 | Oracle | RAC 인스턴스 간 SCN 전파, Data Guard 스탠바이, 지연 블록 정리가 많은 대형 트랜잭션, 언두 부족 ORA-01555 빈도 | Oracle 대사기 정확 규칙의 적용 범위 (Oracle Free는 RAC·Data Guard 미지원) | 미확인 |
| R23 | MySQL | Debezium 3.7.1.Final 업그레이드 후 Connector/J 26.10.0 환경에서 MySQL 8.0 원천이 정상 동작하고 계속 지원되는지 여부 | 3.7.1 업그레이드 및 MySQL 버전 하한 | 확인 (2026-11-17, 시험 조합 한정): MySQL `8.0.46` 원천에서 core_check `7`/`7` 성립을 확인했으나 드라이버 설명서는 `8.4` 이상 지원을 명시하므로 세부 사항은 `docs/MYSQL80-COMPAT-20261117.md`를 따른다. |
| R24 | SQL Server | Debezium의 SQL Server 커넥터는 데이터가 없을 때 오프셋 commit_lsn을 MAX(start_lsn) WHERE tran_id <> 0x00으로 설정하는데, tran_id = 0x00인 `cdc.lsn_time_mapping` 항목도 포함하는 싱크 대기 목표 L1(`sys.fn_cdc_get_max_lsn()`)에 유휴 원천에서 도달하는지 여부 | 전체 대사기의 싱크 대기(3단계) | 미확인 |
| R25 | SQL Server | 원천 전용 모드에서 D10(base 및 shift5x)의 수 ms 읽기 p99 상승이 실제인지 여부 및 그 원인 | SQL Server의 예산 판정 | 미확인 |
| R26 | Oracle | 주(primary) 데이터베이스에서 장기 운영 시 `log.mining.read.only=true`가 안정적으로 유지되는지 여부(Debezium 문서에서는 인큐베이팅 단계 및 대기(standby) 데이터베이스용으로 설명하며, 여기서는 수 분 동안만 확인됨) | Oracle 수집기 설정에 영향 | 미확인 |
| R27 | Oracle | 조용한 Oracle 원천에서 대사기의 대기가 실제로 얼마나 지속되는지(유휴 확인을 위해 `W` 이후 커밋이 필요하며, 사용자 부하가 없는 Oracle Free에서 약 107초 관측됨) 및 운영 데이터베이스의 백그라운드 커밋 빈도가 이를 짧게 유지하는지 여부 | Oracle에서 대사기 대기 시간에 영향 | 미확인 |

## 8. Debezium 지원 버전 하한 (2026-11-13 조사)

- Verdandi는 Debezium `3.7.1.Final`을 고정하며(`src/intake-pg/pom.xml`; `2026-11-16` 이전까지는 `3.7.0.Final`이었고 SQL Server 스키마 이력 결함으로 인해 업그레이드됨, `docs/MSSQL-SCHEMA-HISTORY-20261116.md`), 아래 표는 `2026-11-13`에 확인한 바와 같이 각 Debezium 시리즈의 출시 페이지(`debezium.io/releases/<series>/`)가 시험된 버전으로 명시한 데이터베이스 버전을 나열한다 [문서 확인].

| DB | 3.7 (현재 사용) | 3.0 | 2.7 | 2.4 | 1.9 |
| --- | --- | --- | --- | --- | --- |
| PostgreSQL | 14, 15, 16, 17, 18 | 12–17 | 12–16 | 10–16 | 10–14 |
| MySQL | 8.0.x, 8.4.x, 9.7 | 8.0.x, 8.4.x, 9.0, 9.1 | 8.0.x, 8.2 | 5.7, 8.0.x | 5.7, 8.0.x |
| SQL Server | 2017, 2019, 2022 | 2017, 2019, 2022 | 2017, 2019, 2022 | 2017, 2019 | 2017, 2019 |
| Oracle | 19c, 21c, 23ai, 26ai | 19c, 21c, 23ai (LogMiner only) | 12c, 19c, 21c | 12c, 19c, 21c | 12c, 19c, 21c |
| Java (connectors) | 17+ | 17+ | 11+ | 11+ | 11+ |

### 8.1 PostgreSQL

- 9.6 이하 버전에는 내장된 pgoutput 플러그인이 없으며(PostgreSQL 10 이상 지원), 대체 수단인 decoderbufs는 원천에 직접 설치해야 하므로 원천에 아무것도 설치하지 않는다는 Verdandi 원칙에 위배되어 실질적으로 사용이 불가능하다 [추론].
- 10–13 버전은 3.7의 시험 대상 목록에 포함되지 않으며, 공식 시험 대상 버전 범위에 머무르려면 이전 Debezium 시리즈(2.x)가 필요하다 [문서 확인].
- Verdandi 제약 조건: 스탠바이에서 수집하려면 PostgreSQL 16 이상이 필요하다(스탠바이의 논리 복제 슬롯, R16) [문서 확인].

### 8.2 MySQL

- 5.7은 2.4 시리즈까지 시험 대상이었으며 3.x에서는 제외되었다 [문서 확인].
- 3.7.0에 포함된 Connector/J는 9.1.0이며(`src/intake-pg/target/lib`), 문서상 MySQL 8.0 이상을 지원한다 [문서 확인: Connector/J 9.1.0 release notes].
- `2026-11-16`부터 Debezium `3.7.1.Final` 도입으로 Connector/J `26.10.0`(이전 `9.1.0`) 드라이버를 적용했다. [관측] 드라이버 설명서는 MySQL `8.4` 이상 지원을 명시한다. [문서 확인] core_check `7`/`7` 성립은 `8.4.11` 및 `8.0.46` 환경에서 각 `1`회 달성했다. [관측] R23 작업은 시험된 해당 조합에 한해 종결 처리하며 세부 근거는 `docs/MYSQL80-COMPAT-20261117.md` 문서를 따른다. [결정]
- Verdandi 제약 조건: GTID 활성화(on), gtid_executed는 1부터 순번이 매겨진 단일 원천 UUID여야 한다 [설정].

### 8.3 SQL Server

- CDC는 Standard 및 Enterprise 에디션 기준 SQL Server 2016 SP1부터 사용 가능하며(Debezium SQL Server 커넥터 문서), 2016 SP1 이전에는 Enterprise 에디션에서만 지원된다 [문서 확인].
- Debezium은 2017 이상 버전을 시험 대상으로 하며, 2016 SP1은 공식 시험 대상 목록에서 제외되어 있다 [문서 확인].
- Express 에디션에는 SQL Server Agent가 없어 CDC 수집 작업을 실행할 수 없으므로, 버전에 관계없이 사용할 수 없다 [근거 필요: Express 에디션의 Agent 부재 공식 문서 확인].
- Verdandi 제약 조건: 문자열 기본 키를 대사하려면 `*_BIN2_UTF8` 정렬 규칙(`src/cdc/reconcile_rules_mssql.go`)이 필요하며, 이는 SQL Server 2019부터 제공되므로 2017에서는 정수 키 테이블만 대사할 수 있다 [근거 필요: UTF-8 정렬 규칙 도입 버전 공식 문서 확인].
- Verdandi 제약 조건: S1 기본 규칙(`fn_cdc_get_max_lsn`)은 추가적인 버전 요구 사항이 없으나, 선택 모드인 `log_end_lsn`은 `sys.dm_db_log_stats`를 사용하므로 SQL Server 2016 SP2 이상이 필요하다 [문서 확인].

### 8.4 Oracle

- 11g는 지원되지 않으며, Debezium Oracle FAQ에 따르면 11g와의 하위 호환성은 최선 노력(best-effort) 원칙으로만 지원하는 것을 목표로 한다 [문서 확인].
- 12c는 2.7 시리즈까지만 시험 대상이었고 3.0부터는 제외되었으며, 3.7.0.Alpha2에서 Oracle 12에 대한 연속 마이닝(continuous mining) 지원이 중단되었으므로 3.7 기준 12c는 실질적으로 지원 범위를 벗어난다 [문서 확인].
- 3.7 기준 실질적으로 사용 가능한 지원 범위는 19c 이상이다 [추론].

### 8.5 정리

| DB | 3.7 기준 공식 하한 | 하한 미만일 때 |
| --- | --- | --- |
| PostgreSQL | 14 | 10–13: 이전 Debezium 시리즈 필요; 9.6 이하: 사용 불가 |
| MySQL | 8.0 (3.7.1 이후 드라이버 명시 기준 8.4) | 5.7: 이전 Debezium 시리즈 필요 |
| SQL Server | 2017 Standard/Enterprise | Express: 버전에 관계없이 사용 불가; 2016 SP1: 시험 대상 목록 제외 |
| Oracle | 19c | 12c: 지원 범위 외; 11g: 사용 불가 |

- 하한 미만의 원천을 지원하려면 엔진별로 이전 Debezium 버전을 별도로 고정해야 하며, 이는 고정된 버전마다 전체 검증 묶음이 추가되는 부담이 발생한다 [추론].
