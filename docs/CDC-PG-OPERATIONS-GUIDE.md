# PostgreSQL 로그 기반 수집 운영 가이드 (초안)

본 문서는 공장 및 OT 현장에 Verdandi 수집기를 설치·운영하는 엔지니어와 원천 데이터베이스 관리자(DBA)를 위한 운영 안내서다.

---

## 1. 문서 상태와 근거

본 가이드의 기술적 권고와 수치는 검증 기록 [CDC-PG-VERIFICATION-20261020.md](CDC-PG-VERIFICATION-20261020.md)에 기반한다. 본문의 모든 권고와 기술 내용에는 신뢰 수준을 식별할 수 있도록 아래 기준에 따라 근거 상태 태그를 부여한다.

* **[검증됨]**: 2026-10-20 시험 환경에서 동작과 수치를 직접 확인한 항목이다.
* **[미검증]**: 설계상 동작이나 아직 시험 환경에서 검증을 완료하지 않은 항목이다.
* **[제안값]**: 시험을 통해 확정하지 않은 운영 권장 초기값이다.

태그가 없는 내용은 PostgreSQL의 일반 동작 또는 수집기 구현에 대한 설명이다.

---

## 2. 적용 범위와 수집 등급

### 2.1 적용 범위

* **지원 버전**: PostgreSQL 10 이상부터 논리 디코딩(`pgoutput`)을 통한 수집이 가능하다. 물리 standby 노드를 통한 논리 디코딩 수집은 PostgreSQL 16 이상부터 지원한다.
* **제외 대상**: 레거시 데이터베이스(SQL Server 2000~2008, Oracle 9i/10g, Access)는 별도 트랙으로 다루며 본 문서의 대상이 아니다.

### 2.2 수집 등급 체계

Verdandi 수집기는 원천 영향도와 연결 방식에 따라 4단계 등급으로 구분한다. 본 가이드는 L3와 L2 등급을 다룬다.

| 수집 등급 | 명칭 | 동작 방식 및 원천 연결 특징 | 적용 대상 |
| :--- | :--- | :--- | :--- |
| **L3** | 무접촉 | Standby 노드에서 논리 디코딩을 수행하며, Primary 노드에는 일체의 수집 연결을 생성하지 않는다. | 본 가이드 대상 (권장) |
| **L2** | 설정 변경 필요 | Primary 노드에 직접 복제 슬롯(Slot)을 생성하여 논리 디코딩을 수행한다. | 본 가이드 대상 |
| **L1** | 폴링 | Keyset 조건 조회 방식을 사용하며 Governor 제어를 받는다. | 이 문서 범위 밖 |
| **L0** | 스냅샷만 | 변경 로그 없이 스냅샷만 수집한다. | 이 문서 범위 밖 |

### 2.3 수집 계약 (Collection Contract) [검증됨]

* 원천 트랜잭션 1개는 싱크 트랜잭션 1개로 정확히 1:1 반영한다 [검증됨].
* 커밋 LSN과 동기화 커서는 동일한 싱크 트랜잭션 내부에서 원자적으로 기록한다 [검증됨].
* 복제 슬롯 위치 확인(ACK)은 싱크 커밋이 성공적으로 완료된 이후에만 원천으로 전송한다 [검증됨].
* 프로세스 재시작 시에는 싱크에 기록된 커서 위치부터 수집을 재개한다 [검증됨].
* 위치 확인(ACK) 유실 등으로 재전달된 트랜잭션은 커밋 LSN 키를 기준으로 중복 처리되어 무시된다 [검증됨].
* 복제 슬롯이 무효화된 경우 수집기는 GAP 상태를 기록하고, 스냅샷으로 재동기화를 수행한 후 GAP_RESYNCED로 상태를 닫는다 [검증됨].

---

## 3. 도입 전 점검표

수집기를 설치하기 전 원천 DB 관리자와 현장 엔지니어는 다음 항목을 확인해야 한다.

| 점검 영역 | 점검 세부 항목 | 판단 기준 및 요구 사항 | 근거 |
| :--- | :--- | :--- | :--- |
| **버전 확인** | PostgreSQL 엔진 버전 | 기본 논리 디코딩은 10 이상, Standby 디코딩(L3)은 16 이상 필수 | 일반 사실 |
| **원천 파라미터** | `wal_level` 설정 상태 | `wal_level = logical` 필수. 변경 시 원천 DB 재시작(postmaster 재기동) 작업 창 확보 필요 | 일반 사실 |
| **계정 권한** | 수집용 로그인 역할 권한 | REPLICATION 권한, 대상 테이블 SELECT 권한, publication 생성 권한(소유자 또는 superuser) 필요 | 일반 사실 |
| **테이블 제약조건** | 기본 키(PK) 및 REPLICA IDENTITY | publication 대상 모든 테이블에 기본 키 또는 REPLICA IDENTITY 존재 필수 | [검증됨] |
| **데이터 타입** | 대용량 텍스트·바이너리 열(TOAST) | 대상 테이블 내 TOAST 열 존재 여부 사전 파악 필요(현재 수집기 결함, 9절 참조) | 수집기 결함 |
| **스토리지 여유** | WAL 디스크 여유 공간 | `max_slot_wal_keep_size` 상한 설정값 이상의 디스크 여유 공간 확보 필수 | 일반 사실 |
| **복제 및 백업** | Standby 환경 및 백업 체계 | Standby 노드의 리소스 여유(CPU, 디스크) 및 기존 백업 프로세스 확인 | 일반 사실 |

### 핵심 위험 항목: 기본 키 부재 테이블 [검증됨]

기본 키나 REPLICA IDENTITY가 설정되지 않은 테이블을 UPDATE/DELETE 이벤트가 발생하는 publication에 등록하면, 원천 데이터베이스에서 해당 테이블의 모든 UPDATE 및 DELETE 트랜잭션이 오류를 내며 중단된다 [검증됨].
* 실제 원천 오류 문구: `cannot update table "nopk" because it does not have a replica identity and publishes updates.`
* INSERT 문은 정상 실행된다 [검증됨].
* 즉, 수집 설정이 원천 업무(해당 테이블의 UPDATE/DELETE)를 멈출 수 있다. 등록 전 대상 테이블의 PK 및 REPLICA IDENTITY 상태를 반드시 확인해야 한다.

---

## 4. 원천 설정

### 4.1 Primary 노드 설정

1. **재시작 필요 파라미터**: `wal_level=logical`, `max_wal_senders`, `max_replication_slots`는 인스턴스 재시작(context: postmaster)이 필요한 파라미터다. 사전에 운영 중단 일정을 확보해야 한다.
2. **동적 파라미터**: `max_slot_wal_keep_size`는 인스턴스 재시작 없이 reload(sighup)로 반영할 수 있다.
3. **상한값 지정**: `max_slot_wal_keep_size`는 원천 디스크 풀(Full) 장애를 방지하기 위해 반드시 유한값으로 설정해야 한다. 시험 환경에서는 256MB를 사용했다.
4. **명령행 옵션 충돌 주의 [검증됨]**: 컨테이너나 서비스 구동 스크립트에서 postgres 구동 시 `-c` 명령행 옵션으로 `max_slot_wal_keep_size`를 지정한 경우, `ALTER SYSTEM`으로 설정을 변경해도 적용되지 않는다(`pg_settings.source` 값이 `command line`으로 고정됨) [검증됨]. 시험 환경에서 32MB로 변경을 시도했으나 256MB가 유지되었다 [검증됨]. 변경 후 반드시 `pg_settings` 뷰에서 `setting`과 `source` 열을 조회하여 실제 반영 여부를 검증해야 한다.

### 4.2 Standby 노드 설정 (L3 수집 환경)

1. **복제 피드백**: 시험 환경은 `hot_standby=on` 및 `hot_standby_feedback=on` 조건에서 검증했다 [검증됨].
   * `hot_standby_feedback=on`: Standby 노드의 장기 조회가 Primary 노드의 vacuum 정리를 지연시킬 수 있다.
   * `hot_standby_feedback=off`: Standby 노드의 장기 조회가 복구 충돌(recovery conflict)로 취소될 수 있다.
2. **Standby 자체 WAL 상한 [검증됨]**: Standby 노드 자체에도 `max_slot_wal_keep_size`를 설정해야 한다. Standby 논리 슬롯 무효화는 Standby의 restartpoint 시점에 적용된다 [검증됨].

---

## 5. 초기 적재(스냅샷) 절차

### 5.1 스냅샷 적재 기본 원리

* **가동 중 스냅샷 지원 [검증됨]**: 초당 50 트랜잭션 쓰기 부하가 지속되는 환경에서 재동기화 스냅샷을 수행한 결과, 원천과 완전히 일치하는 데이터를 확보했다 [검증됨]. PostgreSQL MVCC 스냅샷은 원천의 쓰기 작업을 차단하지 않는다.
* **동기화 방식**: 논리 슬롯 생성 시 원천에서 export한 스냅샷 위치(consistent point)를 기준으로 데이터를 읽는다. 스냅샷 시점 이후의 변경분은 로그 디코딩으로 수집하고, 겹치는 트랜잭션은 커밋 LSN 위치 비교를 통해 정리한다. 스냅샷 데이터셋에 존재하지 않는 기존 싱크 행은 삭제 표시(tombstone) 처리한다.

### 5.2 스냅샷 위치 선택

1. **Standby (L3 권장)**: Primary에 수집 연결이 없다.
2. **Primary (L2)**: Standby 노드가 부재한 환경에서 사용한다.
3. **별도 복원 서버 [미검증]**: 원천 백업을 제3의 서버에 복원하여 스냅샷을 읽는 방식이다. 원천 부하는 평소 백업 수준에 그친다. 단, 복원 시점 LSN부터 실제 원천의 로그 수집을 이어 붙이는 방식은 [미검증] 상태다.

### 5.3 스냅샷 수반 비용 및 사전 용량 계산

* **스냅샷 수반 비용**:
  1. 스냅샷 트랜잭션이 유지되는 동안 원천은 삭제된 행 버전(dead tuple)을 정리하지 못한다(vacuum 지연 및 테이블 팽창).
  2. 스냅샷 데이터를 읽는 동안 복제 슬롯이 지속적으로 WAL을 디스크에 보존한다.
  3. 전체 테이블 순회에 따른 대량의 읽기 I/O가 발생한다.
* **WAL 보존 요구량 사전 계산**:
  * 필요 보존량 ≈ 초기 적재 예상 시간(초) × 원천 WAL 생성 속도(바이트/초) × 2
  * 안전계수 2는 [제안값]이다.
  * 계산된 필요 보존량은 원천의 `max_slot_wal_keep_size`보다 작아야 한다. WAL 생성 속도는 60초 간격으로 SQL-7을 실행하여 LSN 차이를 60으로 나누어 산출한다.

### 5.4 실행 성능 및 주의 사항

* **슬롯 생성 대기 시간 [검증됨]**: Standby에서 논리 슬롯 생성 시 Primary의 다음 running-xacts 레코드 생성을 대기한다. 연속 쓰기 환경에서는 1~21초, 진단 실행 환경에서는 약 100초까지 소요되었다 [검증됨]. Primary 노드는 약 1초가 소요되었다 [검증됨].
* **Standby 슬롯 생성 가속 [미검증]**: Primary에서 `pg_log_standby_snapshot()`을 명시적으로 호출하면 Standby의 슬롯 생성을 앞당길 수 있으나, 이는 Primary에 대한 직접 쓰기 작업이다 [미검증].
* **재동기화 소요 시간 [검증됨]**: GAP 감지부터 재동기화 완료까지 Primary 환경에서 58,476행 처리에 1.03초, Standby 환경에서 90,766행 처리에 1.74초가 소요되었다(작은 행 크기, 동일 호스트 싱크 기준) [검증됨].
* **단일 트랜잭션 한계**: 현재 재동기화 엔진은 대상 테이블 전체를 단일 싱크 트랜잭션으로 읽어 들인다. 대규모 테이블 적재를 위한 청크 분할 읽기는 미구현 상태다.
* **작업 관리**: 업무 시간대 대형 테이블의 초기 적재는 지양해야 한다. 초기 동기화 도중 프로세스가 중단되면, 재시작 시 고아 슬롯을 자동으로 삭제하고 처음부터 동기화를 다시 수행한다 [검증됨].

---

## 6. 평시 감시 항목과 경보 기준

### 6.1 감시 SQL 쿼리

운영자는 아래 쿼리를 사용하여 원천 및 싱크 데이터베이스의 상태를 감시한다.

* **SQL-1 (primary의 논리 slot 상태)**:
```sql
SELECT slot_name, active, wal_status, pg_size_pretty(safe_wal_size) AS safe_wal, pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)) AS lag FROM pg_replication_slots WHERE slot_type='logical';
```

* **SQL-2 (standby의 논리 slot 상태, standby에서 실행)**:
```sql
SELECT slot_name, active, wal_status, pg_size_pretty(safe_wal_size) AS safe_wal, pg_size_pretty(pg_wal_lsn_diff(pg_last_wal_replay_lsn(), confirmed_flush_lsn)) AS lag FROM pg_replication_slots WHERE slot_type='logical';
```

* **SQL-3 (스냅샷·긴 트랜잭션이 vacuum을 막는지)**:
```sql
SELECT pid, application_name, state, age(backend_xmin) AS xmin_age, now()-xact_start AS xact_age FROM pg_stat_activity WHERE backend_xmin IS NOT NULL ORDER BY age(backend_xmin) DESC;
```

* **SQL-4 (slot이 붙잡은 xmin)**:
```sql
SELECT slot_name, age(xmin) AS xmin_age, age(catalog_xmin) AS catalog_xmin_age FROM pg_replication_slots;
```

* **SQL-5 (primary에서 standby feedback과 복제 지연)**:
```sql
SELECT application_name, backend_xmin, age(backend_xmin) AS xmin_age, replay_lag FROM pg_stat_replication;
```

* **SQL-6 (dead tuple)**:
```sql
SELECT relname, n_dead_tup, last_autovacuum FROM pg_stat_user_tables ORDER BY n_dead_tup DESC LIMIT 10;
```

* **SQL-7 (WAL 생성 속도 측정용, 60초 간격으로 두 번 실행)**:
```sql
SELECT pg_current_wal_lsn();
```

* **SQL-8 (싱크의 GAP 기록, 싱크 DB에서 실행)**:
```sql
SELECT * FROM sink_coverage ORDER BY seq DESC LIMIT 10;
```

### 6.2 복제 상태 지표 및 경보 기준

* **`wal_status` 상태 정의**:
  * `reserved`: 정상 상태.
  * `extended`: WAL 보존 상한선에 근접함.
  * `unreserved`: 다음 체크포인트 시점에 무효화될 수 있음.
  * `lost`: 슬롯이 무효화됨(수집 중단 및 GAP 발생).

| 감시 항목 | 임계치 및 경보 등급 | 대응 절차 | 근거 |
| :--- | :--- | :--- | :--- |
| **`wal_status` 단계** | `extended` 발생 시 경고 | 슬롯 지연 및 원천 WAL 디스크 여유량 확인 | [제안값] |
| **`wal_status` 단계** | `unreserved` 발생 시 긴급 | 수집기 재개 또는 즉시 정상화 조치 수행 | [제안값] |
| **`wal_status` 단계** | `lost` 발생 시 GAP 처리 확인 | SQL-8로 GAP과 GAP_RESYNCED 기록 확인 | [제안값] |
| **안전 마진** | `safe_wal_size` < 상한의 25% | 원천 WAL 생성량 급증 확인 및 디스크 감시 | [제안값] |
| **복제 지연** | `lag` 10분 이상 지속 증가 | 싱크 DB 처리 속도 및 네트워크 단절 여부 점검 | [제안값] |
| **스냅샷 지속 시간** | 스냅샷 세션 `xact_age` > 10분 | 장기 스냅샷으로 인한 vacuum 지연 여부 점검 | [제안값] |

### 6.3 시험 관찰 결과 [검증됨]

* 소비자가 정지할 경우 복제 슬롯 보존량은 단계마다 약 20MB씩 증가했다 [검증됨].
* 상한 256MB를 초과한 직후 약 273MB 시점에서 슬롯 무효화가 발생했다(대량 WAL 생성 조건에서 약 39초 소요) [검증됨].
* 슬롯 무효화는 Primary의 checkpoint(Standby는 restartpoint) 시점에 반영된다. 따라서 실제 디스크 보존량은 상한값에 다음 체크포인트까지의 증가분이 더해져 상한을 초과할 수 있다. 디스크 공간 계획 시 이 초과분을 반드시 고려해야 한다.
* Governor 연동을 통해 복제 슬롯 지연 및 `wal_status`를 원천 보호 신호로 사용하는 기능은 현재 미구현 상태다.

---

## 7. 장애별 대응

장애 유형별 시스템의 자동 동작과 운영자 조치 절차는 아래와 같다.

| 장애 항목 | 증상 | 시스템 자동 동작 | 운영자 조치 | 근거 |
| :--- | :--- | :--- | :--- | :--- |
| **수집기 강제 종료** | 수집기 프로세스 중단 | 재기동 시 싱크 커서부터 자동 재개하며 데이터 누락 및 중복 없음 | 현재 자동 재기동 프로세스가 없으므로 수집기 프로세스를 수동으로 재시작 | [검증됨] (Primary/Standby 각 10회, 커밋 직전 10회, 커밋 후 ACK 전 10회 검증) |
| **위치 확인 유실 (ACK 유실)** | 동일 트랜잭션이 수집기로 재전달됨 | 싱크 커밋 LSN 키를 기준으로 중복 데이터를 자동 무시 처리 | 조치 불필요 | [검증됨] (노드당 10건 차단 확인) |
| **싱크 장기 정지** | 싱크 장애로 커밋 불가, 원천으로 ACK 미전송 | 슬롯이 WAL을 계속 보존하다가 상한 도달 시 lost로 무효화됨 | SQL-1/SQL-2로 `lag`과 `wal_status` 확인. 상한 도달 전 싱크 복구, 늦으면 lost 감수 후 재동기화 | 싱크 장기 정지 자체는 [미검증], 슬롯 보존 증가 및 무효화는 [검증됨] |
| **슬롯 무효화 (`lost`)** | `wal_status`가 lost로 변경되고 복제 중단 | 다음 기동 시 싱크에 GAP을 기록하고 새 슬롯 기반 스냅샷으로 전체 재동기화 수행 | SQL-8로 GAP 및 GAP_RESYNCED 레코드 확인. 업무 시간대 재동기화 부하 모니터링 | [검증됨] |
| **초기 동기화 중 장애** | 스냅샷 적재 중단으로 고아 슬롯 잔존 | 수집기 재기동 시 잔류 고아 슬롯을 자동 삭제하고 초기 동기화 전체를 처음부터 재수행 | 조치 불필요 | [검증됨] |
| **수동 슬롯 삭제** | 관리자나 외부 요인에 의해 복제 슬롯 삭제 | 조용히 이어 받지 않고 명시적인 GAP 처리 코드 경로로 진입 | 싱크 상태 확인 및 필요 시 재동기화 추적 | 코드 경로는 [미검증], 동일 GAP 처리는 [검증됨] |
| **Standby 재시작 및 장애** | L3 수집 연결 끊김 | 동작 미확인 | Standby 노드 가동 상태 확인 후 수집기 정상 연결 확인 | [미검증] |
| **Standby 승격 (Failover)** | Primary 장애로 Standby가 새 Primary로 승격 | PostgreSQL 16은 failover slot 미지원으로 슬롯 연속성 상실 가능, 슬롯 불가 시 GAP 처리로 연결 | 승격 완료 후 복제 슬롯 상태 점검 및 재동기화 여부 확인 | [미검증] |
| **Primary 재시작** | 파라미터 변경 등으로 원천 재기동 | 수집 연결이 단절되며 현재 수집기는 오류를 출력하고 종료됨 | 원천 재기동 완료 후 수집기 프로세스 재기동(싱크 커서부터 재개 예상) | [미검증] |

---

## 8. 하면 안 되는 것

원천 데이터베이스의 가용성을 저해하거나 데이터 정합성을 깨뜨릴 수 있으므로 아래 행위는 엄격히 금지한다.

1. **`max_slot_wal_keep_size`를 -1(무제한)로 운영**: 수집기가 멈추면 slot이 보존한 WAL이 원천 디스크를 채울 수 있다.
2. **기본 키나 REPLICA IDENTITY 없는 테이블을 publication에 추가**: 해당 테이블의 UPDATE/DELETE가 원천에서 실패한다.
3. **미사용 복제 슬롯 방치**: 사용하지 않는 슬롯이 WAL 정리를 막아 디스크를 고갈시킬 수 있다.
4. **Primary 노드에서 업무 시간대 대형 테이블 전체 재동기화 실행**: 대량의 I/O와 vacuum 지연으로 원천 성능을 저하시킬 수 있다.
5. **`hot_standby_feedback=on` 상태의 Standby에서 장시간 분석 쿼리 실행**: Primary의 vacuum을 지연시켜 원천 테이블 팽창을 유발할 수 있다.
6. **싱크 관리 테이블(`sink_rows`, `sink_txns`, `sink_cursor`, `sink_coverage`) 수동 변경**: 위치 기반 중복 제거가 깨진다.
7. **설정 변경 후 실제 적용값(`pg_settings.source`) 미확인**: 명령행 옵션 등에 의해 파라미터가 적용되지 않은 상태를 방치할 위험이 있다.

---

## 9. 현재 수집기의 미구현·미검증 항목

운영 시 아래 항목들의 제약 사항과 미검증 영역을 사전에 인지하고 있어야 한다.

* **TOAST 미변경 열 처리 결함 (미구현)**: UPDATE 수행 시 내용이 변경되지 않은 대형 텍스트·바이너리 열(TOAST)을 빈 값으로 치환하여 적재하는 결함이 존재한다.
* **데이터 모델 검증 범위 한계**: 현재까지 단일 테이블, 단순 데이터 타입, 텍스트 형식에 대해서만 시험이 완료되었다. DDL 변경, TRUNCATE 연산, 다중 테이블 간 순서 보장 등은 [미검증] 상태다.
* **청크 단위 재동기화 (미구현)**: 대규모 테이블을 분할하여 점진적으로 스냅샷을 적재하는 기능이 없으며, 전체 테이블을 단일 트랜잭션으로 적재한다.
* **Governor 보호 신호 연동 (미구현)**: 복제 슬롯 지연 및 `wal_status` 변화를 감지하여 원천 부하를 조절하거나, 업무 시간 중 재동기화 실행을 승인·제어하는 기능이 없다.
* **수집기 자동 재기동 감독 프로세스 (미구현)**: 수집기 프로세스가 예외로 종료되었을 때 스스로 복구하는 데몬·감독(supervisor) 기능이 없어 외부 프로세스 관리가 필요하다.
* **인프라 결함 시험 [미검증]**: Standby 승격(Failover), 비정상 전원 차단, 디스크 손실, 장기 네트워크 단절 시나리오는 시험하지 않았다.
* **한계 성능 지표 미측정**: 시험 환경의 부하 조건은 초당 50 트랜잭션 수준이었으며, 최대 처리량(Throughput) 및 극한 지연(Latency) 한계는 측정되지 않았다.
* **Kafka 경유 파이프라인 [미검증]**: 메시지 큐(Kafka)를 중간에 경유하는 통합 수집 파이프라인 구성은 검증을 완료하지 않았다.
