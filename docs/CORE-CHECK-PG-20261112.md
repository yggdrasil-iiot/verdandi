# 핵심 약속 확인 묶음 — PostgreSQL (2026-11-12)

## 0. 문서 성격
- 본 문서는 `docs/DIRECTION-CORE-CLAIMS-20261112.md`의 3단계에 해당하는 핵심 약속 확인 묶음 결과 문서다. 해당 단계의 완료 기준은 단일 명령으로 모든 약속 확인을 실행하고 하나의 종합 보고서를 작성하는 것이다.
- 노트북 클러스터(MES 원천의 PostgreSQL 16 프라이머리, lot, inspection, defect 테이블 약 125만~132만 행)에서 수행한 등록 외 단기 확인이다.
- 각 부분당 1회 실행하였으며, 원천 지연시간에 대한 판정은 포함하지 않는다(원천 지연시간은 4단계 대표 시나리오에서 확인한다).
- 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vslice/core-check-1/`, 요약 파일은 `experiments/vslice/results/core-check.json`, 자동 생성된 작업 목록은 `experiments/vslice/results/core-check-inventory.md`에 위치한다.

## 1. 요약
- 단일 명령(`core_check.py`)으로 5개 하네스 부분을 일괄 실행하여 정의된 모든 핵심 약속에 대해 PASS 판정을 확인하였다.
- 소비자 수를 1, 3, 6개로 확장하여도 원천에 추가 연결 및 테이블 읽기가 전혀 발생하지 않음을 원천 문장 로그(`log_statement=all`)로 입증하였다.
- 예산이 지정되지 않은 수집기는 실행을 즉시 거부하며, 로컬 및 제어기 예산 환경과 대사기 실행 모두에서 원천 10초 최고 읽기 속도가 예산의 1.1배 이내에 머물렀다.
- 각 컴포넌트 강제 종료 시 세션이 즉시 정리되고 원천 임대가 10초 이내에 자동 만료되었으며, 철수 절차를 통해 프라이머리와 스탠바이의 모든 Eidos 자원이 완전하게 제거됨을 확인하였다.
- 실행 중 발견된 잔류 복제 슬롯, 철수 SQL의 테이블 권한 종속성 오류, 복구 하네스 처리 로직 등의 결함을 모두 수정하고 검증을 완료하였다.

## 2. 묶음 구성
| 부분 | 하네스 | 확인 내용 |
| :--- | :--- | :--- |
| unit | Go 단위 시험 | 제어기의 원천 읽기 허가 및 대사기의 게이트와 페이싱 단위 시험 검증 |
| budget | `experiments/vslice/v2_source_budget.py` | 예산 없는 수집기 스냅샷 거부, 로컬 예산 적용, 타 보유자 임대 중 제어기 예산 동작 확인 (2단계) |
| cut | `experiments/vslice/s2_cut.py` | writer 동작 중 사본 생성, `GAP` 거부(`open_gap`), GAP 및 재동기화 후 온전하게 유지된 사본 확인 |
| recovery | `experiments/vslice/s5_recovery.py` | 수집기·작업자·제어기 강제 종료 복구, 소비자 1/3/6 구성 시 원천 문장 로그 확인, 오프라인 거부 확인 |
| inventory | `experiments/vslice/v2_inventory_withdraw.py` | 원천 작업 목록 작성, 중단 시 자원 해제, 계정 삭제 및 철수 확인 (신규; 롤 삭제와 복원을 수반하므로 마지막에 실행) |

- 실행 명령: `python experiments/vslice/core_check.py <out-dir> --bin-dir <dir> [--parts ...] [--summary <json>]`
- 실행 파일 디렉토리의 필수 바이너리(`eidos-fanout.exe`, `eidos-cdc.exe`, `duckdb.exe`, `sqlite3.dll`, `frozen-limits.json`) 존재 여부를 선제 점검하고, 하나라도 누락되면 즉시 종료한다.
- 각 부분은 출력 디렉토리 하위의 독립된 폴더에서 개별 `result.json`을 기록하며 실행된다.
- `--parts`에 지정되지 않은 부분이라도 출력 폴더에 기존 `result.json`이 존재하면 해당 결과를 재사용(reused로 표기)하여 보고서를 작성하므로, 특정 부분만 단독으로 다시 실행할 수 있다.
- 실행 완료 시 약속별 검증 결과를 담은 `core-check.json` 요약 파일과 `core-check.md` 보고서를 작성한다.

## 3. 약속별 결과
| 번호 | 약속 | 판정 | 근거 |
| :--- | :--- | :--- | :--- |
| 1 | 소비자의 원천 부하 배제 | PASS | 소비자 1, 3, 6개 구성 시 각 40초 측정에서 `log_statement=all` 기준 Eidos의 테이블 읽기 0건, 신규 연결 0건, 복제 연결 1개 유지, 원천 세션 구성 동일; 모든 소비자가 성공하며 Python 참조 구현과 일치 |
| 2 | 모든 원천 읽기의 예산 준수 | PASS | 예산 미지정 수집기는 `BUDGET_NOT_SET` 및 종료 코드 2로 슬롯 생성 없이 즉시 종료; 로컬 예산 10,000 행/초에서 원천 10초 피크 10,602 행/초(1.06배); 제어기 예산 8,000 행/초에서 피크 8,547 행/초(1.068배); 제어기 연동 대사기는 20,000 행/초 허가 하에 1,273,447행 조회를 181.5초에 완료(예산 기준 최소 63.7초 소요); Go 단위 시험 통과 |
| 3 | 연산 모드와 분리된 허가 | PASS | 타 보유자가 임대 중일 때 수집기가 `SOURCE_READ_BUSY`로 28.7초간 대기(원천 송신 1,863바이트); 작업 목록 실행 시 슬롯 생성 전 및 Governor 보고 모드가 DEGRADED인 상태에서 초기 동기화 스냅샷 허가 부여; Go 단위 시험 통과 |
| 4 | 장애의 가시적 표출 | PASS | GAP 발생 중 사본 요청은 `open_gap`으로 거부되며 등록되지 않음; 보존 위치보다 최신 위치 요청은 `NOT_YET_RETAINED`, 이전 사본 대상 요청은 `SNAPSHOT_OLDER_THAN_REQUIRED`로 거부; 수집기 3회 강제 종료 후 단 1회의 스냅샷으로 싱크와 원천 일치; 5개 사본 재확인 시 모두 일치 |
| 5 | 중단 및 철수 | PASS | 각 컴포넌트 강제 종료 시 세션 0.2~0.21초 내 정리, 임대 9.99초 내 만료; 철수 절차 수행 후 프라이머리와 스탠바이에서 롤, 슬롯, 퍼블리케이션, 세션, `pg_hba.conf` 설정 완전 제거(`pg_hba.conf` 제거와 reload 0.81초) |
| 6 | 실행 기반 작업 목록 생성 | PASS | 3개 Eidos 계정 외 세션 없음, 쓰기 문장 0건, 인가된 테이블만 읽음, 모니터링 계정 테이블 읽기 0건, Eidos 롤 소유 객체 없음, Eidos 생성 슬롯 정확히 1개(`CREATE_REPLICATION_SLOT` 1회) |
| 7 | 예산 감소 시 교란 감소 | PASS | 원천 10초 피크 읽기 속도 순서가 예산 미지정(45,172 행/초) > 10,000 예산(10,602 행/초) > 8,000 예산(8,547 행/초) 순으로 확인됨(부분 판정; 원천 지연시간은 4단계 대표 시나리오에서 측정) |

- 약속 1: 소비자 확장 시 원천에 가해지는 추가 부하가 0임을 입증하였다. 수집기의 복제 연결 1개 외에 소비자가 증가하여도 새로운 연결이나 테이블 읽기 문장은 일체 발생하지 않았다.
- 약속 2: 수집기 초기 동기화의 원천 10초 최고 속도는 예산의 1.06–1.07배였고, 대사기의 한 바퀴는 예산으로 계산한 최소 시간보다 길었다.
- 약속 3: Governor가 보고한 모드가 DEGRADED인 상황에서도 초기 동기화 읽기 허가가 부여되었고, 타 보유자가 임대를 보유한 동안에는 수집기가 대기 상태를 유지하였다.
- 약속 4: GAP 발생 및 유효 범위를 벗어난 사본 요청에 대해 정해진 거부 코드(`open_gap`, `NOT_YET_RETAINED`, `SNAPSHOT_OLDER_THAN_REQUIRED`)가 명확히 반환되었으며, 수집기 비정상 종료 후에도 데이터 유실 없이 싱크가 원천과 일치하였다.
- 약속 5: 비정상 중단 시 세션과 임대가 신속히 정리되며, 철수 시 어떠한 자원도 남지 않음을 검증하였다.
- 약속 6: 실제 실행 로그 분석을 통해 3개 계정이 허가된 테이블에 대해서만 정해진 문장 형태로 동작함을 검증하였다.
- 약속 7: 예산을 낮출수록 원천 최고 읽기 속도가 낮아졌다. 원천 지연시간 영향은 4단계 대표 시나리오에서 측정한다.

## 4. 원천 작업 목록
- `eidos_capture` (수집기):
  - 연결 9회, 실행 문장 1,522건을 기록하였다.
  - 애플리케이션 명칭은 Debezium (General, Slot Info, Streaming, Validate Connection) 및 JDBC 드라이버로 식별되었다.
  - 복제 명령 문장 형태는 3종(IDENTIFY_SYSTEM, `CREATE_REPLICATION_SLOT` 1회, START_REPLICATION)이다.
  - 읽기 문장 형태는 26종이며, lot, inspection, defect 테이블 스냅샷 SELECT 3종, 카탈로그 및 데이터 타입 조회, WAL 위치 조회가 포함된다.
  - 세션 제어 문장 형태는 6종이며, BEGIN/COMMIT, SET application_name, SHOW wal_level, 스냅샷용 `REPEATABLE READ` 트랜잭션 설정이 수행되었다.
  - 읽기 대상 테이블은 public.lot, public.inspection, public.defect이며, 스냅샷 SELECT 문장은 1,000행 인출(fetch)마다 1회씩 발생하였다.
- `eidos_monitor` (수집 지표):
  - 연결 1회, 실행 문장 1,010건을 기록하였다.
  - 읽기 문장 형태는 2종(WAL 위치 조회, 복제 슬롯 상태 조회)이다.
  - 원천 테이블 읽기는 0건이다.
- `eidos_reconcile` (대사기):
  - 연결 1회, 실행 문장 1,569건을 기록하였다.
  - 읽기 문장 형태 9종, 세션 제어 문장 형태 3종을 실행하였다.
  - 모든 청크는 SET LOCAL statement_timeout이 지정된 `REPEATABLE READ` `READ ONLY` 트랜잭션(총 261회) 내에서 격리되어 실행되었다.
  - 읽기 대상 테이블은 public.lot, public.inspection, public.defect이다.
- 공통 및 카탈로그:
  - 상기 3개 Eidos 계정과 하네스 자체 계정(postgres) 외 다른 계정의 원천 세션은 존재하지 않았다.
  - 원천 롤 구성은 `eidos_capture` (LOGIN REPLICATION, 연결 제한 4), `eidos_monitor` (LOGIN, 연결 제한 2, statement_timeout 2s), `eidos_reconcile` (LOGIN, 연결 제한 1)이며, 수퍼유저 권한을 가진 롤은 없다.
  - `eidos_capture` 계정은 `pg_read_all_stats`의 멤버로 등록되었다.
  - 테이블 권한은 `eidos_capture`에 lot, inspection, defect, mes_audit 테이블의 SELECT 권한이 부여되었고, `eidos_reconcile`에 lot, inspection, defect 테이블의 SELECT 권한이 부여되었다.
  - 퍼블리케이션은 4개 테이블을 포함하는 `eidos_mes_pub` 1개가 등록되었다.
  - 논리적 복제 슬롯은 Eidos가 생성한 1개만 존재하며, 쓰기 문장은 0건이고 Eidos 롤이 소유한 객체는 존재하지 않는다.
  - 데이터베이스 서버 설정은 `wal_level` logical, `max_slot_wal_keep_size` 256 MB, max_replication_slots 10, max_wal_senders 10으로 구성되었다.
  - 접속 제어는 프라이머리와 스탠바이 양측의 `pg_hba.conf`에 3개 계정의 접속 허용 설정이 등록되었다.

## 5. 중단과 철수
- 컴포넌트 강제 종료(자체 자원 정리 절차 없이 비정상 종료되는 상황을 검증):
  - 대사기 강제 종료: 0.21초 만에 원천 세션이 정리되었으며, 원천 읽기 임대는 임대 유효 시간(10초) 이내인 9.99초에 정상 만료되어 해제되었다.
  - 수집기 강제 종료: 0.2초 만에 세션이 정리되었고, 복제 슬롯은 0.22초 만에 비활성 상태로 전환되었다.
  - 제어기 강제 종료: 모니터링 세션이 0.2초 만에 정리되었다.
  - 최종 컴포넌트 종료 후 15초간 관측한 결과, 원천 문장 로그에서 Eidos 계정의 신규 연결과 문장 실행이 0건이었으며 잔여 세션도 존재하지 않았다.
  - 컴포넌트 중단만으로는 복제 슬롯이 자동 삭제되지 않고 비활성 상태로 유지되어 WAL을 계속 보존한다(writer가 정지된 본 시험 환경에서 68,880바이트 보존). 보존량은 `max_slot_wal_keep_size` 한도 내로 제한되며 슬롯의 완전한 정리는 철수 절차를 통해 이루어진다.
- 철수 절차 검증:
  - 기존 체크리스트 9절의 SQL(복제 슬롯 삭제, DROP PUBLICATION, `DROP ROLE eidos_capture`, `DROP ROLE eidos_monitor`)을 트랜잭션 내에서 시험 실행한 결과, 테이블 권한 의존성으로 인해 `role "eidos_capture" cannot be dropped because some objects depend on it` 오류가 발생하며 실패하였다. 또한 `eidos_reconcile` 계정과 `pg_hba.conf` 설정 제거 절차가 누락되어 있었다(시험 후 롤백 처리).
  - 완전한 철수 절차를 적용하여 검증을 성공하였다: 복제 슬롯 삭제, 퍼블리케이션 삭제, 3개 계정에 대한 `DROP OWNED BY` 실행, 3개 계정에 대한 `DROP ROLE` 실행, 프라이머리와 스탠바이 노드의 `pg_hba.conf` 항목 제거 및 reload 완료(총 0.81초 소요).
  - 철수 완료 후 프라이머리와 스탠바이 양측 모두에 Eidos 관련 롤, 복제 슬롯, 퍼블리케이션, 잔여 세션, `pg_hba.conf` 항목이 전혀 남지 않음을 확인하였다. `DROP ROLE` 실행에 따라 `pg_read_all_stats` 멤버십도 함께 정리되었다.
  - 이후 하네스는 `mes_env.py up` 명령을 실행하여 원천 환경을 정상 복원하였다.

## 6. 실행 중 발견하여 고친 것
- `v2_source_budget.py`(2단계): 종료 시 수집기만 정지하고 복제 슬롯을 삭제하지 않아 비활성 슬롯이 남아 있었으며, 본 확인 묶음의 작업 목록 검사에서 발견될 때까지 15.8 MB의 WAL을 보존하고 있었다. 실행 완료 시 복제 슬롯을 명시적으로 삭제하도록 수정하였다.
- 체크리스트 9절 철수 SQL 결함: 테이블 권한 종속성으로 인한 `DROP ROLE` 실패 및 대사기 계정 누락 문제를 해결하기 위해 `DROP OWNED BY`를 추가하고 누락 계정을 포함하는 완전한 절차로 개정하였다.
- `s2_cut.py`: writer 가동 중 최소 3개의 사본을 생성해야 하나, 반복 실행으로 원천 데이터가 증가하여 사본 1개 생성 및 확인에 약 30초가 소요됨에 따라 90초 가동 시 2개만 생성되었다. 확인 묶음은 이 하네스를 writer 가동 시간 150초로 실행한다.
- `s5_recovery.py`: 수집기 강제 종료 직후 약 125만 행에 대한 사본 생성이 싱크에 부하를 주어 수집 지표의 싱크 조회가 시간 초과되고 지표가 지연 상태(`CAPTURE_METRICS_STALE`)로 전환되었다. 이에 제어기가 설계된 대로 소비자 요청을 거부하였으나, 기존 하네스가 이를 영구 실패로 판단하여 중단하던 결함이 있었다. 최대 120초 동안 해당 거부를 재시도하고 시도 횟수를 기록하도록 보완하였다(통과된 실행에서 1회 재시도 후 성공).
- 바이너리 누락 점검: 1회차 복구 검증 시 실행 파일 디렉토리에 `duckdb.exe`가 누락되어 모든 소비자 요청이 실패하였다. 확인 묶음 시작 시 바이너리 파일들의 존재 여부를 선제 점검하여 누락 시 즉시 중단하도록 로직을 보강하였다.

## 7. 변경 파일
- `experiments/vslice/core_check.py`: 확인 묶음 실행 및 종합 보고서 작성
- `experiments/vslice/v2_inventory_withdraw.py`: 작업 목록 추출, 비정상 중단 자원 해제 및 철수 검증
- `experiments/vslice/v2_source_budget.py`: 종료 시 복제 슬롯 정리 로직 추가
- `experiments/vslice/s5_recovery.py`: `CAPTURE_METRICS_STALE` 거부 시 재시도 로직 추가
- `experiments/vslice/results/core-check.json`: 확인 묶음 실행 결과 요약 데이터
- `experiments/vslice/results/core-check-inventory.md`: 자동 생성된 원천 작업 목록 및 카탈로그 명세
- `docs/SOURCE-DBA-CHECKLIST-PG.md`: 9절 수집 해제 절차 및 SQL 개정
- `docs/CORE-CHECK-PG-20261112.md`: 본 핵심 약속 확인 묶음 문서 생성

## 8. 한계와 후속 항목
- 단일 호스트 환경에서 각 부분당 1회 실행된 결과이며, 수치는 해당 환경의 관측치로서 다른 호스트나 현장에 대한 한계값이 아니다.
- 컴포넌트 중단 검증은 강제 종료 상황만을 대상으로 측정하였으며, 컴포넌트 자체의 정상 종료 절차는 별도로 계측하지 않았다(정상 종료 시 즉시 임대를 반환하므로 해제 시간이 더 단축된다).
- 작업 목록의 문장 분류는 정규표현식에 의한 문장 형태 기반이며, 여러 줄에 걸쳐 로깅된 문장은 첫 번째 줄을 기준으로 집계되었다.
- 예산 제어 시 원천 지연시간에 미치는 영향(약속 7)은 4단계 대표 시나리오에서 측정한다.
- 본 확인 묶음은 향후 구현 단계 및 MySQL, SQL Server, Oracle 수집기 구현(7단계) 시 회귀 시험 기준으로 사용된다.
