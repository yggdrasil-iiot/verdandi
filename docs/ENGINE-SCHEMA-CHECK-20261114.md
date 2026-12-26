# Oracle·MySQL 주기 스키마 점검과 fence (2026-11-14)

## 0. 문서 성격
- PR1 #44 `docs/RESYNC-LIFECYCLE-20261113.md`, PR2 #45 `docs/ENGINE-SCHEMA-APPROVE-20261113.md`, PR3 #46 `docs/ORACLE-APPROVAL-APPLY-20261113.md`, PR4 #48 `docs/MYSQL-RESYNC-APPROVAL-20261114.md`에 이은 계획의 PR5로서, Oracle과 MySQL 원천에 대한 주기적 스키마 점검 및 fence 동작 구현과 확인 결과를 기록한 문서이다.
- 분류: 등록 외 단기 확인
- 일자: 2026-11-14
- 환경: MySQL (`verdandi-cdc-mysql`), Oracle (`verdandi-prot-oracle`, `FREEPDB1`)
- 실행 명령: `python experiments/vslice/v1_schema_engines.py <out> D:/vs/obin --engine oracle|mysql`
- 원시 데이터: MySQL `D:/Eidos-Reference-Archive/working/runtime/vslice/schema-engines-mysql-1/`, Oracle 실행 1 `D:/Eidos-Reference-Archive/working/runtime/vslice/schema-engines-oracle-1/`, Oracle 실행 2 `D:/Eidos-Reference-Archive/working/runtime/vslice/schema-engines-oracle-2/`
- 요약 파일: `experiments/vslice/results/v1-schema-mysql.json`, `experiments/vslice/results/v1-schema-oracle.json`
- 잠금 및 바이너리: 공유 측정 잠금 `D:/vs/measure.lock`, 바이너리 경로 `D:/vs/obin`

## 1. 요약
- PostgreSQL 전용이던 주기 스키마 점검(`schemaChecker`, `sample`, `record`)을 Oracle과 MySQL 수집 루프(`captureLoopOracle`, `captureLoopMySQL`)로 확장했다.
- 제어기의 기존 단일 감시 연결(`verdandi_monitor`)을 유지하고 수집 계정의 4개 세션을 사용하지 않으며, 승인된 각 테이블에 `REFERENCES` 권한을 부여하여 딕셔너리 카탈로그를 조회하도록 구성했다.
- 수집 계정의 가용 범위(`unapproved_readable`)는 주기 점검 시 측정하지 않고(`reach=false`) 승인 시점에만 측정하여 PostgreSQL 처리 방식과 일치시켰다.
- 감시 계정에서 테이블이 조회되지 않으면 `table_missing`으로 판정하고 상세 내역에 `"not visible to the monitoring account: dropped, or its REFERENCES grant not given"`을 기록하며 fail-closed 원칙에 따라 fence를 적용한다. 승인된 모든 테이블이 미조회되면 `schema_check_none_visible` 이벤트를 발행한다.
- fence는 원천 권한 재부여만으로는 해제되지 않으며 동일 스키마 재승인을 거쳐 명시적으로 해제된다.
- 감시 연결 DSN(`VERDANDI_CAPTURE_SOURCE`)의 엔진과 승인의 엔진을 비교하여 타 엔진 승인은 점검 오류로 처리한다.
- 신규 하네스(`v1_schema_engines.py`) 확인 결과 MySQL 16개, Oracle 17개 확인 항목이 모두 통과했다.

## 2. 변경 전
- `src/schema_check.go`의 주기 스키마 점검(`schemaChecker`, `sample`, `record`)은 PostgreSQL에서만 실행되었다.
- 매 `VERDANDI_SCHEMA_EVERY`번째 수집 표본마다(기본값 60, 약 1분 간격) 제어기의 감시 연결(`verdandi_monitor`, 테이블 권한 없음)을 통해 승인된 테이블 카탈로그 행을 읽고, 싱크 행의 JSON 키를 읽어 최신 승인과 비교(`control.CompareSchema`, `control.SinkKeyDrift`)한 뒤 `schema_observations`에 기록하고 변동이 발생한 테이블을 `schema_fences`에 fence했다. `cut`은 fence된 테이블의 신규 복사를 거부하며, `schema-approve`가 새 승인 버전을 기록할 때 모든 fence가 해제되었다.
- Oracle 및 MySQL 수집 루프(`captureLoopOracle`, `captureLoopMySQL`)는 스키마 점검을 호출하지 않았다.
- 감시 계정은 승인된 테이블을 전혀 볼 수 없었다. MySQL `verdandi_monitor`는 아무런 권한이 없었고, Oracle `verdandi_monitor`는 `CREATE SESSION`과 `V_$DATABASE`, `V_$LOG`, `V_$ARCHIVED_LOG`에 대한 `SELECT` 권한만을 보유했다.

## 3. 설계
- 외부 검토자인 검토자 B 및 검토자 A와의 3회 의견 교환을 거쳐 설계를 확정했다. (검토자 A는 처음에 별도 DSN을 통한 수집 계정 실행을 제안했으나, 논의 끝에 감시 계정 기반 설계에 동의했다.)
- 감시 계정과 `REFERENCES` 권한:
  - 점검은 PostgreSQL의 규칙을 유지하여 수집 루프의 기존 단일 감시 연결에서 감시 계정으로 실행된다. 제어기는 테이블 행을 읽을 수 있는 자격증명을 보유하지 않으며, 수집 계정의 4개 세션을 일절 사용하지 않는다.
  - 감시 계정에는 승인된 각 테이블에 대해 테이블별 `REFERENCES` 권한을 부여한다 (MySQL: `GRANT REFERENCES ON verdandimes.lot TO 'verdandi_monitor'@...;`, Oracle: `GRANT REFERENCES ON VERDANDIMES.LOT TO verdandi_monitor`).
  - 임의의 테이블 권한이 있으면 MySQL은 `information_schema`, Oracle은 `ALL_OBJECTS`, `ALL_TAB_COLUMNS`, `ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS`, `ALL_LOG_GROUPS`에서 테이블 행이 노출되므로 `schema-approve`와 동일한 관측 문장을 변경 없이 사용할 수 있다.
  - `REFERENCES` 권한은 `SELECT`를 허용하지 않으며, 계정에 `CREATE` 권한이 없으므로 외래 키를 생성할 수도 없다.
  - 주의점으로 Oracle의 `ALL_TAB_COLUMNS`는 열 통계(`LOW_VALUE`, `HIGH_VALUE`)도 노출하므로 감시 계정이 데이터 유래 값을 담은 딕셔너리 행을 읽게 된다. 단, 테이블 행 자체는 읽지 않는다.
- 주기 점검 시 도달 범위 미측정:
  - 관측 함수(`src/schema_observe_engines.go`의 `observeSchemaOracle`, `observeSchemaMySQL`)는 `reach` 플래그를 인자로 받는다.
  - `schema-approve`는 `true`를 전달하여 수집 계정이 읽을 수 있는 다른 테이블 수(`unapproved_readable`)를 집계한다.
  - 주기 점검은 `false`를 전달하여 `unapproved_readable`을 `nil`로 유지하고 `CompareSchema`에서 이를 비교하지 않는다. 따라서 수집 계정의 권한 범위가 사후에 넓어지더라도(DBA가 수집 계정에 다른 테이블 `SELECT` 권한을 추가 부여) 주기 점검에서는 감지되지 않으며 다음 `schema-approve` 실행 시 다시 측정된다. 이는 `unapproved_readable`을 포함하지 않는 PostgreSQL 동작과 일치한다.
- 보이지 않는 테이블의 fence:
  - 감시 계정이 조회할 수 없는 테이블은 `table_missing`으로 읽히고 fence 처리된다.
  - SQL 문장만으로는 테이블이 삭제된 것인지, `REFERENCES` 권한이 미부여되거나 취소된 것인지 구분할 수 없으므로 Oracle과 MySQL에서는 상세 내역에 `"not visible to the monitoring account: dropped, or its REFERENCES grant not given"`으로 두 사유를 모두 명시한다.
  - 승인된 테이블이 하나도 보이지 않는 경우에도 동일하게 모든 승인 테이블을 fence하며(fail-closed), 제어기는 `schema_check_none_visible` 이벤트를 1회 발행한다(`engine`, `tables`, `fenced`, `detail` 포함).
  - 질의 및 연결 실패는 점검 오류(`schema_check_error`)로 남아 다음 점검에서 재시도되며 기존 불일치 및 fence 상태는 그대로 유지된다.
- 승인 시까지 fence 유지:
  - 누락되거나 취소된 `REFERENCES` 권한으로 fence 처리된 테이블은 권한을 복구하더라도 `schema-approve`가 다시 실행될 때까지 `cut` 거부가 지속된다. 변경 없는 동일 스키마를 재승인하면 fence가 해제된다.
  - 따라서 DBA는 Oracle 또는 MySQL 제어기에 `VERDANDI_SCHEMA_CATALOG`를 설정하기 전에 `REFERENCES` 권한을 먼저 부여해야 하며, 신규 승인 테이블마다 수집 계정의 `SELECT` 권한 부여와 동일한 단계에서 `REFERENCES` 권한을 부여해야 한다.
- 엔진 비교 확인:
  - 점검 시 승인의 엔진과 감시 연결 DSN(`VERDANDI_CAPTURE_SOURCE`)의 엔진을 비교한다. 다른 엔진의 승인은 점검 오류로 보고하고 비교를 수행하지 않는다.
  - 단, 감시 대상 노드가 승인 대상 노드의 standby 노드 또는 복제 노드일 수 있으므로 원천 주소는 비교하지 않는다.

## 4. 코드 변경
1. `src/schema_check.go`: `schemaObserver` 클로저 타입을 정의했다. `sample(n, observe, sink)`가 `pgx` 연결 대신 수집 루프의 관측 함수를 전달받도록 수정했다. `newSchemaChecker(c, source)`가 감시 DSN을 전달받아 엔진을 기록하도록 변경했다(이벤트 `schema_check_started`에 `engine` 추가). 엔진 비교 확인 로직을 추가했다. `sourceDrift`에서 Oracle 및 MySQL의 `table_missing` 발생 시 미노출 상세 내역을 추가하도록 했다. `schema_check_none_visible` 이벤트를 추가했다. `schema-approve`는 `reach=true`를 전달하도록 했다.
2. `src/schema_observe_engines.go`: `reach` 플래그를 추가하고 주기적 사용 및 `REFERENCES` 권한에 대한 주석을 추가했다.
3. `src/capture_metrics.go`, `src/capture_metrics_oracle.go`, `src/capture_metrics_mysql.go`: 세 수집 루프 모두 자체 단일 감시 연결을 기반으로 관측 함수를 생성하고(오류 발생 시 해당 연결을 해제), 매 표본마다 `schema.sample`을 호출하도록 수정했다. `captureLoopOracle`과 `captureLoopMySQL`이 `schemaChecker`를 매개변수로 수신하도록 변경했다.
4. `src/schema_check_test.go`: `TestSourceDriftPeriodic`(`unapproved_readable` 2를 가진 MySQL 승인과 이를 포함하지 않은 관측 결과: 누락된 테이블만 상세 내역과 함께 변동 감지, 전체 미노출 시 승인된 모든 테이블 fence, PostgreSQL은 빈 상세 내역 유지) 및 `TestSampleRefusesOtherEngine` 시험을 추가했다.
5. `experiments/vslice/mes_env_mysql.py`, `experiments/vslice/mes_env_oracle.py`: `verdandi_monitor` 계정에 보존(승인) 테이블 3개인 `lot`, `inspection`, `defect`에 대한 `REFERENCES` 권한을 부여하도록 수정하고 docstring을 갱신했다.
6. `experiments/vslice/v1_schema_engines.py`: PostgreSQL 하네스 `v1_schema.py`에 대응하는 신규 하네스(`--engine oracle|mysql`)를 추가했다.
7. `docs/SOURCE-DBA-CHECKLIST-MYSQL.md`, `docs/SOURCE-DBA-CHECKLIST-ORACLE.md`: `verdandi_monitor`에 대한 `REFERENCES` 권한 부여 절차를 추가했다.

## 5. 단위 시험
- `go build ./...` 및 `go test ./...` 명령이 정상 통과했다.

## 6. 확인 실행
- 시험 하네스(`experiments/vslice/v1_schema_engines.py`)를 통해 등록 외 단기 확인을 수행했다. `VERDANDI_SCHEMA_EVERY=10`으로 설정하여 10초마다 1회 스키마를 점검했다. 수집기는 `columns=*` 조건으로 스트리밍을 진행했고, 제어기 수집 지표는 `VERDANDI_SCHEMA_CATALOG` 환경변수를 설정하고 `verdandi_monitor` 계정으로 실행되었으며, 승인은 수집 계정 권한의 `schema-approve`로 수행했다.
- 승인 대상 테이블 범위: `lot`, `inspection`, `defect` 및 스키마 소유자가 생성한 probe 테이블인 `verdandi_probe_v1`(Oracle은 `VERDANDIMES.VERDANDI_PROBE_V1`)이다. probe 테이블에는 `verdandi_monitor`에 `REFERENCES`, 수집 계정에 `SELECT` 권한을 부여했다(수집기가 수집하지는 않음).
- 확인 단계별 결과:

| 단계 | 내용 | MySQL | Oracle |
| :--- | :--- | :--- | :--- |
| baseline | `REFERENCES` 권한만으로 변동 및 오류 없음(Oracle의 supplemental log group 및 primary key 포함 모든 관측 필드가 수집 계정 승인과 일치), `cut` 정상 제공 | 통과 | 통과 |
| column_added | probe 테이블 열 추가 감지, probe fence 및 신규 승인으로 해제 | 통과 | 통과 |
| column_type | probe 테이블 열 유형 변경 감지, probe fence 및 신규 승인으로 해제 | 통과 | 통과 |
| column_not_null | probe 테이블 NOT NULL 제약 변경 감지, probe fence 및 신규 승인으로 해제 | 통과 | 통과 |
| column_removed | probe 테이블 열 제거 감지, probe fence 및 신규 승인으로 해제 | 통과 | 통과 |
| primary_key | probe 테이블 기본 키 변경 감지, probe fence 및 신규 승인으로 해제 | 통과 | 통과 |
| replica_identity | probe 테이블의 supplemental log group 삭제 감지, probe fence 및 신규 승인으로 해제 | - | 통과 |
| recreated | probe 테이블 삭제 후 권한 없이 재생성 시 상세 내역과 함께 `table_missing` 감지, `REFERENCES` 재부여 시 `table_recreated`(신규 `OBJECT_ID`) 감지, 승인으로 해제 | - | 통과 |
| grant_revoked | `lot`의 `REFERENCES` 권한 취소 시 상세 내역과 함께 fence, `cut` 거부(종료 코드 3, 사유 `schema_drift`, 대상 `[lot]`), 권한 재부여 시에도 fence 유지, 무변경 재승인으로 fence 해제(`fences_lifted 1`) 및 `cut` 제공 | 통과 | 통과 |
| none_visible | 모든 `REFERENCES` 권한 취소 시 승인 테이블 4개 모두 fence, `schema_check_none_visible` 이벤트 발행, 권한 복구 및 재승인(`fences_lifted 4`)으로 해제 | 통과 | 통과 |
| reach_not_compared | 수집 계정에 다른 테이블 조회 권한 추가 부여 시 2회 점검 동안 변동 및 오류 없음, 카탈로그에 미승인 테이블 이름 미저장 | 통과 | 통과 |
| monitor SELECT | 제어기 정지 후 `verdandi_monitor`의 `lot` 대상 `SELECT` 거부 확인 (MySQL: `ERROR 1142 SELECT command denied`, Oracle 26ai: `ORA-41900 missing READ privilege`) | 통과 | 통과 |

- 전 확인 과정 동안 `schema_check_error` 미발생, `CAPTURE_METRICS_STALE` 미발생, 수집 지표 내 원천 오류 미발생, 잔여 fence 없음, 카탈로그 내 미승인 테이블 이름 저장 없음을 확인했다.
- 실행 결과 상세:
  - MySQL (`verdandi-cdc-mysql`): 16개 점검 항목 중 16개 통과. 초기 동기화 68.0초, 문장 실행 후 각 변경 사항 9.9초 이내 감지(주기 간격 10초), 권한 취소 9.8초 이내 감지, `none_visible` 9.9초 이내 감지. 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/schema-engines-mysql-1/`, 요약 파일: `experiments/vslice/results/v1-schema-mysql.json`.
  - Oracle (`verdandi-prot-oracle`, `FREEPDB1`): 실행 1(`schema-engines-oracle-1`)에서는 17개 점검 항목 중 16개 통과했다. 유일하게 실패한 확인 항목은 하네스가 감시 계정의 `SELECT` 거부 오류 패턴으로 `ORA-01031`과 `ORA-00942`만을 지정했으나, Oracle 26ai 환경에서 `ORA-41900 missing READ privilege`로 거부되어 발생한 것이었다(`SELECT` 자체는 정상 거부됨). 패턴에 `ORA-41900`을 추가한 후 진행된 실행 2(`schema-engines-oracle-2`)에서는 17개 점검 항목 중 17개 모두 통과했다. 실행 2 수치: 초기 동기화 92.0초, 각 변경 사항 10.0초 이내 감지, recreated 단계는 missing 9.7초, recreated 9.9초 내 감지, `none_visible` 9.8초 내 감지, 총 24개 관측이 기록되었다. 원시 데이터: `D:/Eidos-Reference-Archive/working/runtime/vslice/schema-engines-oracle-2/`, 요약 파일: `experiments/vslice/results/v1-schema-oracle.json`.
  - 두 실행 모두 공유 측정 잠금(`D:/vs/measure.lock`)과 `D:/vs/obin` 내 바이너리를 사용했다.

## 7. 한계와 다음 단계
- 수집 계정의 가용 범위(`unapproved_readable`)는 스키마 승인 시점에만 측정된다. 주기적인 도달 범위 측정은 제어기가 수집 자격증명을 보관하는 방식 대신, 이미 수집 세션을 보유하고 있는 수집기가 싱크에 테이블 개수를 보고하는 방식(후속 PR)으로 처리할 예정이다.
- MySQL은 `PROCESS` 권한 없이 읽을 수 있는 객체 식별자(OID)가 없으므로 동일한 이름과 동일한 열 구조로 삭제 후 재생성된 테이블을 구분하지 못한다(OID는 0으로 유지되며, 이는 `schema-approve`의 기존 한계와 같다). 또한 MySQL 권한은 테이블 삭제 후에도 유지되므로 재생성된 테이블이 계속 보이는 상태로 남는다. 반면 Oracle에서는 테이블 삭제 시 권한이 함께 소멸하므로 권한을 다시 부여하기 전까지 누락 상태로 감지된다.
- Oracle의 `ALL_TAB_COLUMNS`는 `REFERENCES`를 포함한 임의의 테이블 권한을 가진 계정에 열 통계를 노출한다.
- 시험 원천 환경에서 하네스는 10초 간격으로 점검을 실행했으며 기본 설정 간격은 60초이다.
- 계획상 다음 단계: MySQL 대사기 R1–R8 단계, R21 경계 시험, Oracle Free 범위 문서화.

## 8. 변경 파일
- `src/schema_check.go`
- `src/schema_observe_engines.go`
- `src/capture_metrics.go`
- `src/capture_metrics_oracle.go`
- `src/capture_metrics_mysql.go`
- `src/schema_check_test.go`
- `experiments/vslice/mes_env_mysql.py`
- `experiments/vslice/mes_env_oracle.py`
- `experiments/vslice/v1_schema_engines.py`
- `docs/SOURCE-DBA-CHECKLIST-MYSQL.md`
- `docs/SOURCE-DBA-CHECKLIST-ORACLE.md`
