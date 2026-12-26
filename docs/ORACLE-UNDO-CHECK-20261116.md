# Oracle 스냅샷 전 undo 보존 확인 (I-10)

## 0. 문서 성격
- 본 문서는 원장 등급 `A1`/`B1` 이슈인 `I-10`을 해결하기 위해 작성된 엔지니어링 기록이다. [결정]
- Verdandi의 Oracle 수집기가 원천 읽기 예산(`source_read_rate`)에 따라 속도를 조절하며 스냅샷을 수행할 때, 원천의 undo 보존 시간이 부족하여 발생할 수 있는 `ORA-01555`(`snapshot too old`) 위험을 스냅샷 착수 전에 감지하고 경고하는 체계를 다룬다. [결정]
- 본 기록은 `I-10`의 원장 결정 범위에 따라 운영 전제를 공식 문서화하고 스냅샷 개시 전 점검 1회를 신설한 내역을 서술하며, 위험 상황의 인위적인 `ORA-01555` 재현 시험은 범위에서 보류한다. [결정]

## 1. 요약
- Oracle 수집기의 스냅샷 읽기는 Flashback 질의(`AS OF` 스냅샷 SCN)를 사용하여 락을 획득하지 않고 각 테이블을 순차적으로 읽는다. [관측]
- 원천 읽기 예산(`source_read_rate`)에 의해 속도가 조절되는 스냅샷의 전체 소요 시간이 원천이 undo를 유지하는 시간을 초과할 경우, 질의에 필요한 과거 이미지가 이미 재활용되어 `ORA-01555`가 발생할 위험이 존재한다. [추론]
- `ORA-01555`는 필요한 undo가 재사용된 경우에 발생하므로 읽기 시간이 길어진다고 해서 필연적으로 실패하는 것은 아니며 발생 가능성이 있는 위험에 해당한다. [추론]
- 본 변경 전에는 `OracleMain.java` 내부의 코드 주석과 선행 문서 `docs/ORACLE-COLLECTOR-20261113.md` §7 및 `docs/ORACLE-CUT-BUDGET-20261113.md` §7의 한계 목록 1행에서만 해당 위험이 언급되어 있었고, 당시 cut-budget 실행 시 스냅샷 소요 시간은 약 `2`분으로 기본 `UNDO_RETENTION` `15`분(`900 s`)보다 크게 낮았다. [관측]
- 이에 따라 `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`에 새 메서드 `undoCheck`를 도입하여, 예산 허가를 획득한 직후(`budget.acquire()`) 스냅샷 읽기를 시작하기 전에 1회 확인을 수행하도록 수정하였다. [결정]
- `undoCheck`는 원천 PDB에서 `UNDO_RETENTION`, 최신 `TUNED_UNDORETENTION`, undo 테이블스페이스의 `RETENTION` 속성, 각 테이블의 옵티마이저 통계(`NUM_ROWS`)를 조회하여 읽기 추정 소요 시간을 산출한다. [결정]
- 판정 로직 `undoVerdict`는 `UNDO_RETENTION`과 최신 튜닝 유지 시간 중 더 작은 값을 비교 기준으로 삼는 보수적 방식을 채택하여, 추정 시간이 유지 시간을 초과하면 `estimate_over_retention` 경고 이벤트를 발행한다. [결정]
- 점검 작업은 데몬 스레드에서 비동기 방식으로 구동되며, 최대 대기 한도 `UNDO_CHECK_WAIT_MS`(`10,000 ms`)와 각 질의문별 `10 s` 대기 한도를 두어 원천 무응답 시에도 스냅샷 흐름이 멈추지 않고 계속 진행되도록 안전장치를 마련하였다. [결정]
- 독립 단위 프로브 `probe_undo_verdict.py`(`9`개 사례)와 Oracle 연동 하네스 `v1_undo_check_oracle.py`(`3`개 사례, `oracle-undo-2` 및 `oracle-undo-1`)를 통해 적합 판정, 경고 발행, 통계 누락 감지, 응답 지체 시 계속 진행 등의 동작을 확인하였다. [관측]

## 2. 운영 전제
- Oracle 공식 문서(Managing Undo, Oracle Database 26 Administrator's Guide 및 19c V$UNDOSTAT reference)에 따르면, 초기화 파라미터 `UNDO_RETENTION`은 자동 튜닝 기능이 유지를 시도하는 최선 노력 기준값(best-effort minimum)일 뿐 확약된 값이 아니다. [관측]
- 원천 데이터베이스에서 실제로 적용되는 튜닝된 유지 시간은 `V$UNDOSTAT.TUNED_UNDORETENTION`(초 단위)으로 확인되며, 이는 트랜잭션이 커밋된 시점부터 해당 undo 데이터가 재사용되지 않고 보존되는 시간을 나타낸다. [관측]
- `V$UNDOSTAT` 뷰는 `10`분 간격마다 1행씩 기록을 생성하며, 공식 문서에 명시된 바와 같이 임의의 시점에서 과거 특정 시점에 커밋된 데이터가 재사용 가능한지 여부를 결정할 때 가장 최신의 `TUNED_UNDORETENTION` 값이 사용된다. [관측]
- 자동 튜닝 환경에서 undo 공간이 넉넉하면 `TUNED_UNDORETENTION`이 설정된 `UNDO_RETENTION`보다 크게 높아질 수 있으나, undo 테이블스페이스가 `RETENTION GUARANTEE` 속성을 갖지 않는 한 undo 공간이 부족해지면 만료되지 않은 undo 블록도 재사용되어 실제 유지 시간이 `UNDO_RETENTION` 아래로 떨어질 수 있다. [관측]
- 크기가 고정된 undo 테이블스페이스에서는 자동 튜닝 방식과 무관하게 `UNDO_RETENTION` 파라미터 자체가 무시된다. [관측]
- undo 공간 부족으로 인해 필요한 블록이 재활용되면 Flashback 질의는 `ORA-01555`를 반환하며 실패하게 된다. [추론]
- 반면 undo 테이블스페이스에 `RETENTION GUARANTEE`가 설정된 경우 지정된 시간 동안 undo가 소멸되지 않도록 유지되지만, undo 공간이 부족해지면 원천 데이터베이스에서 신규 DML 트랜잭션이 실패하는 부작용이 발생할 수 있다. [관측]
- 운영 전제 결정 사항으로서, 원천의 undo 유지 시간은 스냅샷 전체 읽기 시간보다 길어야 한다는 원칙을 수립한다. [결정]
- 원천 읽기 예산 하에서 스냅샷의 추정 소요 시간은 대상 행 수의 합을 부여된 읽기 속도로 나눈 `ceil(rows / rate)` 공식으로 정의된다. [결정]
- 시스템 운영자는 스냅샷 소요 시간을 감당할 수 있도록 원천의 `UNDO_RETENTION` 및 undo 테이블스페이스 크기(또는 `RETENTION GUARANTEE` 적용)를 적절히 증설하거나, `source_read_rate`(와 제어기 예산)를 상향 조정해야 한다. [결정]
- Verdandi 수집기는 원천 데이터베이스의 DBA 권한 영역에 속하는 undo 파라미터나 테이블스페이스 설정을 직접 변경하지 않는 것을 원칙으로 한다. [결정]

## 3. 변경 내용
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`에 `undoCheck(source, snapshotTables, rate)` 메서드를 추가하였다. [결정]
- 해당 점검은 예산 적용 스냅샷이 실행될 때, 예산 허가를 획득한 직후(`budget.acquire()`) 실제 테이블 데이터를 읽어 들이기 직전에 1회 호출된다. [결정]
- 점검 대상은 최초 스냅샷 및 GAP 스냅샷 시에는 설정된 전체 테이블이며, 재수집이나 승인 스냅샷 시에는 해당 작업에서 실제로 읽을 테이블 목록으로 한정된다. [결정]
- `undoCheck`는 원천 PDB 환경에서 4가지 항목을 조회한다: [결정]
  - `V$PARAMETER`에서 `UNDO_RETENTION` 설정값을 조회한다. [결정]
  - `V$UNDOSTAT`에서 `END_TIME`이 가장 최신인 1행의 `TUNED_UNDORETENTION` 값을 조회한다. [결정]
  - `DBA_TABLESPACES`에서 `CONTENTS = 'UNDO'`인 모든 undo 테이블스페이스(사용 중이 아닌 것 포함)의 `RETENTION` 값을 모아 `retention_guarantee`에 쉼표로 적는다. 사용 중인 undo 테이블스페이스를 따로 가리지 않으며, 판정에는 쓰지 않는다. [결정]
  - `DBA_TABLES`에서 점검 대상 테이블들의 옵티마이저 통계 수치인 `NUM_ROWS` 값을 조회한다. [결정]
- 초기 설계안에서는 `V$UNDOSTAT`에서 최근 `1`시간 동안의 최대 튜닝 유지 시간을 조회하도록 작성되었으나, 내부 검토 과정에서 과거의 높은 수치가 최근 급격히 하락한 유지 시간을 가려 위험 경고를 누락시킬 수 있다는 지적을 수용하여 가장 최근 간격의 최신 행을 읽도록 개선하였다. [결정]
- 조회에 필요한 권한은 기존 수집 계정에 부여된 `SELECT_CATALOG_ROLE` 역할에 이미 포함되어 있으므로, 신규 데이터베이스 권한 부여는 요구되지 않는다. [관측]
- 점검 실행 시 연결 지체나 원천의 응답 정지로 인해 스냅샷 착수 자체가 무한정 지체되는 현상을 방지하기 위해 데몬 스레드 기반의 시간제한 구조를 적용하였다. [결정]
- `undoCheck`는 `UNDO_CHECK_WAIT_MS` 상수로 정의된 `10,000 ms` 동안만 대기하며, 개별 SQL 질의문에도 `10 s` 대기 한도를 설정하였다. [결정]
- 제한 시간 내에 조회가 완료되지 않으면 `snapshot_undo_check_failed` 이벤트를 남기며 원인 메시지로 `"no answer within 10000 ms"`를 기록하고, 스냅샷 읽기 작업은 즉시 후속 단계로 이어진다. [결정]
- 대기 한도 초과 이후 늦게 반환된 조회 결과는 아무런 이벤트도 기록하지 않고 버려진다. [결정]
- 판정 로직 `undoVerdict(rows, statsMissing, rate, undoRetention, tuned)`는 다음과 같은 규칙으로 동작한다: [결정]
  - 비교 대상 유지 시간(`retention_compared_s`)은 `UNDO_RETENTION`과 튜닝 유지 시간(`tuned`) 중 더 작은 값을 선택한다. [결정]
  - 이는 원천이 실제로는 더 오래 undo를 보존할 수 있는 상황에서도 사전에 경고를 발생시킬 수 있는 보수적인 판정 규칙이다. [추론]
  - 읽기 추정 소요 시간(`estimate_s`)은 대상 행 수 합계를 초당 읽기 속도로 나눈 올림값인 `ceil(rows / rate)`로 계산한다. [결정]
  - 계산된 추정 시간이 비교 대상 유지 시간을 초과하는 경우 `warning` 문자열을 `"estimate_over_retention"`으로 지정한다. [결정]
  - 대상 테이블 중 `NUM_ROWS` 통계가 없는 테이블이 하나라도 존재하면 행 수 추정이 불가능하므로 `warning`을 `"no_statistics"`로 지정한다. [결정]
  - 그 외의 경우 및 읽기 속도가 `0`으로 지정되어 속도 조절이 이루어지지 않는 무예산 실행의 경우에는 `warning`을 빈 문자열(`""`)로 설정한다. [결정]
- 이벤트 발행 규격: [결정]
  - 점검이 완료되면 기본적으로 `snapshot_undo_check` 이벤트를 기록하며 속성으로 `tables`, `rows_estimate`, `tables_without_statistics`, `rate`, `estimate_s`, `undo_retention_s`, `tuned_undo_retention_s`, `retention_compared_s`, `retention_guarantee`, `warning`을 포함한다. [결정]
  - 만약 `warning`이 빈 문자열이 아닌 경우, 후속하여 `snapshot_undo_warning` 이벤트를 추가 기록한다. [결정]
  - `snapshot_undo_warning` 이벤트는 `warning`, `estimate_s`, `retention_compared_s`와 함께 조치 안내(`remedy`) 속성을 담아 발행된다. [결정]
  - 조치 안내에는 `UNDO_RETENTION` 및 undo 테이블스페이스를 추정 읽기 시간 이상으로 증설하거나 `source_read_rate`를 상향할 것, 통계 누락 시 테이블 통계를 수집할 것을 명시한다. [결정]
  - 해당 이벤트는 오직 경고 목적의 알림이며, 경고가 발생하더라도 수집기는 스냅샷 읽기를 차단하지 않고 계획대로 수행한다. [결정]

## 4. 확인 방법
- 신설된 로직의 확인은 독립 모의 시험 프로브 `probe_undo_verdict.py`와 실제 Oracle 컨테이너 환경을 활용하는 통합 하네스 `v1_undo_check_oracle.py`의 두 갈래로 수행되었다. [결정]
- 모의 시험 프로브 `experiments/vslice/probe_undo_verdict.py`는 총 `9`개 사례를 다룬다: [결정]
  - 로컬 네트워크 포트를 대상으로 `undoCheck`의 네트워크 예외 처리 `2`개 사례를 확인한다. [결정]
  - `stall` 사례: TCP 포트 연결은 수락하되 질의 응답을 일절 전송하지 않는 간이 리스너를 대상으로, `10,000 ms` 대기 한도 초과 시 `"no answer within 10000 ms"` 메시지와 함께 `snapshot_undo_check_failed`가 발행되는지 확인한다. [결정]
  - `refused` 사례: 닫힌 포트에 연결을 시도하여 `ORA-12541` 오류 발생과 함께 신속히 실패 이벤트가 남는지 확인한다. [결정]
  - 순수 판정 로직 `undoVerdict`의 `7`개 사례: 행 수 적합(`fits`), 유지 시간 초과(`over`), 동일 시간 경계(`equal`), 튜닝값이 더 낮음(`tuned_lower`), 튜닝값이 더 높음(`tuned_higher`), 통계 누락(`no_statistics`), 무예산(`unbudgeted`)을 확인한다. [결정]
- 통합 하네스 `experiments/vslice/v1_undo_check_oracle.py`는 단일 노트북 장비의 Oracle Free 컨테이너와 `collector-supervise` Job(`768 MiB`, `-Xmx256m`), 예산을 부여하는 제어기 환경에서 실행되었다. [관측]
- 하네스는 각 사례마다 독립적인 슬라이스(자체 카탈로그, Debezium 상태 저장소, 싱크 테이블)를 할당하여 최초 스냅샷을 기동한다. [결정]
- 첫 사례 전에 1회 `DBMS_STATS`로 `LOT`, `INSPECTION`, `DEFECT` 테이블의 옵티마이저 통계를 수집한다(`DEFECT`는 `U3` 뒤에 다시 수집). [결정]
- 하네스는 `snapshot_undo_check` 이벤트와 그 이후의 최초 진행 이벤트인 `snapshot_progress`가 수집기 이벤트 로그(`collector.jsonl`)에 기록되면 해당 사례를 종료하고 수집기 프로세스를 중단한다. [결정]
- 스냅샷 전체 데이터를 끝까지 읽지 않고 착수 직후의 확인 동작과 진행 이벤트 발행 여부만을 확인하는 방식으로 실행을 경량화하였다. [결정]
- 모든 사례에서 설정 파일 `intake.properties`의 `source_read_rate`는 `20000`이었으며(`snapshot_permit_wait`의 `local_rate` `20000`), 제어기 환경 변수 `VERDANDI_SOURCE_BUDGET`을 조정하여 제어기가 부여하는 예산 속도를 사례별로 제어하였다. [관측]
- 1차 코드(최근 1시간 최대 튜닝값, 대기 한도 미적용)를 적용한 실행을 `oracle-undo-1`로 기록하였고, 최종 개선 코드(최신 행 튜닝값, `10,000 ms` 대기 한도 적용)를 적용한 실행을 `oracle-undo-2`로 기록하여 비교 분석하였다. [관측]

## 5. 결과
- 하네스 및 프로브의 시험 결과 요약: [관측]

| 사례 | 관측 | 판정 |
| :--- | :--- | :--- |
| U1 (적합 예산) | 20,000/s 부여, 추정 56 s, 유지 시간 900 s, `warning` 없음 | 충족 |
| U2 (초과 예산) | 500/s 부여, 추정 2,236 s, 유지 시간 900 s, `estimate_over_retention` 경고 | 충족 |
| U3 (통계 누락) | `DEFECT` 통계 삭제, 20,000/s 부여, `no_statistics` 경고 | 충족 |
| stall (지체 모의) | 리스너 무응답, 10,157 ms 후 반환, `snapshot_undo_check_failed` 기록 | 충족 |
| refused (거부 모의) | 닫힌 포트 연결, 803 ms 후 `ORA-12541` 실패 기록 | 충족 |
| fits (프로브) | 1,117,733 행, 20,000/s, 900 s 대비 추정 56 s, 경고 없음 | 충족 |
| over (프로브) | 1,117,733 행, 500/s, 900 s 대비 추정 2,236 s, 초과 경고 | 충족 |
| equal (프로브) | 추정 900 s vs 유지 시간 900 s, 경고 없음 | 충족 |
| tuned_lower (프로브) | 파라미터 3,600 s, 튜닝 600 s -> 비교치 600 s, 초과 경고 | 충족 |
| tuned_higher (프로브) | 파라미터 900 s, 튜닝 4,000 s -> 비교치 900 s, 추정 1,118 s로 `estimate_over_retention` 경고 | 충족 |
| no_statistics (프로브) | 통계 누락 테이블 존재 시 추정 생략 및 통계 누락 경고 | 충족 |
| unbudgeted (프로브) | 속도 0 지정 시 속도 조절 미수행으로 판정 생략 | 충족 |

- `oracle-undo-2` 실행의 세부 관측 결과: [관측]
  - `U1` 사례: 제어기가 `20,000/s`를 부여하였고, `rows_estimate` `1,117,733` 행에 대해 추정 소요 시간은 `56 s`로 계산되었다. [관측]
  - `U1`의 원천 `UNDO_RETENTION`은 `900 s`, 최신 `TUNED_UNDORETENTION`은 `900 s`로 비교 기준 시간은 `900 s`였으며 테이블스페이스 속성은 `NOGUARANTEE`였다. [관측]
  - `U1`에서는 `warning`이 `""`로 기록되어 `snapshot_undo_warning`이 발생하지 않았고, 즉시 후속 `snapshot_progress` 이벤트가 기록되었다. [관측]
  - `U2` 사례: 제어기가 `500/s` 예산을 부여하였으며, 추정 소요 시간이 `2,236 s`로 산출되어 비교 기준 시간 `900 s`를 초과하였다. [관측]
  - `U2`에서는 `snapshot_undo_warning` 이벤트가 발생하여 `warning`으로 `estimate_over_retention` 및 해결 방안 문자열이 기록되었고, 수집기는 중단되지 않고 `snapshot_progress`를 기록하며 `collector-supervise` 감독 하에 정상 실행을 지속하였다. [관측]
  - `U3` 사례: 사전 준비 단계에서 `DEFECT` 테이블의 옵티마이저 통계를 의도적으로 삭제하고 `20,000/s` 속도로 구동하였다. [관측]
  - `U3`의 점검 결과 `tables_without_statistics`에 `VERDANDIMES.DEFECT`가 명시되었고, `warning` 속성에 `no_statistics`가 기록되었으며 확인 종료 시점에 통계를 재수집하여 복원하였다. [관측]
- 확인 소요 시간 관측: [관측]
  - 최종 코드인 `oracle-undo-2`에서 `snapshot_permit_granted` 발생 시점부터 `snapshot_undo_check` 기록 시점까지 소요된 시간은 `0.686-0.737 s` 범위로 측정되었다. [관측]
  - 이는 코드 흐름상 신규 데이터베이스 물리 연결 1회 수립 및 4건의 메타데이터 조회에 소요된 시간에 해당한다. [추론]
  - `oracle-undo-2` 하네스 실행 중 `snapshot_undo_check_failed`는 일절 발생하지 않았으며, 하네스의 `7`개 확인 항목이 모두 참이었다. [관측]
- 선행 실행 `oracle-undo-1`과의 비교 결과: [관측]
  - `oracle-undo-1`에서도 추정치, 유지 시간, 경고 판정 결과는 `oracle-undo-2`와 동일하게 도출되었다. [관측]
  - `oracle-undo-1`의 허가 획득부터 점검 완료까지 소요 시간은 각각 `1.674 s`, `0.975 s`, `0.686 s`로 측정되었다. [관측]
  - 통계 수집과 관련하여 `oracle-undo-1` 실행 시 통계 수집 전 `DEFECT`의 `NUM_ROWS`는 `106,128`이었고 `DBMS_STATS` 수집 후 `106,131`로 `3`행 변동되었다 (`INSPECTION` `879,767`, `LOT` `131,835`는 변동 없음). [관측]
  - 하네스는 별도의 `COUNT` 질의를 수행하지 않으므로 본 관측은 오직 옵티마이저 통계 지표의 변동만을 반영한다. [관측]
  - `oracle-undo-2` 실행에서는 통계 수집 전후 모두 `DEFECT`가 `106,131`로 유지되었다. [관측]
- 독립 단위 프로브 관측: [관측]
  - `stall` 모의 시험에서 응답이 없는 연결에 대해 `undoCheck`는 `10,157 ms` 동안 대기한 후 호출을 반환하였으며 기대한 실패 이벤트가 정확히 기록되었다. [관측]
  - `refused` 모의 시험에서는 포트 연결 거부로 인해 `803 ms`만에 `ORA-12541` 원인과 함께 신속히 실패 이벤트가 기록되었다. [관측]
  - 순수 판정 `7`개 사례 모두 알고리즘 명세와 정확히 일치하는 판정 결과를 산출하였다. [관측]

## 6. 한계
- 본 확인은 단일 노트북 환경의 개발용 컨테이너에서 사례별 1회 실행된 결과에 기반한다. [관측]
- `ORA-01555` 오류 현상 자체를 인위적으로 유발하여 재현하는 시험은 원장 결정에 따라 수행하지 않고 보류하였다. [결정]
- 행 수 추정에 사용되는 `DBA_TABLES.NUM_ROWS`는 옵티마이저 통계이므로 실제 테이블 데이터 행 수와 차이가 있을 수 있으며, 과거 시점의 통계일 경우 오차가 발생할 가능성이 존재한다 (`oracle-undo-1` 통계 수집 시 `3`행 차이 관측됨). [추론]
- 읽기 시간 추정 공식은 스냅샷 개시 시점에 제어기가 부여한 단일 속도만을 반영하므로, 스냅샷 진행 도중 제어기가 속도를 동적으로 재조정하거나 Governor가 속도를 낮추는 경우 실제 소요 시간과 달라질 수 있다. [추론]
- 추정 공식은 오직 행 수만을 산술적으로 계산할 뿐, 행당 데이터 크기, 디스크 I/O 대기 시간, 원천 데이터베이스의 처리 부하 등 물리적 지체 요인을 반영하지 못한다. [추론]
- 점검 시점에 조회한 최신의 `TUNED_UNDORETENTION` 수치가 수 시간 이상 지속되는 장기 스냅샷 진행 도중 원천의 트랜잭션 증가나 undo 공간 압박으로 인해 하락할 수 있다. [추론]
- 본 기능은 위험 징후를 발견하더라도 경고 이벤트만을 남길 뿐, 스냅샷 진행을 강제로 차단하거나 속도를 늦추지 않는다. [결정]
- 원천의 undo 테이블스페이스에 `RETENTION GUARANTEE`가 활성화된 경우 undo는 지정 시간 동안 보존되나 공간 부족 시 원천의 신규 DML 트랜잭션이 실패할 수 있으며, 본 시험 환경에서는 해당 상황을 발생시키지 않았다. [관측]
- SQL Server 환경의 스냅샷 격리(`tempdb` 버전 저장소) 문제는 아키텍처가 상이한 별개 사안이므로 본 문서의 범위에 포함하지 않는다. [결정]
- 실제 Oracle 인스턴스 상에서 수집 계정의 카탈로그 권한이 결손된 상황에 대한 시험은 수행되지 않았으며, 실패 경로는 프로브의 `stall` 및 `refused` 시험을 통해서만 확인되었다. [관측]
- 원천 데이터베이스가 응답하지 않는 상황에서는 스냅샷 착수 전 최대 `10,000 ms`의 대기 시간이 추가될 수 있다. [추론]

## 7. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: `undoCheck`, `undoVerdict`, `UNDO` 상수 선언 추가, `budget.acquire` 호출 직후 점검 로직 연동, 클래스 설명 주석 갱신. [결정]
- `experiments/vslice/v1_undo_check_oracle.py`: Oracle Free 환경에서 `U1`, `U2`, `U3` 사례를 순차 구동하고 이벤트를 확인하는 통합 하네스 스크립트 신규 추가. [결정]
- `experiments/vslice/probe_undo_verdict.py`: 네트워크 예외 모의 및 `7`가지 판정 분기를 확인하는 독립 단위 프로브 신규 추가. [결정]
- `docs/ORACLE-CUT-BUDGET-20261113.md`: §7 한계 목록에 본 undo 확인 도입 및 신규 문서 참조 안내를 담은 1개 항목 추가. [결정]
- `experiments/vslice/evidence/oracle-undo-check-20261116/`: 시험 실행 결과 로그, 모의 프로브 결과, 검토 질의응답 및 매니페스트를 수록한 근거 폴더 신규 추가. [결정]

## 8. 근거
- 실행 로그 파일: `experiments/vslice/evidence/oracle-undo-check-20261116/runs/oracle-undo-2/` 및 콘솔 출력 `oracle-undo-2.out` (최종 코드 실행 기록). [관측]
- 비교 실행 로그: `experiments/vslice/evidence/oracle-undo-check-20261116/runs/oracle-undo-1/` 및 콘솔 출력 `oracle-undo-1.out` (초기 코드 실행 기록). [관측]
- 단위 판정 결과 파일: `experiments/vslice/evidence/oracle-undo-check-20261116/observations/undo-probe/result.json` (`9`개 시험 사례의 실행 결과). [관측]
- 무결성 확인 자료: `experiments/vslice/evidence/oracle-undo-check-20261116/scripts/manifest.py` 및 생성된 `MANIFEST.json`. [관측]
- 수집기 패키지 빌드 방법: `src/intake-pg` 경로에서 `mvn -o -DskipTests package` 명령으로 컴파일 및 패키징 완료 (Go 언어 모듈 변경 없음). [결정]
- 공식 기술 문서 참조: Oracle Database 26 Administrator's Guide의 Managing Undo 안내 페이지 (`https://docs.oracle.com/en/database/oracle/oracle-database/26/admin/managing-undo.html`) 및 19c V$UNDOSTAT reference (`https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-UNDOSTAT.html`). [관측]
