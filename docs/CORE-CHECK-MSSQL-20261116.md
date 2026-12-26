# 핵심 약속 확인 묶음 — SQL Server (2026-11-16)

## 0. 문서 성격

- 본 문서는 Verdandi 프로젝트의 SQL Server 데이터베이스 엔진에 대한 핵심 약속 확인 묶음(core-promise check set) 수행 기록이다. [관측]
- 본 확인은 `docs/DIRECTION-CORE-CLAIMS-20261112.md`에 정의된 7단계 원천 엔진별 검증 지침 및 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`의 실행 계획에 근거하며, 프로젝트 이슈 대장(issue ledger)의 항목 `I-05`를 이행하기 위해 수행되었다. [결정]
- Verdandi 프로젝트 내 타 관계형 데이터베이스 엔진인 PostgreSQL, MySQL, Oracle에 대해서도 동일한 확인 묶음 체계를 따르는 자매 문서가 존재하며, 본 문서는 SQL Server 2022 환경의 엔진 특성과 고유 제약 조건을 반영한 대응 결과를 기술한다. [관측]
- 본 기록은 2026-11-16 개발자 노트북 환경에서 수행된 별도 등록 없는 약식 단기 확인에 기반한다. [관측]
- 확인 대상 원천 데이터베이스 환경은 Docker 컨테이너 `verdandi-cdc-mssql`로 가동된 SQL Server 2022 (공식 이미지 `mssql/server:2022-latest`, Developer 에디션, vCPU 2개, 메모리 2,560 MB 할당, SQL Server Agent 활성화) 인스턴스이다. [관측]
- 원천 데이터베이스는 `verdandimes`이며, 대상 테이블은 MES 제조 도메인을 모사한 `dbo.lot`, `dbo.inspection`, `dbo.defect`의 보존 싱크(retained sink) 대상 3개 테이블과 확인 보조용 테이블인 `dbo.mes_audit`으로 구성된다. [관측]
- 원천 작업 목록(inventory) 부문 실행 시점을 기준으로 3개 보존 싱크 대상 테이블의 데이터 규모는 약 115만 행이다(writer 동작 전 `dbo.lot` 135,040행, `dbo.inspection` 899,959행, `dbo.defect` 111,657행). [관측]
- 원천 데이터베이스의 변경 데이터 수집(CDC)은 게이팅 역할(gating role)인 `verdandi_cdc_reader`가 지정된 상태로 활성화되었으며, CDC 수집(capture) 작업의 폴링 주기는 1초, 정리(cleanup) 작업의 변경 데이터 유지 보존 시간은 4320분(72시간), 복구 모델은 `SIMPLE`로 구성되었다. [관측]
- 변경 데이터를 수집하는 수집기는 Debezium SQL Server 커넥터 3.7.0.Final 기반의 `verdandi.intake.SqlServerMain`을 사용하였으며, `data.query.mode=function`, `snapshot.isolation.mode=read_committed` 옵션으로 구동되었다. 실험실 컨테이너 내 인증서 미설치로 인해 통신 옵션은 `ssl_mode=disabled`로 설정되었다. [관측]
- 대사기와 제어기 감시 계정(monitor account) 구성요소는 Go 언어로 작성되었으며 원천 통신 드라이버로 `go-mssqldb`를 사용하였다. [관측]
- 확인 묶음 전체 실행은 `python experiments/vslice/core_check.py <out-dir> --bin-dir <dir> --engine mssqlmes` 명령어로 구동되었다. [관측]
- 확인 결과 요약은 `experiments/vslice/results/core-check-mssql.json`에 저장되었고, 자동 생성된 원천 작업 목록 보고서는 `experiments/vslice/results/core-check-inventory-mssql.md`에 보관되었다. [관측]
- 원시 실행 로그와 세부 증거 파일은 `experiments/vslice/evidence/mssql-core-check-20261116/`에 보존되었다. 로컬 파일 경로는 `<repo>`, `<runs>`, `<bin>`, `<home>`으로 정규화 치환되었으며, 대용량 복제 데이터(`.csv`, `.parquet`) 및 Debezium 내부 상태 파일은 저장 공간 절약을 위해 제외되었다. 64자리 16진수 제어기 실행 식별자는 Windows 파일 경로 길이 한계를 고려하여 16자리로 축약 보존되었다. [관측]
- 수집기, 대사기, 감시자가 원천에 영구 객체 쓰기나 미인가 작업을 유발하지 않고 통제된 예산 하에서 정상 동작함을 확인하였다. [관측]

## 1. 요약

- 최종 확인 결과 Verdandi가 규정한 7대 핵심 약속 모두 PASS 판정을 획득하였다. [관측]
- 본 확인 묶음 완결을 위해 전체 점검 실행 2회(`full1`, `full2`)와 부문별 선별 재실행(`full2` 종료 후 `--parts cut,recovery` 1회, `--parts unit` 1회)이 투입되었다. [관측]
- 최종 합격 기록에 반영된 각 부문별 소요 시간은 `unit` 7.2초, `budget` 414.8초, `cut` 860.4초, `recovery` 711.0초, `inventory` 461.3초이다. [관측]
- 확인 수행 과정에서 총 8건의 결함이 발견되어 모두 수정 조치되었다(제6장 참조). 이 중 4건(결함 1, 2, 4, 7)은 Verdandi 코드(수집기 연결 반복 생성, 예산 초과 스냅샷 폭주, cut 검증기의 SQL Server 분기 누락, 제어기 최신성 점검의 LSN 처리)에 해당하며, 나머지 4건은 하네스 결함이었다. [관측]

## 2. 묶음 구성과 SQL Server 대응

- 확인 묶음은 PostgreSQL 원천과 동일한 5개 부문(`unit`, `budget`, `cut`, `recovery`, `inventory`)과 세부 점검 항목 체계를 따르며, `inventory` 부문은 SQL Server 전용 점검 스크립트인 `experiments/vslice/v2_inventory_withdraw_mssql.py`로 분리 수행되었다. [결정]
- SQL Server(`mssqlmes`) 엔진 특성을 수용하기 위해 `core_check.py` 상에서 다음 4개의 점검 항목 별칭(ALIAS)을 매핑하였다: [결정]
  - `snapshot_granted_before_slot` -> `snapshot_granted_before_stream`
  - `stop_collector_slot_inactive_30s` -> `stop_collector_sessions_30s`
  - `inventory_one_slot_by_verdandi` -> `inventory_no_reader_state_by_verdandi`
  - `C1_one_replication_connection` -> `C1_capture_sessions_constant`
- 원천 실행문 로그(statement log) 수집은 SQL Server의 확장 이벤트(Extended Events)를 활용하였다. [결정]
  - 첫 번째 이벤트 세션인 `verdandi_vs`는 Verdandi 계정에 대해 `login`, `logout`, `sql_statement_completed`, `sp_statement_completed` 이벤트를 수집한다. [관측]
  - 두 번째 이벤트 세션인 `verdandi_vs_err`는 심각도(severity) 11 이상의 `error_reported` 이벤트를 수집한다. 이는 SQL Server가 단일 이벤트 세션에 `NO_EVENT_LOSS` 옵션과 `error_reported` 이벤트를 동시에 지정하는 것을 거부하는 제약(Msg 25643)이 존재하기 때문에 세션을 분리한 것이다. [결정]
  - 확장 이벤트의 `login` 이벤트에서 `is_cached` 속성이 true인 경우는 물리적 신규 연결이 아니라 연결 풀 재설정(`sp_reset_connection`)을 의미하므로 신규 연결 건수와 엄격히 분리하여 집계하였다. [결정]
  - 권한 부족 등으로 인해 원천 데이터베이스 엔진에서 거부된 실행문은 `sql_statement_completed` 이벤트가 발생하지 않고 `error_reported` 이벤트로만 기록된다. [관측]
- 원천 활동도 및 활성 세션 추적은 시스템 동적 관리 뷰인 `sys.dm_exec_sessions`를 조회하여 수행하였다. [관측]
- 복제 슬롯(replication slot) 대응: PostgreSQL과 달리 SQL Server CDC는 리더(reader)별 위치 상태 객체를 원천 내부에 보존하지 않는다. 이에 따라 Verdandi에 의한 임의의 리더 상태 객체 미생성 여부와, 소비자(consumer) 수의 증감과 무관하게 수집기의 세션 수가 일정하게 유지되는지를 대체 검증 기준으로 적용하였다. [결정]
- 원천 위치 식별자(Position)는 10바이트 커밋 LSN(Commit Log Sequence Number, 예: `00000102:0001d0b8:0003`)을 사용한다. [관측]
- 제어기 수집 지표(`src/capture_metrics_mssql.go`) 수집은 전용 계정인 `verdandi_monitor`를 통해 수행되며, `cdc.change_tables` 테이블의 `capture_instance` 및 `start_lsn` 컬럼에 대한 `SELECT` 권한만을 사용한다. 제어기는 초당 1회 `SELECT CONVERT(varchar(22), MAX(start_lsn), 1), COUNT(*) FROM cdc.change_tables` 질의를 실행하여 원천 최하위 보존 LSN과 싱크 위치를 비교하고, 이를 바탕으로 `wal_status`를 `reserved` 또는 `lost`로 판정한다. [관측]

## 3. 약속별 결과

| # | 약속 | 판정 | 근거 수치 |
|---|---|---|---|
| 1 | 소비자는 원천에 추가 작업을 유발하지 않는다 | PASS | 소비자 1/3/6개(각 40초) 동작 중 원천 테이블 직접 읽기 0회, 신규 연결 0건, 수집기 세션 3개 불변 유지, 감시 계정 세션 1개 유지. 40초당 실행문 수 `verdandi_capture` 1,717 / 1,632 / 1,648건(CDC 변경 함수 폴링으로 소비자 수와 무관), `verdandi_monitor` 39건 불변. 모든 소비자 정상 종료 및 Python 결과와 일치. |
| 2 | 모든 원천 읽기는 강제되는 예산 하에서 수행된다 | PASS | 무예산 측정(U) 원천 최고치 43,867행/초(10초 최고치). 예산 미지정(N) 시 수집 세션 진입 전 `BUDGET_NOT_SET` 종료 코드 2로 거부. 로컬 10,000행/초(L) 최고치 10,528행/초(1.053배), 제어기 8,000행/초(C) 최고치 8,422행/초(1.053배). 대사기 20,000행/초 예산 승인 하 1,150,302행 전수 통과 144.4초(이론 최저 바닥 57.5초). 단위 시험 통과. |
| 3 | 원천 읽기 허가는 연산 모드와 분리된 계약이다 | PASS | 타 점유자가 리스를 보유한 동안 C가 `SOURCE_READ_BUSY`로 거부되고 28.3초 후 리스 획득. 대기 중 원천 유입 바이트 2,855바이트. 수집기 초기 동기화 시 스트리밍 전 `snapshot_permit_wait` -> `snapshot_permit_granted` 절차 이행. 단위 시험 통과. |
| 4 | 실패는 항상 가시적이다 | PASS | writer 동작 하 수집기 강제 종료 3회(7,501 커밋, 누락 0건), 싱크-원천 일치(1,187,036행; missing 0, differ 0, extra 0; 싱크 트랜잭션 7,501건 = 감사 트랜잭션). 초기 스냅샷 1회(`INITIAL_SNAPSHOT`), 중복 68건 스킵, 추적 61.3초, 초기 동기화 후 테이블 직접 읽기 0건. 작업자 및 제어기 강제 종료 각 1회 발행(제어기 재제출 `IDEMPOTENT`), 13건 발행 고유성 확인. 대사 cut 일치(1,187,036행, 원천 차이 0) 및 재확인 일치. cut 부문: 6개 cut(가동 중 4개) 이력 일치, 반복 요청 시 기등록 cut 반환(0.19초), 3초 writer(151 커밋) 후 CDC 정리로 공백(GAP) 유발, 공백 열림 상태에서 cut 거부(`open_gap`), 재동기화 중 크래시 주입(코드 77) 후 `GAP_RESYNCED` 1회 및 재확인 일치. 오프라인: 보존 초과 요청(`...:0004` > `...:0003`) `NOT_YET_RETAINED` 거부, 과거 스냅샷(`...:0004` < `...:0006`) `SNAPSHOT_OLDER_THAN_REQUIRED` 거부, 예산 내 오프라인 소비자 정상 완료 및 Python 결과 일치. |
| 5 | 중단·철수 시 제한된 시간 안에 원천 작업과 자원을 해제한다 | PASS | 대사기 강제 종료: 종료 반환 후 0.21초의 첫 확인에서 세션 없음, 리스 반환은 세션 확인 후 9.82초(종료 후 10.03초). 수집기 세션: 종료 반환 후 0.22초의 첫 확인에서 없음. 제어기 감시 세션: 닫힘 반환 후 0.21초의 첫 확인에서 없음. 종료 15초 후 Verdandi 이벤트 0건, 세션 0건. 철수: 점유 세션 강제 종료(`KILL` 반환 후 0.22초의 첫 확인에서 세션 없음), 13단계 철수 절차 전원 성공, 잔여 객체 전무, 원상 복구 완료. |
| 6 | 실행 결과로부터 원천 작업 목록을 생성한다 | PASS | 원천 작업 목록 생성 완료. 3개 계정만 사용. 원천 대상 쓰기 실행문 0건. 수집기 및 대사기는 `dbo.lot`, `dbo.inspection`, `dbo.defect`만 읽음. 감시 계정은 테이블을 읽지 않음. Verdandi에 의한 reader 상태 객체 전무, 영구 소유 객체 전무. |
| 7 | 예산을 낮추면 원천 교란이 감소한다 (부분: 원천 읽기 속도만, 지연시간은 단계 4) | PASS | 최고치 순서 U 43,867 > L 10,528 > C 8,422행/초 확인. 원천 지연시간 영향 계측은 단계 4에서 수행 예정. |

- 약속 1 세부 근거:
  - 소비자를 1개, 3개, 6개로 점진적으로 증가시키며 각 40초 동안 가동하였을 때, 수집기가 원천 데이터 테이블(`dbo.lot`, `dbo.inspection`, `dbo.defect`)을 직접 읽는 행위는 0회로 유지되었다. [관측]
  - 이 과정에서 원천에 대한 신규 물리 연결은 0건이었으며, 수집기의 세션 수는 3개, 감시 계정 세션 수는 1개로 변함없이 유지되었다. [관측]
  - 40초 측정 동안 발생한 `verdandi_capture` 계정의 실행문 수는 소비자 수(1, 3, 6개)에 따라 각각 1,717건, 1,632건, 1,648건으로 집계되었다. 이는 CDC 변경 테이블 함수를 주기적으로 폴링하는 작업에서 발생한 것이며 소비자 수에 따라 늘지 않았다. [관측]
  - `verdandi_monitor` 계정의 질의 실행문 역시 40초당 39건으로 일정하게 유지되었다. [관측]
  - 모든 소비자는 오류 없이 정상 종료되었으며 수신 데이터는 Python 참조 검증 결과와 완전히 일치하였다. [관측]
- 약속 2 세부 근거:
  - 예산 제약이 없는 무예산(U) 측정 환경에서 수집기의 10초 원천 읽기 속도 최고치는 43,867행/초에 달하였다. [관측]
  - 반면 예산이 지정되지 않은 무예산(N) 환경에서 실행을 시도할 경우, 수집기는 원천 세션을 맺기 전에 `BUDGET_NOT_SET` 오류와 함께 종료 코드 2를 반환하며 즉시 거부되었다. [관측]
  - 로컬 예산 10,000행/초(L) 적용 시 원천 읽기 최고치는 10,528행/초(예산의 1.053배), 제어기 통제 예산 8,000행/초(C) 적용 시 최고치는 8,422행/초(예산의 1.053배)로 측정되어 허용 오차 범위 내에서 안정적으로 제어되었다. [관측]
  - 최대치인 `43,867`(예산 없음), `10,528`(로컬 `10,000` rows/s), `8,422` rows/s(제어기 `8,000` rows/s)는 계수된 행 수가 아닌 행 환산값으로, 원천 컨테이너에서 가장 전송량이 높았던 `10`초 동안 전송된 바이트를 행당 평균 바이트로 나눈 수치이며 비율 `1.053`은 이로부터 계산되었다. [관측]
  - 대사기는 제어기로부터 20,000행/초의 예산을 승인받은 후 1,150,302행의 원천 데이터를 144.4초 만에 전수 통과하였다. 이는 20,000행/초 예산 하에서의 이론적 최저 한계 시간인 57.5초를 상회하는 정상 제어 상태임을 보여준다. [관측]
  - 관련 단위 시험 항목 역시 모두 통과하였다. [관측]
- 약속 3 세부 근거:
  - 제어기 예산 하에서 수집기(C)가 리스를 요청했을 때, 다른 점유자가 이미 리스를 보유하고 있는 경우 `SOURCE_READ_BUSY` 상태로 즉시 거부되었다. [관측]
  - 수집기는 선행 작업이 완료될 때까지 대기한 후 28.3초 뒤에 리스를 정상 획득하였다. 대기 시간 동안 원천에서 수집기로 유입된 데이터는 2,855바이트(핸드셰이크 및 제어 메타데이터)에 불과하여 원천 부하를 유발하지 않았다. [관측]
  - 수집기의 초기 동기화 과정은 스트리밍 시작 전에 반드시 `snapshot_permit_wait` 상태를 거쳐 제어기의 `snapshot_permit_granted` 승인을 얻은 후에만 스냅샷을 개시하는 계약 분리 규약을 정확히 준수하였다. [관측]
- 약속 4 세부 근거 ("실패는 항상 가시적이다"):
  - writer가 7,501건의 커밋을 수행하는 도중 수집기 프로세스에 대해 3회의 강제 종료(KILL)를 주입하였다. 수집기 재기동 후 보존 싱크와 원천의 최종 행 수는 1,187,036행으로 일치하였으며, 누락(missing) 0건, 불일치(differ) 0건, 초과(extra) 0건으로 데이터 결손이 없음을 확인하였다. [관측]
  - 싱크에 기록된 트랜잭션 수는 7,501건으로 원천의 감사 트랜잭션 수와 정확히 일치하였다. [관측]
  - 초기 스냅샷은 단 1회(`INITIAL_SNAPSHOT`)만 수행되었고, 재기동 복구 과정에서 중복 수신된 68건은 안전하게 건너뛰었으며, 스트리밍 추적 시간(catch-up)은 61.3초를 기록하였다. 초기 동기화 완료 이후 원천 데이터 테이블에 대한 직접 읽기는 0건이었다. [관측]
  - 작업자 프로세스 강제 종료와 제어기 강제 종료 이벤트가 각각 1회씩 정상 발행되었으며, 제어기 재제출 시 멱등성(`IDEMPOTENT`)이 유지되어 총 13건의 발행 이벤트 모두 중복 없이 고유함을 확인하였다. [관측]
  - 대사 cut 결과 역시 1,187,036행 전수 비교에서 원천과의 차이가 0건으로 일치하였고, 재확인에서도 완벽한 일치를 보였다. [관측]
  - cut 부문 검증: 총 6개의 cut(가동 중 4개) 요청 이력이 모두 정확히 일치하였고, 동일 cut에 대한 반복 요청 시 등록된 cut 식별자를 즉시 반환하였다(응답 시간 0.19초). [관측]
  - 3초간 writer 구동(151개 커밋 발생) 후 CDC 정리 작업을 수동 실행하여 max LSN까지의 데이터를 삭제함으로써 인위적인 공백(GAP)을 유발하였다. 공백이 열려 있는 동안 cut 요청은 `open_gap` 상태로 즉시 거부되었다. [관측]
  - 공백 복구를 위한 재동기화 과정 도중 의도적인 비정상 종료(종료 코드 77)를 주입한 후 수집기를 재기동하자, 정상적으로 `GAP_RESYNCED` 이벤트가 1회 발생하며 복구되었고 이후의 재확인에서도 데이터 일치가 확인되었다. [관측]
  - 오프라인 환경 검증: 원천 컨테이너를 정지시켜 `source_ok`를 false로 만들고 `NORMAL` 모드로 구동한 상태에서, 보존 범위를 초과하는 최신 위치에 대한 요청(요구 위치 `00000102:0001d0b8:0004`, 보존 한계 `...:0003`)은 `NOT_YET_RETAINED` 오류로 거부되었다. [관측]
  - 요구 기준보다 오래된 과거 스냅샷에 대한 요청(`00000102:00009b38:0004` < 요구 `00000102:0001c370:0006`)은 `SNAPSHOT_OLDER_THAN_REQUIRED` 오류로 거부되었다. [관측]
  - 예산 한도 내에서 수행된 오프라인 소비자 읽기는 정상적으로 완료되었으며 결과는 Python 검증 결과와 정확히 일치하였다. [관측]
- 약속 5 세부 근거:
  - 대사기 프로세스 강제 종료(KILL) 후 종료 반환 0.21초 뒤의 첫 확인에서 원천 세션은 없었으며, 제어기 상의 점유 리스는 세션 확인 9.82초 후(강제 종료 시점 기준 10.03초 후) 정상 해제되었다. [관측]
  - 수집기 프로세스 강제 종료 후 종료 반환 0.22초 뒤의 첫 확인에서 수집기가 점유하던 원천 세션은 없었다. [관측]
  - 제어기 감시 세션 역시 닫힘 반환 0.21초 뒤의 첫 확인에서 원천에 없었다. [관측]
  - 전체 구성요소 중단 15초 경과 후 원천 확장 이벤트 로그에서 Verdandi 관련 이벤트는 0건이었고 잔여 세션도 0건이었다. [관측]
  - 철수 점검: 인위적으로 점유 중이던 활성 세션에 대해 `KILL`을 수행하자 `KILL` 반환 0.22초 뒤의 첫 확인에서 세션이 없었으며, 이어진 13단계 철수 절차가 모두 성공하여 잔여 객체가 남지 않았음을 확인한 후 환경을 복구하였다. [관측]
- 약속 6 세부 근거:
  - `full2` 실행 결과로부터 원천 작업 목록 보고서가 성공적으로 생성되었다. [관측]
  - Verdandi는 원천에 사전에 합의된 3개의 로그인 계정(`verdandi_capture`, `verdandi_reconcile`, `verdandi_monitor`)만을 사용하였다. [관측]
  - 원천 데이터베이스에 대해 데이터 수정, 삽입, 삭제 등의 영구 쓰기 실행문은 0건이었다. [관측]
  - 수집기와 대사기는 인가된 MES 테이블(`dbo.lot`, `dbo.inspection`, `dbo.defect`)만을 조회하였으며 감시 계정은 데이터 테이블을 일절 조회하지 않았다. [관측]
  - Verdandi에 의해 생성된 reader 상태 객체나 영구 소유 객체는 존재하지 않았다. [관측]
- 약속 7 세부 근거:
  - 원천 읽기 속도 최고치 측정 결과 무예산(U) 43,867행/초 > 로컬 예산(L) 10,528행/초 > 제어기 예산(C) 8,422행/초의 순서가 명확히 성립함을 확인하였다. [관측]
  - 예산 설정값을 낮춤에 따라 원천에서 데이터를 읽어내는 속도가 비례하여 감소함으로써 원천에 가해지는 잠재적 교란을 줄일 수 있음을 확인하였다. [관측]
  - 원천 트랜잭션 지연시간에 미치는 영향은 엔진 계획 단계 4에서 본격 계측될 예정이다. [결정]

## 4. 원천 작업 목록

- 원천 작업 목록은 `full2` 실행의 `inventory` 부문(부여 예산 20,000행/초)에서 자동 추출되었다. [관측]
- 초기 스냅샷 단계는 총 98.2초 동안 수행되었다. 수집기는 기동 직후 `snapshot_permit_wait` 상태로 진입하였으며, 제어기가 기동하는 과정에서 1회의 `snapshot_permit_denied CONTROLLER_STARTING` 응답을 수신하며 대기하였다. 제어기 기동 완료 후 20,000행/초의 예산을 승인받아 스냅샷을 완료하고 리스를 반환하였다. [관측]
- 스냅샷 완료 후 가동된 writer는 1,500건의 커밋을 수행하였으며, 수집기의 스트리밍 추적 시간(catch-up)은 66.3초가 소요되었다. 보존 싱크 행 수는 1,150,302행으로 원천과 일치하였고, 싱크에 기록된 1,500건의 트랜잭션은 원천 감사 트랜잭션과 일치하였다. [관측]
- 계정별 세부 활동 내역:
  - `verdandi_capture`: 물리 신규 연결 6건(단절 6건; 결함 1 수정 전에는 119건이었음), 세션 4개, 실행문 총 30,630건 발생. [관측]
    - 세부 분류: CDC 변경 조회 질의(`cdc`) 6,117건, 메타데이터 및 카탈로그 조회(`read`) 7,752건(CDC 내부 프로시저의 `cdc.lsn_time_mapping` 조회 포함), 세션 제어(`session`) 167건, 임시 테이블 변수 쓰기(`session_temp_write`) 3건, 기타 제어 질의(`other`) 16,591건(프로시저 제어문 및 서버 커서 기반 `FETCH API_CURSOR`). [관측]
    - 거부된 실행문 3건: `DECLARE` / `declare` 키워드 부근 문법 오류 2건, `dbo` 권한이 필요한 `sp_cdc_help_jobs` 실행 거부 1건. [관측]
    - 읽은 MES 원천 테이블: `dbo.defect`, `dbo.inspection`, `dbo.lot` 3개 테이블로 엄격히 한정됨. [관측]
  - `verdandi_reconcile`: 물리 신규 연결 1건, 세션 1개, 실행문 총 1,407건 발생. [관측]
    - 세부 분류: 원천 읽기 질의(`read`) 706건, CDC LSN 조회(`cdc`) 466건, 기타 제어 질의(`other`) 233건, 세션 제어(`session`) 2건. [관측]
    - 읽은 테이블 및 객체: 보존 대상 3개 테이블(`dbo.lot`, `dbo.inspection`, `dbo.defect`), `cdc.lsn_time_mapping`, 시스템 카탈로그 뷰(`sys.columns`, `sys.index_columns`, `sys.indexes`). [관측]
  - `verdandi_monitor`: 물리 신규 연결 1건(단절 1건), 연결 풀 재설정(`sp_reset_connection`)을 수반한 `logout_cached` 352회(`go-mssqldb`가 질의마다 풀 연결을 재설정함; 물리 신규 연결 0건), 실행문 352건(`logout_cached` 352건은 실행문에서 제외). [관측]
    - 실행문은 전적으로 `cdc.change_tables` 컬럼 조회에 한정되며 데이터 테이블 읽기는 0건임. [관측]
- 카탈로그 및 권한 구성 상태:
  - 원천 로그인 계정: `verdandi_capture`, `verdandi_reconcile`, `verdandi_monitor` (이상 `SQL_LOGIN`), 그리고 `verdandi_agent_status_login` (`CERTIFICATE_MAPPED_LOGIN`, 인증서 기반 매핑 로그인, 서버 수준 `CONNECT SQL` 및 `VIEW SERVER STATE` 보유). Verdandi의 3대 일반 로그인은 오직 `CONNECT SQL` 권한만을 보유함. [관측]
  - 데이터베이스 권한:
    - `capture`: 대상 4개 테이블에 대한 `SELECT`, `cdc.change_tables` 및 `cdc.captured_columns`에 대한 `SELECT`, `VIEW DATABASE PERFORMANCE STATE`, `dbo.verdandi_agent_running` 함수에 대한 `EXECUTE`, 데이터베이스 역할 `verdandi_cdc_reader` 구성원. [관측]
    - `reconcile`: 보존 싱크 대상 3개 테이블에 대한 `SELECT`. [관측]
    - `monitor`: `cdc.change_tables`의 `capture_instance` 및 `start_lsn` 두 개 컬럼에 대한 `SELECT` 권한으로 엄격히 한정됨. [관측]
  - 데이터베이스 설정: `is_cdc_enabled = 1`, `recovery_model = SIMPLE`, `agent_function_signed = 1`. [관측]
  - CDC 구성: 게이팅 역할 `verdandi_cdc_reader`가 지정된 4개의 capture 인스턴스 구동, SQL Server Agent의 CDC 수집(`capture`, 폴링 1초) 및 정리(`cleanup`, retention 4320) 작업 구동. [관측]
- `session_temp_write`의 성격과 분류 기준:
  - 수집기가 사용하는 Microsoft JDBC 드라이버(`mssql-jdbc 12.4.2`)의 메타데이터 조회 모듈(`SQLServerDatabaseMetaData`)이 실행 중에 `DECLARE @mssqljdbc_temp_sp_columns_result TABLE(...)` 형태의 인메모리 테이블 변수를 선언하고 질의 결과를 삽입(`INSERT`)하는 동작이 관측되었다. [관측]
  - 이는 해당 세션의 메모리 범위 안에서만 존재하는 일시적 테이블 변수 조작이며, 데이터베이스 카탈로그에 영구 테이블이나 객체를 남기지 않는다. [추론]
  - 따라서 `#` 또는 `@` 문자로 시작하는 객체 조작은 영구 쓰기 문장과 명확히 구분하여 `session_temp_write`라는 별도 항목으로 분류하였다. 이는 Oracle 점검에서 `SYS.LOGMNR_GT_*` 임시 테이블 조작을 별도 분류한 것과 동일한 원칙이다. [결정]

## 5. 중단과 철수

- 프로세스 중단에 따른 자원 회수 시간 계측:
  - 대사기 강제 종료(KILL) 후 종료 반환 0.21초 뒤의 첫 확인에서 원천 세션은 없었으며, 제어기 상의 점유 리스는 세션 확인 9.82초 후(강제 종료 시점 기준 10.03초 후) 정상 해제되었다. [관측]
  - 수집기 강제 종료 후 종료 반환 0.22초 뒤의 첫 확인에서 수집기가 점유하던 원천 세션은 없었다. [관측]
  - 제어기 감시 세션 역시 닫힘 반환 0.21초 뒤의 첫 확인에서 원천에 없었다. [관측]
  - 정지 소요 시간(대사기 세션 종료 `0.21`초, 수집기 `0.22`초, 제어기 모니터 세션 `0.21`초)은 `kill` 명령이 아니라 프로세스 종료(또는 제어기 닫힘)에 대한 하네스의 대기가 반환된 시점부터 계산되었다. 각 수치는 대략 `1`회의 세션 목록 읽기에 해당하며, 프로세스가 종료된 직후 첫 확인 시점에 세션은 이미 사라진 상태였다. 따라서 이 수치들은 서버가 세션을 종료하는 데 걸린 시간이 아니라, 종료 반환 후 `0.21`~`0.22`초의 첫 확인에서 세션이 없었음을 나타낸다. [관측]
  - 대사기의 리스는 `kill` 후 `10.03`초에 해제되었으며, 그중 `9.82`초는 세션 확인 이후의 시간이었다(나머지는 세션 확인에 소요되었다). `kill`된 프로세스는 리스를 반환할 수 없으므로, 해당 리스는 제어기에서 만료될 때 해제된다. [관측]
  - 구성요소 중단 15초 경과 후 확장 이벤트 로그에서 Verdandi 관련 이벤트 발생은 0건이었으며 활성 세션 역시 0건으로 잔여 자원 누수가 없음을 확인하였다. [관측]
- 철수(Withdrawal) 절차 및 미인가 삭제 방어 확인:
  - 계정별로 `sqlcmd` 세션에서 `WAITFOR DELAY '00:10:00'`을 실행하여 세션을 점유한 상태(연결을 놓지 않은 구성요소)를 만든 뒤 철수를 진행하였다. [관측]
  - 세션이 점유된 상태에서 `DROP LOGIN verdandi_monitor`를 호출하자, SQL Server 엔진은 오류 메시지 Msg 15434 ("Could not drop login 'verdandi_monitor' as the user is currently logged in.")를 반환하며 로그인의 삭제를 거부하였다. [관측]
  - 1초 후 확인한 결과 원천 데이터베이스 내에 `verdandi_monitor` 로그인과 세션이 온전히 유지되어 있음을 확인하였다. [관측]
  - 이어서 원천에서 점유 세션 3개(SPID 59, 60, 61)에 대해 `KILL` 명령을 수행하였으며, `KILL` 반환 0.22초 뒤의 첫 확인에서 세션이 없음을 확인하였다. [관측]
  - 철수 확인에서 `0.22`초는 `3`개의 `KILL` 실행문이 반환된 이후부터 계산된 시간이며, 마찬가지로 대략 `1`회의 세션 목록 읽기에 해당한다. [관측]
  - 정식 철수 절차 13단계 수행:
    1. `master`에서 `KILL 59`, `KILL 60`, `KILL 61` (3단계) [관측]
    2. `verdandimes`에서 `DROP USER IF EXISTS` `verdandi_capture`, `verdandi_reconcile`, `verdandi_monitor` (3단계) [관측]
    3. `verdandimes`에서 `DROP FUNCTION IF EXISTS dbo.verdandi_agent_running` [관측]
    4. `verdandimes`에서 `DROP CERTIFICATE verdandi_agent_status_cert` [관측]
    5. `master`에서 `DROP LOGIN` `verdandi_capture`, `verdandi_reconcile`, `verdandi_monitor`, `verdandi_agent_status_login` (4단계) [관측]
    6. `master`에서 `DROP CERTIFICATE verdandi_agent_status_cert` [관측]
  - 철수 후 확인 결과 Verdandi와 관련된 로그인, 데이터베이스 사용자, 활성 세션, 소유 객체, 함수, 인증서가 원천 데이터베이스에 일절 남지 않았음을 확인하였다. [관측]
- CDC 자원의 원천 DBA 관리 위임:
  - 원천 데이터베이스에 생성된 4개의 CDC capture 인스턴스와 SQL Server Agent 작업(`capture`, `cleanup`)은 Verdandi 철수 시 자동으로 삭제하지 않고 원천 DBA의 관리 영역으로 남겨두었다(`withdrawal_cdc_left_to_dba`). 원천에 다른 CDC 소비자가 있을 수 있으므로 해제 여부는 원천 DBA가 판단한다. [결정]
  - 확인 묶음 완료 후 후속 작업을 위해 `experiments/vslice/mes_env_mssql.py accounts` 스크립트를 실행하여 계정 및 권한 구성을 원상태로 복구하였다. [관측]
  - DBA가 수행해야 할 세부 사전 작업 및 영구 정리 절차는 `docs/SOURCE-DBA-CHECKLIST-MSSQL.md`에 명시하였다. [결정]

## 6. 실행 중 발견하여 고친 것

1. 수집기 연결의 빈번한 생성과 단절 (제품 코드 결함)
   - 현상: 최초 원천 작업 목록 점검(`p1`) 실행 중 약 6분간 `verdandi_capture` 계정의 `login` 이벤트가 119회 관측되었다(`is_cached` 속성 false). 대부분 동일한 단일 세션 번호에 대해 발생하였다. 이어진 단기 탐색 `probe3`(40초 구동, writer 활성)에서도 세션 63번에 대해 8회의 `login`/`logout` 쌍이 추가로 포착되었다. [관측]
   - 원인: 수집기 내부에서 스트리밍 진행 중 5초 간격으로 공백(GAP) 여부를 판독하는 로직(`minLsns`, `maxLsn`, `currentLsn`)이 호출될 때마다 매번 새로운 JDBC 물리 연결을 수립하여 질의를 수행하고 즉시 닫았기 때문이다. 이로 인해 5초마다 최대 3회의 신규 로그인이 반복적으로 원천에 유입되었다. [추론]
   - 조치: 수집기 코드 `SqlServerMain.java`에 정적 유지 연결 구조(`SqlServerMain.onHeld`)를 도입하여 단일 연결을 상시 유지하도록 변경하고, 통신 오류 발생 시에만 새 연결로 1회 재시도하도록 보완하였다. 수정 후 `probe4` 탐색 실행 결과 40초 동안 신규 로그인이 0건으로 억제되고 3개의 세션이 안정적으로 유지됨을 확인하였으며, `full2` 실행의 원천 작업 목록에서도 전체 물리 연결 수가 6건으로 급감하였다. [관측]
2. 예산 통제를 벗어난 스냅샷 폭주 (제품 코드 결함)
   - 현상: `full1` 실행의 `budget` 부문에서 로컬 예산 10,000행/초(L) 적용 시 10초 원천 읽기 최고치가 21,071행/초(예산의 2.107배), 제어기 예산 8,000행/초(C) 적용 시 19,225행/초(예산의 2.403배)까지 치솟아 허용 기준을 크게 초과하였다. 반면 파이프라인 후단 처리기(handler)의 소비 속도는 각각 10,008행/초, 8,014행/초로 예산 한도 내에서 정확히 제어되고 있었다. [관측]
   - 원인: Microsoft JDBC 드라이버(`mssql-jdbc`)의 기본 동작 방식인 `selectMethod=direct`가 JDBC 드라이버의 `fetchSize` 설정을 무시하고, SQL Server 인스턴스가 각 대상 테이블의 초기 약 5 MB 분량 행들을 제어 없이 일괄 버퍼링하여 전송했기 때문이다. [추론]
   - 조치: 수집기가 Debezium에 넘기는 드라이버 속성의 기본값을 `driver.selectMethod=cursor`로 전환하여 서버 측 커서를 강제함으로써 원천 데이터베이스가 `fetchSize`에 맞추어 점진적으로 행을 반환하도록 수정하였다(환경변수 `VERDANDI_MSSQL_SELECT_METHOD`를 통해 필요 시 재정의 가능하도록 설계). 수정 후 `budget2` 단독 점검에서 L 1.051배, C 1.054배로 안정화되었고, 최종 `full2` 점검에서도 L 1.053배, C 1.053배로 예산 범위 내로 억제됨을 확인하였다. [관측]
3. 예산 점검 도구의 차단기 종류 지정 오류 (점검 도구 결함)
   - 현상: `budget2` 점검 결과 보고서에서 `C_waited_for_lease` 점검 항목이 false로 기록되었다(실제 대기 시간은 4.2초 발생). [관측]
   - 원인: 2026-11-14부터 스냅샷은 대사기가 가진 리스를 앞질러 받는다(허가 우선순위, permit priority). 예산 점검 스크립트(`v2_source_budget.py`)의 선행 차단기(`blocker`)는 여전히 `kind` `reconcile`로 리스를 요청하였으므로, 수집기의 스냅샷이 이를 앞질러 대기가 짧았다. [추론]
   - 조치: `experiments/vslice/v2_source_budget.py`에서 차단기가 리스를 `kind` `snapshot`으로 요청하도록 변경하여, 수집기의 스냅샷이 다른 스냅샷 보유자를 기다리게 하였다. 조치 후 `full2` 점검에서 수집기가 `SOURCE_READ_BUSY` 상태를 수신하며 28.3초간 정상적으로 대기한 후 리스를 획득함을 확인하였다. 본 수정은 PostgreSQL, MySQL, Oracle과 공유하는 스크립트에 반영되었으나 타 엔진의 기합격 결과를 재실행하지는 않았다. [결정]
4. cut 검증 도구의 SQL Server 연결 분기 누락 (제품 도구 결함)
   - 현상: `full1` 실행 도중 `cut` 및 `recovery` 부문이 `verdandi-cdc verify-cut` 하위 프로세스 호출 단계에서 예외를 던지며 비정상 종료(크래시)되었다. [관측]
   - 원인: `src/cdc/cutverify.go`의 연결 핸들러가 `sqlserver://` 형태의 DSN 형식을 인식하지 못하고 기본 폴백 경로인 PostgreSQL 드라이버(`pgx`, `localhost:5432`)로 연결을 시도하여 연결 실패가 발생하였다. [추론]
   - 조치: DSN 검사 로직에 `isMSSQLDSN` 판별 분기를 신설하고, `mssqlmes` 검증기에서 사용하는 행 판독 메커니즘(`FOR JSON` 문장)을 `cutverify.go` 내부에도 연동하도록 구현을 보완하였다. [결정]
5. 임시 테이블 변수 삽입의 원천 쓰기 오분류 (점검 도구 결함)
   - 현상: `p1` 및 `full1`의 원천 작업 목록 점검에서 `inventory_no_write_statement` 항목이 1건의 쓰기 발생으로 인해 false로 실패 판정되었다. [관측]
   - 원인: `mssql-jdbc 12.4.2` 드라이버가 테이블 메타데이터를 질의하는 과정에서 내부적으로 `DECLARE @mssqljdbc_temp_sp_columns_result TABLE(...)` 변수를 선언하고 `INSERT INTO` 문장을 실행한 것이 원천 데이터 테이블에 대한 영구 쓰기로 집계기에 포착되었다. [추론]
   - 조치: `#` 또는 `@` 문자로 시작하는 객체는 세션 내부의 임시 테이블 또는 테이블 변수이므로, 이를 영구 객체 쓰기와 구분하여 `session_temp_write`라는 별도 항목으로 분류하도록 점검 스크립트의 정규식을 개선하였다(Oracle의 `SYS.LOGMNR_GT_*` 임시 테이블 분류 선례 적용). 아울러 초기 `p1` 점검 스크립트에 포함되어 있던 `inventory_cdc_by_capture_and_monitor_only` 점검은 대사기가 max LSN을 읽는 설계상 정상 행위를 오탐하고 있었으므로 점검 항목에서 영구 제거하였다. [결정]
6. 유휴 원천 조건에서의 공백(GAP) 미발생 (점검 도구 결함)
   - 현상: `full2` 실행의 `cut` 부문에서 중단된 수집기를 재기동했을 때 공백(GAP)이 전혀 인지되지 않아 재동기화 단계로 진입하지 못하고 900초 동안 대기하다가 실패 판정되었다. [관측]
   - 원인: 점검 도구의 `stall_until_lost` 함수가 유휴 상태의 원천 데이터베이스를 대상으로 현재의 max LSN까지 CDC 정리 작업을 실행하였다. 그러나 수집기가 정지하기 직전에 이미 원천의 max LSN까지 모든 변경분을 읽어들인 상태였기 때문에, CDC 정리 작업이 수행되었음에도 불구하고 수집기가 아직 읽지 못한 변경 데이터가 원천에서 삭제되지 않았고, 따라서 재기동된 수집기 입장에서는 정상적으로 공백이 없다고 판단한 것이었다(제품 자체는 지극히 정상적인 판정을 내린 상태였다). [추론]
   - 조치: `experiments/cdc/engine_mssqlmes.py`의 공백 유발 로직을 수정하여, CDC 정리 작업을 호출하기 전에 3초간 writer를 강제 구동하여 원천의 max LSN을 반드시 전진시킨 후 정리 프로시저를 실행하도록 변경하였다. 재실행 결과 writer 151 커밋으로 max LSN이 `0x00000101000121280006`에서 `0x00000101000129E80005`로 전진한 뒤 정리가 수집기가 읽지 않은 변경 행을 제거하여 공백(GAP)이 발생하였고, 이후 수집기가 `GAP_RESYNCED` 이벤트를 정상적으로 발행하며 복구됨을 확인하였다. [관측]
7. 제어기 최신성 점검 파서의 SQL Server LSN 처리 오류 (제품 코드 결함)
   - 현상: `full2` 실행의 `recovery` 부문 오프라인 검증 단계에서 제어기가 HTTP 400 응답과 함께 순수 문자열 형태의 오류 메시지를 반환하여, 구조화된 JSON 객체 응답을 기대하던 시험 도구가 비정상 종료되었다. [관측]
   - 원인: `src/task_service.go` 내부의 `sourcePosition` 파서가 기존 계열(PostgreSQL LSN, MySQL GTID, Oracle SCN)만 다루어, 콜론으로 구분된 10바이트 형태의 SQL Server LSN(예: `00000100:00013388:0006`)을 올바른 위치 식별자로 인식하지 못하고 파싱 오류를 일으켰기 때문이다. [추론]
   - 조치: 10바이트 바이너리 비교를 지원하는 `validPosition` 유효성 검증 함수와 `positionCmp` 대소 비교 함수를 제어기 코드에 구현하고, 단위 시험 `TestPositionCmp`를 추가하여 동등성, 대소 판별, VLF(가상 로그 파일) 경계 횡단, `0x` 16진수 접두어 표현, 64비트 정수 범위를 초과하는 경우, 타 엔진 식별자(PostgreSQL LSN, Oracle SCN, MySQL GTID)와의 이종 체계 거부 등을 폭넓게 검증하였다. 수정 후 재실행 결과 오프라인 요청에 대한 `C2_newer_refused` 및 `C2_older_snapshot_refused` 점검 항목이 모두 정상적으로 합격 판정되었다. [관측]
8. core_check의 결과 파일 누락에 대한 합격 오판 위험 (점검 도구 결함)
   - 현상: 부문 실행 과정에서 치명적 결함으로 인해 `result.json` 파일 자체가 생성되지 않았음에도, 상위 조율기인 `core_check.py`가 이를 합격으로 오인하여 전체 결과를 통과로 처리할 수 있는 취약점이 발견되었다. [관측]
   - 원인: `result.json` 파일의 부재를 명시적인 실패 상태로 간주하지 않고 누락된 키에 대해 기본값을 허용하던 코드 구조 때문이었다. [추론]
   - 조치: `core_check.py`에서 하위 부문의 `result.json` 파일이 존재하지 않는 경우 해당 부문을 실패(`false`)로 기록하도록 수정하였다. [결정]
- 추가 참고사항: 최종 기록으로 보존된 `recovery` 부문의 `result.json` 파일 내부에는 실패(`false`)가 기록되어 있는데, 이는 PostgreSQL 전용 복제 연결 단일성 점검 항목인 `C1_one_replication_connection`(정확히 1개의 연결만을 요구함)이 3개의 세션을 정상적으로 유지하는 SQL Server 수집기에 그대로 적용되었기 때문이다. 해당 파일 내의 다른 15개 점검 항목은 모두 true로 통과하였으며, 상위 확인 묶음 판정에서는 SQL Server용 대체 항목인 `C1_capture_sessions_constant`를 적용하여 7대 약속 전체를 최종 합격 처리하였다. 이후 점검 스크립트 `s5_recovery.py`에 엔진별 분기 적용이 완료되었으나, 부문별 재실행 횟수 상한 원칙을 준수하기 위해 `recovery` 부문을 추가로 재실행하지 않고 본 기록을 그대로 확정하였다. [결정]

## 7. 관측

- 확장 이벤트의 `login` 이벤트에 포함된 `is_cached` 속성은 연결 풀에 의한 재설정(`sp_reset_connection`)과 신규 물리 연결을 명확하게 분리하여 식별할 수 있는 유효한 수단임을 확인하였다. `go-mssqldb` 기반의 제어기 감시자는 초당 약 1회의 풀 연결 재설정 문장을 실행하였으나 물리적 신규 연결은 0건을 유지하였다. [관측]
- 대사기 및 수집기가 대량의 행을 원천에서 읽어들일 때, SQL Server의 자동 통계 생성 및 갱신 기능(`AUTO_CREATE_STATISTICS`, `AUTO_UPDATE_STATISTICS`)이 활성화되어 원천 엔진 내부적으로 `StatMan` 관련 질의가 자동으로 실행되는 현상이 관측되었다. 이는 원천 DB 엔진 자체의 질의 최적화 동작이며 Verdandi 구성요소가 생성한 쓰기 작업이 아님을 확인하였다. [관측]
- Debezium 수집기가 실행하는 `EXEC sys.sp_cdc_help_jobs` 프로시저는 `verdandi_capture` 계정에 `db_owner` 권한이 부여되지 않았기 때문에 실행이 거부되었으나, 수집기는 이 오류에 구애받지 않고 정상적으로 CDC 스트리밍을 지속하였다. [관측]
- 드라이버 옵션 `selectMethod=cursor` 적용 후 확장 이벤트 오류 로그에 "Incorrect syntax near the keyword 'DECLARE'" 및 "'declare'" 오류 2건이 거부된 질의로 기록되었다. 이 오류는 `direct` 방식을 사용하던 `p1` 및 `full1` 실행에서는 관측되지 않았던 현상이다. 해당 `DECLARE` 문맥은 `mssql-jdbc 12.4.2`의 메타데이터 조회 클래스 내부에 실재하지만, 오류는 커서 모드를 켠 상태에서 관측되었을 뿐 거부된 문장과 실행 경로는 특정되지 않았다 [근거 필요]. 그러나 수집기는 정상적으로 스트리밍을 완결하였으며 보존 싱크와 원천의 데이터 일치성이 완벽히 유지되었다. 아울러 `recovery` 부문의 프로세스 강제 종료 단계에서는 3회의 종료 및 재시작 동안 `verdandi_capture` 계정에서 18건의 연결과 6건의 오류가 기록되었다. [관측]
- 명령행 도구인 `sqlcmd`는 `nvarchar(max)` 컬럼을 출력할 때 256자에서 잘라내는 특성이 있으며, `LEFT()` 함수를 적용해도 반환 타입이 max로 유지되므로, 실행문 로그를 추출할 때는 `CONVERT(nvarchar(3500), ...)` 변환을 명시적으로 적용하였다. 또한 카탈로그 테이블 간의 조인 질의 시 대상 데이터베이스의 데이터 정렬 방식(`Latin1_General_100_BIN2_UTF8`)과 시스템 데이터베이스의 기본 정렬 방식 간의 불일치로 인한 오류(Msg 451)를 방지하기 위해 모든 조인 질의에 `COLLATE DATABASE_DEFAULT`를 명시하였다. [결정]
- 대사기가 원천의 현재 최상위 LSN을 확인하기 위해 `sys.fn_cdc_get_max_lsn` 및 `cdc.lsn_time_mapping` 테이블을 조회하는 것은 `public` 역할에 부여된 표준 권한을 사용하는 설계상의 정상 동작임을 확인하였다. [관측]

## 8. 변경 파일

- `src/intake-pg/src/main/java/verdandi/intake/SqlServerMain.java`: 정적 유지 연결(`onHeld`) 도입 및 기본 `selectMethod=cursor` 전환.
- `src/cdc/cutverify.go`: SQL Server DSN(`isMSSQLDSN`) 인식 및 `FOR JSON` 기반 판독 분기 추가.
- `src/task_service.go`: SQL Server LSN 처리를 위한 `validPosition` 및 바이트 비교 `positionCmp` 구현.
- `src/capture_metrics_mssql_test.go`: LSN 대소 및 유효성 비교 단위 시험 `TestPositionCmp` 추가.
- `src/capture_metrics.go`: `sqlserver://` 원천에 대해 SQL Server 지표 수집 루프로 분기(`source_engine: mssql`).
- `src/capture_metrics_mssql.go`: SQL Server용 제어기 capture 지표 수집 루프 `captureLoopMSSQL` 및 `mssqlLSN` 구현.
- `src/go.mod`: `go-mssqldb`, `mysql`, `go-ora` 모듈을 직접 의존성으로 정리.
- `src/go.sum`: 의존성 체크섬 갱신.
- `experiments/vslice/vslice.py`: SQL Server용 확장 이벤트 문장 로그 파서 `MSSQLSourceLog`, 세션 및 LSN 대기 보조 함수 추가.
- `experiments/vslice/v2_inventory_withdraw_mssql.py`: SQL Server 전용 원천 작업 목록 추출 및 철수 점검 스크립트 신규 작성.
- `experiments/vslice/probe_mssql_connections.py`: 수집기 연결 안정성 점검용 탐색 도구 신규 작성.
- `experiments/vslice/core_check.py`: `--engine mssqlmes` 옵션, 별칭 매핑, 단위 시험 필터 및 `result.json` 부재 시 실패 처리 보완.
- `experiments/vslice/s5_recovery.py`: 엔진별 복제 연결 확인 분기(`C1_capture_sessions_constant`) 추가.
- `experiments/vslice/s2_cut.py`: `mssqlmes` 환경에서 재동기화 후 writer 기동 로직 추가.
- `experiments/vslice/v2_source_budget.py`: SQL Server 질의 분기 및 리스 차단기 `kind=snapshot` 변경.
- `experiments/vslice/mes_env_mssql.py`: 감시 계정에 대한 `cdc.change_tables` 컬럼 권한 부여 추가.
- `experiments/cdc/engine_mssqlmes.py`: CDC 정리 전 공백 유발을 위한 3초 writer 기동 추가.
- `experiments/vslice/results/core-check-mssql.json`: 확인 묶음 실행 결과 요약.
- `experiments/vslice/results/core-check-inventory-mssql.md`: 생성된 원천 작업 목록 보고서.
- `docs/SOURCE-DBA-CHECKLIST-MSSQL.md`: SQL Server DBA 사전 작업 및 철수 절차 안내서 신규 작성.
- `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`: 6단계 확인 결과 반영.

## 9. 한계와 후속 항목

- 본 점검은 개발용 노트북의 단일 Docker 컨테이너 환경에서 부문당 1회의 합격 기록을 채택한 약식 단기 확인이다. 원천 트랜잭션 지연시간에 미치는 구체적 영향 평가는 계획서의 단계 4에서 본격 수행할 예정이다. [결정]
- 보안 통신: 본 점검 환경에서는 컨테이너 내 인증서 부재로 인해 `ssl_mode=disabled` 및 Go 구성요소 `encrypt=disable` 조건에서 실행되었다. 운영 수준의 공인 인증서를 적용한 `verify_identity` 보안 통신 검증은 엔진 계획 단계 4의 후속 과제로 추진한다. [결정]
- 로그인 계정별 동시 세션 수 상한: SQL Server 인스턴스 차원에서 계정별 세션 수에 대한 엄격한 제한 정책을 강제하거나 검증하지 않았으며, 본 확인에서는 실측된 세션 수(수집기 3개, 감시 계정 1개, 대사기 1개)가 안정적으로 유지됨만을 확인하였다. [관측]
- 확장 이벤트의 원천 부하: 실행문 로그 수집을 위해 가동한 Extended Events 세션(`verdandi_vs`, `verdandi_vs_err`)이 원천 데이터베이스의 CPU 및 I/O에 미친 영향도는 별도로 분리 측정하지 않았다(확인 점검 동안에만 한시적으로 활성화됨). [관측]
- 공용 점검 하네스 변경의 타 엔진 미반영: 예산 점검 스크립트의 차단기 종류 변경(`kind=snapshot`)과 복구 시험의 엔진별 C1 분기는 기존에 이미 통과한 PostgreSQL, MySQL, Oracle 환경에 역적용하여 재확인하지 않았다. [결정]
- `selectMethod=cursor` 환경에서의 `DECLARE` 오류: 커서 모드를 켠 상태에서 거부된 2건의 `DECLARE` 문장의 정확한 원문과 실행 경로는 규명되지 않았으며, 추후 드라이버 추적 로그를 통한 분석을 후속 과제로 남긴다. [근거 필요]
- 제어기 신선도 점검이 이번에 처음 SQL Server LSN을 비교하게 되면서(이전에는 HTTP 400), SQL Server에서 `positionCmp`의 비교 기준인 `source_lsn`은 마지막으로 통과한 GAP 확인 위치를 따르므로 cut의 실제 `position`보다 GAP 점검 1회(5초)와 재개 텍스트 갱신 1회(최대 10초)만큼 뒤처질 수 있다. 따라서 cut이 변경 사항을 포함하고 있더라도 `MinSourceLSN` 요구 위치가 `source_lsn`과 실제 `position` 사이에 있으면 `SNAPSHOT_OLDER_THAN_REQUIRED` 또는 `NOT_YET_RETAINED`로 요청이 거부된다. [추론]
- 자체 GAP 확인(`onHeld`)을 위한 수집기의 보유 연결에는 실행문 또는 네트워크 시간 제한이 설정되어 있지 않아, 스톨된 보유 읽기가 해당 확인을 지연시킬 수 있으나 이번 확인에서는 관측되지 않았다. [추론]
- `driver.selectMethod=cursor`는 스냅샷뿐만 아니라 수집기 연결에서 커서를 쓸 수 있는 실행문 전반(스트리밍·메타데이터 조회 포함)에 적용되며, 거부된 `2`개의 `DECLARE` 실행문은 해당 모드를 켠 상태에서 관측되었다(발생 경로는 미확인). 하네스의 `stall_until_lost`는 `60`초 대기 후에도 계속 진행되며, 최대 LSN의 모든 상승을 writer의 변경 사항이 반영된 것으로 수용한다. [추론]
- 측정 이후 제어기의 SQL Server capture 지표는 수집기의 `capture` 인스턴스(`VERDANDI_CAPTURE_INSTANCES`, 하나라도 누락되면 `missing`으로 표시)만을 집계하도록 변경되었다. 측정된 원천은 정확히 수집기의 `4`개 `capture` 인스턴스를 보유하고 있었으므로 결과 판독값은 동일하며, 부문별 재실행 제한에 따라 범위 한정 읽기를 재실행하지는 않았다. [추론]
- 고가용성 및 복구 모델 확장: Always On 가용성 그룹의 보조 복제본 연동, 트랜잭션 로그 백업을 수반하는 FULL 복구 모델 환경, 그리고 본 확인 묶음의 범위를 넘어서는 대사기 R1-R8 전체 규칙의 SQL Server 확장은 본 문서의 범위 밖이며 향후 단계에서 지속 검증한다. [결정]

## 10. 실행 이력과 근거

| run | 부문 | 결과 |
|---|---|---|
| `mssql-cc-p1` | `inventory` | 실패: `inventory_no_write_statement`, `inventory_cdc_by_capture_and_monitor_only` 실패(결함 5), 119회 로그인 폭주(결함 1) |
| `mssql-conn-probe1` | probe | 수집기 스트리밍 전 조기 샘플링으로 유효 데이터 미확보 (단일 세션, 3-4문장 관측) |
| `mssql-conn-probe2` | probe | 수집기 스트리밍 전 조기 샘플링으로 유효 데이터 미확보 (새 실행 디렉터리에서 스트리밍 대기하도록 탐색 도구 보완) |
| `mssql-conn-probe3` | probe | 연결 누수 수정 전, 40초 동안 8회의 `login`/`logout` 쌍 관측 (세션 63번) |
| `mssql-conn-probe4` | probe | 정적 유지 연결 적용 후, 40초 동안 신규 로그인 0건 및 3개 세션 불변 관측 |
| `mssql-cc-full1` | 전체 (`unit`, `budget`, `cut`, `recovery`, `inventory`) | 실패: `unit` PASS, `budget` 실패(스냅샷 폭주, 결함 2), `cut` 및 `recovery` 크래시(결함 4), `inventory` 실패(테이블 변수 쓰기 오분류, 결함 5) |
| `mssql-cc-budget2` | `budget` | 실패: L 1.051배, C 1.054배 달성, `C_waited_for_lease` 실패(차단기 종류 불일치, 결함 3) |
| `mssql-cc-full2` | 전체 (`unit`, `budget`, `cut`, `recovery`, `inventory`) | 부분 성공 (`mssql-cc-full2-attempt1` 보존): `unit`, `budget`, `inventory` PASS, `cut` 실패(유휴 공백 미발생, 결함 6), `recovery` 크래시(LSN 파싱 오류, 결함 7) |
| `mssql-cc-full2` (재실행 1) | `cut`, `recovery` (`--parts cut,recovery`) | 성공: `cut` 860.4초 PASS, `recovery` 711.0초(16개 점검 중 15개 참, 6절 추가 참고사항); 7대 핵심 약속 전원 PASS 확정 |
| `mssql-cc-full2` (재실행 2) | `unit` (`--parts unit`) | 성공: `TestPositionCmp` 반영 단위 시험 7.2초 PASS |

- 실행 근거 디렉터리 구조 (`experiments/vslice/evidence/mssql-core-check-20261116/`):
  - `runs/`: 부문별 세부 실행 산출물, 측정 지표 및 이벤트 로그 (원천 파일 경로는 `<repo>`, `<runs>`, `<bin>`, `<home>`으로 마스킹됨). [관측]
  - `runs/outs/`: 부문별 표준 출력 및 콘솔 출력 기록. [관측]
  - `README.md`: 근거 디렉터리 구조 및 각 실행 실행문 요약 설명서. [관측]
  - `MANIFEST.json`: 보존된 증거 아티팩트의 해시 및 체크섬 목록. [관측]
- 외부 리뷰 `1` 이후 신규 실행 없이 저장된 `full2` 기록으로부터 `scripts/recount.py`(출력 `observations/recount.json`)를 통해 `2`개 수치가 재집계되었다. (1) 풀링된 연결 리셋 중 로그아웃 부분인 `logout_cached`가 실행문으로 집계되었으나 이제 별도로 집계되어(`pooled_logouts`), 원천 작업 목록에서 `verdandi_monitor`의 실행문은 `704`개가 아닌 `352`개, 소비자 측정 시간대에서는 `40`초당 `78`개가 아닌 `39`개, `verdandi_reconcile`은 `1,408`개가 아닌 `1,407`개가 되었다. (2) 대사기의 행 수가 writer 이전에 측정되었으나 대사기가 읽은 행 수는 `1,150,302`개(writer 이후의 확인 계수)이므로 `20,000` rows/s에서의 하한값은 `57.3`초가 아닌 `57.5`초이며, `144.4`초의 통과 시간은 그대로 유지된다. 현재 하네스 코드는 두 수치를 모두 이 방식으로 집계한다. [결정]
