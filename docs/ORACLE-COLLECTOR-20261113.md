# Oracle 보존 싱크 수집기와 확인 (2026-11-13)

## 0. 문서 성격
* 본 문서는 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` §4의 3단계(Oracle 수집기)에 대한 확인 기록 문서다.
* 선행 병합 작업: O1 가시성 확인(`docs/O1-ORACLE-SCN-VISIBILITY-20261113.md`), 대사기의 Oracle 원천 어댑터 및 원천 전용 모드, 원천 전용 용량-반응(`docs/DOSE-RESPONSE-ORACLE-20261113.md`)이 완료되었다.
* 문서 분류는 등록 외다.
* 최종 실행은 `실행 e`이며, 이전 실행 a~d에서 발견한 결함을 보완하고 두 번의 추가 실행을 통해 권한을 각각 하나씩 제거했다.

## 1. 요약
* Debezium Oracle 커넥터 3.7.0.Final(내장 엔진, LogMiner 어댑터, 버퍼 모드)을 사용하여 Oracle AI Database 26ai Free 23.26.3 원천의 변경 내역을 수집하고 PostgreSQL 보존 싱크에 적재하는 수집기(`src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`)를 구현하고 확인을 완료했다.
* `Main` 및 `MySqlMain`과 동일한 보존 싱크 규약을 충족하여 원천 트랜잭션 1건을 싱크 트랜잭션 1건으로 온전히 반영하며, 싱크 커밋 완료 후에만 레코드를 처리 완료로 표시한다.
* 원천 데이터베이스에 대한 쓰기 작업을 일절 수행하지 않도록 구성했다.
* 수집 전용 공통 계정 `C##VERDANDI_CAPTURE`를 최소 권한 원칙에 따라 구성하여 Debezium 공식 문서 대비 불필요한 권한을 대폭 축소했다.
* 확인 실행 결과 `실행 e`의 4개 확인 단계(`initial`, `kill`, `redo`, `idle`)를 모두 통과했다.
* 스냅샷 동기화(740,311행), 40초 부하 중 강제 종료 후 재기동 복구, redo 로그 강제 순환 및 아카이브 제거 후 `GAP` 감지와 재동기화, 유휴 상태에서의 대기 위치 도달 확인이 모두 정상 동작했다.

## 2. 수집기 설계
* 수집기 실행 환경 및 대상 구성은 다음과 같다.
  * `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`는 Debezium Oracle 커넥터 3.7.0.Final(내장 엔진, LogMiner 어댑터, 버퍼 모드)을 실행한다.
  * 대상은 `verdandi-prot-oracle`의 주(primary) 인스턴스(Oracle AI Database 26ai Free 23.26.3, ARCHIVELOG 모드, 200 MB redo 그룹 4개, 8 GB FRA, RMAN 관리)다.
  * 실행 명령은 `java -cp "target/classes;target/lib/*" verdandi.intake.OracleMain SOURCE_DSN SINK_DSN SLOT SECONDS` 형식을 따른다.
  * `SOURCE_DSN`은 `oracle://user:password@host:port/CDB?pdb=PDB` 형식이며, LogMiner가 CDB 루트에서 실행되므로 CDB 루트의 공통 사용자를 지정하고 대상 테이블은 PDB `FREEPDB1`에 둔다.
* 보존 싱크 규약은 다음과 같이 동작한다.
  * `Main` 및 `MySqlMain`과 동일하게 원천 트랜잭션 1건을 변경 사항, 키, 커서를 담은 싱크 트랜잭션 1건으로 매핑한다.
  * 싱크 커밋이 성공한 후에만 레코드를 처리 완료로 표시한다.
  * `txn_key`는 `oracle:<commit SCN>:<transaction id>` 형식이다.
  * `position`은 O1의 대사기 규칙(`commit SCN <= s visible`)에 맞춰 커밋 SCN을 8바이트 빅엔디안(big-endian)으로 표현한다.
  * `resume text`는 커넥터의 재시작 SCN(오프셋 `scn`)을 기록한다.
* 원천 쓰기 배제 설계는 다음과 같다.
  * `log.mining.read.only=true`를 설정하여 `LOG_MINING_FLUSH` 테이블을 생성하거나 쓰지 않는다.
  * `log.mining.strategy=online_catalog`를 사용하여 `DBMS_LOGMNR_D.BUILD`를 호출하지 않는다.
  * 신호 테이블 및 하트비트 액션 쿼리를 일절 사용하지 않는다.
  * `log.mining.query.filter.mode=in`을 사용한다.
  * Debezium은 읽기 전용 모드에서도 Oracle background LogMiner 프로세스를 위해 LogMiner 테이블스페이스에 쓰기 접근이 여전히 필요하다는 경고를 남기지만, 커넥터 자체는 원천에 쓰기 작업을 수행하지 않는다.
* 스냅샷 동기화 방식은 다음과 같다.
  * 스냅샷 SCN 시점 기준의 Flashback 쿼리(`AS OF SCN`)를 사용한다.
  * `snapshot.locking.mode=none`을 설정하여 `LOCK ANY TABLE` 권한 없이 동작한다.
  * `src/intake-pg/mes-oracle.properties`에 정의된 원천 읽기 예산 `source_read_rate` 20000 rows/s에 맞춰 읽기 속도를 조절한다.
  * 마지막 스냅샷 레코드의 오프셋은 `{commit_scn=null, snapshot_scn=S, snapshot=INITIAL, snapshot_completed=true, scn=S}` 형태이며, 스냅샷 기준점은 S다.
* 공백(Gap) 감지 및 대응 체계는 다음과 같다.
  * LogMiner는 재시작 SCN 이후의 아카이브 또는 온라인 redo를 필요로 하지만, RMAN이나 DBA는 수집기와 무관하게 아카이브 redo를 삭제할 수 있다.
  * 시작 시 커서의 재시작 SCN을 원천에 남아 있는 가장 오래된 redo(`V$ARCHIVED_LOG` 중 삭제되지 않은 항목, `V$LOG`)와 비교한다.
  * 재시작 SCN이 더 오래되었거나 Debezium의 오프셋 또는 스키마 히스토리가 누락된 경우, `GAP`을 기록하고 툼스톤을 포함한 새 스냅샷 재동기화를 수행한다.
  * 커넥터가 동작 중 redo 누락으로 중단되는 경우에도 `GAP`을 기록한다.
* 유휴 증명(Idle proof) 원리는 다음과 같다.
  * Debezium 3.7의 `BufferedLogMinerStreamingChangeEventSource` 동작에 따라, 버퍼에 대기 중인 트랜잭션이 없으면 하트비트 오프셋 `scn`은 마이닝된 가장 높은 커밋 SCN을 나타내며, 버퍼에 트랜잭션이 있으면 가장 오래된 버퍼 트랜잭션의 바로 직전 SCN을 가리킨다.
  * 수집기 내에 열려 있는 트랜잭션이 없으면 해당 SCN까지 수집된 모든 트랜잭션이 싱크에 반영되었음이 보장되므로, 대사기의 대기 위치 W에 도달하면 `sink_cursor.quiet_pos`를 기록한다.
  * 하트비트 오프셋 `scn`은 수집 대상 여부와 관계없이 마이닝된 트랜잭션의 커밋에 의해서만 전진하므로, W에 도달하려면 W 이후의 커밋이 필요하다.
* 수집 계정 권한은 다음과 같이 구성했다.
  * `experiments/vslice/mes_env_oracle.py`의 `capture` 명령을 통해 `C##VERDANDI_CAPTURE` 계정을 설정했다.
  * 계정에 부여한 기본 권한은 `CREATE SESSION`, `SET CONTAINER`, `LOGMINING`, `SELECT ANY TRANSACTION`, `SELECT_CATALOG_ROLE`이다.
  * 12개 V_$ 뷰(`V_$DATABASE`, `V_$LOG`, `V_$LOG_HISTORY`, `V_$LOGMNR_LOGS`, `V_$LOGMNR_CONTENTS`, `V_$LOGMNR_PARAMETERS`, `V_$LOGFILE`, `V_$ARCHIVED_LOG`, `V_$ARCHIVE_DEST_STATUS`, `V_$TRANSACTION`, `V_$MYSTAT`, `V_$STATNAME`)에 대해 `SELECT` 권한을 부여했다.
  * 프로시저 권한으로 `EXECUTE ON DBMS_LOGMNR`을 부여했다.
  * 상기 권한은 모두 `CONTAINER=ALL`로 부여했고, 계정에 `CONTAINER_DATA=ALL`을 설정했다.
  * 대상 테이블 권한은 `FREEPDB1`의 `VERDANDIMES.LOT`, `INSPECTION`, `DEFECT`, `MES_AUDIT`에 한정하여 `SELECT` 및 `FLASHBACK`을 부여했다.
  * 공통 프로파일을 통해 최대 세션을 4개로 제한했다.
  * Debezium 공식 문서의 권장 목록과 비교하여 `CREATE TABLE`, `CREATE SEQUENCE`, 테이블스페이스 할당량(`tablespace quota`), `LOCK ANY TABLE`, `EXECUTE_CATALOG_ROLE`, `EXECUTE ON DBMS_LOGMNR_D`, `SELECT ANY TABLE`, `FLASHBACK ANY TABLE` 권한을 모두 제외했다.
* 첫 버전 제외 항목은 다음과 같다.
  * 컬럼 구성이 달라지는 신규 승인 버전은 시작 시 거부한다.
  * 운영자 재수집 요청(`sink_resync_request`)은 지원하지 않으며 `resync_request_unsupported` 로그를 남긴다.

## 3. 확인에서 찾아 고친 결함
* 1. 수집 스트림이 비어 있던 결함(`실행 b`)을 발견하여 해결했다.
  * 원인: `log.mining.query.filter.mode=in` 설정 시 Debezium은 스키마 및 테이블 포함 목록을 LogMiner 쿼리의 `IN` 절 리터럴 이름으로 직접 삽입하는데, 수집기가 정규식 이스케이프 문자열(`\Q..\E`)을 전달하여 어떤 변경 사항도 일치하지 않았다.
  * 현상: 스냅샷은 정상 완료되고 하트비트로 오프셋도 전진했으나, 원천에 901건의 감사 트랜잭션이 기록되는 동안 싱크 트랜잭션은 0건으로 유지되었다.
  * 조치: 정규식 이스케이프를 제거하고 이름을 그대로 전달하도록(`OracleMain.plain`) 수정했으며, 일반 식별자인지에 대한 검증은 유지했다.
* 2. 유휴 단계 대기 위치 미도달 결함(`실행 c`)을 해결했다.
  * 원인: 마지막 커밋이 발생한 이후에 대기 위치 W를 조회하여 하트비트 판독값이 확인 단계의 60초 내내 W 미만에 머물렀다.
  * 측정: 별도 유휴 측정 결과, 수집 대상 외 테이블에 대한 커밋이 하트비트 판독값에 반영되기까지 1.8초가 걸렸으며, 조용한 원천에서 그 다음 전진은 약 107초 뒤 데이터베이스 자체의 내부 커밋에서 발생했다.
  * 조치: 하네스에서 W를 먼저 설정한 뒤 수집 대상 외 테이블에 커밋을 수행하도록 순서를 바로잡았으며, 이는 청크 문장 실행 전에 s를 읽어 W로 삼고 쓰기를 지속하는 대사기의 실제 처리 순서와 일치한다.
* 3. 유휴 상태에서의 오프셋 정체 결함(동일 측정에서 발견)을 해결했다.
  * 원인: 하트비트 레코드를 처리 완료로 표시하지 않아 수집 대상 변경이 없는 동안 Debezium 저장 오프셋과 싱크 커서의 `resume text`가 갱신되지 않았다.
  * 영향: 장시간 유휴 상태가 지속된 뒤 아카이브가 정리되면 기동 시점 검사에서 불필요하게 `GAP`을 판정하고 재동기화를 수행할 위험이 있었다.
  * 조치: 열려 있는 트랜잭션이 없을 때 하트비트를 처리 완료로 표시하고, 커서의 `resume text`가 최대 10초 주기로 재시작 SCN을 따라가도록 `Sink.resumeAt`을 추가했다.
* 4. 동일 커밋 SCN 공유 트랜잭션에 대한 방어 조치를 구현했다. 이는 실제로는 관측되지 않은 사전 방어 조치다.
  * 배경: 복수의 트랜잭션이 동일한 커밋 SCN을 공유할 수 있으며, 이 경우 상태 보호 가드(`src_pos`, `src_seq`)에서 나중 트랜잭션의 변경이 더 작은 `src_seq`를 가지면 동일 행에 대한 반영이 거부될 수 있었다.
  * 조치: 발행 순서에 따라 커밋 SCN당 단일 `src_seq` 시퀀스를 이어서 부여하도록 개선했으며, 재기동 후에도 `sink_txns`를 참조하여 시퀀스가 이어지도록 `Sink.seqAfter`를 구현했다.
  * 결과: `실행 e`에서는 총 2,102건의 싱크 트랜잭션 중 커밋 SCN을 공유한 사례가 0건이었다.
* 5. 빌드 의존성 결함을 수정했다.
  * 원인: `debezium-connector-oracle`이 운영 중단된 `maven.java.net` 저장소에만 존재하는 사전 릴리스 `javax.xml.bind:jaxb-api` POM을 참조하여 빌드 오류가 발생했다.
  * 조치: `src/intake-pg/pom.xml`에서 해당 의존성을 제외(`exclude`) 처리했으며, 다른 의존성을 통해 `jaxb-api` 2.3.1 버전이 정상 공급됨을 확인했다.

## 4. 확인 방법
* 확인 하네스 및 도구 구성은 다음과 같다.
  * 하네스 스크립트 `experiments/vslice/m2_oracle_collector.py`를 사용하여 `initial`, `kill`, `redo`, `idle` 단계를 순차적으로 실행했으며, `--steps` 및 `--without GRANT` 옵션을 지원한다.
  * 어댑터로 `experiments/cdc/engine_oraclemes.py`를 사용했다.
  * 검증기로 `verdandi-cdc verify oraclemes`를 사용했으며, 검증기의 Oracle 구현(`src/cdc/mes_db_oracle.go`)은 대문자 식별자를 사용하고 대사기의 시간 표현 규격에 맞춘 `JSON_OBJECT`를 생성한다.
* `실행 e` 시작 시점의 원천 데이터 건수는 다음과 같다.
  * `LOT` 테이블은 82,323건이다.
  * `INSPECTION` 테이블은 590,322건이다.
  * `DEFECT` 테이블은 67,666건이며 스냅샷 대상 합계는 740,311건이다.
  * `MES_AUDIT` 테이블은 109,072건이며 수집 대상이지만 스냅샷 대상에는 포함되지 않는다.
* 단계별 확인 절차는 다음과 같이 수행했다.
  * `initial`: 초기 동기화(스냅샷) 완료 후 30초 동안 MES 부하(초당 30 트랜잭션, 4개 연결)를 인가했다.
  * `kill`: 40초 동안 부하를 인가하면서 15초 시점에 수집기 프로세스를 강제 종료(`kill`)하고 5초 후 재시작하여 복구 과정을 확인했다.
  * `redo`: 수집기를 중지한 상태에서 15초간 부하를 인가하고, `ALTER SYSTEM ARCHIVE LOG CURRENT`를 5회(redo 그룹 수 + 1) 실행하여 온라인 redo가 재시작 SCN을 넘어가도록 순환시킨 뒤, RMAN `DELETE NOPROMPT ARCHIVELOG ALL`로 아카이브 redo를 모두 제거하고 수집기를 시작했다.
  * `idle`: W = `CURRENT_SCN`으로 설정한 뒤 수집 대상 외 테이블에 트랜잭션 1건을 커밋하고 최대 60초 동안 대기했다.
* 부가 확인 절차는 다음과 같다.
  * 각 실행 전후에 수집 계정(`C##VERDANDI_CAPTURE`)이 CDB 루트와 PDB에서 소유한 객체 수를 조회하여 기록했다.
  * 모든 실행은 공유 측정 잠금 `D:/vs/measure.lock`을 획득한 상태로 진행했다.

## 5. 결과
* 요약 결과 파일은 `experiments/vslice/results/m2-oracle-collector.json`에 저장되었으며, 원시 로그는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-collector-1/`에 보존되었다.
* `실행 e`의 단계별 확인 결과는 다음과 같다.

| 단계 | 확인 내용 | 결과 | 따라잡기 s |
| :--- | :--- | :--- | :--- |
| initial | 초기 동기화(스냅샷 740,311행) 및 30초 부하 수집 | 통과 (state_equal true, 불일치 0, 감사 트랜잭션 901건 전수 수집) | 21.3 |
| kill | 40초 부하 중 15초 시점 강제 종료 후 5초 뒤 재시작 | 통과 (state_equal true, 감사 트랜잭션 2,102건 전수 수집) | 20.7 |
| redo | 수집기 정지 중 재시작 SCN 이후 redo 제거 | 통과 (시작 시 GAP 감지, 재동기화 746,188행, 툼스톤 39건, state_equal true) | 22.9 |
| idle | W 4,470,111 설정 후 수집 대상 외 커밋 | 통과 (5.1초 만에 quiet_pos 도달) | - |

* 세부 측정 및 관측 지표는 다음과 같다.
  * `initial`: 초기 동기화에 60.1초가 소요되었으며, 스냅샷 처리 속도는 최대 20,068 rows/s로 예산 설정값(20,000 rows/s)에 부합했다.
  * `redo`: 재시작 SCN은 4,464,438이었고 잔여 온라인 redo의 최소 SCN은 4,465,918이었다. 기동 시 "redo unavailable" 사유로 `gap_detected` 이벤트가 발생했으며, 기록된 커버리지는 `INITIAL_SNAPSHOT,GAP,GAP_RESYNCED`였다.
  * `idle`: 수집 대상 테이블의 변경 없이도 `resume text`가 4,470,061에서 4,470,130으로 정상 전진했다.
  * 읽기 전용 확인: 모든 실행의 시작 전과 종료 후에 수집 계정이 CDB 루트 및 PDB에서 소유한 객체 수는 0개로 유지되었다.
  * 재개 특이 사항: `실행 c`에서는 kill 단계 재기동 시 트랜잭션 중간에서 재개되어 END만 도착한 사례(`resume_end_skipped` 1건)가 있었으나 MySQL과 동일한 방식으로 안전하게 처리되었고 `실행 e`에서는 0건이었다.
  * 쓰기 부하: 세 차례의 부하 단계 모두에서 실패 0건, 누락 0건을 기록했다. 쓰기 지연 시간은 p50 7.6~8.2 ms, p99 11.3~13.4 ms였으며 부하율이 초당 30건이므로 지연 시간 측정 목적의 수치는 아니다.
* `initial` 및 `kill` 단계에서 진행한 권한 제거 확인 실행 결과는 다음과 같았다.
  * `EXECUTE_CATALOG_ROLE`을 제거하고 실행한 결과 두 단계 모두 통과했다(`experiments/vslice/results/m2-oracle-collector-without-execute-catalog-role.json`). 이에 따라 해당 권한을 최종 계정 설정에서 제외했다.
  * `SELECT_CATALOG_ROLE`을 제거하고 실행한 결과 커넥터가 시작 시 `V$PARAMETER` 조회에서 ORA-00942 오류를 내며 기동에 실패했다. 이에 따라 해당 권한은 필수 권한으로 유지했다.
  * `EXECUTE ON DBMS_LOGMNR_D`는 어떤 실행에서도 부여되지 않았다.

## 6. 변경 파일
* `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: Debezium Oracle 수집기를 구동하는 신규 진입점 파일이다.
* `src/intake-pg/src/main/java/verdandi/intake/Main.java`: `Sink.seqAfter`, `seqBase`를 통한 변경 적용, `Sink.resumeAt` 메서드를 추가했다.
* `src/intake-pg/mes-oracle.properties`: Oracle 수집기 동작을 위한 신규 속성 정의 파일이다.
* `src/intake-pg/pom.xml`: `debezium-connector-oracle`, `ojdbc11` 23.26.1.0.0 의존성을 추가하고 미지원 저장소의 `jaxb-api`를 제외 처리했다.
* `experiments/vslice/mes_env_oracle.py`: Oracle 수집 계정 설정과 `capture --without` 옵션을 추가했다.
* `experiments/vslice/m2_oracle_collector.py`: 수집기 4개 확인 단계를 수행하는 신규 하네스 스크립트다.
* `experiments/cdc/engine_oraclemes.py`: Oracle MES CDC 엔진 어댑터를 신규 구현했다.
* `experiments/vslice/vslice.py`: `oraclemes` 대상의 원천 행 수 집계 기능을 추가했다.
* `src/cdc/main.go`, `src/cdc/mes.go`, `src/cdc/mes_db_oracle.go`: `oraclemes` 대상 쓰기 부하(`writer`)와 검증(`verify`) 분기를 추가했다.

## 7. 한계와 후속 항목
* 이번 확인에서 초기 동기화, 강제 종료 후 재기동, redo 제거 후 `GAP` 감지 및 재동기화, 유휴 대기 위치 도달, 수집 계정에 의한 원천 쓰기 0건, 축소한 권한 목록으로의 동작을 확인했다.
* 읽기 전용 모드는 Debezium 공식 문서상 인큐베이팅 단계이며 대기(standby) 데이터베이스용으로 분류되어 있다. 이번 확인에서는 주(primary) 데이터베이스에서 수 분 동안 정상 동작함을 확인했으나, 장시간 운영 시의 안정성은 후속 확인(cut 및 예산, 복구)을 통해 확인해야 한다.
* Debezium 문서는 축소 가능하다고 명시된 것 외의 권한을 수정하지 않도록 경고한다. `EXECUTE_CATALOG_ROLE`의 제외는 이번 실행 결과(실행 `e`의 4개 단계 전체, 권한 실행의 `initial` 및 `kill`)에 근거하며, 후속 단계(cut 및 예산, 복구)에서 다시 확인한다.
* 대기 위치 W 이후 원천에 아무런 커밋이 없는 경우, 유휴 증명은 데이터베이스 자체의 다음 내부 커밋(실측 약 107초)까지 대기하게 되므로 한산한 Oracle 원천에서 대사기 대기 시간이 그만큼 길어질 수 있다.
* 원천의 `UNDO_RETENTION`을 초과하여 장시간 이어지는 속도 조절 스냅샷 읽기는 ORA-01555 오류를 일으킬 위험이 있으나, 이번 확인에서는 시험하지 않았다.
* 컬럼 부분 집합 승인 시의 컬럼 이름 형식(`column.include.list`)은 확인하지 않았으며, 이번 확인에서는 `columns=*` 설정을 사용했다.
* 후속 작업 항목: TLS 구성(4단계), cut 및 예산 확인(5단계), 복구, 인벤토리(inventory), 모니터링 메트릭 및 DBA 점검 목록(6단계), 대사기 R1~R8 확인(7단계)을 순차적으로 진행한다.
