# 스탠바이 읽기 옵션: 엔진·버전별 전제 조건 (2026-11-11)

## 0. 문서 성격

- 목적: 스탠바이 읽기 옵션에 관한 소유자의 정책(2026-11-11)을 기록하고, 데이터베이스 엔진 및 버전별로 현장이 충족해야 하는 전제 조건과 그 근거를 제시한다.
- 독자: 소유자와 현장 DBA다. PostgreSQL 현장 점검표 `docs/SOURCE-DBA-CHECKLIST-PG.md`는 스탠바이 옵션 항목에서 본 문서를 참조하며, 대사 설계서 `docs/RECONCILIATION-DESIGN-20261030.md` §1에 해당 결정 사항을 기록하였다.
- 버전별 명시 이유: 데이터베이스 파라미터 이름, 기본값, 재시작 필요 여부, 지원 기능이 데이터베이스 버전마다 상이하므로 각 전제 조건은 확인 기준 버전을 명시한다.
- 근거 확인 기준일 및 방법: 근거 확인일은 2026-11-11이다. 벤더 공식 문서와 PostgreSQL 원본 코드를 직접 확인한 후, 외부 검토 도구 두 종으로 3회 및 1회의 교차 검토를 수행하였다. 교차 검토에서 채택한 모든 사실은 반영 전 원문 확인을 거쳤다. 검토 과정에서 제기되었으나 확인되지 않은 주장은 사실로 채택하지 않고 `[근거 필요]` 또는 `[추론]`으로 유지하였다.
- 기준 시험 환경 이미지 버전:
  - PostgreSQL 16 (시험 클러스터 16.15, 프라이머리 1대 + 물리 스탠바이 1대) `[설정]`
  - MySQL 8.4 (`mysql:8.4`) `[설정]`
  - SQL Server 2022 Developer `[설정]`
  - Oracle Database Free release 23.26.3.0.0: Oracle 공식 문서는 23.26.x 릴리스를 "Oracle AI Database 26ai"로 명명하므로(앞자리 23은 주 버전, 26은 릴리스 업데이트 연도; 출처: Oracle 26ai Upgrade Guide, "Oracle Database release numbers"), 기존 Eidos 문서의 "23ai Free" 표기는 이 26ai (23.26.3) Free 릴리스를 의미한다 `[문서 확인]`.
- 현장 운영 대상 기타 버전: PostgreSQL 14–18, MySQL 8.0 및 8.4, SQL Server 2019/2022/2025, Oracle 19c 및 26ai는 각 엔진별 버전 표에서 다룬다.
- 근거 태그: 본 문서의 모든 사실 문장과 표 행은 다음 태그 중 하나를 명시하며, `[근거 필요]` 항목은 추후 확인 시 출처와 날짜로 대체한다.

| 태그 | 설명 |
| --- | --- |
| `[문서 확인]` | 명시된 버전의 벤더 공식 문서나 원본 코드에서 확인된 사실이다. |
| `[검증됨]` | Eidos 자체 시험을 통해 입증된 동작이다. |
| `[관측]` | 시험 과정에서 직접 측정한 결과이다. |
| `[설정]` | Eidos 시험 환경의 구성 설정이다. |
| `[추론]` | 공식 문서에 명시되지 않았으나 문서화된 동작으로부터 도출한 추론이다. |
| `[제안값]` | 벤더 권고가 아닌 Eidos가 제안하는 수치 또는 공식이다. |
| `[근거 필요]` | 공식 출처에서 아직 확인되지 않은 항목이다. |
| `[코드 확인]` | 파일과 라인이 명시된 Eidos 자체 원본 코드에서 확인된 사실이다. |

## 1. 정책

1. 기본 경로는 프라이머리다. 현장에 프라이머리만 존재하는 경우 Eidos는 프라이머리에서 동작하며, 모든 현장은 이 기본 경로로 실행할 수 있어야 한다(소유자 결정).
2. 스탠바이 읽기는 Eidos의 옵션이다. 현장이 본 문서에 수치로 명시된 전제 조건을 충족하는 경우에만 활성화한다(소유자 결정).
3. 전제 조건 설계 원칙: 각 조건은 데이터베이스 자체가 해당 기능에 요구하는 사양이거나 고가용성(HA) 환경에서 이미 적용 중인 설정이다. 현장 DBA가 합리적이라고 판단하고 큰 작업 없이 적용할 수 있는 수준이어야 하며, 현장에 무리한 조건은 채택하지 않는다(소유자 결정).
4. 옵션 분리 적용: 엔진별로 (a) 수집기의 읽기 작업을 스탠바이로 이전하는 것과, (b) 대사기의 청크 읽기 작업을 스탠바이로 이전하는 것을 분리하여 판단한다. 엔진에 따라 한쪽만 허용될 수 있다(Oracle은 대사기만 허용, §6 참조).
5. 운영 중 게이트: 스탠바이의 지연시간이 임계값을 초과하면 대사기는 대기하며, 프라이머리로 대체(fall back)하지 않는다. 원천 보호를 최우선으로 한다(설계 규칙, 미구현; 항목 7 참조).
6. 페일오버 시 조치: Eidos가 페일오버를 감지하면 스탠바이 수집 및 대사를 즉시 중단하고 조건을 재확인한 후에만 재개한다. 이는 데이터베이스의 제약이 아닌 Eidos의 자체 정책이며 그 이유는 다음과 같다:
   - PostgreSQL 16: 스탠바이에 생성된 논리적 복제 슬롯은 해당 스탠바이가 페일오버되어 프라이머리가 된 후에도 디코딩을 계속 유지한다(비활성 복제 슬롯 및 연결된 `pg_recvlogical` 모두 포함하며 페일오버 전후의 행 디코딩 유지; 출처: PostgreSQL REL_16_STABLE `src/test/recovery/t/035_standby_logical_decoding.pl`, promotion 절) `[문서 확인]`. 그러나 다른 스탠바이가 프라이머리가 되는 경우 새 프라이머리에는 해당 복제 슬롯이 존재하지 않는다(16에는 복제 슬롯 동기화가 없음, §3.3) `[추론]`.
   - MySQL: Eidos MySQL 수집기는 위치를 단일 원천 서버 UUID 및 연속적인 GTID `1-N`으로 표현한다(주석 "The test environment resets GTIDs so one source UUID with contiguous numbers holds", 정규표현식 `^([0-9a-fA-F-]{36}):1(?:-(\d+))?$`), `src/cdc/mysql.go:23-27` `[코드 확인]`. 페일오버 후에는 GTID 집합에 다른 서버 UUID가 나타나므로 현재 수집기가 이를 일치시키지 못한다 `[추론]`.
7. 사전 조건 자동 점검 및 운영 중 지속 모니터링은 향후 설계 목표이며 현재는 구현되지 않았다(계획). 항목 5의 지연 게이트와 항목 6의 페일오버 감지·중단도 현재 코드에 없다(`src/cdc/reconcile.go`, `src/cdc/mysql.go`) `[코드 확인]`. 구현 전까지는 현장의 페일오버 절차에 Eidos 스탠바이 작업 중단을 포함하고, 지연 확인은 현장 감시로 수행해야 옵션을 적용할 수 있다 `[제안값]`.
8. 스탠바이 옵션의 원천 보호 효과 입증 근거는 해당 옵션의 전제 조건을 충족하는 환경에서 별도로 측정하며, 옵션의 조건이 해당 시험의 조건이 된다. 현재 시험 환경은 두 PostgreSQL 노드가 동일한 VM 디스크를 공유하므로 측정 전 이를 해소하거나 적용 범위의 한계로 명시해야 한다 `[설정]`.
9. 마이너 릴리스에서도 스탠바이 동작이 변경되므로 메이저 버전뿐만 아니라 마이너 버전을 함께 기록한다(예시는 §3 참조).

## 2. 엔진별 적용 범위 요약

| 엔진 | 스탠바이 수집기 | 스탠바이 대사기 | 에디션·라이선스 조건 | 프라이머리에 미치는 영향 | 페일오버 후 |
| --- | --- | --- | --- | --- | --- |
| PostgreSQL | 16부터 가능 (13–15 버전 불가; 스탠바이의 논리적 디코딩은 16에 신규 도입됨, PostgreSQL 16 릴리스 노트) `[문서 확인]` | 14–18 버전 가능 (핫 스탠바이 읽기 질의) `[문서 확인]` | 별도 에디션 및 라이선스 조건 없음 | `hot_standby_feedback=on` 설정 시 프라이머리의 데드 튜플 정리 지연으로 테이블 팽창이 발생할 수 있으나 프라이머리에서 직접 질의를 수행하는 것보다 나쁘지 않음(PostgreSQL 16 문서, Hot Standby) `[문서 확인]` | §1 항목 6 참조 |
| MySQL | 레플리카(replica)가 자체 바이너리 로그를 기록하는 경우(`log_bin` 활성화, `log_replica_updates=ON`) 가능 `[문서 확인]` | 가능 `[문서 확인]` | 상용 에디션 라이선스 조건 미확인 `[근거 필요]` | 기본 비동기 복제에서는 레플리카 읽기가 원천 커밋을 지연시키지 않음; 준동기 복제는 원천 커밋이 레플리카 수신을 대기하므로 별도 확인 필요 `[문서 확인]`; 레플리카 읽기가 원천 서버의 purge를 지연시키는지 공식 언급 없음 `[근거 필요]` | §1 항목 6 참조 |
| SQL Server | CDC는 프라이머리에서만 활성화 가능; 변경 테이블은 CDC 함수로 읽기 가능 보조 복제본(readable secondary)에서 읽을 수 있으므로 수집기의 변경 테이블 읽기는 보조 복제본으로 이전 가능하며 CDC 작업은 프라이머리에 유지됨 `[문서 확인]` | 읽기 가능 보조 복제본에서 가능 `[문서 확인]` | Always On 가용성 그룹 필요(Enterprise 에디션; Standard의 Basic AG는 미지원); 데이터 조회를 제공하는 읽기 가능 보조 복제본은 전체 라이선스 필요 `[문서 확인]` | 14바이트 행 오버헤드 발생; 보조 복제본의 장시간 질의가 프라이머리의 고스트 정리, 로그 잘라내기, ADR 버전 저장소 정리를 지연시킬 수 있음 `[문서 확인]` | 새 프라이머리에 CDC 작업이 없으면 생성해야 함(§5.3) `[문서 확인]` |
| Oracle | LogMiner의 스탠바이 동작에 관한 공식 근거 없음 → 검증 전까지 Eidos 적용 대상에서 제외함(Eidos 자격 요건이며 Oracle의 공식 금지 주장은 아님) `[근거 필요]` | Active Data Guard 환경에서만 가능(Enterprise Edition 유료 옵션, 프라이머리 및 스탠바이 모두 라이선스 필요) `[문서 확인]` | Free 및 XE 에디션은 Data Guard를 지원하지 않으므로 Eidos 시험 환경(Free)에서 스탠바이 옵션 확인 불가 `[문서 확인]` | 프라이머리의 언두(undo) 보존 공간이 스탠바이 질의 시간을 수용할 수 있어야 함(§6 참조) | §1 항목 6 참조 |

기본 경로는 프라이머리이며 스탠바이는 수치 조건을 충족할 때 활성화한다는 정책 틀은 4개 엔진 모두에 동일하게 적용되며, 엔진별로 전제 조건 표만 상이하다.
표의 "가능"은 데이터베이스 기능 기준이다. 현재 Eidos 대사기 구현은 PostgreSQL 전용이며, MySQL·SQL Server·Oracle 대사기는 구현되지 않았다(`src/cdc/reconcile.go`) `[코드 확인]`.

## 3. PostgreSQL

### 3.1 조건 표 (스탠바이 옵션, PostgreSQL 16 기준)

| # | 조건 | 수치·설정 | 적용 대상(수집기·대사기) | 근거 | 현장 조치 |
| --- | --- | --- | --- | --- | --- |
| 1 | 데이터베이스 버전 | 수집기 16 이상, 대사기 14 이상 (13 버전은 2025-11-13 공식 지원 종료됨; 14–18 지원; 출처 postgresql.org 버전 정책). 마이너 버전을 기록함 `[문서 확인]`. | 수집기, 대사기 | postgresql.org 버전 정책 `[문서 확인]` | 마이너 버전을 확인하고 기록한다. |
| 2 | `wal_level` | 스탠바이 자체 및 프라이머리 모두 `logical`. 스탠바이 디코딩 시 "logical decoding requires wal_level >= logical" 오류 및 추가로 "wal_level >= logical on the primary" 요구. 재시작 필요. 기본값 `replica`. | 수집기 | PostgreSQL REL_16_STABLE `src/backend/replication/logical/logical.c` `CheckLogicalDecodingRequirements`, PG16 문서 runtime-config-wal `[문서 확인]` | 프라이머리에 `logical` 설정이 이미 필요한 기본 프라이머리 경로와 동일하게 조치한다. |
| 3 | `hot_standby` | `on` (PostgreSQL 기본값, 서버 시작 시에만 설정 가능) | 수집기, 대사기 | PG16 문서 runtime-config-replication `[문서 확인]` | 기본값 유지 여부를 확인한다. |
| 4 | `hot_standby_feedback` | 스탠바이에서 `on`. PG16 문서 §49.2.2는 스탠바이 논리적 디코딩 시 "스탠바이에서 설정해야 한다(should be set on the standby)"고 명시함; 기본값 `off` `[문서 확인]`. Eidos 스탠바이 옵션의 필수 조건으로 지정함 `[제안값]`. `postgresql.conf` 또는 서버 명령줄에서 설정하므로 reload로 적용되며 재시작은 필요 없음 `[문서 확인]`. | 수집기, 대사기 | PG16 문서 §49.2.2 `[문서 확인]`, Eidos 필수 요건 `[제안값]` | 변경 후 reload를 수행한다. |
| 5 | 물리 복제 슬롯 | 프라이머리와 스탠바이 간 물리 복제 슬롯 사용. PG16 문서 §49.2.2에서 "강력히 권장(highly recommended)"함; 미사용 시 피드백은 연결 유지 중에만 동작하며 재시작 시 피드백 중단으로 필수 카탈로그 행이 제거되어 스탠바이의 논리적 복제 슬롯이 무효화될 수 있음 `[문서 확인]`. Eidos 필수 조건으로 지정함 `[제안값]`. 일반적인 HA 구성 항목임. | 수집기, 대사기 | PG16 문서 §49.2.2 `[문서 확인]`, Eidos 필수 조건 `[제안값]` | 프라이머리와 스탠바이 간 물리 복제 슬롯을 생성하고 활성화한다. |
| 6 | `max_slot_wal_keep_size` | 양쪽 노드 모두 유한한 값으로 설정. 기본값 `-1`은 무제한 WAL 보존을 뜻함 `[문서 확인]`. Eidos 스탠바이 옵션은 `-1`을 허용하지 않음 `[제안값]`. Eidos 시험 환경 설정값은 256MB임 `[설정]`. | 수집기, 대사기 | PG16 문서 runtime-config-replication `[문서 확인]`, Eidos 시험 클러스터 `[설정]` | 점검표 `docs/SOURCE-DBA-CHECKLIST-PG.md` §2 절차에 따라 유한한 크기로 설정한다. |
| 7 | 스탠바이 파라미터 하한선 | `max_connections`, `max_prepared_transactions`, `max_locks_per_transaction`, `max_wal_senders`, `max_worker_processes` 값이 프라이머리 값 이상이어야 함. WAL에 기록된 프라이머리 값이 더 큰 경우 핫 스탠바이는 경고를 기록하고 복구를 멈춘다(복구를 재개하면 서버가 종료됨). 설정 변경 후 스탠바이 재시작 필요 `[문서 확인]`. (복구를 멈출 경우 Eidos의 수집 지연과 대사 기준점 전진이 중단됨 `[추론]`). | 수집기, 대사기 | PG16 문서 Hot Standby §27.4.3 `[문서 확인]`, Eidos 영향 `[추론]` | 프라이머리 설정값 이상으로 파라미터를 조정한 후 스탠바이를 재시작한다. |
| 8 | `output_plugin_libraries` | `pgoutput` 라이브러리를 포함해야 함. 마이너 릴리스 14.24, 15.19, 16.15, 17.11, 18.6(2026-08-13 릴리스)에 신규 도입됨; 기본값이 `'pgoutput, test_decoding'`이므로 변경하지 않은 현장은 조치 불필요함. 파라미터 설명에는 적용 방식이 명시되지 않았으나, 문서의 오류 예시 HINT가 목록에 추가한 뒤 서버 설정을 reload하라고 안내함 `[문서 확인]`. | 수집기 | 14.24, 16.15, 18.6 릴리스 노트 직접 확인 `[문서 확인]`, 15.19 및 17.11 교차 검토 `[근거 필요]` | 기본값을 유지하거나 목록에 `pgoutput`이 포함되어 있는지 확인한다. |
| 9 | `UNLOGGED` 테이블 | `UNLOGGED` 테이블의 내용은 스탠바이로 복제되지 않으므로 스탠바이 대사 대상에서 제외함(프라이머리에서 대사하거나 대사 대상에서 제외) `[문서 확인]`. | 대사기 | PG16 문서 CREATE TABLE, UNLOGGED ("The contents of an unlogged table are also not replicated to standby servers.") `[문서 확인]` | 대사 대상에서 `UNLOGGED` 테이블을 제외한다. |
| 10 | 재생 지연 게이트 | 바이트 단위 `pg_wal_lsn_diff(<primary current LSN>, <standby replay LSN>)` 및 `pg_stat_replication.replay_lag`(인터벌)로 측정함. 임계값: 현장별 `B_bytes` / `B_seconds` 설정; 초기 제안값은 "평시 재생 지연 p99 ≤ 1초"이며 스탠바이 측정 후 확정함 `[제안값]`. `now() - pg_last_xact_replay_timestamp()` 단독 사용 금지(유휴 원천에서는 밀린 작업 없이도 수치가 계속 증가함 `[추론]`). | 수집기, 대사기 | Eidos 초기 제안값 `[제안값]`, 유휴 원천 왜곡 `[추론]` | 지연 모니터링 질의를 구성하고 현장 임계값을 설정한다. |
| 11 | 복구 충돌 예산 | `max_standby_streaming_delay` 기본값 30초 (아카이브 WAL은 `max_standby_archive_delay`). 이는 충돌 질의들이 공유하는 복구 재생 대기 시간의 상한선이며 질의당 30초 보장이 아님 `[문서 확인]`. 대사기의 최대 청크 트랜잭션 시간 및 허용 취소율은 셰이크다운 측정 후 설정하며, `pg_stat_database_conflicts` 변화량과 `pg_stat_activity.xact_start` 경과 시간을 모니터링함 `[제안값]`. | 대사기 | PG16 문서 runtime-config-replication, Hot Standby `[문서 확인]`, Eidos 설정 지침 `[제안값]` | 대사기 청크 크기와 실행 시간을 조정하고 충돌 지표를 모니터링한다. |
| 12 | 호스트 및 스토리지 분리 | 스탠바이가 프라이머리와 디스크를 공유하지 않는 현장을 적격으로 판정함 `[제안값]`. 시험 환경에서는 두 노드가 단일 VM 디스크를 공유하여 대사기 읽기 부하가 프라이머리 쓰기 부하로 전이되는 경로로 의심됨 `[추론]`. 일반적인 HA 현장은 이미 분리되어 있음. 옵션 적용을 위해 인프라를 재구성하도록 요구하지 않으며, 공유 현장은 프라이머리 기본 경로를 사용함 `[제안값]`. | 수집기, 대사기 | 시험 환경 사후 분석 `[추론]` | 기존 구성의 호스트 및 스토리지 분리 여부를 확인한다. |

- 참고: `hot_standby_feedback`은 vacuum 정리 레코드에 의한 충돌만 방지한다 `[문서 확인]`. 프라이머리의 `AccessExclusive` 락(DDL 포함) 및 테이블스페이스/데이터베이스 삭제로 인한 충돌은 여전히 스탠바이 질의를 취소시키므로, 대사기 질의 취소 가능성은 여전히 존재한다(PG16 문서 Hot Standby §27.4.2) `[문서 확인]`. 복제 충돌로 취소된 문장은 해당 청크만 재시도한다(`docs/RECONCILIATION-DESIGN-20261030.md` §6).

### 3.2 스냅샷과 위치

- 스탠바이 대사기는 `REPEATABLE READ READ ONLY` 트랜잭션을 시작하기 전에 별도 문장으로 L0(재생 위치, `pg_last_wal_replay_lsn()`)을 읽고, 트랜잭션의 첫 문장에서 `pg_current_snapshot()`과 함께 L1(수신 위치, `pg_last_wal_receive_lsn()`; 스트리밍 중이 아니어서 NULL이면 `pg_last_wal_replay_lsn()`)을 읽는다(`docs/RECONCILIATION-DESIGN-20261030.md` §3, `src/cdc/reconcile.go` `readChunk`) `[코드 확인]`.
- 마지막 커밋 LSN이 L0과 L1 사이에 위치하는 키는 판정 불가 키로 분류하며 다음 바퀴에서 다시 확인한다(`docs/RECONCILIATION-DESIGN-20261030.md` §3, 단위 시험 `src/cdc/reconcile_rules_test.go`) `[검증됨]`.
- 트랜잭션 내부에서 스냅샷이 확정된 후 읽은 재생 LSN은 스냅샷에 포함되지 않은 후속 커밋까지 반영한 위치일 수 있다 `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E1).
- `REPEATABLE READ` 격리 수준은 첫 번째 문장에서 스냅샷을 고정하지만 `pg_last_wal_replay_lsn()`은 복구 재생 진행 상황을 계속 보고하기 때문이다 `[추론]`.
- 따라서 스냅샷과 해당 LSN은 상호 결합되지 않으며, 스냅샷 확정 전에 별도로 측정한 L0만이 유효한 하한선 역할을 수행할 수 있다(출처: PG16 문서 Transaction Isolation §13.2.2, System Administration Functions) `[추론]`.

### 3.3 페일오버와 복제 슬롯

- PostgreSQL 16: 페일오버 시 동작은 §1 항목 6에 기술된 바와 같다 `[문서 확인]`. Eidos는 페일오버 감지 시 수집 및 대사 작업을 중단하고 조건을 재확인한다.
- PostgreSQL 16에는 페일오버 복제 슬롯 동기화 기능이 없다 `[문서 확인]`.
- PostgreSQL 17 추가 기능: 복제 슬롯에 대한 `failover` 옵션, `sync_replication_slots`, `synchronized_standby_slots`, `pg_sync_replication_slots()` 함수가 도입되었다 `[문서 확인]`.
- 이 기능들은 물리 복제 슬롯과 `hot_standby_feedback` 설정을 필수로 요구한다("mandatory"/"must") `[문서 확인]`.
- 동기화된 복제 슬롯은 핫 스탠바이에서 디코딩하거나 제거할 수 없다(PG17 문서 §47.2.3, release-17) `[문서 확인]`.
- 이는 프라이머리에 생성된 복제 슬롯을 스탠바이로 동기화하는 기능이며, 스탠바이에 직접 생성한 복제 슬롯과는 구분된다 `[추론]`.
- `pg_replication_slots` 뷰: `conflicting` 컬럼은 16 버전에 이미 존재한다 `[문서 확인]`.
- `invalidation_reason`(`wal_removed`, `rows_removed`, `wal_level_insufficient` 등의 값), `synced`, `failover` 컬럼은 17 버전에 추가되었다 `[문서 확인]`.
- PostgreSQL 18 추가 기능: `idle_replication_slot_timeout` 파라미터가 도입되었다 `[문서 확인]`.
- `idle_replication_slot_timeout`의 기본값은 0(비활성화)이다 `[문서 확인]`.
- 활성화 시 복제 슬롯 무효화는 체크포인트 시점에 발생하므로 다음 체크포인트까지 무효화 처리가 지연될 수 있다 `[문서 확인]`.
- WAL을 보존하지 않는 복제 슬롯과 스탠바이의 동기화된 복제 슬롯(`synced=true`)은 적용 대상에서 제외된다 `[문서 확인]`.
- 현장에서 이 설정을 활성화하는 경우 수집기의 허용 중단 시간은 이 설정값보다 짧아야 한다(PG18 문서 runtime-config-replication의 무효화 동작에서 도출) `[추론]`.

### 3.4 버전별 차이

| 버전 | 스탠바이 수집기 | 스탠바이 대사기 | 차이 |
| --- | --- | --- | --- |
| 13 | 불가 | 가능 (지원 대상 외 버전) | 2025-11-13 공식 지원 종료됨 `[문서 확인]`. |
| 14–15 | 불가 (스탠바이 논리적 디코딩은 16 신규 기능) | 가능 | `output_plugin_libraries` 파라미터는 14.24 및 15.19부터 도입됨 `[문서 확인]`/`[근거 필요]`. `max_slot_wal_keep_size` 파라미터는 13 버전부터 지원됨 `[문서 확인]`. |
| 16 (시험 버전) | 가능 (§3.1 조건 충족 시) | 가능 | `vacuum_defer_cleanup_age` 파라미터가 16 버전에서 제거됨(release-16) `[문서 확인]`. 마이너 릴리스 패치: 16.9(2025-05-08)에서 핫 스탠바이가 아닌 스탠바이의 복제 슬롯 복원 및 카탈로그 xmin 과도 전진 수정; 16.15(2026-08-13)에서 페일오버 중 스탠바이 논리적 디코딩의 타임라인 경합("requested WAL segment has already been removed" 오류 발생 시 재시도 성공) 수정 및 `output_plugin_libraries` 추가 `[문서 확인]`. |
| 17 | 가능 | 가능 | 페일오버 복제 슬롯 동기화 도입 (§3.3 참조) `[문서 확인]`; `pg_replication_slots` 뷰 신규 컬럼 추가 `[문서 확인]`; `output_plugin_libraries`는 17.11부터 도입됨 `[근거 필요]`. |
| 18 | 가능 | 가능 | `idle_replication_slot_timeout` 파라미터 도입 `[문서 확인]`; `pg_recvlogical --enable-failover` 명령 추가(release-18) `[문서 확인]`; `output_plugin_libraries`는 18.6부터 도입됨 `[문서 확인]`. |

### 3.5 복제 슬롯 생성 시점

- 스탠바이에서 논리적 복제 슬롯을 생성할 때 프라이머리가 트랜잭션 실행(running-transactions) 레코드를 기록할 때까지 대기한다 `[문서 확인]`.
- 프라이머리에서 `pg_log_standby_snapshot()` 함수를 실행하면 이 대기 과정을 가속할 수 있다(PG16 문서 §49.2.2) `[문서 확인]`.
- 현장의 상세 수행 절차는 `docs/SOURCE-DBA-CHECKLIST-PG.md` §3에 기술되어 있다.

## 4. MySQL

MySQL 기준 버전은 8.4(LTS)이며, Eidos 시험 이미지는 `mysql:8.4`이다 `[설정]`.
스탠바이에서 읽기 작업을 수행할 때 대상 노드는 레플리카(replica)다.

### 4.1 조건 표

| # | 조건 | 수치·설정 | 적용 대상(수집기·대사기) | 근거 | 현장 조치 |
| --- | --- | --- | --- | --- | --- |
| 1 | 버전 지원 | 8.4 (LTS) 기준. 8.0은 §4.4의 추가 확인을 거쳐 허용 | 수집기·대사기 | mysql.com EOL 공지(8.0은 2026-04-21부터 Sustaining Support) [문서 확인] | 마이너 버전을 기록하고, 8.0 현장은 §4.4 항목을 추가로 확인한다 [제안값] |
| 2 | 레플리카 바이너리 로그 활성화 | `log_bin=ON`, `log_replica_updates=ON` | 수집기 | 8.4 문서 replication-options-binary-log | 파라미터 적용 및 인스턴스 재시작 [문서 확인] |
| 3 | GTID 자동 위치 지정 | 양 서버 `gtid_mode=ON`, `enforce_gtid_consistency=ON`, 레플리카의 원천 채널에 `SOURCE_AUTO_POSITION=1` | 수집기·대사기 | 8.4 문서 replication-gtids-auto-positioning | 양 서버 GTID 모드 확인, 레플리카 채널의 자동 위치 지정 활성화 [문서 확인] |
| 4 | 커밋 순서 보존 | `replica_preserve_commit_order=ON`, `replica_parallel_type=LOGICAL_CLOCK`(8.4 기본값, 파라미터 자체는 사용 중단) | 수집기·대사기 | 8.4 문서 replication-options-replica [문서 확인] | 8.4는 기본값 유지를 확인하고, 변경이 필요할 때만 복제 어플라이어 정지 후 적용한다 [제안값] |
| 5 | 커밋 순서 보존 예외 배제 | 복제 필터 미사용, InnoDB 엔진 사용, 그룹 복제 외부 원천 배제 | 수집기·대사기 | 8.4 `replica_preserve_commit_order` Notes | 필터 제거 및 대상 테이블 InnoDB 확인 [제안값] |
| 6 | 복제 필터 금지 | 복제 필터 없음 | 수집기·대사기 | 8.4 문서 replication-gtids-concepts, `SHOW REPLICA STATUS` | 레플리카 복제 필터 전면 배제 [문서 확인] |
| 7 | 레플리카 직접 쓰기 방지 | `super_read_only=ON` | 수집기·대사기 | 8.4 문서 server-system-variables (`read_only`, `super_read_only`) [문서 확인]; 레플리카 로컬 쓰기는 레플리카 UUID를 `gtid_executed`에 추가하여 현재 수집기의 단일 UUID 해석과 맞지 않음(`src/cdc/mysql.go`) [코드 확인] | `super_read_only` 적용 또는 현장 규칙 수립 [제안값] |
| 8 | 준동기 복제 확인 | 준동기 복제 사용 여부 확인(사용 시 별도 검증) | 수집기·대사기 | 8.4 문서 replication | 준동기 복제 사용 현장은 레플리카 읽기의 원천 커밋 영향을 별도로 검증한다 [제안값] |
| 9 | 레플리카 바이너리 로그 보관 주기 | `binlog_expire_logs_seconds` 사이징 및 자동 퍼지 관리 | 수집기 | 8.4 문서 `PURGE BINARY LOGS` 및 파일 미보존 특성 | 사이징 수식 적용 및 수동 퍼지 통제 절차 수립 [제안값] |
| 10 | 지연 게이트 | GTID 셋 포함 여부 및 현장 임계치 `B` | 수집기·대사기 | 8.4 문서 GTID functions 및 `SHOW REPLICA STATUS` | GTID 확인 함수 적용 및 현장 임계치 `B` 설정 [제안값] |
| 11 | 현재 수집기 호환성 | 레플리카 `binlog_format=ROW`, `binlog_row_image=FULL`, `binlog_row_metadata=FULL`(8.4 기본값 `MINIMAL`), `gtid_executed`가 단일 UUID `uuid:1-N` 형태 | 수집기 | `src/cdc/mysql.go`(컬럼 이름을 `ColumnNameString()`으로 읽음, GTID 정규표현식) [코드 확인] | 설정값과 GTID 형태를 확인한다. 맞지 않는 현장은 적격하지 않은 것으로 판정하며, 운영 GTID를 초기화하도록 요구하지 않는다 [제안값] |

- 8.0은 2026-04-21부터 Oracle Sustaining Support 상태다(mysql.com EOL 공지) `[문서 확인]`.
- 8.4 프리미어 및 익스텐디드 지원 종료일은 Oracle 원문에서 확인되지 않았다 `[근거 필요]`.
- 레플리카의 바이너리 로그는 `log_bin`이 활성화되어 있어야 하고(기본값 ON), `log_replica_updates=ON`이어야 한다(8.4 문서 replication-options-binary-log) `[문서 확인]`.
- `log_replica_updates`는 기본값이 ON이며, 전역 변수이고 동적 변경이 불가능하여 서버 재시작이 필요하다(8.4 문서 replication-options-binary-log) `[문서 확인]`.
- 자동 위치 지정을 사용하려면 원천 서버와 레플리카 양쪽 모두 `gtid_mode=ON`이어야 하고, 레플리카의 원천 채널에 `SOURCE_AUTO_POSITION=1`(기본값 OFF)을 지정한다(8.4 문서 replication-gtids-auto-positioning) `[문서 확인]`. Eidos 스탠바이 옵션은 이를 전제 조건으로 둔다 `[제안값]`.
- 레플리카가 새 원천 서버에 연결할 때 자신의 GTID 셋을 전송하고 누락된 트랜잭션만 수신한다(8.4 문서 replication-gtids-auto-positioning) `[문서 확인]`.
- 원천 서버가 필요한 GTID를 이미 퍼지한 경우 복제가 시작되지 않는다(`ER_SOURCE_HAS_PURGED_REQUIRED_GTIDS`)(8.4 문서 replication-gtids-auto-positioning) `[문서 확인]`.
- `replica_preserve_commit_order=ON`(8.0.27부터 기본값 ON)은 `replica_parallel_type=LOGICAL_CLOCK`(8.4 기본값; 8.0.27 이전 기본값은 `DATABASE`)을 요구한다(8.4 문서 replication-options-replica) `[문서 확인]`.
- `replica_parallel_workers` 기본값은 4다(8.4 문서 replication-options-replica) `[문서 확인]`.
- `replica_preserve_commit_order`가 ON이고 워커가 2개 이상이면 트랜잭션은 릴레이 로그 순서대로 커밋된다(8.4 문서 replication-options-replica) `[문서 확인]`.
- 8.4에서 `replica_parallel_type`은 사용 중단(deprecated) 상태이며 이후 `LOGICAL_CLOCK`만 사용될 예정이다(8.4 문서 replication-options-replica) `[문서 확인]`.
- `replica_preserve_commit_order` 또는 `replica_parallel_type` 변경은 서버 재시작이 필요 없으나 모든 채널의 복제 어플라이어를 먼저 정지해야 한다(8.4 문서 replication-options-replica) `[문서 확인]`.
- 8.4 문서의 `replica_preserve_commit_order` Notes에 따르면 레플리카의 바이너리 로그 필터(예: `--binlog-do-db`) 사용 시 순서와 이력이 보존되지 않는다 `[문서 확인]`.
- 비트랜잭션 DML은 순서가 보장되지 않아 간극이 발생할 수 있다 `[문서 확인]`.
- 원천 서버에서 롤백된 트랜잭션 엔진과 비트랜잭션 엔진 혼용 비 XA 트랜잭션을 문장 기반 복제로 적용하면 순서가 달라질 수 있다 `[문서 확인]`.
- 8.4.4 이상 그룹 복제에서 새 멤버가 조인하는 동안 비동기 채널을 통해 외부 원천 트랜잭션을 적용하는 그룹 프라이머리는 충돌 없는 트랜잭션의 순서를 보장하지 않는다("no actual divergence") `[문서 확인]`.
- `replica_preserve_commit_order`는 `Exec_master_log_pos` 지연을 방지하지 못한다 `[문서 확인]`.
- 레플리카에 복제 및 바이너리 로그 필터를 두지 않고, 대사 대상 테이블은 InnoDB(트랜잭션 엔진)를 사용하며, 그룹 복제 외부 원천 토폴로지는 제외하거나 별도 검증해야 한다 `[제안값]`.
- 필터링된 트랜잭션의 GTID도 `gtid_executed`에 유지되며, 바이너리 로그가 꺼져 있어도 유지된다(8.4 문서 replication-gtids-concepts, `SHOW REPLICA STATUS`) `[문서 확인]`.
- GTID가 존재한다는 사실이 데이터가 실제로 적용되었음을 증명하지는 않는다(8.4 문서 replication-gtids-concepts) `[문서 확인]`.
- `read_only`가 켜져 있어도 `CONNECTION_ADMIN`(또는 사용 중단된 `SUPER`) 권한 사용자의 쓰기는 허용된다(8.4 문서 server-system-variables) `[문서 확인]`.
- `super_read_only`는 이 권한 사용자의 쓰기도 막으며, 레플리카의 복제 스레드가 수행하는 갱신은 두 설정 모두에서 허용된다(8.4 문서 server-system-variables) `[문서 확인]`.
- Eidos 전제 조건은 `super_read_only=ON` 또는 이에 준하는 현장 규칙을 적용하는 것이다 `[제안값]`.
- 준동기 복제에서는 원천 서버의 커밋이 레플리카의 수신 확인을 대기한다(8.4 문서 replication) `[문서 확인]`. 따라서 준동기 복제 현장은 레플리카 읽기의 영향을 별도로 검증한다 `[제안값]`.
- 수집기는 레플리카의 바이너리 로그를 읽으며, PostgreSQL의 복제 슬롯과 달리 이 수집기를 위해 파일을 보존하는 장치가 없다 `[추론]`.
- `PURGE BINARY LOGS` 명령은 연결된 레플리카가 읽고 있는 파일만 보호하며, 연결 끊긴 리더가 읽지 않은 파일은 제거될 수 있다(8.4 문서 `PURGE BINARY LOGS`) `[문서 확인]`.
- 제안 사이징 수식은 레플리카 `binlog_expire_logs_seconds` ≥ 장애 시작 시점의 읽지 않은 가장 오래된 이벤트 경과 시간 + 최장 수집기 장애 시간 + 따라잡기 시간 + 여유분이다 `[제안값]`.
- 설정만으로는 필요한 파일의 존재를 증명하지 못하므로 `SHOW BINARY LOGS`(`File_size` 바이트 단위)를 수집기의 필요 최소 위치와 비교하여 확인해야 한다 `[제안값]`.
- 8.0.29부터 `binlog_expire_logs_auto_purge`(기본값 ON, 동적)가 제공되며, OFF 설정 시 자동 퍼지가 비활성화되고 `binlog_expire_logs_seconds`보다 우선하지만 수동 `PURGE BINARY LOGS`에는 영향을 주지 않는다(8.0 문서 replication-options-binary-log) `[문서 확인]`.
- 수동 `PURGE` 및 `RESET` 명령은 현장 절차로 엄격히 통제해야 한다 `[제안값]`.
- 대사기가 필요로 하는 GTID 셋은 레플리카의 `gtid_executed`에 완전히 포함되어야 한다 `[제안값]`.
- `GTID_SUBTRACT(<필요 셋>, @@GLOBAL.gtid_executed)` 결과가 비어 있거나 `WAIT_FOR_EXECUTED_GTID_SET(<셋>, <제한 시간 s>)`가 0을 반환해야 한다(0은 성공, 1은 제한 시간 초과; 8.4 문서 GTID functions) `[문서 확인]`. 이를 게이트 조건으로 쓰는 것은 Eidos 제안이다 `[제안값]`.
- `performance_schema.replication_applier_status_by_worker`의 원천 커밋 시각 대비 적용 완료 시각(초 단위)은 시계 정확도에 의존하며 유휴 상태에서는 마지막 적용 경과 시간이 왜곡될 수 있다 `[추론]`.
- 지연시간 게이트 임계치 `B`는 현장별로 결정한다 `[제안값]`.
- `Seconds_Behind_Source` 지표는 빠른 네트워크에서만 유용하고 멀티스레드 레플리카의 최근 커밋을 반영하지 못할 수 있으며 어플라이어 정지 시 NULL이 되므로 단독 게이트로 사용할 수 없다(8.4 문서 `SHOW REPLICA STATUS`) `[문서 확인]`.

- 현재 MySQL 수집기는 행 이벤트의 컬럼 이름을 `ColumnNameString()`으로 읽으므로 `binlog_row_metadata=FULL`이 필요하고, 위치를 단일 UUID `uuid:1-N`으로만 해석한다(`src/cdc/mysql.go`) `[코드 확인]`. 이 요건은 프라이머리 경로에도 동일하게 적용되며, 과거 페일오버로 GTID 셋에 UUID가 여러 개인 현장은 최초 적격성 판정에서 제외된다 `[추론]`.

### 4.2 스냅샷과 위치

- `START TRANSACTION WITH CONSISTENT SNAPSHOT` 명령은 REPEATABLE READ 격리 수준에서 일관된 읽기를 제공한다(8.4 문서) `[문서 확인]`.
- 해당 스냅샷이 `gtid_executed`와 어떻게 일치하는지는 공식 문서에 기술되어 있지 않다 `[근거 필요]`.
- 현재 Eidos 대사기는 PostgreSQL 전용이며 MySQL 대사기는 구현되어 있지 않다(`src/cdc/reconcile.go`, pgx 연결) `[코드 확인]`.
- MySQL 대사기를 구현하는 경우 PostgreSQL의 L0/L1처럼 읽기 전후의 GTID 셋으로 트랜잭션을 감싸는 방식을 제안한다 `[제안값]`.
- `performance_schema.log_status` 테이블은 바이너리 로그 위치와 일관된 `gtid_executed`를 한 번의 읽기로 반환하지만(`BACKUP_ADMIN` 및 `SELECT` 권한 필요), InnoDB 스냅샷과는 일치하지 않는다(8.4 문서 performance-schema-log-status-table) `[문서 확인]`.
- 레플리카에서 수행되는 SELECT는 트랜잭션이 종료될 때까지 메타데이터 락을 유지한다(8.4 문서 metadata-locking) `[문서 확인]`.
- 레플리카에서 충돌하는 DDL의 적용이 대기하게 되며(8.4 문서 metadata-locking) `[문서 확인]`, 커밋 순서 보존 활성화 시 해당 채널의 후속 커밋들도 그 뒤에서 대기한다(replica_preserve_commit_order) `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E2).
- 대사기 청크 트랜잭션을 짧게 유지해야 하며, 청크 크기는 실측하여 결정한다 `[제안값]`.

### 4.3 페일오버

- Eidos 정책에 따라 페일오버 발생 시 작업을 멈추고 재확인한다(§1).
- 현재 수집기는 단일 원천 UUID와 연속적인 GTID를 가정한다(`src/cdc/mysql.go:23-27`) `[코드 확인]`.

### 4.4 버전별 차이

| 항목 | 8.0.26 미만 | 8.0.26–8.0.x | 8.4 |
| --- | --- | --- | --- |
| 레플리카 갱신 기록 | `log_slave_updates` | `log_replica_updates` (구 명칭 사용 중단 예정) | `log_replica_updates` 유지, `log_slave_updates` 별칭 유지 [문서 확인] |
| 병렬 어플라이어 파라미터 | `slave_parallel_workers`, `slave_parallel_type`, `slave_preserve_commit_order` | `replica_*` 명칭으로 변경 (8.0.26) | `replica_*` 명칭 유지 [문서 확인] |
| 병렬 어플라이어 기본값 | 워커 0, 커밋 순서 보존 OFF | 워커 4, 커밋 순서 보존 ON, `LOGICAL_CLOCK` (8.0.27부터) | 8.0.27 이후 기본값 유지 [문서 확인] |
| 커밋 순서 보존 전제 조건 | `log_bin` 및 `log_slave_updates` 필수 (8.0.18 이하) | 8.0.19부터 바이너리 로그 불필요 (8.0 docs `slave_preserve_commit_order`) | 바이너리 로그 불필요 [문서 확인] |
| 상태 및 제어 명령 | `SHOW SLAVE STATUS`, `CHANGE MASTER TO` | `SHOW REPLICA STATUS` (8.0.22), `CHANGE REPLICATION SOURCE TO` (8.0.23) 도입 | 구 명령 및 `MASTER_*` 옵션 제거됨 (문법 오류 발생) [문서 확인] |
| 로그 보관 주기 파라미터 | `expire_logs_days` | `expire_logs_days` 사용 중단 예정, 8.2.0에서 제거됨 | `binlog_expire_logs_seconds`만 제공 [문서 확인] |
| 자동 퍼지 제어 파라미터 | 미지원 | `binlog_expire_logs_auto_purge` 도입 (8.0.29부터) | `binlog_expire_logs_auto_purge` 유지 [문서 확인] |
| 바이너리 로그 포맷 파라미터 | `binlog_format` 지원 | `binlog_format` 사용 중단 예정 (8.0.34부터) | `binlog_format` 제거되지 않고 유지 [문서 확인] |

- 8.0.27 미만 현장에서는 `replica_preserve_commit_order`(또는 구 명칭)와 `replica_parallel_type=LOGICAL_CLOCK` 설정을 명시적으로 확인해야 한다 `[제안값]`.
- 8.0.19 미만 현장에서는 `log_bin` 및 `log_slave_updates` 설정도 필수 확인 대상이다 `[제안값]`.

### 4.5 미확인

- 원천 서버가 `binlog_row_image=MINIMAL`을 사용할 때 레플리카의 바이너리 로그에서 전체 행 이미지를 온전히 얻을 수 있는지 공식 출처를 확인하지 못하였으며, Eidos 시험 환경은 FULL을 사용한다. 원천 세션 MINIMAL·레플리카 전역 FULL·`log_replica_updates=ON` 구성에서 레플리카 바이너리 로그는 전체 행 이미지를 기록하였다 `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E3).
- 레플리카의 읽기 작업이 원천 서버의 퍼지 또는 언두(undo)를 지연시키는지에 대한 공식 기술을 확인하지 못하였으므로 주장을 제한적으로 유지한다 `[근거 필요]`. 이 배포 환경에서는 레플리카의 600초 스냅샷이 원천 서버의 퍼지를 지연시키지 않았다 `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E4).

## 5. SQL Server

SQL Server 기준 버전은 2022이며, Eidos 시험 환경은 SQL Server 2022 Developer이다 `[설정]`.
Microsoft 공식 문서는 대부분 2022 전용 차이 없이 "SQL Server 2017 이상" 공용 문서로 제공되며 에디션 표는 버전별로 제공된다 `[문서 확인]`.
스탠바이에서 읽기 작업을 수행할 때 대상 노드는 읽기 가능 보조 복제본(readable secondary)이다.

### 5.1 조건 표

| # | 조건 | 수치·설정 | 적용 대상(수집기·대사기) | 근거 | 현장 조치 |
| --- | --- | --- | --- | --- | --- |
| 1 | 에디션 | Enterprise (비프로덕션은 Developer) | 수집기·대사기 | editions-and-components-of-sql-server-2022 | Enterprise 또는 Developer 에디션 확인 [문서 확인] |
| 2 | 라이선스 요건 | 읽기 가능 보조 복제본 정식 라이선스 | 수집기·대사기 | Microsoft "SQL Server 2022 Licensing guide" (pp.25–30) | 이미 정식 라이선스가 부여된 보조 복제본에만 적용 [문서 확인] |
| 3 | 읽기 가능 보조 복제본 구성 | 읽기 허용(동일 주 빌드) | 수집기·대사기 | active-secondaries-readable-secondary-replicas | 읽기 접속 허용 및 실제 쿼리 성공 확인 [문서 확인] |
| 4 | CDC 활성화 위치 | 프라이머리에서 CDC 활성화 | 수집기 | replicate-track-change-data-capture-always-on-availability, `sys.sp_cdc_add_job` | 프라이머리에서 CDC 활성화 및 변경 테이블 조회 [문서 확인] |
| 5 | CDC에 대한 가용성 그룹 영향 | 로그 판독기 대기(참고 사항, 옵션 조건 아님) | 수집기 | replicate-track-change-data-capture-always-on-availability [문서 확인] | 보조 복제본 지연 시 프라이머리의 CDC 수집이 대기할 수 있음을 인지한다. 추적 플래그 1448은 현장 판단 사항이며 Eidos가 요구하지 않는다 [제안값] |
| 6 | 지연 게이트 | `sys.dm_hadr_database_replica_states` 및 임계치 `B` | 수집기·대사기 | sys-dm-hadr-database-replica-states | 지연 지표 다중 조회 및 현장 임계치 `B` 설정 [제안값] |
| 7 | CDC 유효 기간 윈도우 | min LSN 검증 및 잔여 보관 주기 사이징 | 수집기 | `cdc.fn_cdc_get_all_changes`, `sys.sp_cdc_enable_table` | `sys.fn_cdc_get_min_lsn` 사전 조회 및 보관 주기 확보 [제안값] |
| 8 | 보조 복제본의 CDC 종점 | `sys.fn_cdc_get_max_lsn` 로컬 조회 | 수집기 | `cdc.lsn_time_mapping` 로컬 조회 특성 | 수집 대상과 동일한 보조 복제본에서 종점 조회 [관측] (`docs/STANDBY-SEC8-RESULT-20261111.md` E5) |
| 9 | CDC 작업 기본값 | `@pollinginterval=5`, `@maxtrans=500`, `@maxscans=10` | 수집기 | `sys.sp_cdc_add_job`, `sys.sp_cdc_change_job` | 작업 파라미터 확인 및 변경 시 작업 재시작 [문서 확인] |
| 10 | 수집 지연시간 측정 위치 | 프라이머리의 `sys.dm_cdc_log_scan_sessions` | 수집기 | change-data-capture-sys-dm-cdc-log-scan-sessions | 프라이머리에서 `latency` 컬럼 및 권한 점검 [문서 확인] |

- Always On 가용성 그룹은 Enterprise 에디션이 필요하다(editions-and-components-of-sql-server-2022) `[문서 확인]`.
- Standard 에디션은 기본 가용성 그룹(Basic availability groups, 복제본 2개, 데이터베이스 1개, 읽기 가능 보조 복제본 미지원)만 제공한다(editions-and-components-of-sql-server-2022) `[문서 확인]`.
- CDC는 Enterprise 및 Standard 에디션 모두 제공된다(editions-and-components-of-sql-server-2022) `[문서 확인]`.
- Developer 에디션은 비프로덕션 환경에 한해 모든 Enterprise 기능을 제공한다(2019, 2022)(editions-and-components-of-sql-server-2022) `[문서 확인]`.
- 사용자 데이터베이스에 활성 사용자 연결이 있는 읽기 가능 보조 복제본은 수동(passive) 복제본이 아니다(Microsoft "SQL Server 2022 Licensing guide" 25–30쪽) `[문서 확인]`.
- 수동 복제본은 무결성 검사, 로그 및 전체 백업, 리소스 모니터링만 수행할 수 있다(Microsoft "SQL Server 2022 Licensing guide" 25–30쪽) `[문서 확인]`.
- 데이터를 제공하는 보조 복제본은 반드시 라이선스를 부여해야 한다(Microsoft "SQL Server 2022 Licensing guide" 25–30쪽) `[문서 확인]`.
- 무료 수동 복제본 권한은 Software Assurance 또는 구독(HA 1, DR 1, Azure DR 1)이 있는 경우에만 유효하다(Microsoft "SQL Server 2022 Licensing guide" 25–30쪽) `[문서 확인]`.
- Eidos의 수집기 또는 대사기를 보조 복제본에 배치하면 해당 복제본은 정식 라이선스가 부여된 서버여야 한다(출처: Microsoft "SQL Server 2022 Licensing guide" 2022년 11월 25–30쪽, Microsoft Learn Azure Arc 라이선스 과금 페이지) `[문서 확인]`.
- 현장에서 이미 보조 복제본에 정식 라이선스를 부여한 환경에만 적용해야 한다 `[제안값]`.
- 보조 역할이 읽기 연결을 허용하도록 구성되어야 한다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 동일한 주(major) 빌드의 복제본만 읽기가 가능하므로 롤링 업그레이드 중에는 읽기가 중단된다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 읽기 기능을 활성화한 직후에는 활성화 시점에 프라이머리에서 진행 중이던 트랜잭션이 완료될 때까지 쿼리가 차단된다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 따라서 보조 복제본을 대상으로 받아들이기 전에 실제 쿼리가 성공하는지 확인한다 `[제안값]`.
- CDC는 보조 복제본 단독으로 활성화할 수 없으며, 프라이머리에서 활성화하고 보조 복제본에서는 CDC 함수로 변경 테이블을 읽는다(replicate-track-change-data-capture-always-on-availability) `[문서 확인]`.
- 수집 작업과 정리 작업은 프라이머리에서 실행된다(replicate-track-change-data-capture-always-on-availability) `[문서 확인]`.
- 트랜잭션 복제가 존재하는 경우 별도의 수집 작업은 생성되지 않는다(`sys.sp_cdc_add_job`) `[문서 확인]`.
- 프라이머리의 로그 판독기(CDC 포함)는 기본적으로 모든 보조 복제본에 harden되지 않은 로그를 처리하지 않는다 `[문서 확인]`.
- 추적 플래그 1448(trace flag 1448)은 비동기 보조 복제본을 건너뛸 수 있게 허용하지만, 동기 보조 복제본은 항상 대기한다 `[문서 확인]`.
- `sys.dm_hadr_database_replica_states`의 `secondary_lag_seconds`(2016+)는 데이터 이동이 정지(suspended)된 동안 0으로 표시되므로 `is_suspended` 및 `synchronization_state`와 함께 확인해야 한다 `[문서 확인]`.
- `log_send_queue_size`, `redo_queue_size`(KB 단위), `log_send_rate`, `redo_rate`(KB/s 단위, 큐/속도는 해소 시간의 개략적 추정치임), `last_commit_time`(초 단위 차이), `last_commit_lsn`을 함께 확인한다 `[문서 확인]`.
- 권한은 2022 이상에서 VIEW SERVER PERFORMANCE STATE, 2019 이하에서는 VIEW SERVER STATE가 필요하다 `[문서 확인]`.
- 지연 게이트 임계치 `B`는 현장별로 결정한다 `[제안값]`.
- 지연 게이트 `B`는 보조 복제본의 redo 지연에 대한 값이며, CDC 수집 작업의 폴링 주기(기본 5초)는 별도로 수집 최신성에 영향을 준다. 따라서 PostgreSQL의 1초 제안값을 그대로 옮기지 않고 SQL Server 전용 수치를 정한다 `[추론]`.
- 매 읽기 전에 `sys.fn_cdc_get_min_lsn`을 확인해야 한다(`cdc.fn_cdc_get_all_changes`) `[문서 확인]`.
- 수집 인스턴스의 유효 범위를 벗어난 범위를 요청하면 313 오류로 실패한다(`cdc.fn_cdc_get_all_changes`) `[문서 확인]`.
- 정리 작업은 소비자의 위치를 고려하지 않고 진행된다(`cdc.fn_cdc_get_all_changes`) `[문서 확인]`.
- 보관 주기 기본값은 4320분(72시간)이다(`sys.sp_cdc_add_job`) `[문서 확인]`.
- 제안 사이징 기준은 잔여 보관 주기 > 최장 수집기 장애 시간 + 따라잡기 시간 + 여유분이다 `[제안값]`.
- 테이블당 수집 인스턴스는 최대 2개로 제한된다(`sys.sp_cdc_enable_table`) `[문서 확인]`.
- `sys.fn_cdc_get_max_lsn`은 로컬 `cdc.lsn_time_mapping` 테이블의 최댓값을 반환한다 `[추론]`.
- 수집 종점 확인은 수집기가 읽고 있는 동일한 보조 복제본에서 수행해야 한다 `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E5).
- 공식 문서상 동일 보조 복제본 규칙은 없으며 대사기 데이터와 원자적이지 않다 `[추론]`.
- CDC 수집 작업 기본값은 `@pollinginterval` 5초(범위 0–86399, 0은 대기 없음), `@maxtrans` 500, `@maxscans` 10이다(`sys.sp_cdc_add_job`, `sys.sp_cdc_change_job`) `[문서 확인]`.
- 파라미터 변경 사항은 작업 재시작 후 적용된다(`sys.sp_cdc_change_job`) `[문서 확인]`.
- `sys.dm_cdc_log_scan_sessions`는 보조 역할의 데이터베이스에 대해 레코드를 반환하지 않으므로 수집 지연시간은 프라이머리에서 측정해야 한다(change-data-capture-sys-dm-cdc-log-scan-sessions) `[문서 확인]`.
- 이 DMV는 인스턴스 재시작 또는 페일오버 시 초기화되며 초 단위의 `latency` 컬럼을 확인한다(change-data-capture-sys-dm-cdc-log-scan-sessions) `[문서 확인]`.
- 권한은 2019에서 VIEW DATABASE STATE, 2022 이상에서 VIEW DATABASE PERFORMANCE STATE가 필요하다(change-data-capture-sys-dm-cdc-log-scan-sessions) `[문서 확인]`.

### 5.2 프라이머리에 미치는 영향

- 보조 복제본의 쿼리는 스냅샷 격리(snapshot isolation)로 매핑되며 잠금 힌트는 무시된다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 읽기 접근이 구성된 경우 프라이머리는 수정된 행에 14바이트를 추가하므로 페이지 분할이 발생할 수 있다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 보조 복제본의 장기 실행 쿼리는 프라이머리의 고스트 정리(ghost cleanup) 및 로그 잘라내기(log truncation)를 차단할 수 있다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- SQL Server 2019 이상에서 가속 데이터베이스 복구(ADR)가 활성화된 경우 보조 복제본의 장기 실행 쿼리는 프라이머리의 지속적 버전 저장소(PVS) 정리도 지연시킨다(accelerated-database-recovery-troubleshoot) `[문서 확인]`. 보조 복제본 트랜잭션 유지 중 low-water mark 고정은 관측되었으나 이 부하에서 PVS 크기 증가는 나타나지 않았다 `[관측]` (`docs/STANDBY-SEC8-RESULT-20261111.md` E6).
- 프라이머리에서 쓰기 부하 상태임에도 `low_water_mark_for_ghosts`가 증가하지 않으면 PVS 정리가 지연되고 있음을 나타낸다(accelerated-database-recovery-troubleshoot) `[문서 확인]`.
- Microsoft는 PVS 크기가 데이터베이스 크기의 50%에 근접할 때 크다고 판단한다(accelerated-database-recovery-troubleshoot) `[문서 확인]`.
- 보조 복제본 읽기 쿼리는 Sch-S 잠금을 획득하여 DDL의 Redo를 차단할 수 있으며, 이 경우 `sqlserver.lock_redo_blocked` 확장 이벤트가 발생한다(active-secondaries-readable-secondary-replicas) `[문서 확인]`.
- 대사기 청크 쿼리는 짧게 유지해야 하며, 최장 허용 길이는 셰이크다운에서 실측한다 `[제안값]`.

### 5.3 페일오버

- 페일오버 발생 후 새 프라이머리에 수집 및 정리 작업이 없으면 `sp_cdc_add_job`으로 생성하고, 이미 있으면 필요에 따라 다시 활성화하며, 이전 프라이머리의 작업은 비활성화한다. 트랜잭션 복제가 구성된 데이터베이스에서는 별도의 수집 작업을 만들지 않는다(replicate-track-change-data-capture-always-on-availability, `sys.sp_cdc_add_job`) `[문서 확인]`.
- Eidos 정책에 따라 페일오버 발생 시 작업을 멈추고 재확인한다(§1).

### 5.4 버전별 차이

| 항목 | 2019 | 2022 | 2025 |
| --- | --- | --- | --- |
| 읽기 가능 보조 복제본 및 CDC 한계 | 동일함 | 동일함 | 동일함 (2017 이상 공용 문서) [문서 확인] |
| 14바이트 오버헤드 및 고스트 정리 영향 | 동일함 | 동일함 | 동일함 (2017 이상 공용 문서) [문서 확인] |
| 서버 DMV 권한 | VIEW SERVER STATE | VIEW SERVER PERFORMANCE STATE | 2022와 동일 [문서 확인] |
| CDC DMV(데이터베이스) 권한 | VIEW DATABASE STATE | VIEW DATABASE PERFORMANCE STATE | 2022와 동일 [문서 확인] |
| Developer 에디션 기능 구성 | Enterprise 기능 전체 제공 | Enterprise 기능 전체 제공 | Enterprise Developer와 Standard Developer로 분리됨 (editions-and-components-of-sql-server-2025) [문서 확인] |
| 가속 데이터베이스 복구(ADR) | 지원 | 지원 | tempdb에서도 ADR 활성화 가능 [문서 확인] |
| 라이선스 요건 | 정식 라이선스 필요 [문서 확인] | 정식 라이선스 필요 [문서 확인] | 2022 라이선스 가이드(2022년 11월)는 2025 이전 문서이므로 별도 확인 필요 [근거 필요] |
| 지원 수명 주기(Lifecycle) | 일반 "3/1/2025 6:59:59 AM", 연장 "1/9/2030 6:59:59 AM" (PT 표기) [문서 확인] | 일반 "1/12/2028 6:59:59 AM", 연장 "1/12/2033 6:59:59 AM" (PT 표기) [문서 확인] | 확인되지 않음 [근거 필요] |

- 2025 Developer 에디션 중 Standard Developer는 Always On 가용성 그룹을 지원하지 않고 기본 가용성 그룹만 지원한다(editions-and-components-of-sql-server-2025) `[문서 확인]`.
- 2025는 `tempdb`에서도 ADR을 활성화할 수 있으므로 tempdb 용량 확인 시 기존 버전 저장소만 가정할 수 없다 `[문서 확인]`.
- Microsoft 수명 주기 페이지에 표기된 지원 종료 일시는 태평양 시간(PT) 기준이다 `[문서 확인]`.
- 2019의 일반 지원 종료일은 "3/1/2025 6:59:59 AM", 연장 지원 종료일은 "1/9/2030 6:59:59 AM"이다 `[문서 확인]`.
- 2022의 일반 지원 종료일은 "1/12/2028 6:59:59 AM", 연장 지원 종료일은 "1/12/2033 6:59:59 AM"이다 `[문서 확인]`.
- 2025의 수명 주기는 확인되지 않았다 `[근거 필요]`.

## 6. Oracle

기준 엔진 버전은 Oracle 26ai(릴리스 23.26.x)이며, 자체 확인용 시험 이미지는 `gvenzl/oracle-free:23`(릴리스 23.26.3.0.0, Free edition)을 사용한다 `[설정]`.

### 6.1 조건 표

| # | 조건 | 수치·설정 | 적용 대상(수집기·대사기) | 근거 | 현장 조치 |
| --- | --- | --- | --- | --- | --- |
| 1 | 적용 범위 제한 | 대사기 전용 (스탠바이 수집기 미지원) | 대사기 | §6.3 참조 | 스탠바이에는 대사기만 연결한다 [제안값] |
| 2 | 에디션 및 라이선스 | Active Data Guard(ADG) 유료 옵션 필요 | 대사기 | Database Licensing Information (19c Table 1-14, 26ai Table 1-15) | 현장에 이미 ADG가 도입되어 있는 환경에만 적용한다 [문서 확인] |
| 3 | Free 및 Express Edition 제약 | Free 및 Express Edition 사용 불가 (EE + ADG 필요) | 대사기 | Licensing Information (26ai Table 1-5, 21c Table 1-5), 18c Data Guard §2.3.2 | EE 및 ADG 라이선스를 갖춘 검증 환경을 확보한다 [문서 확인] (18c는 [근거 필요]) |
| 4 | 지연 게이트 (lag gate) | `STANDBY_MAX_DATA_DELAY = B_seconds` | 대사기 | 26ai 및 19c Data Guard Concepts and Administration (Real-time Query) | 대사기 세션에 양수 임계값 `B_seconds`를 설정한다 [제안값] |
| 5 | 지연 감시 (lag monitoring) | 표본 시차 < 30초, 표본 나이 ≤ `B_freshness` | 대사기 | 26ai Data Guard Concepts and Administration (Monitoring Apply Lag in a Real-time Query Environment) | 표본 유효성을 검증하고 `B_freshness` 초과 표본을 배제한다 [제안값] |
| 6 | 프라이머리 Undo 보존 | 프라이머리(PDB) undo 보존이 측정된 청크 수행시간을 수용하는지 확인, 부족할 때만 `UNDO_RETENTION` 상향 | 대사기 | 26ai 및 19c Reference (`UNDO_RETENTION`, `V$UNDOSTAT`) | 기존 undo 보존의 충분성을 측정하고, 부족할 때만 상향하며 신규 `ORA-01555` 0건을 확인한다 [제안값] |
| 7 | 임시 테이블스페이스 | 최소 1개 이상의 tempfile 보유 | 대사기 | 26ai Data Guard Concepts and Administration (Adding Temp Files) | 스탠바이의 임시 테이블스페이스 및 tempfile 생성을 확인한다 [문서 확인] |
| 8 | 로깅 모드 강제 | `FORCE LOGGING` 모드 적용 | 대사기 | 26ai Upgrade Guide (Enable an Appropriate Logging Mode) | 프라이머리를 `FORCE LOGGING`으로 설정한다 [제안값] |
| 9 | 읽기 전용 제약 준수 | 읽기 전용 데이터베이스 제약 준수 | 대사기 | 26ai Data Guard Concepts and Administration | 대사기 쿼리를 읽기 전용 제약에 맞추어 구성한다 [문서 확인] |

- **1. 적용 범위**
  - 스탠바이 읽기 옵션은 대사기만을 적용 대상으로 한다 `[제안값]`.
  - 스탠바이에 수집기를 두는 것은 검증 전까지 적격하지 않다(§6.3 참조) `[추론]`.

- **2. 에디션 및 라이선스**
  - Active Data Guard(ADG)는 Enterprise Edition(EE, EE-ES)의 유료 옵션(extra-cost option)이며, 프라이머리와 ADG 기능을 사용하는 모든 스탠바이에 라이선스가 필요하다 `[문서 확인]`.
  - 동일한 문구가 19c와 26ai에 명시되어 있다(Database Licensing Information, 19c Table 1-14, 26ai Table 1-15) `[문서 확인]`.
  - ADG가 없으면 Redo Apply가 실행되는 동안 물리적 스탠바이(physical standby)를 쿼리용으로 열 수 없다 `[문서 확인]`.
  - 따라서 현장에 이미 ADG 라이선스가 확보된 경우에만 본 옵션을 적용한다 `[제안값]`.

- **3. Free 및 Express Edition**
  - 26ai Free edition의 경우 Data Guard Redo Apply와 ADG가 모두 "N"으로 명시되어 있다(26ai Licensing Information Table 1-5) `[문서 확인]`.
  - Express Edition의 경우 21c Licensing Information Table 1-5에서 XE의 Data Guard Redo Apply 및 ADG가 "N"으로 지정되어 있다 `[문서 확인]`.
  - 18c Data Guard 문서(§2.3.2)에서는 Data Guard가 Enterprise Edition 전용이라고 명시한다 `[근거 필요]`.
  - 이에 따라 자체 Oracle 시험 환경에서는 스탠바이 옵션을 시험할 수 없으며 EE 및 ADG 환경이 별도로 필요하다 `[추론]`.

- **4. 지연 게이트**
  - 대사기 세션에서 세션 파라미터 `STANDBY_MAX_DATA_DELAY`(초 단위, 기본값 NONE)를 구성한다 `[문서 확인]`.
  - 적용 지연이 이 값을 초과하면 오래된 데이터를 반환하는 대신 `ORA-3172`(`ORA-03172`) 오류와 함께 쿼리가 실패한다 `[문서 확인]`.
  - 값을 0으로 지정하거나 `ALTER SESSION SYNC WITH PRIMARY` 명령을 실행하려면 SYNC redo transport, 전송 상태 SYNCHRONIZED, maximum protection 또는 maximum availability 모드의 프라이머리, real-time apply가 필수적이며 미충족 시 `ORA-3173` 오류가 발생한다(26ai 및 19c Data Guard Concepts and Administration, Real-time Query) `[문서 확인]`.
  - Eidos는 현장별로 설정되는 양수 임계값 `B_seconds`를 사용한다 `[제안값]`.

- **5. 지연 감시**
  - `V$DATAGUARD_STATS` 뷰의 apply lag 및 transport lag(인터벌을 초로 환산)를 감시한다 `[문서 확인]`.
  - `DATUM_TIME`과 `TIME_COMPUTED`의 시차는 30초 미만이어야 하며, 30초를 넘으면 apply lag 메트릭이 정확하지 않을 수 있다(26ai Data Guard Concepts and Administration, Monitoring Apply Lag in a Real-time Query Environment) `[문서 확인]`.
  - 아울러 현재 시각 기준 표본 나이가 `B_freshness`를 초과하는 표본은 배제한다 `[제안값]`.

- **6. 프라이머리의 Undo**
  - 프라이머리의 `UNDO_RETENTION` 기본값은 900초이며 ALTER SYSTEM으로 수정한다. Oracle은 일반적으로 기본값 유지를 권하며, 장시간 질의를 수용해야 할 때 상향이 적절할 수 있다고 기술한다 `[문서 확인]`.
  - Eidos는 기존 보존 시간과 공간이 스탠바이 청크 수행시간을 수용하는지 측정하고, 부족할 때만 상향한다 `[제안값]`.
  - 이는 undo 테이블스페이스에 여유 공간이 있을 때만 보장되며, 공간이 부족하면 만료되지 않은 undo가 재사용되어 쿼리가 "snapshot too old"(`ORA-01555`) 오류로 실패할 수 있다 `[문서 확인]`.
  - 19c 릴리스 업데이트 19.9부터는 CDB root 설정값이 PDB로 상속되지 않으므로 개별 PDB에서 직접 설정하고 확인해야 한다 `[문서 확인]`.
  - 19.7 이전에는 retention guarantee가 활성화되지 않은 고정 크기 undo 테이블스페이스가 `UNDO_RETENTION`을 무시하였으나, 19.7부터 두 형태 모두 이를 준수한다(26ai 및 19c Reference, UNDO_RETENTION) `[문서 확인]`.
  - 판정은 프라이머리(PDB)를 기준으로 수행해야 하며, ADG 스탠바이의 `V$UNDOSTAT.TUNED_UNDORETENTION` 수치는 유의미하지 않다("not meaningful")(26ai Reference, V$UNDOSTAT) `[문서 확인]`.
  - Eidos는 측정된 스탠바이 청크 수행시간에 여유분을 더한 크기로 undo를 산정하고, 적격성 평가 기간 동안 신규 `ORA-01555` 및 undo 공간 오류가 0건이어야 한다는 조건을 제시한다 `[제안값]`.

- **7. 임시 테이블스페이스**
  - 쿼리 오프로드에 사용되는 스탠바이는 최소 1개 이상의 tempfile을 포함하는 임시 테이블스페이스를 갖추어야 한다 `[문서 확인]`.
  - 26ai는 tempfile을 자동으로 생성할 수 있다(26ai Data Guard, Adding Temp Files) `[문서 확인]`.

- **8. 로깅 모드**
  - 기본 로깅 모드는 스탠바이가 구성된 데이터베이스에 적절하지 않다("not appropriate") `[문서 확인]`.
  - 로깅 없이 적재된 데이터는 스탠바이에서 누락되어 수동 복구가 필요하다 `[문서 확인]`.
  - Oracle은 `FORCE LOGGING`, `STANDBY NOLOGGING FOR DATA AVAILABILITY`, `STANDBY NOLOGGING FOR LOAD PERFORMANCE`의 세 가지 모드를 허용한다 `[문서 확인]`.
  - 마지막 모드는 데이터가 일시적으로 누락될 수 있으며 ADG 환경의 관리 복구 중 스탠바이가 이를 가져온다 `[문서 확인]`.
  - 비로깅 블록의 자동 복구는 특정 플랫폼(Oracle Database Appliance, Exadata, Exadata Cloud Service, Database Cloud Service EE Extreme Performance)에서만 지원된다(26ai Upgrade Guide, Enable an Appropriate Logging Mode) `[문서 확인]`.
  - Eidos 조건은 프라이머리의 `FORCE LOGGING` 모드 적용이며, 두 가지 STANDBY NOLOGGING 모드는 별도의 평가가 필요하다 `[제안값]`.
  - `FORCE LOGGING`만을 선택하는 것은 Eidos의 보수적 정책이며 Oracle이 유일하게 허용하는 모드는 아니다 `[제안값]`.

- **9. 읽기 전용 제한**
  - 읽기 전용 스탠바이는 일반적인 읽기 전용 데이터베이스와 동일한 제한 사항을 가진다 `[문서 확인]`.

### 6.2 버전별 차이

| 항목 | 19c | 26ai (23.26.x) |
| --- | --- | --- |
| ADG 라이선스 및 실시간 쿼리 | ADG 유료 라이선스, real-time query, `STANDBY_MAX_DATA_DELAY`, `V$DATAGUARD_STATS` 동일 문구 확인 | 19c와 동일한 공식 문서 문구 확인 [문서 확인] |
| `UNDO_RETENTION` 동작 | 19.7 고정 크기 테이블스페이스 준수, 19.9 PDB 비상속 경계 적용 | 19.9 이후 규칙과 동일하게 PDB별 설정 및 준수 [문서 확인] |
| Free 에디션 | 해당 에디션 없음 | Data Guard Redo Apply 및 ADG 미지원(N) [문서 확인] |
| Express Edition (XE) | 18c 및 21c에서 Data Guard 미지원 (§6.1 3번 항목 참조) | 확인하지 않음 [근거 필요] |
| 문서 버전 경로 명명 규칙 | 해당 없음 | 공식 문서 경로 `/23/` 접근 시 26ai로 리다이렉트됨 [관측] |

### 6.3 수집기를 스탠바이로 옮기지 않는 이유

- Oracle의 LogMiner 장에서는 LogMiner가 디버깅 도구("debugging tool")이며, 운영 환경에서 제3자 데이터 복제를 위해 사용하도록 설계되지 않았다("not intended to be used for any third party replication of data in a production environment")고 명시한다(19c 및 26ai Utilities, Oracle LogMiner 동일 문구) `[문서 확인]`.
- 온라인 카탈로그를 사용하는 LogMiner는 redo 로그를 생성한 동일 데이터베이스("the same database that generated")에서 마이닝을 수행한다 `[문서 확인]`.
- redo 로그로 딕셔너리를 빌드하려면 데이터베이스가 열려 있고 ARCHIVELOG 모드여야 한다 `[문서 확인]`.
- `CONTINUOUS_MINE` 옵션은 19c에서 지원 중단(desupported)되었다 `[문서 확인]`.
- LogMiner가 물리적 스탠바이에서 실행 가능한지에 대해서는 Oracle 공식 문서에 직접 명시된 내용이 없다 `[근거 필요]`.
- 간접 벤더 출처에 따르면, AWS DMS 문서는 LogMiner 방식이 원천으로 Oracle Standby를 지원하지 않으며 ADG 환경에서 Binary Reader를 사용할 때만 스탠바이를 지원한다고 명시한다(AWS DMS 사용자 가이드, Oracle 원천) `[문서 확인]`.
- Oracle GoldenGate Extract는 Data Guard 또는 ADG 스탠바이에서 변경분을 직접 수집할 수 없으며, 대안으로 스탠바이가 별도의 마이닝 데이터베이스로 redo를 전달하는 다운스트림 마이닝(Downstream Extract) 방식을 사용한다(GoldenGate 23 문서, Downstream Extract) `[문서 확인]`.
- 결론적으로 Oracle 스탠바이는 검증되기 전까지 Eidos 수집기 원천 대상으로 적격하지 않다 `[추론]`.
- 이는 Oracle의 자체 금지 규정이 아니라 Eidos의 안전 규칙이다 `[추론]`.

## 7. 엔진별 수치 측정량

본 워크로드에 보편적으로 안전한 지연시간, 청크 수행시간, WAL 여유 공간(headroom), 따라잡기 여유분 수치는 벤더 공식 문서에서 찾지 못하였다 `[추론]`.
아래 표의 모든 임계값은 현장 측정 및 셰이크다운을 통해 확정해야 하는 현장 예산 `B`이다 `[제안값]`.
위치를 확인하더라도 스냅샷과 위치 사이의 원자성이 보장되는 것은 아니다 `[추론]`.

| 엔진·버전 | 측정량 | 단위 | 조건 형태 | 주의 |
| --- | --- | --- | --- | --- |
| PostgreSQL 14–18 | `pg_wal_lsn_diff(primary LSN, standby replay LSN)` | bytes | ≤ `B_bytes` | 유휴 원천에서 타임스탬프 기반 지연시간 측정 시 왜곡 주의 [제안값] |
| PostgreSQL 14–18 | `pg_stat_replication.replay_lag` | interval | ≤ `B_seconds` | 원천에 쓰기가 없는 유휴 상태 시 주의 [제안값] |
| PostgreSQL 16+ (스탠바이 복제 슬롯) | 현재 재생 위치에서 `restart_lsn`까지, `confirmed_flush_lsn`까지의 각 거리(`pg_wal_lsn_diff`), `wal_status`, `safe_wal_size`, 디스크 여유 공간(필요 시 상위 물리 복제 슬롯 포함) | bytes | `safe_wal_size`와 디스크 여유 공간 모두 > 중단 중 생성 WAL + 따라잡기 + 여유분 | NULL인 `safe_wal_size`를 무제한으로 해석하지 말 것 [제안값] |
| PostgreSQL 14–18 | `pg_stat_database_conflicts` 델타, `pg_stat_activity.xact_start` 경과 시간 | count, seconds | 취소율 ≤ 허용치, 경과 시간 ≤ 최대 청크 길이 | 복구 충돌로 인한 쿼리 취소율 및 청크 장기화 방지 [제안값] |
| MySQL 8.0/8.4 | `GTID_SUBTRACT(required, @@GLOBAL.gtid_executed)` | GTID 집합 | 반드시 비어 있어야 함(empty) | 시간 단위가 아님에 주의 [제안값] |
| MySQL 8.0/8.4 | `replication_applier_status_by_worker` 커밋 시각 대비 반영 종료 타임스탬프 | seconds | ≤ `B_seconds` | 서버 간 시계 동기화에 의존한다. 완료된 트랜잭션의 지연시간만으로는 현재 최신성을 보장하지 못하므로 수신·코디네이터·워커의 실행 상태와 오류, 진행 중 트랜잭션의 경과 시간, 새로 읽은 원천 `gtid_executed` 포함 여부를 함께 확인하며, 유휴 원천과 타임스탬프가 없는 경우의 처리를 현장 절차에 정한다 [제안값] |
| MySQL 8.0/8.4 | `binlog_expire_logs_seconds`, `SHOW BINARY LOGS`의 `File_size` | seconds, bytes | §4 보존 공식 준수 | 설정만으로 필요한 파일의 존재가 보장되지 않음 [제안값] |
| SQL Server 2019–2025 | `log_send_queue_size`, `redo_queue_size` | KB | ≤ `B_KB` | KB/s 단위 전송률은 대략적 소진 추정치만 제공함 [제안값] |
| SQL Server 2019–2025 | `secondary_lag_seconds` (`is_suspended`, `synchronization_state` 동반) | seconds | ≤ `B_seconds` | 데이터 이동 중지(suspended) 상태에서는 0으로 표시됨에 주의 [제안값] |
| SQL Server 2019–2025 | 수집 인스턴스(capture instance)별 CDC 최소/최대 LSN | binary(10) 순서 | 요청 범위가 로컬 범위 내에 위치 | LSN 차이는 바이트나 시간이 아니며 최소 LSN 확인 후 정리 경쟁 가능 [제안값] |
| Oracle 19c/26ai | `V$DATAGUARD_STATS`의 apply lag, transport lag 및 표본 나이 | seconds | 지연시간 ≤ `B_seconds`, 표본 나이 ≤ `B_freshness` | `DATUM_TIME`과 `TIME_COMPUTED` 차이가 30초 미만이어야 함 [제안값] |
| Oracle 19c/26ai | 프라이머리(PDB) `V$UNDOSTAT`의 `TUNED_UNDORETENTION`, `MAXQUERYLEN`, `SSOLDERRCNT`, `NOSPACEERRCNT` | seconds, counts | undo가 측정된 청크 길이 + 여유분을 수용하고 신규 오류가 0건이어야 함 | 스탠바이의 `TUNED_UNDORETENTION` 수치는 무의미함 [제안값] |

이전에 제시된 PostgreSQL 제안값인 "평시 replay lag p99 ≤ 1초"는 §3 조건을 충족하는 스탠바이에서 측정될 때까지 제안값으로 유지한다 `[제안값]`.
SQL Server와 Oracle은 CDC 폴링 주기(기본값 5초) 및 Data Guard 지연시간 보고 주기 특성으로 인해 별도의 기준값을 설정한다 `[제안값]`.

## 8. 미확인 항목과 확인 실험

본 항목들에 대한 구체적인 확인 시험 절차와 관측 결과는 `docs/STANDBY-SEC8-RESULT-20261111.md`에 기록하였다 `[설정]`.

| 항목 | 결과 (2026-11-11) | 가장 작은 확인 실험 |
| --- | --- | --- |
| PostgreSQL 16: 스냅샷 이후 읽은 재생 LSN이 스냅샷 시점보다 앞설 수 있는 가능성 | 동일 트랜잭션 내에서 마커는 과거 값을 유지하였으나 재생 LSN은 커밋 위치 이상으로 증가함을 확인하였다 `[관측]` | 스탠바이에서 `REPEATABLE READ`를 시작하고 마커 행을 읽는다. 프라이머리에서 마커 행을 갱신하고 커밋한다. 스탠바이 재생이 반영된 후 동일한 스탠바이 트랜잭션에서 마커 행과 `pg_last_wal_replay_lsn()`을 다시 조회한다. 마커는 과거 값을 유지하면서 LSN만 증가한 상태가 확인되면 불일치가 입증된다 |
| MySQL 8.4: 레플리카(replica) `SELECT`의 메타데이터 락이 applier DDL 및 해당 채널의 후속 커밋을 차단(stall)할 가능성 | 레플리카 읽기 트랜잭션 유지 중 applier의 DDL 배타적 메타데이터 락이 대기 상태가 되고 후속 무관 커밋 반영도 차단됨을 확인하였다 `[관측]` | 레플리카에서 `START TRANSACTION; SELECT … FROM t`를 유지한다. 원천 서버에서 `ALTER TABLE t …`를 실행한 뒤 연관 없는 다른 갱신을 커밋한다. 레플리카 트랜잭션이 커밋될 때까지 대기 중인 메타데이터 락과 복제 채널의 진행 상태를 관찰한다 |
| MySQL 8.4: 원천 서버의 `binlog_row_image=MINIMAL` 설정과 레플리카 바이너리 로그의 전체 이미지 유지 여부 | 원천 세션이 `MINIMAL`로 갱신하더라도 레플리카 바이너리 로그에는 4개 컬럼 전체의 사전 및 사후 이미지가 온전하게 기록됨을 확인하였다 `[관측]` | 레플리카를 `FULL`로 설정한 상태에서 원천 세션을 `MINIMAL`로 설정하고 다중 컬럼 행의 비키(non-key) 컬럼 하나를 갱신한다. 이후 레플리카의 바이너리 로그에서 해당 트랜잭션을 `mysqlbinlog -vv`로 검사한다 |
| MySQL 8.4: 레플리카 읽기 작업이 원천 서버의 퍼지(purge)를 지연시키지 않는다는 점 | 레플리카에서 600초간 스냅샷을 유지하는 동안 원천 서버의 히스토리 리스트 길이는 0~143으로 안정적이었으며 퍼지 지연은 관측되지 않았다 `[관측]` | 레플리카에서 `REPEATABLE READ` 스냅샷을 유지하면서 원천 행들을 지속해서 갱신한다. 원천의 히스토리 리스트(history list)와 바이너리 로그 만료를 관찰한다. 이 결과는 해당 배포 환경만을 증명하며 모든 토폴로지로 일반화할 수 없다 |
| SQL Server 2022: 동일한 읽기 가능 보조 복제본(readable secondary)에서 취득한 CDC 엔드포인트의 일치 여부 | 보조 복제본의 CDC 최대 LSN은 로컬 복제 진행 상태를 반영하므로 수집 엔드포인트는 동일한 보조 복제본에서 직접 취득해야 함을 확인하였다. 기본 설정에서는 보조 복제본의 데이터 이동이 중단되자 프라이머리의 CDC 수집도 멈추었다 `[관측]` | 보조 복제본으로의 데이터 이동을 중단(suspend)하고 프라이머리에서 수집 대상 변경분을 커밋한 후 양쪽의 `sys.fn_cdc_get_max_lsn`을 비교한다. 데이터 이동을 재개한 후 다시 비교한다 |
| SQL Server 2022: 보조 복제본의 장기 스캔이 프라이머리의 PVS(Persistent Version Store)에 미치는 영향 규모 | 보조 복제본의 480초 장기 트랜잭션 동안 프라이머리의 버전 정리 최저 기준점이 고정되었으나 해당 부하에서 PVS 크기 증가는 관측되지 않았다 `[관측]` | 프라이머리에서 갱신이 일어나는 동안 보조 복제본에서 스캔을 유지한다. 양쪽의 PVS 통계와 프라이머리의 `low_water_mark_for_ghosts`를 표본 수집한 뒤 스캔을 해제한다 |
| Oracle 26ai: 물리적 스탠바이에서의 LogMiner 동작 가능 여부 | Oracle Free의 Data Guard 미지원 및 라이선스 환경 부재로 인해 미실행되었다 `[근거 필요]` | 라이선스가 부여된 23.26.3 물리적 스탠바이에서 `DBMS_LOGMNR.ADD_LOGFILE`로 알려진 redo를 등록하고 수집기 옵션으로 `START_LOGMNR`을 호출한 뒤 `V$LOGMNR_CONTENTS`에서 알려진 트랜잭션 1건을 조회한다 |

## 9. 범위 밖 발견과 후속 항목

### 9.1 범위 밖 발견 사항
- Eidos의 Oracle 수집기는 LogMiner 기반으로 작성되어 있다(`src/cdc/oracle.go`) `[코드 확인]`.
- Oracle 공식 문서에서는 LogMiner가 운영 환경에서 제3자 데이터 복제를 위해 사용하도록 설계되지 않았다고 명시한다(§6.3 참조) `[문서 확인]`.
- 이는 스탠바이 읽기 옵션과 무관하게 프라이머리에서의 Oracle 수집 기능 자체의 지원 범위에 관한 사안이며, 별도의 의사결정을 위해 기록한다 `[추론]`.

### 9.2 후속 항목
1. 공유 VM 디스크 과제(§1 8번 항목)를 해결하거나 범위를 한정한 뒤, §3 조건 하에서 PostgreSQL 스탠바이 보호 측정을 수행한다 `[제안값]`.
2. 엔진별 셰이크다운 측정을 통해 임계값 `B`를 확정한다(§7 참조) `[제안값]`.
3. 시험 대상 버전이 확보된 PostgreSQL, MySQL, SQL Server에서 §8의 확인 실험을 실행한다 `[제안값]`.
4. Oracle 스탠바이 옵션 검증을 위한 EE 및 ADG 환경을 확보하며, 환경 확보 전까지는 문서화 상태를 유지하되 미시험 항목으로 관리한다 `[제안값]`.
5. 전제 조건 자동 점검 및 지속적 감시 기능을 구현한다(§1 7번 항목 참조) `[제안값]`.
