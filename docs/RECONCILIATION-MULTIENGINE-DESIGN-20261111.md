# 다중 엔진 대사기 설계: 공통 핵심과 엔진 어댑터 (2026-11-11)

## 0. 문서 성격
- 본 문서는 현재 PostgreSQL 전용인 대사기를 기존 PostgreSQL 동작 변경 없이 MySQL, SQL Server, Oracle로 확장하는 방식을 정의한다 [제안값].
- 본 문서는 설계 문서이며 본 문서 작성에 따른 코드 변경은 포함하지 않는다 [제안값].
- 본 설계의 기준 문서는 PostgreSQL 설계를 정의한 `docs/RECONCILIATION-DESIGN-20261030.md`, 스탠바이 읽기 조건을 다룬 `docs/STANDBY-OPTION-20261111.md`, E1~E6 확인 시험 결과를 기록한 `docs/STANDBY-SEC8-RESULT-20261111.md`, 엔진별 수집 방식을 다룬 `docs/CDC-MULTIDB-VERIFICATION-20261021.md`다 [제안값].
- 본 문서는 `docs/RECONCILIATION-DESIGN-20261030.md`의 규칙을 변경하지 않는다 [제안값].
- 2026-11-11 기록된 소유자 결정에 따라 다중 엔진 설계와 공통 핵심 및 PostgreSQL 어댑터 분리 리팩터링은 등록된 PostgreSQL 실행(읽기 속도 예산 B, Governor 제어 하의 대사기)보다 선행한다.
- MySQL, SQL Server, Oracle용 엔진 구현은 Eidos 명칭 변경 이후에 진행한다(소유자 결정, 2026-11-11).

## 1. 결론
- 대사기를 엔진 중립적인 공통 핵심과 엔진별 원천 어댑터로 분리하여 기존 PostgreSQL의 가시성 규칙과 동작을 그대로 유지한다 [제안값].
- 위치 표현을 바이트 슬라이스로 일반화하고 가시성 판정을 인터페이스로 추상화하여 MySQL, SQL Server, Oracle로 확장한다 [제안값].
- 타 엔진 대사를 완전히 수행하려면 해당 엔진용 보존 싱크 수집기가 선행 구축되어야 하며, 원천 전용 모드를 통한 보호 측정은 수집기 구현 전에도 실행할 수 있다 [추론].
- 엔진별 가시성 경계를 검증하기 위해 M1(MySQL), S1(SQL Server), O1(Oracle) 확인 시험을 수행한다 [제안값].
- 공통 핵심 리팩터링을 등록된 PostgreSQL 측정보다 먼저 진행하고, 타 엔진 구현은 verdandi 명칭 변경 이후 순차적으로 진행한다 [제안값].

## 2. 현재 상태
- 대사기(`eidos-cdc reconcile`)는 현재 PostgreSQL 전용으로 동작하며 pgx로 연결하고 `pg_current_snapshot()`을 조회하며 L0과 L1을 WAL LSN으로 다룬다(`src/cdc/reconcile.go`, `readChunk`, `l0Expr`) [코드 확인].
- 가시성 규칙은 PostgreSQL에 종속적이며 `xmin:xmax:xip` 스냅샷 파싱, `pg:<commit lsn>:<xid>:<lsn>` 형태의 `txn_key`에서 추출한 xid, 스탠바이 커밋 LSN 범위를 사용한다(`src/cdc/reconcile_rules.go`, `pgSnapshot`, `visibility.of`) [코드 확인].
- 위치 정보는 8바이트 부호 없는 정수로 처리된다(`waitApplied`는 `sink_cursor.src_pos`와 `quiet_pos`를 `binary.BigEndian.Uint64`로 비교하고 `sink_reconcile.l1`은 `posBytes`로 8바이트를 저장함) [코드 확인].
- 키 범위 할당은 PostgreSQL 싱크 내부에서 싱크 `pk`를 원천 키 타입과 데이터 정렬(collation)로 변환하며 지원 키 타입은 `bigint`, `integer`, `smallint`, `text`, `character varying`이다(`reconTables`, `sinkKey`) [코드 확인].
- PostgreSQL에 종속되지 않는 부분은 순수 함수나 싱크 전용 코드로 이미 구현되어 있다(`expectedState`, `classify`, `sinkStateHolds`, `nextChunkSize`, `project`, 싱크 측 `history`, `current`, `record`, `release`, `snapshotEntry`, `skipReason`, `table`의 청크 처리 반복, Governor 대기 `governorMode`) [코드 확인].
- 대사기가 비교 대상으로 삼는 보존 싱크(`raw_changes`, `state_rows`, `sink_approval`, `sink_coverage`, `sink_cursor.quiet_pos`, `sink_resync_request`)는 PostgreSQL 수집기 `src/intake-pg`(Debezium `PostgresConnector`, `Main.java`)만 기록한다 [코드 확인].
- MySQL, SQL Server, Oracle용 Go 수집기(`src/cdc/mysql.go`, `mssql.go`, `oracle.go`)는 고정 검증 테이블 `sink_rows`(`id`, `val`, `note`, `ver`)와 `sink_txns`, `sink_cursor`를 기록하며 `raw_changes`나 `state_rows`는 기록하지 않는다 [코드 확인].
- 따라서 타 엔진용 보존 싱크 수집기가 구현되기 전까지 해당 엔진의 대사기는 비교할 대상이 존재하지 않는다 [추론].
- Go 수집기의 위치 정보는 MySQL GTID 일련번호 8바이트 빅엔디안(`gnoBytes`), SQL Server 커밋 LSN인 `__$start_lsn` 10바이트, Oracle 커밋 SCN 8바이트와 XID 12바이트를 합친 20바이트(`oraPos`)다 [코드 확인].
- Go 수집기의 기존 재수집은 정확한 위치 일치 없이 원천을 읽고 이후 재적용을 통해 수렴하는 방식에 의존한다(MySQL은 `gtid_executed` 조회 후 `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY` 실행, SQL Server는 `sys.fn_cdc_get_max_lsn()` 조회 후 READ COMMITTED 읽기 실행, Oracle은 현재 SCN에서 `AS OF SCN` 실행) [코드 확인].
- 수렴 방식은 재수집에는 충분하지만 청크 읽기가 어떤 변경을 볼 수 있는지 알아야 하는 대사기에는 충분하지 않다 [추론].

## 3. 공통 핵심과 엔진 어댑터의 경계
- 공통 핵심은 엔진 중립적이며 동작 변경 없이 유지된다 [제안값].
- 청크 처리 반복과 진행 상황(`sink_reconcile_progress`), 승인 버전 검사, Governor 대기, 청크 크기 반감 및 `reconcile_stalled`, 제한 시간을 둔 커서 또는 `quiet_pos` 대기, 스냅샷 항목 확인, 싱크 키와의 키 범위 합집합, 이력 기반 기대 상태 계산, 분류(`missing`, `extra`, `differ`, `sink_state`), 발견된 키의 재확인, `sink_reconcile` 및 `sink_reconcile_tables` 기록, 거부 해제(`release`)는 공통 핵심에 속한다 [제안값].
- 엔진별 원천 어댑터는 엔진마다 하나씩 둔다 [제안값].
- 원천 어댑터는 지원되는 타입의 단일 컬럼 기본키를 가진 승인된 테이블을 식별하고 싱크의 `pk->>key`와 일치해야 하는 키의 텍스트 표현을 제공하는 테이블 탐색을 수행한다 [제안값].
- 원천 어댑터는 마지막 키 이후 키 순서에 따라 읽거나 지정된 키 목록을 정확히 읽으며 청크별 제한 시간을 적용하는 청크 읽기를 수행한다 [제안값].
- 원천 어댑터는 가시성 판단을 위해 엔진이 제공하는 읽기 경계와 수집기 위치 공간에서의 대기 대상 W를 산출한다 [제안값].
- 원천 어댑터는 엔진의 문장 제한 시간을 관리하고 제한 시간 오류 발생 시 청크 크기를 반감하는 오류 매핑을 수행한다 [제안값].
- 가시성은 `of(pos []byte, txnKey string) → visible | hidden | undecided` 형태의 인터페이스로 추상화된다 [제안값].
- PostgreSQL 프라이머리 xid 규칙과 스탠바이 커밋 LSN 범위 규칙은 가시성 인터페이스의 두 가지 구현체가 된다 [제안값].
- 위치 정보는 싱크의 `bytea` 정렬 방식과 일치하도록 `bytes.Compare`로 바이트 단위 비교되는 바이트 슬라이스로 전환하며 W는 자체 길이와 함께 저장한다 [제안값].
- Oracle의 경우 수집기 위치와 대기 대상 W 모두 8바이트 빅엔디안 커밋 SCN을 사용하며 W = s이다. 기존의 20바이트 위치(SCN+XID)와 12바이트 `0xFF` 덧붙임 대기 목표 안은 O1 결정으로 대체되었다(docs/O1-ORACLE-SCN-VISIBILITY-20261113.md) [관측: O1].
- PostgreSQL 어댑터는 기존의 모든 규칙과 문장을 유지하므로 리팩터링 이후에도 PostgreSQL 대사기의 원천 실행 문장과 판정 결과는 변경되지 않는다 [제안값].
- 기존 단위 시험(`reconcile_rules_test.go`, `reconcile_source_test.go`)과 PostgreSQL 설계 문서 §7의 하네스 단계 R1~R8 통과를 통해 동작 불변성을 검증한다 [제안값].
- 원천 비용 측정에 사용되는 원천 전용 모드(`reconcile-source`)는 동일한 어댑터를 사용하므로 실제 대사기와 동일한 원천 문장을 실행한다 [제안값].
- 싱크 환경에서 MySQL, SQL Server, Oracle의 데이터 정렬(collation)을 재현할 수 없으므로 해당 엔진들의 첫 버전에서는 정수형 기본키만 지원하고 문자 타입 기본키 지원은 후속 과제로 둔다 [제안값].

## 4. 엔진별 가시성 규칙
| 엔진 | 청크 읽기 | 경계 | 가시성 규칙 | 근거 |
| --- | --- | --- | --- | --- |
| PostgreSQL 프라이머리 | `REPEATABLE READ READ ONLY` | 트랜잭션 전 L0, 내부 L1 및 `pg_current_snapshot()` | 기존 xid 규칙 유지 (`xmin:xmax:xip` 파싱) | [코드 확인] |
| PostgreSQL 스탠바이 | `REPEATABLE READ READ ONLY` | 트랜잭션 전 L0(재생 LSN), 내부 L1(수신 LSN) | 커밋 LSN < L0이면 visible, > L1이면 hidden, 사이는 undecided(판정 불가 키) | [코드 확인] |
| MySQL (원천 또는 레플리카) | `START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY` | 트랜잭션 전 G0(`gtid_executed` 최댓값), 직후 G1 | GTID 일련번호 ≤ G0이면 visible, > G1이면 hidden, 사이는 undecided | [제안값] |
| SQL Server (프라이머리) | `WITH (READCOMMITTEDLOCK)`을 적용한 단일 READ COMMITTED 문장 | 기본: 문장 실행 전 `sys.fn_cdc_get_max_lsn()`(L0) 및 문장 실행 후(싱크 대기 대상); 선택: 문장 실행 전(L0) 및 실행 후(L1) DBA 제공 함수의 `log_end_lsn` | 기본: 커밋 LSN <= L0이면 가시, 초과는 판정 불가, 은닉 영역 없음; 선택: 추가로 > L1은 은닉 | [관측: S1] |
| SQL Server (보조 복제본) | 스냅샷 격리 수준 질의 매핑 | 문장 실행 전 redo 위치, 실행 후 receive 위치 | 커밋 LSN < 실행 전 redo이면 visible, > 실행 후 receive이면 hidden, 사이는 undecided | [제안값] |
| Oracle (프라이머리) | `AS OF SCN s` 단일 문장 | 실행 직전 읽은 SCN s | 커밋 SCN ≤ s이면 visible, > s이면 hidden (판정 불가 범위 없음) | [관측: O1] |

- PostgreSQL 스탠바이에서 트랜잭션 내부에서 읽은 재생 LSN은 스냅샷이 보지 못하는 커밋을 포함할 수 있음이 E1에서 관측되었으므로 L0은 트랜잭션 시작 전에 읽는다 [관측].
- MySQL 문서에는 InnoDB 스냅샷과 `gtid_executed`의 정확한 일치 관계가 기술되어 있지 않다 [근거 필요].
- 트랜잭션이 `gtid_executed`에 포함된 후 후속 스냅샷에서 항상 보이고, 스냅샷이 보는 트랜잭션이 직후 읽은 G1 시점의 `gtid_executed`에 반드시 포함되어야 후보 규칙이 성립하며 M1 시험으로 이를 확인한다 [근거 필요].
- MySQL 수집기는 이미 단일 원천 UUID와 연속된 번호를 요구하고 있다(`parseExecuted`) [코드 확인].
- `sys.fn_cdc_get_max_lsn()`은 수집 작업 진행 위치다. E5에서는 보조 복제본로의 데이터 이동이 중단된 동안 프라이머리에서 전진을 멈추었으나, S1 확인 시험에서는 이것이 잘못된 판정이 아닌 정체(키가 판정 불가 상태에 더 오래 머무름)에 불과하며 유효한 하한이지만 상한은 될 수 없음을 보여주었기에 기본 L0으로 사용된다(docs/S1-MSSQL-LSN-VISIBILITY-20261113.md) [관측].
- SQL Server 보조 복제본 질의는 스냅샷 격리 수준에 매핑된다(마이크로소프트 문서 active-secondaries-readable-secondary-replicas) [문서 확인].
- SQL Server 보조 복제본의 종료 지점 위치는 동일한 보조 복제본에서 읽어야 함이 E5에서 관측되었다 [관측].
- Oracle 스탠바이 LogMiner는 검증되지 않았고 E7 시험이 미실행 상태이므로 프라이머리만 지원 대상으로 둔다 [관측].
- SCN s 시점의 Flashback 질의(`AS OF SCN s`)는 4번의 O1 확인 시험에서 누락 0건, s 초과 가시 0건이었으며, 커밋 SCN = s인 경계 마커 3,796건이 모두 가시화되어 커밋 SCN ≤ s인 커밋만을 정확히 조회함을 확인하였다(docs/O1-ORACLE-SCN-VISIBILITY-20261113.md) [관측].
- 모든 엔진에서 스냅샷 기록 이력(`txn_key` `snapshot:<position>`)은 청크 시작 전에 이미 존재하던 경우에만 유효하다는 기존 규칙을 유지한다 [코드 확인].

## 5. 엔진별 선행 조건: 보존 싱크 수집기
- 각 엔진용 수집기는 `src/intake-pg`와 동일한 계약으로 보존 싱크를 기록해야 한다 [제안값].
- 수집기는 `src_pos`, `src_seq`, `txn_key`를 포함한 `raw_changes` 및 `state_rows`를 기록해야 한다 [제안값].
- 수집기는 `sink_coverage` 상태를 기록해야 한다 [제안값].
- 수집기는 `consistent_pos`를 포함한 `sink_approval` 승인 버전을 기록해야 한다 [제안값].
- 수집기는 대사기 대기 시 `quiet_pos`를 기록하는 유휴 증명을 제공해야 한다 [제안값].
- 수집기는 `sink_resync_request`에 따른 재수집 요청을 처리해야 한다 [제안값].
- 유휴 증명은 수집기 고유 조건이며 해당 수집기와 함께 설계되어야 하고, PostgreSQL은 하트비트와 walsender 위치를 활용한다(`Handler.quiet`, `Handler.reconcileQuiet`) [코드 확인].
- 타 엔진용 유휴 증명 메커니즘은 아직 설계되지 않았다 [근거 필요].
- 보존 싱크 수집기 구축 방식으로 두 가지 방안을 검토하였으며, 소유자는 2026-11-11 (a)안을 채택하였다(소유자 결정).
- (a) `src/intake-pg`를 확장하여 MySQL, SQL Server, Oracle용 Debezium 커넥터를 추가하는 방안은 단일 싱크 작성기와 단일 승인 및 재수집 경로를 유지한다 [추론].
- (b) `src/cdc`의 기존 Go 수집기를 확장하여 보존 싱크를 기록하는 방안은 `docs/CDC-MULTIDB-VERIFICATION-20261021.md`에서 이미 검증된 위치 체계와 재수집 로직을 유지한다 [추론].
- (a)안에서는 각 엔진의 `src_pos`·`txn_key` 형식을 `src/intake-pg`의 커넥터별 설계에서 정하며, §2의 Go 수집기 위치 형식은 참고 사항이 된다. §4의 가시성 규칙과 §3의 대기 대상 W는 그 형식에 맞추어 다시 확인한다 [추론].
- 특정 엔진 대상 대사기의 보호 측정은 원천 전용 모드만 필요로 하고 보존 싱크를 요구하지 않으므로 해당 엔진용 수집기 구현보다 먼저 진행할 수 있다 [추론].

## 6. 확인 실험
| 실험 | 질문 | 가장 작은 절차 | 결과가 바꾸는 것 |
| --- | --- | --- | --- |
| M1 | `START TRANSACTION WITH CONSISTENT SNAPSHOT` 전 `gtid_executed`에 포함된 트랜잭션이 항상 스냅샷에 보이고, 스냅샷이 본 모든 트랜잭션이 직후 읽은 `gtid_executed`에 나타나는가? | 단일 테이블에 부하 발생기로 다수의 짧은 커밋을 발생시키면서 G0 조회, 스냅샷 생성, 커밋별 마커 확인, G1 조회를 반복하고 규칙을 벗어난 커밋 수 측정 | MySQL 범위 규칙의 유지 여부 또는 다른 경계의 필요성 여부 [근거 필요] |
| S1 | READ COMMITTED 문장 실행 전후 읽은 어떤 로그 위치가 해당 문장이 본 모든 변경의 커밋 LSN(`__$start_lsn`)을 감싸는가? | 후보 함수들을 대상으로 마커 방식을 동일하게 적용하여 커밋 LSN 포함 여부 측정 | SQL Server 경계 정의 및 판정 불가 범위의 크기 [근거 필요] |
| O1 | `AS OF SCN s`가 LogMiner가 보고하는 커밋 SCN ≤ s인 커밋을 정확히 조회하는가? | s 전후로 커밋 SCN이 확인된 커밋을 발생시킨 후 `AS OF SCN s`로 각 마커 조회 | Oracle이 판정 불가 범위 없는 정확한 규칙을 사용할 수 있는지 여부 [근거 필요] |

- 세 실험은 모두 기존 시험 컨테이너에서 각자의 객체를 사용하여 수행하는 E1~E6과 유사한 소규모 미등록 관측이다 [제안값].

## 7. 작업 순서
1. 본 설계 문서 작성(현재 단계) [제안값].
2. 리팩터링: 공통 핵심과 PostgreSQL 어댑터 분리, 바이트 슬라이스 위치 표현 전환, 가시성 인터페이스 도입, 기존 PostgreSQL 동작 보존, 단위 시험 및 하네스 단계 R1~R8 통과 [제안값].
3. 읽기 속도 예산 B 측정(등록된 PostgreSQL 실행): 리팩터링된 코드 대상 측정 [제안값].
4. Governor 제어 하의 대사기 측정(등록된 PostgreSQL 실행) [제안값].
5. 스탠바이 보호 측정(PostgreSQL) [제안값].
6. Eidos에서 verdandi로 명칭 변경 [제안값].
7. MySQL → SQL Server → Oracle 순서로 각 엔진별 단계적 진행: 확인 시험(M1 / S1 / O1) → 원천 어댑터 및 원천 전용 모드 구현 → 원천 전용 모드 기반 보호 측정 → 보존 싱크 수집기 구현 → 해당 엔진 대상 전체 대사기 완성 및 하네스 단계 R1~R8 검증 [제안값].
- 2단계를 3단계보다 먼저 진행하는 이유: 등록된 측정은 실제 출시될 코드를 대상으로 수행되어야 하며, 측정 후 리팩터링을 진행하면 측정 대상 문장이 변경될 수 있기 때문이다 [추론].
- 확인 시험은 Eidos 코드를 수정하지 않으므로 더 이른 시점에 실행할 수 있으며, 모든 규칙이 `of(pos, txnKey)` 인터페이스에 부합하므로 시험 결과가 2단계의 인터페이스 설계를 변경하지 않는다 [추론].

## 8. 소유자 결정 사항
- 결정됨(2026-11-11): MySQL, SQL Server, Oracle용 보존 싱크 수집기는 (a) `src/intake-pg`에 Debezium 커넥터를 추가하는 방안으로 구축한다(소유자 결정).
- 해당 엔진들의 첫 번째 버전에서 문자 타입 기본키 지원이 필요한가? [제안값]
- SQL Server 프라이머리 대사기에서 각 행을 읽는 동안 공유 잠금을 유지하는 READ COMMITTED 방식을 허용할 것인가, 아니면 데이터베이스 환경에서 행 버전 관리 설정을 활성화하도록 요구할 것인가(현재 제안값은 작은 청크를 적용한 READ COMMITTED 사용임)? [제안값]

## 9. 범위 밖
- 복합 기본키 지원: PostgreSQL 설계 문서에서도 후속 과제로 지정되어 있으며(`docs/RECONCILIATION-DESIGN-20261030.md` §8) 본 설계 범위에 포함하지 않는다 [제안값].
- Oracle 스탠바이 대사: 라이선스를 보유한 Enterprise Edition 및 Active Data Guard 환경이 갖추어지지 않았고 E7 시험이 수행되지 않았으므로 본 설계 범위에 포함하지 않는다 [관측].
