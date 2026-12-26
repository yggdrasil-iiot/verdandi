# SQL Server 스키마 이력 복원 결함과 Debezium 3.7.1 상향 (I-18)

## 0. 문서 성격
- 원장 이슈 `I-18`에 대한 엔지니어링 기록이며, 최초에 불확실한 `A1/B1?` 등급으로 분류되었으나 단일 판정 실행에서 실제 손실이 나타나 `A0/B1` 등급으로 상향되었다. [결정]
- 대상 범위는 `Debezium` 임베디드 엔진, SQL Server 커넥터, `FileSchemaHistory`를 사용하는 SQL Server 수집기 `verdandi.intake.SqlServerMain`이다. [관측]

## 1. 요약
- Debezium `3.7.0.Final`의 SQL Server 커넥터는 저장된 오프셋의 `change_lsn`이 NULL일 때 스키마 이력 복원 과정에서 `change_lsn`을 가진 스트리밍 중 이력 기록을 모두 건너뛰는 결함(`dbz#2867`)이 존재한다. [관측]
- Verdandi 수집기는 데이터가 없는 유휴 반복의 하트비트를 처리 완료로 표시하므로, 해당 하트비트 이후 정지된 수집기는 `change_lsn`이 NULL인 오프셋에서 다시 시작한다. [관측]
- 스트리밍 중 새 `capture instance`로 전환되어 스키마 변경 기록에 `change_lsn`이 남은 상태에서 유휴 재시작이 발생하면 스키마가 스냅샷 시점으로 되돌아가 컬럼 값이 유실된다. [관측]
- 이 결함을 해결하기 위해 `src/intake-pg/pom.xml`의 `debezium.version`을 `3.7.0.Final`에서 `3.7.1.Final`로 상향했다. [결정]
- `3.7.1.Final` 적용 후 네 개 엔진 전체에 걸쳐 `core_check`를 수행하여 모든 핵심 약속을 통과함을 확인했다. [관측]

## 2. 결함
- 수집기가 저장된 오프셋에서 시작할 때 Debezium은 스키마 이력 파일에서 테이블 구조를 복원(`AbstractSchemaHistory.recover`)하며, `HistoryRecordComparator.isAtOrBefore(record, stored offset)`가 참일 때만 이력 기록을 적용한다. [관측]
- `3.7.0.Final`의 `SqlServerConnectorConfig.getHistoryRecordComparator`는 오직 `change_lsn`만을 비교하며, `Lsn.compareTo`는 왼쪽 LSN이 있고 오른쪽 LSN이 없으면 `1`을, 둘 다 없으면 `0`을 반환한다. [관측]
- 따라서 `3.7.0.Final`에서는 저장된 오프셋의 `change_lsn`이 NULL일 때 `change_lsn`을 가진 모든 이력 레코드가 오프셋보다 이후인 것으로 비교되어 건너뛰어지고, 테이블은 스냅샷 레코드의 구조로 되돌아간다(`dbz#2867`, `2026-11-06` 출시된 `3.7.1.Final`에서 수정됨). [관측]
- `3.7.1.Final`은 SQL Server 커넥터에서 두 가지를 변경한다: 비교기는 둘 중 어느 하나의 `change_lsn`이 누락되었을 때 이제 `commit_lsn`을 비교하며, `SqlServerStreamingChangeEventSource.migrateTable`은 레코드의 두 LSN에 새 capture instance의 시작 LSN과 일련번호 `0`(코드 주석: 레코드가 이전 구조의 마지막 행 뒤에 정렬되도록 하여, 이로부터 재시작하면 한 번의 폴링을 다시 읽어 행을 누락하지 않고 중복 처리함)을 부여하는 새로운 `withCaptureStartPosition`을 통해 스키마 변경 기록을 작성한다. [관측]
- `AbstractSchemaHistory.java`는 두 태그에서 동일하다. [관측]
- SQL Server 커넥터는 스트리밍 중 수집 대상 테이블의 새 `capture instance`에 도달할 때(Debezium SQL Server 문서의 온라인 스키마 변경 절차: ALTER TABLE 후 두 번째 `capture instance` 등록) 스키마 변경 기록을 작성한다. [관측]
- `3.7.0`에서 스키마 변경 기록은 해당 시점의 오프셋 위치를 취한다: 변경 루프 내부에서는 직전에 읽은 변경(`change_lsn` 사용 가능)의 위치이며, 반복 시작 시점에서는 이전 반복의 위치인데 이는 데이터가 없는 반복 이후에는 `change_lsn`이 `NULL`이고 일련번호가 `0`인 상한 `toLsn`이다. [관측]
- `SqlServerMain`은 데이터가 없는 반복의 하트비트(오프셋 `change_lsn` "NULL", `commit_lsn`은 반복 상한선)를 처리 완료로 표시하여 유휴 상태에서 과거 오프셋을 유지하지 않도록 제어한다(`SqlServerMain` 클래스 주석). [관측]
- 따라서 그러한 하트비트 이후 중지된 수집기는 `change_lsn`이 `NULL`인 오프셋을 남기고 재시작 시 이를 읽으며, 최대 LSN이 이동하지 않는 유휴 원천은 그러한 하트비트를 보내지 않고(실행 `1`은 `60`초 동안 마지막 변경의 오프셋에 머물렀다), `--other-table`은 최대 LSN을 이동시켜 수집 대상 테이블의 데이터 없는 반복이 발생하도록 한다. [관측]
- 3.7.0에서 결함 발생에는 `change_lsn`을 가진 스트리밍 이력 기록과 `change_lsn`이 없는 저장된 오프셋이라는 두 조건이 모두 필요하다. [추론]
- 복원 시 오류나 경고는 남지 않으며, 두 버전 모두 "Finished database schema history recovery of 2 change(s)"만을 기록한다. [관측]

## 3. 판정 실행
- 판정 하네스 `experiments/vslice/v1_schema_restart_mssql.py <out-dir> [--joined] [--other-table]`를 사용하여 재현을 수행했다. [관측]
- 실험실 SQL Server `2022` 컨테이너에 전용 데이터베이스 `verdandi_i18`를 생성하고, `dbo_t` `capture instance`를 가진 `dbo.t(id, a)` 테이블을 구성했으며 수집기는 `sa` 계정으로 접속했다(비교기 동작은 계정과 무관하다). [관측]
- 싱크 데이터베이스로는 `verdandivs_i18`를 쓰고 `columns=*` 설정을 적용했으며, 원천 데이터베이스 `verdandi_i18`는 최종 코드(`6`-`7`번 실행)에서 실행 종료 시점에 삭제된다. [결정]
- 단계 A에서는 스냅샷 및 `1`-`5`번 행을 스트리밍한다. [관측]
- 단계 B에서는 `ALTER TABLE dbo.t ADD b` 실행 후 `b`를 포함하는 두 번째 `capture instance` `dbo_t_v2`를 등록하고 `b`를 가진 `6`-`10`번 행을 스트리밍하여 재시작 전 싱크 도달을 비교 기준으로 확인한다. [관측]
- 단계 C에서는 저장된 오프셋의 `change_lsn`이 NULL이 될 때까지 최대 `60`초간 유휴 상태를 유지한다. [관측]
- 단계 D에서는 강제 종료 후 재시작하고, `b`를 포함하는 `11`-`15`번 행을 삽입한 뒤 `6`번 행의 `b`를 `'b6-updated'`로 갱신한다. [관측]
- `--joined`는 `dbo_t`를 통해 `5`번 행을 먼저 갱신하는 하나의 묶음으로 B 단계를 실행하여 이전 capture instance의 변경, 스키마 변경, 새 행들이 하나의 반복에 속하게 되며, `3.7.0`에서는 이력 기록이 `5`번 행의 `change_lsn`을 취하고 `3.7.1`에서는 새 capture instance의 시작 위치(실행 `3`, `5`, `7`, `9`, `11`: `commit_lsn`과 `change_lsn`이 동일, 일련번호 `0`)를 취한다. [관측]
- `--other-table` 옵션은 수집 대상이 아닌 `dbo.u` 테이블에 CDC를 활성화하고 단계 C에서 `2`초마다 행을 기록하여 최대 LSN을 전진시킴으로써 Debezium의 반복에서 `dbo.t` 데이터가 발견되지 않도록 유도한다. [관측]
- 판정 결과는 `6`번 행이나 `11`-`15`번 행 중 싱크의 `b` 값이 원천과 하나라도 다르면 `column_values_lost`, 모두 일치하면 `columns_kept`로 분류하며 각 단계마다 저장된 오프셋과 스키마 이력 기록을 보관한다. [결정]
- 하네스 버전의 경우 실행 `1`은 옵션이 없는 첫 버전이고, 실행 `2`-`5`는 옵션이 있는 버전이며, 실행 `6`-`7`은 끝에서 데이터베이스를 삭제하고 jar 이름에서 Debezium 버전을 읽는 버전이고, 실행 `8`-`9`는 첫 번째 외부 검토 후의 코드이며, 실행 `10`-`11`은 두 번째 외부 검토 후의 코드다. [관측]
- 최종 코드는 어느 단계가 시간 초과되었거나, 수집기가 종료되었거나, 강제 종료 후 `commit_lsn`을 가진 저장된 오프셋을 읽을 수 없었거나, 단계 B에서 행 `6`-`10`의 `b`가 싱크에 도달하지 않았거나, `target/lib`에 정확히 하나의 Debezium 버전만 들어있지 않은 경우(Java는 그곳의 모든 jar를 적재함) `incomplete`를 보고하고 아무런 판정도 내리지 않는다. [결정]
- 하네스는 강제 종료 후 저장된 오프셋에 `change_lsn`이 있거나 스트리밍 이력 기록에 `change_lsn`이 없으면 `condition_not_met`으로 보고하고 판정하지 않으며, 강제 종료 후 저장된 오프셋을 읽고 단계 B에서 재시작 전 비교 기준을 가져온다. [결정]
- 세 번째 외부 검토 이후 하네스는 단계 C에서 시간 초과된 유휴 대기도 `incomplete`로 보고하며, 해당 변경 전에는 판정 규칙이 이를 살펴보지 않았다. 실행 `10`과 `11`에서는 유휴 대기가 `2.4`초 후 종료되었으므로(`result.json`의 `C_idle_offset`) 이 변경은 해당 결과에 영향을 주지 않는다. [관측]
- 실행 `1`-`5`는 `2026-11-16 13:12-13:19 UTC`에, 실행 `6`-`7`은 `16:31-16:32 UTC`에, 실행 `8`-`9`는 `22:03-22:04 UTC`에, 실행 `10`-`11`은 `22:16-22:17 UTC`에 수행되었다. [관측]

## 4. 결과
| 실행 | Debezium | 옵션 | 저장된 오프셋 change_lsn NULL | 이력 기록 change_lsn 보유 | 판정 결과 | b 값이 다른 행 |
| --- | --- | --- | --- | --- | --- | --- |
| `1` | `3.7.0.Final` | 없음 | 아니오 (`60`초 경과, 오프셋이 마지막 변경에 머뭄) | 아니오 (기록 change_lsn NULL) | `columns_kept` | 없음 |
| `2` | `3.7.0.Final` | `joined`, `other-table` | 예 | 예 | `column_values_lost` | `6`, `11`-`15` |
| `3` | `3.7.1.Final` | `joined`, `other-table` | 예 | 예 | `columns_kept` | 없음 |
| `4` | `3.7.0.Final` | `joined`, `other-table` | 예 | 예 | `column_values_lost` | `6`, `11`-`15` |
| `5` | `3.7.1.Final` | `joined`, `other-table` | 예 | 예 | `columns_kept` | 없음 |
| `6` | `3.7.0.Final` | `joined`, `other-table` | 예 | 예 | `column_values_lost` | `6`, `11`-`15` |
| `7` | `3.7.1.Final` | `joined`, `other-table` | 예 | 예 | `columns_kept` | 없음 |
| `8` | `3.7.0.Final` | `joined`, `other-table` | 예 | 예 | `column_values_lost` | `6`, `11`-`15` |
| `9` | `3.7.1.Final` | `joined`, `other-table` | 예 | 예 | `columns_kept` | 없음 |
| `10` | `3.7.0.Final` | `joined`, `other-table` | 예 | 예 | `column_values_lost` | `6`, `11`-`15` |
| `11` | `3.7.1.Final` | `joined`, `other-table` | 예 | 예 | `columns_kept` | 없음 |

- `2`번 실행에서 스트리밍 ALTER 기록은 `5`번 행의 갱신 위치인 `0000002c:00000420:0002`의 `change_lsn`을 가졌고, 재시작 시점 오프셋은 `commit_lsn` `0000002d:00000018:001c` 및 NULL인 `change_lsn`을 가졌다. [관측]
- 재시작 후 `11`-`15`번 행은 `b` 키가 누락된 채 싱크에 도달했고, `6`번 행의 갱신은 기존 행을 `b`가 없는 행으로 덮어써서 이전에 정상 반영되었던 `b6` 값마저 제거되었다. [관측]
- `1`번 실행은 이력 기록의 `change_lsn`이 NULL이어서 `3.7.0.Final`에서도 적용되었으므로 조건이 형성되지 않은 비교군이며, 결함이 Debezium의 새 `capture instance` 감지 시점에 의존함을 보여준다. [관측]
- 조건을 충족한 `10`개의 실행 중 `3.7.0.Final`은 `5`개 중 `5`개에서 열 값을 잃었고, `3.7.1.Final`은 `5`개 중 `5`개에서 이를 유지했다. [관측]
- 실제 변경의 컬럼 값이 오류 이벤트 없이 누락된 채 수집기가 정상 동작을 이어갔으므로 등급을 `A0/B1`로 최종 판정했다. [결정]

## 5. 고침: Debezium 3.7.1.Final
- `src/intake-pg/pom.xml`에서 pom 내 `6`개 Debezium 아티팩트가 공유하는 `debezium.version`을 `3.7.0.Final`에서 `3.7.1.Final`로 변경했다. [결정]
- `mvn package` 빌드 후 `target/lib` 내 jar 파일 수는 두 버전 모두 `169`개로 동일하며, `17`개 Debezium jar의 버전이 변경되고 전이 의존성인 MySQL 드라이버 `mysql-connector-j`가 `9.1.0`에서 `26.10.0`으로 상향(`CVE-2025-30706` 조치)되었다. [관측]
- 수집기 코드 자체의 수정은 발생하지 않았다. [관측]
- `3.7.1` 커넥터와 `3.7.0` 핵심 모듈이 혼합되는 상태를 피하기 위해 SQL Server 커넥터만 단독으로 상향하지 않았다. [결정]
- `3.7.1.Final` 릴리스 노트에는 PostgreSQL의 `lsn_events_processed`가 `1`이거나 트랜잭션 논리 메시지 시점 재시작 시 변경 유실(`dbz#2889`), MySQL의 XA 사용 시 재시작 후 행 누락(`dbz#2738`)과 GTID 집합 없는 오프셋에서 재개 불가(`dbz#2852`), Oracle의 RAC 로그 경계 SCN 결함(`dbz#2862`) 등 타 엔진 수정 사항도 포함되어 있다. [관측]
- 타 엔진 결함 경로가 Verdandi에 직접 해당하는지는 개별 확인하지 않았으며 아래의 회귀 검증을 통해서만 다루었다. [결정]
- `3.7.1`에서 제거된 Oracle 옵션 `snapshot.database.errors.max.retries`는 코드 검색 결과 Verdandi 수집기에서 설정하지 않음을 확인했다. [관측]

## 6. 네 엔진 회귀
- `main`의 `b822d58` 커밋에서 빌드된 바이너리와 `3.7.1`을 바탕으로 네 개 엔진 전체에 대해 일곱 개 핵심 약속 및 다섯 개 세부 단계(`unit`, `budget`, `cut`, `recovery`, `inventory`)로 구성된 `core_check`(`experiments/vslice/core_check.py`) 회귀 검증을 수행했다. [관측]
- 본 검증은 SQL Server 작업 중 발생한 공용 하네스 변경 이후 PG, MySQL, Oracle에 대해 `core_check`를 재실행하지 않았던 원장 이슈 `I-27`도 함께 해소한다. [결정]

| 엔진 | 실행 폴더 | 결과 | 세부 단계 시간(초) unit / budget / cut / recovery / inventory | 총 소요 시간 |
| --- | --- | --- | --- | --- |
| SQL Server | `core371-mssqlmes` | `7/7` | `12.8` / `464.7` / `864.5` / `789.7` / `465.0` | `2,597`초 |
| PostgreSQL | `core371-pgmes` | `7/7` | `18.8` / `681.8` / `1,085.0` / `659.0` / `1,157.1` | `3,602`초 |
| MySQL | `core371-mysqlmes-2` | `7/7` | `10.9` / `391.5` / `671.0` / `475.6` / `329.1` | `1,878`초 |
| Oracle | `core371-oraclemes` | `7/7` | `6.8` / `424.6` / `735.5` / `531.0` / `595.7` | `2,294`초 |

- MySQL의 `1`차 실행(`core371-mysqlmes`)에서는 `unit`과 `budget`을 통과한 뒤 `recovery` 단계에서 원천 컨테이너가 메모리 한도(`768` MiB, 종료 코드 `137`, OOMKilled true)로 강제 종료되었으며, 정지된 컨테이너로 인해 `inventory`가 실패했다. [관측]
- 동일한 컨테이너 OOM은 상향 작업 전에도 한 차례 발생(원장 `T-07`)했으므로 수집기 결함이 아닌 실험실 환경의 메모리 제약에 해당하며, `3.7.1`이나 새 MySQL 드라이버가 원천의 메모리 사용량을 증가시켰는지는 측정하지 않았다. [추론]
- 동일한 `1`차 실행의 `cut` 단계에서는 모든 `7`개 cut이 원천과 일치했음에도 실패로 판정되었는데, 쓰기 부하가 끝나 정지 후 cut이 마지막 가동 중 cut과 같은 위치에 떨어졌고 Verdandi가 등록된 cut(`cut_exists`)을 돌려주어 카탈로그가 `7`개 요청에 대해 `6`개 스냅샷을 보유했으나 기존 `s2_cut.py`가 요청당 `1` 스냅샷을 요구했기 때문이었다. [관측]
- 고유 cut 식별자당 `1` 스냅샷(`distinct_cuts`)을 요구하도록 `s2_cut.py`를 수정했으며, 이전 MySQL 실행은 가동 중 cut이 `4`개여서 이 조건에 도달하지 않았었다. [결정]
- 동일 폴더에 `cut`, `recovery`, `inventory`만을 재실행한 결과는 기존 파일들을 덮어썼으므로 근거 자료로 채택하지 않았으며, 해당 수치는 콘솔 로그와 `observations/mysql-first-run.txt`에 보존되었다. [결정]
- 새 폴더에서 수행한 전체 MySQL 재실행(`core371-mysqlmes-2`)은 컨테이너 OOM 없이 `7/7`로 통과했다. [관측]

## 7. 한계
- 판정 실행은 최소 권한 계정을 사용하는 MES 원천이 아닌 실험실 환경에서 `sa` 권한을 가진 소규모 전용 데이터베이스를 대상으로 수행되었다. [관측]
- 컬럼이 누락된 `3.7.0` 재시작 이후 싱크는 재동기화 전까지 잘못된 행을 유지하는데, R2/R3 대사기가 이를 감지하여 보고할지는 실제로 실행하여 확인하지 않았다. [근거 필요]
- `3.7.0` 환경에서 `change_lsn`이 없는 스트리밍 기록은 임의의 오프셋과 같거나 앞선 것으로 평가되어 적용되는데(`1`번 실행이 적용 사례에 해당한다), 해당 기록보다 앞선 오프셋에 대해 적용하는 시나리오는 실행하지 않았다. [추론]
- `3.7.1`에 포함된 타 엔진 결함 수정 사항은 개별 경로별로 확인하지 않고 오직 `core_check`를 통해서만 간접 검증했다. [관측]
- MySQL 실험실 컨테이너의 OOM 현상은 실험실 설정 과제(`T-07`)로 남아 있다. [관측]
- 이번 업그레이드는 Connector/J `26.10.0`을 가져오며, 해당 설명서에 따르면 이는 MySQL `8.4` 및 그 이후 버전을 지원한다. 시험실 MySQL 원천은 `8.4.11`이므로 업그레이드 후 `8.0` 원천이 여전히 동작하는지는 점검되지 않았다(`docs/ENGINE-ENVIRONMENT-NOTES.md`의 `R23`) [근거 필요]

## 8. 변경 파일
- `src/intake-pg/pom.xml`: Debezium 의존성 버전을 `3.7.0.Final`에서 `3.7.1.Final`로 상향했다. [결정]
- `experiments/vslice/v1_schema_restart_mssql.py`: SQL Server 스키마 이력 복원 결함을 재현하고 판정하는 하네스를 신규 작성했다. [결정]
- `experiments/vslice/s2_cut.py`: 중복 위치의 cut 처리를 위해 cut 판정 기준을 고유 식별자 단위로 수정했다. [결정]
- `experiments/vslice/results/v2-budget-mysql.json`: 로컬 사용자 경로를 `<runs>`로 대체했다(원장 `T-01`). [결정]
- `docs/MSSQL-COLLECTOR-20261114.md` §`5` 및 `docs/ENGINE-ENVIRONMENT-NOTES.md`: Debezium 버전 명시 라인을 `3.7.1.Final`로 갱신했다. [결정]
- `docs/MSSQL-SCHEMA-HISTORY-20261116.md`: 결함 분석, 판정 결과, 회귀 수행 내용을 기술한 본 기록 문서를 신규 작성했다. [결정]

## 9. 근거
- 판정 및 검증 근거 파일들은 `experiments/vslice/evidence/mssql-schema-history-20261116/` 경로 아래에 보관되어 있다. [관측]
- 실행 결과 파일 `runs/mssql-i18-1`부터 `runs/mssql-i18-11`까지의 각 폴더에 `result.json`, `collector.jsonl`, `collector.err`, `i18.properties`, `schema-history.jsonl`이 저장되어 있다. [관측]
- 비교기 차이 분석 및 언급된 코드 위치는 `observations/comparator-3.7.0-vs-3.7.1.txt`에 기록되어 있다. [관측]
- 라이브러리 변경 내역은 `observations/target-lib-diff.txt`에, MySQL `1`차 실행 기록은 `observations/mysql-first-run.txt`에 보관되어 있다. [관측]
- 다섯 개 `core_check` 폴더 및 실행 로그는 `core371/`에 저장되어 있다. [관측]
- 전체 파일 목록과 체크섬은 `MANIFEST.json`에 명시되어 있다. [관측]
- 외부 참고 자료는 Debezium `3.7` 릴리스 노트(`https://debezium.io/releases/3.7/release-notes`), 이슈 `dbz#2867`(`https://github.com/debezium/dbz/issues/2867`), GitHub의 `v3.7.0.Final` 및 `v3.7.1.Final` 태그 코드이다. [관측]
