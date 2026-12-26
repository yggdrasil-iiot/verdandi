# 핵심 약속 엔진별 근거 표 (2026-11-17)

## 0. 문서 성격

- 본 문서는 신규 측정을 수행하지 않고 기존 근거만을 정리한다 [결정].
- 본 문서는 [`DIRECTION-CORE-CLAIMS-20261112.md`](DIRECTION-CORE-CLAIMS-20261112.md) §5의 7단계 계획을 종결한다 [결정].
- 평가 환경은 단일 호스트(Docker) 기반 연구용 대표 MES 시나리오이며, 실제 운영 사업장 환경이 아니다 [결정].
- 약속 번호 체계는 해당 문서의 §3을 따른다 [결정].

## 1. 요약

- Debezium `3.7.1.Final`(PR #83) 환경에서 core_check는 4개 엔진(PostgreSQL, MySQL `8.4.11`, SQL Server, Oracle) 전체에 걸쳐 `7`개 약속을 모두 충족했다 [관측].
- MySQL `8.0.46` 역시 단일 실행(PR #85)에서 `7`/`7` 약속을 모두 충족했다 [관측].
- core_check의 약속 7은 원천 읽기 속도만 다루며, 지연 시간의 방향성은 각 엔진의 4단계 용량-반응 문서에서 도출된다 [관측].
- 예산 차단기(Governor)는 PostgreSQL에 한해 오프라인 재생 및 그림자 모드로만 확인되었으며, 현재 효력을 발휘하는 보호 수단은 강제된 고정 예산이다 [관측].
- 7대 핵심 약속의 정의는 다음과 같다 [결정]:
  - 약속 1: 소비자는 원천 작업을 추가하지 않는다 [결정].
  - 약속 2: 모든 원천 읽기는 강제된 예산 아래에서 실행된다 [결정].
  - 약속 3: 원천 읽기 허가는 계산 모드와 분리된 계약이다 [결정].
  - 약속 4: 실패는 가시적이다 [결정].
  - 약속 5: 정지 및 철수는 제한된 시간 안에 원천 작업을 해제한다 [결정].
  - 약속 6: 실행 결과로부터 원천 작업 목록이 생성된다 [결정].
  - 약속 7: 예산을 낮추면 원천 교란이 감소한다 [결정].

## 2. 약속별 판정

| 약속 | 근거 점검(core_check) | PostgreSQL | MySQL | SQL Server | Oracle |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1: 소비자는 원천 작업을 추가하지 않는다 | `recovery:C1_no_table_reads_by_verdandi`, `C1_no_new_connections`, `C1_same_sources_for_1_3_6`, `C1_consumers_ok`, 연결 점검: `C1_one_replication_connection`(PostgreSQL, MySQL, Oracle) 또는 `C1_capture_sessions_constant`(SQL Server) | PASS | PASS | PASS | PASS |
| 2: 모든 원천 읽기는 강제된 예산 아래에서 실행된다 | `budget:N_refused_without_slot`, `L_within_budget`, `C_controller_rate`, `inventory:reconciler_granted_controller_budget`, `reconciler_pass_within_budget`, `unit:go_test` | PASS | PASS | PASS | PASS |
| 3: 원천 읽기 허가는 계산 모드와 분리된 계약이다 | `budget:C_waited_for_lease`, `unit:go_test`, 그리고 `inventory:snapshot_granted_before_slot`(PostgreSQL) 또는 `inventory:snapshot_granted_before_stream`(기타) | PASS | PASS | PASS | PASS |
| 4: 실패는 가시적이다 | `cut:pass`, `recovery:C2_newer_refused`, `C2_older_snapshot_refused`, `C3_sink_equal_after_kills`, `C3_one_snapshot_only` | PASS | PASS | PASS | PASS |
| 5: 정지 및 철수는 제한된 시간 안에 원천 작업을 해제한다 | `inventory:stop_reconciler_sessions_10s`, `stop_reconciler_lease_free_15s`, `stop_controller_sessions_10s`, `stop_no_source_work_after`, `withdrawal_steps_succeeded`, `withdrawal_nothing_left`, `restored`, 수집기 정지: `stop_collector_slot_inactive_30s`(PostgreSQL) 또는 `stop_collector_sessions_30s`(기타) | PASS | PASS | PASS | PASS |
| 6: 실행 결과로부터 원천 작업 목록이 생성된다 | `inventory_three_accounts_only`, `inventory_no_write_statement`, `inventory_reads_approved_tables_only`, `inventory_monitor_reads_no_table`, `inventory_no_owned_objects`, 엔진별: `inventory_one_slot_by_verdandi`(PostgreSQL), `inventory_one_dump_thread`(MySQL), `inventory_no_reader_state_by_verdandi`(SQL Server), `inventory_one_logminer_session`(Oracle) | PASS | PASS | PASS | PASS |
| 7: 예산을 낮추면 원천 교란이 감소한다 | `budget:peak_order_U_L_C` (원천 읽기 속도만 해당; 지연 시간은 4단계 문서) | PASS (부분) | PASS (부분) | PASS (부분) | PASS (부분) |

- MySQL `8.0.46`은 `8.4.11`과 동일한 점검 항목을 바탕으로 7개 약속 모두를 충족했다 [관측].

## 3. 엔진별 실행

| 엔진 | 서버 | core_check 부문 초(unit/budget/cut/recovery/inventory) | 날짜 | 용량-반응 문서 | 요지 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| PostgreSQL | PostgreSQL 16 프라이머리 | `18.8 / 681.8 / 1085.0 / 659.0 / 1157.1` | `2026-11-17` | [`SCENARIO-MES-20261112.md`](SCENARIO-MES-20261112.md) | shift5x 쓰기 p50은 `4.00 → 4.30 → 4.34 → 4.61 → 8.11` ms(D0, D1, D3, D10, DU, 2회 반복 평균)였다. DU(약 `79,000` rows/s)의 p50은 D0의 약 2배였으며, base 단계에서 D1/D3/D10은 D0과 구별되지 않았다. |
| MySQL `8.4.11` | 1 CPU, 768 MiB | `10.9 / 391.5 / 671.0 / 475.6 / 329.1` | `2026-11-17` | [`DOSE-RESPONSE-MYSQL-20261113.md`](DOSE-RESPONSE-MYSQL-20261113.md) | D1/D3/D10은 잡음 범위 내에서 D0과 구별되지 않았다. DU(약 `82,000` rows/s)는 base 읽기를 제외한 모든 단계와 종류에서 2회의 반복 모두 p50을 상승시켰다. 원천 비용에 미치는 영향이 측정되지 않은 `DATE_FORMAT` 및 `SET time_zone` 변경 전의 빌드로 측정되었다. |
| MySQL `8.0.46` | 1 CPU, 768 MiB | `16.2 / 209.1 / 406.4 / 378.2 / 204.9` | `2026-11-17` | 없음 (미측정) | [`MYSQL80-COMPAT-20261117.md`](MYSQL80-COMPAT-20261117.md) |
| SQL Server | 2022 `16.0.4305.5` CU27 Developer, 2 CPU, 2,560 MB | `12.8 / 464.7 / 864.5 / 789.7 / 465.0` | `2026-11-16` | [`DOSE-RESPONSE-MSSQL-20261113.md`](DOSE-RESPONSE-MSSQL-20261113.md) | D1/D3/D10 p50은 D0와 구분되지 않는다; D10 기본 읽기 p99는 `6.05 / 5.87` ms로 D0 `3.59 / 3.56` ms 대비 높다; DU(약 `54,000` rows/s)는 p50을 약 2배로 증가시킨다. |
| Oracle | 26ai Free `23.26.3.0.0`, 2 CPU, 3 GB | `6.8 / 424.6 / 735.5 / 531.0 / 595.7` | `2026-11-17` | [`DOSE-RESPONSE-ORACLE-20261113.md`](DOSE-RESPONSE-ORACLE-20261113.md) | 예산을 둔 수준은 목표의 `99%` 이상을 유지하였으며 응답 시간은 잡음 내에서 D0과 구별되지 않았다. DU(약 `73,000` rows/s)의 쓰기 p50은 `8.6~10.1` ms였고 D0은 `5.2~7.3` ms였다. |

- MySQL, SQL Server, Oracle의 용량-반응 실행은 수집기와 싱크가 없는 원천 전용 대사기 실행이므로 결과가 Debezium 버전에 의존하지 않는다. PostgreSQL 측정(`SCENARIO-MES-20261112.md`)은 전 과정에서 수집기 스트리밍을 유지하며 `3.7.1` 업그레이드 전의 Debezium `3.7.0.Final`에서 이루어졌고, `3.7.1`에서는 반복되지 않았다. [관측]
- `3.7.1`에서의 첫 MySQL 실행은 원천 컨테이너의 메모리 부족(종료 `137`)과 하네스의 잘못된 컷 집계라는 두 가지 이유로 실패했다. `s2_cut.py`는 컷 집계만 수정했으며 메모리 부족 문제는 원장 항목 `T-07`로 열려 있는 상태이고, 새 폴더(`core371-mysqlmes-2`)의 통과한 실행에서는 단순히 다시 발생하지 않았다. 실패한 실행은 사용되지 않는다. [관측]
- 채택된 통과 실행에서 각 부문은 엔진마다 한 번씩 실행되었다. [관측]

## 4. 부분 범위

- 약속 7에서 core_check는 원천 읽기 속도만 점검하며 지연 시간 방향성은 4단계 용량-반응 문서에서 제공된다; MySQL `8.0.46`의 경우 해당 문서가 존재하지 않는다 [관측].
- 용량-반응 실행은 호스트를 통제하지 않은 환경에서 했으며, MySQL(`975.79` ms p99)과 SQL Server(`116.59` ms p99)의 두 DU 블록 중 하나에서 나타난 꼬리 이상치는 반복 발생 여부가 확인되지 않았다 [관측].
- MySQL 용량-반응 실행은 MySQL 어댑터의 `DATE_FORMAT` 및 `SET time_zone` 변경 전 빌드를 사용했다. `DATE_FORMAT`이 원천 비용을 변경하는지는 별도로 측정되지 않았다(`DOSE-RESPONSE-MYSQL-20261113.md` §7). [관측]
- 차단기(Governor)는 PostgreSQL 환경에 한해 오프라인 재생 및 그림자 모드로만 점검되었다([`BREAKER-SHADOW-PG-20261112.md`](BREAKER-SHADOW-PG-20261112.md)) [관측].
- 재생 기준선 개입률은 `2.6%` 및 `2.9%`(T 0.95)로 `2~5%` 목표 범위 내였다. 실제 그림자 모드 실행에서 D0 개입률은 전체 블록 기준 `20.5%`, 최초 `60`초 제외 시 `10.8%`로 둘 다 목표치를 넘었다. 호스트 캘리브레이션에는 더 긴 기준선이 필요하다. [관측]
- 차단기가 통과 판정을 받기 전까지는 자동 또는 적응형 보호를 주장하지 않는다 [결정].
- 약속 6의 원천 작업 목록은 문장 로그(SQL Server Extended Events, Oracle audit)에 기반하며, 해당 기록 작업이 원천에 유발하는 비용은 측정되지 않았다 [관측].

## 5. 엔진별 한계

- 공통 환경: 단일 호스트와 Docker에서 부문별 1회 실행했으며 프라이머리만 다루고 스탠바이, replica 읽기, RAC는 제외했다 [관측].
- 공통 리스: 리스를 상실한 스냅샷은 최대 `60`초 동안 원천 트랜잭션을 유지할 수 있고 그동안 대사기 허가가 발급될 수 있다 [관측].
- 공통 스트리밍: LogMiner 등 스트리밍 읽기 비용은 예산 범위 밖이며 이를 범위로 명시했다 [결정].
- 공통 허가: 허가 엔드포인트는 보유자를 인증하지 않으며 감사 계수를 메모리에만 유지한다 [관측].
- 공통 스키마 점검: 주기적 스키마 점검은 PostgreSQL에서만 수행되고 다른 엔진에는 수집기 측 감지가 있다 [관측].
- PostgreSQL: 수집기만 단독 정지하면 복제 슬롯이 비활성 상태로 유지되어 WAL(시험실에서 `68,880` 바이트)을 보존하며, 그 양은 `max_slot_wal_keep_size`로 제한된다 [관측].
- MySQL: GTID 스냅샷 상한은 replica 원천 환경에서 불일치할 수 있어 단일 프라이머리로 범위를 제한한다 [결정].
- MySQL: 마지막 트랜잭션이 DDL인 유휴 원천은 다음 트랜잭션까지 대기한다 [관측].
- MySQL: MySQL `8.0.46`은 실행이 확인된 조합일 뿐이며 Connector/J `26.10.0` 제품 설명서에는 `8.4` 이상만 등재되어 있다 [문서 확인].
- SQL Server: 시험실에서는 TLS를 끄고 확인했다 [관측].
- SQL Server: 로그인당 세션 한도를 구성하지 않았다 [관측].
- SQL Server: `selectMethod=cursor` 사용 시 거부된 `DECLARE` 문이 `2`건 발생했으나 출처가 확인되지 않았다 [근거 필요].
- SQL Server: AG 세컨더리 및 전체 대사기 R1-R8은 범위에서 제외했다 [결정].
- Oracle: Go 대사기 및 모니터 연결에 TLS를 적용하지 않았다 [관측].
- Oracle: 26ai Free 에디션으로 실행되어 Enterprise 에디션에 대한 대표성은 확인되지 않았다 [근거 필요].
- Oracle: 유휴 원천은 내부 커밋(약 `107`초)까지 대기할 수 있다 [관측].

## 6. 다음 방향 후보

- 7단계 계획은 종결되었으며, 다음 트랙 선정은 소유자의 결정 사항이다 [결정].
- 파일럿 준비 및 패키징: 엔진별 설치 절차, 운영자 안내서, DBA 점검 목록을 구비한다 [결정].
- 허가 인증 및 감사 영속화: 원장 I-13 및 I-14에 따라 허가 엔드포인트 인증과 감사 내역 영속 저장을 구현한다 [결정].
- SQL Server 및 Oracle 연결 암호화: I-17에 따라 해당 데이터베이스 연결에 TLS를 적용한다 [결정].
- 차단기 강제 모드 도입: 약속 7을 자동화된 보호로 내세워야 할 경우 I-15에 따라 그림자 모드를 넘어 차단기 강제(enforce) 모드를 가동한다 [결정].

## 7. 근거

- Debezium 3.7.1 기반 core_check 실행 기록은 [`../experiments/vslice/evidence/mssql-schema-history-20261116/core371/`](../experiments/vslice/evidence/mssql-schema-history-20261116/core371/) 디렉터리에 수록되어 있다(`core371-pgmes`, `core371-mysqlmes-2`, `core371-mssqlmes`, `core371-oraclemes`) [관측].
- MySQL 8.0 호환 실행 기록은 [`../experiments/vslice/evidence/mysql80-compat-20261117/`](../experiments/vslice/evidence/mysql80-compat-20261117/) 디렉터리에 수록되어 있다 [관측].
- 엔진별 세부 점검 결과는 [`CORE-CHECK-PG-20261112.md`](CORE-CHECK-PG-20261112.md), [`CORE-CHECK-MYSQL-20261113.md`](CORE-CHECK-MYSQL-20261113.md), [`CORE-CHECK-MSSQL-20261116.md`](CORE-CHECK-MSSQL-20261116.md), [`CORE-CHECK-ORACLE-20261113.md`](CORE-CHECK-ORACLE-20261113.md)에 기록되어 있다 [관측].
- Debezium 업그레이드 내역은 [`MSSQL-SCHEMA-HISTORY-20261116.md`](MSSQL-SCHEMA-HISTORY-20261116.md)에 기술되어 있다 [관측].
