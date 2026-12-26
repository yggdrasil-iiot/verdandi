# 핵심 약속 확인 묶음 — Oracle (2026-11-13)

## 0. 문서 성격
- 본 문서는 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` 2절 6단계에 명시된 Oracle 대응 엔진 확인 묶음의 실행 기록이다.
- 분류: 등록 외 (unregistered short check) 확인이다.
- 수행 일자: 2026-11-13이다.
- 범위: 장애 복구(recovery), 원천 작업 목록 생성 및 철수(inventory and withdrawal), 제어기의 원천 수집 지표(capture metrics), 원천 DBA 점검 목록 및 핵심 약속 확인 기록을 포괄한다.
- 원천 환경:
  - 원천 인스턴스: `verdandi-prot-oracle` (`Oracle AI Database 26ai Free 23.26.3`, `ARCHIVELOG` 모드, 200 MB 온라인 리두 그룹 4개, 8 GB FRA, `RMAN` 운용)
  - PDB: `FREEPDB1`
  - 스키마: `VERDANDIMES`
  - 대상 테이블: 보존 대상 테이블인 `LOT`, `INSPECTION`, `DEFECT` 및 검증 보조용 `MES_AUDIT`
  - 수집기: `verdandi.intake.OracleMain` (`Debezium Oracle connector 3.7.0.Final` 기반, `LogMiner` 엔진, `log.mining.read.only=true`, `snapshot.locking.mode=none`). 1~9절 수치는 `log.mining.strategy=online_catalog`로 실행한 결과이고, 현재 수집기는 PR #46 이후 `hybrid`를 쓰며, `hybrid` 재실행 결과는 10절에 있다.
  - 수집기 연결: 릴레이 컨테이너 `verdandi-prot-oracle-tcps`(`127.0.0.1:58241` -> `2484`)를 경유하여 TCPS(`ssl_mode verify_identity`)로 연결된다.
  - Go 구성요소: 대사기(`verdandi_reconcile`) 및 제어기 감시자(`verdandi_monitor`)는 일반 리스너(`127.0.0.1:58240`)를 통해 원천에 연결된다.
- 실행 명령:
  `python experiments/vslice/core_check.py <out-dir> --bin-dir <dir> --engine oraclemes`
- 원시 데이터 경로:
  `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-core-1/`
- 요약 결과 파일:
  `experiments/vslice/results/core-check-oracle.json`
- 생성된 원천 작업 목록 파일:
  `experiments/vslice/results/core-check-inventory-oracle.md`

## 1. 요약
- Oracle 환경에서 Verdandi의 7개 핵심 약속 준수 여부를 확인하였으며, 7개 약속 모두 `PASS` 판정을 기록하였다.
- 부문별 소요 시간:
  - 단위 시험(`unit`): 5.3 s
  - 예산 강제(`budget`): 340.0 s
  - cut 확인(`cut`): 639.7 s
  - 장애 복구(`recovery`): 482.5 s
  - 원천 작업 목록 및 철수(`inventory`): 첫 실행 811 s (결함 3으로 인해 1개 항목 실패), 원천 작업 목록 단독 재실행(`--parts inventory`, 앞선 4개 부문 결과 재사용) 811.0 s 소요되었다.
- 수집기, 대사기, 감시자가 원천에 영구 객체 쓰기나 미인가 작업을 유발하지 않고 통제된 예산 하에서 정상 동작함을 확인하였다.

## 2. 묶음 구성과 Oracle 대응
- 별칭(Aliases) 대응 관계:
  - `snapshot_granted_before_slot` -> `snapshot_granted_before_stream`
  - `stop_collector_slot_inactive_30s` -> `stop_collector_sessions_30s`
  - `inventory_one_slot_by_verdandi` -> `inventory_one_logminer_session`
- Oracle 대응 구성요소:
  - 문장 로그(statement log) -> Unified Auditing (통합 감사)
  - 활동 세션(activity) -> `v$session`
  - 복제 슬롯(replication slot) -> LogMiner 세션 `v$logmnr_session` (마이닝 수집기당 1개)
  - LSN -> SCN (10진수 SCN 체계)
- 제어기 수집 지표와 감시자 계정:
  - 감시자 전용 계정 `verdandi_monitor`: `FREEPDB1` 로컬 계정이며 프로파일 `verdandi_monitor_p`(`SESSIONS_PER_USER 1`)를 적용받는다. 최소 권한 원칙에 따라 `CREATE SESSION` 및 `SYS.V_$DATABASE`, `SYS.V_$LOG`, `SYS.V_$ARCHIVED_LOG`에 대한 `SELECT` 권한만 부여받았고, 업무 테이블인 `VERDANDIMES.LOT` 조회를 시도하면 `ORA-00942`가 발생한다.
  - 지표 수집 루프(`src/capture_metrics_oracle.go`): `verdandi_monitor` 계정으로 매 초 원천 상태를 조회한다.
  - SCN 및 리두 상태 판정: `V$DATABASE`의 `current_scn`과 잔류 리두의 최저 SCN(`V$ARCHIVED_LOG` 중 미삭제 `status A` 행 및 `V$LOG`의 `MIN(first_change#)`)을 비교한다. 싱크 재시작 SCN이 최저 SCN 이상이면 `wal_status`를 `reserved`, 미만이면 `lost`, 식별되지 않으면 `missing`으로 보고한다.
  - 지연 지표: Oracle은 바이트 거리 산출이 불가능하므로 `sink_lag_bytes`는 `-1`로 설정하고 신규 필드인 `sink_lag_scn`(`current SCN - sink SCN`)을 계산하여 지연시간과 뒤처짐을 추적한다.

## 3. 약속별 결과
| # | 약속 | 판정 | 근거 수치 |
|---|---|---|---|
| 1 | 소비자는 원천에 추가 작업을 유발하지 않는다 | PASS | 소비자 1/3/6 동시 실행(각 40 s) 동안 원천 세션 수 동일(`C##VERDANDI_CAPTURE` 2개, `VERDANDI_MONITOR` 1개), LogMiner 세션 1개 유지. Verdandi 계정의 감사된 테이블 읽기 0건, 신규 연결 0건. 감사 문장은 40 s당 약 456~504건(마이닝의 딕셔너리 및 V$ 읽기) 및 39~40건(감시자, 초당 1회)으로 소비자 수와 무관. 모든 소비자 성공 및 Python 결과와 일치. |
| 2 | 모든 원천 읽기는 강제되는 예산 하에서 수행된다 | PASS | 측정 전용 무예산 실행(`U`) 시 최고 속도 40,400 rows/s. 예산 미설정(`N`) 시 `BUDGET_NOT_SET` exit 2 및 수집 세션 미개방. 로컬 예산 10,000 rows/s(`L`) 시 최고 속도 10,102 rows/s (1.01x). 제어기 예산 8,000 rows/s(`C`) 시 `SOURCE_READ_BUSY` 대기 29.1 s 후 최고 속도 8,079 rows/s (1.01x), 대기 중 전송 0 바이트. 대사기 예산 20,000 rows/s 하에서 846,279행을 621.3 s에 순회(예산 기준 최소 소요 42.3 s). |
| 3 | 원천 읽기 허가는 연산 모드와 분리된 계약이다 | PASS | 다른 보유자가 허가를 가진 동안 `SOURCE_READ_BUSY`로 거부된 뒤 29.1 s 대기 후 허가(`C`). 수집기 초기 동기화는 `snapshot_permit_wait` -> `snapshot_permit_granted` 후 시작. 단위 시험 통과. |
| 4 | 실패는 항상 가시적이다 | PASS | 수집기 강제 종료 3회(쓰기 부하 7,501 커밋, 실패 0건), 싱크 상태 일치(누락 0, 상이 0, 추가 0, 싱크 트랜잭션 7,501 = 감사 트랜잭션). 초기 스냅샷 1회(`INITIAL_SNAPSHOT`), 중복 63건 건너뜀, 따라잡기 29.7 s. 작업자 종료 및 제어기 종료 작업 1회 발행(제어기 종료 재제출 `IDEMPOTENT`). 6개 cut(4개 live) 모두 이력과 일치, 반복 요청 시 등록된 cut 반환, 공백(GAP)이 열린 동안 cut 거부(`open_gap`), 1건 `GAP_RESYNCED`, 재확인 일치. 오프라인(원천 컨테이너 정지, `source_ok false`, 모드 `NORMAL`)에서 보존 범위보다 새 요청(`required 5230797`, 보존 5230796까지)은 `REJECTED NOT_YET_RETAINED`, 요구보다 오래된 스냅샷(`5125964 < 5174310`)은 `REJECTED SNAPSHOT_OLDER_THAN_REQUIRED`, 예산 내 오프라인 소비자는 성공. |
| 5 | 중단·철수 시 제한된 시간 안에 원천 작업과 자원을 해제한다 | PASS | 구성요소 강제 종료 시 대사기 세션 0.23 s 만에 해제, 원천 읽기 허가(lease)는 강제 종료 후 8.98 s 만에 해제. 수집기 세션 0.22 s 및 LogMiner 세션 0.22 s 만에 해제. 감시자 세션 0.22 s 만에 해제. 이후 15 s 동안 Verdandi 감사 행위 0건 및 세션 0개 유지. 철수 시 열린 세션 `ALTER SYSTEM KILL SESSION ... IMMEDIATE`로 0.22 s 만에 해제, 모든 사용자 및 프로파일 `DROP` 성공, 잔여 계정·프로파일·세션·소유 객체 0개. |
| 6 | 실행 결과로부터 원천 작업 목록을 생성한다 | PASS | `v2_inventory_withdraw_oracle.py` 실행을 통해 `experiments/vslice/results/core-check-inventory-oracle.md` 자동 생성. 감사 추적에서 `C##VERDANDI_CAPTURE`(12,722건 문장), `VERDANDI_RECONCILE`(355건), `VERDANDI_MONITOR`(769건) 작업 분류 확인. 영구 객체 쓰기 0건, LogMiner 세션 1개(수집 계정), Verdandi 소유 객체 0개, 카탈로그에서 계정·권한·설정 수집. |
| 7 | 예산을 낮추면 원천 교란이 감소한다 (부분: 원천 읽기 속도만, 지연시간은 단계 4) | PASS | 원천 읽기 속도 순서 `U`(40,400 rows/s) > `L`(10,102 rows/s) > `C`(8,079 rows/s) 확인. (원천 지연시간 영향 평가는 단계 4 항목). |

## 4. 원천 작업 목록
- 원천 데이터 규모 및 동기화:
  - `LOT`: 96,336행
  - `INSPECTION`: 671,642행
  - `DEFECT`: 78,301행
  - 보존 대상 3개 테이블 총합 846,279행이다.
  - 초기 동기화: `snapshot_permit_wait` 후 `snapshot_permit_granted`를 거쳐 78.2 s 동안 진행되었다 (허가 속도 20,000 rows/s).
  - 쓰기 부하: 1,501개 커밋이 발생하였고 수집기의 변경 따라잡기는 29.0 s 소요되었다.
- 대사기 순회 검증:
  - 제어기 예산 초당 20,000행 하에서 읽기 허가를 획득하였다.
  - 전체 846,279행에 대한 1회 전체 순회를 621.3 s 만에 완료하였다 (예산 기준 최소 소요 시간은 42.3 s).
  - 순회 중 원천과 싱크 간 불일치 0건, 거부 0건으로 기록되었다.
- 감사 추적(Unified Auditing) 기반 문장 목록:
  - `C##VERDANDI_CAPTURE`: 연결 4회, 세션 9개, 문장 12,722건(읽기 12,068건, `DBMS_LOGMNR.add_logfile` 등 LogMiner 호출 612건, 세션 작업 30건, 세션 임시 쓰기 12건), 거부 0건이다. 데이터 딕셔너리 외에 읽은 업무 테이블은 `VERDANDIMES.LOT`, `INSPECTION`, `DEFECT`로 한정되었다.
  - `VERDANDI_RECONCILE`: 연결 1회, 문장 355건(읽기 351건, 세션 작업 4건)이며 대상 테이블 `LOT`, `INSPECTION`, `DEFECT`만 읽었다.
  - `VERDANDI_MONITOR`: 연결 1회, 문장 769건(읽기 766건, 세션 작업 3건)이며 업무 테이블 읽기는 0건으로 확인되었다.
  - 영구 객체 쓰기 0건이다.
  - LogMiner 세션 수: 실행 전 0개, 실행 중 1개이다.
  - Verdandi 계정 소유 객체: 0개이다.
- 세션 임시 쓰기 12건 분석:
  - `DBMS_LOGMNR` 호출 시 발생하는 내부 재귀 SQL(바인드 변수 `:B1` 등)로 `SYS.LOGMNR_GT_TAB_INCLUDE$`, `SYS.LOGMNR_GT_USER_INCLUDE$`, `SYS.LOGMNR_GT_XID_INCLUDE$`에 대해 실행된 `DELETE` 문장이다.
  - `DBA_TABLES` 확인 결과 해당 테이블들은 `SYS` 소유이며 `TEMPORARY = Y`, `DURATION = SYS$SESSION`으로 정의된 세션 전용 글로벌 임시 테이블이다.
  - 세션 종료 시 데이터가 소멸하므로 원천의 영구 상태를 변경하지 않는다. 원천 작업 목록에서는 이를 별도 유형(`session_temp_write`)으로 분류하여 기록하였으며, `inventory_temp_writes_logminer_only` 확인 항목(수집 계정만 수행, 대상은 `SYS.LOGMNR_GT_*`에 국한)을 통과하였다.
- 카탈로그 및 계정 권한 전수 검증:
  - `C##VERDANDI_CAPTURE`: `CDB$ROOT` 및 `FREEPDB1`(`con_id` 1 및 3)에 존재하는 공통 사용자이며 프로파일 `C##VERDANDI_CAPTURE_P`(`SESSIONS_PER_USER 4`)가 적용되었다.
    - 보유 권한: `CREATE SESSION`, `SET CONTAINER`, `LOGMINING`, `SELECT ANY TRANSACTION`, `SELECT_CATALOG_ROLE`, `EXECUTE ON SYS.DBMS_LOGMNR`, `SYS.V_$DATABASE`, `V_$LOG`, `V_$LOG_HISTORY`, `V_$LOGMNR_LOGS`, `V_$LOGMNR_CONTENTS`, `V_$LOGMNR_PARAMETERS`, `V_$LOGFILE`, `V_$ARCHIVED_LOG`, `V_$ARCHIVE_DEST_STATUS`, `V_$TRANSACTION`, `V_$MYSTAT`, `V_$STATNAME`에 대한 `SELECT` (`CONTAINER = ALL`), `CONTAINER_DATA = ALL`. 그리고 `FREEPDB1` 내 4개 테이블(`LOT`, `INSPECTION`, `DEFECT`, `MES_AUDIT`)에 대한 `SELECT` 및 `FLASHBACK`이다.
    - 미보유 권한 (3단계에서 축소한 목록): 쓰기 권한(`CREATE TABLE`, `CREATE SEQUENCE`, 테이블스페이스 할당량 quota), `LOCK ANY TABLE`, `EXECUTE_CATALOG_ROLE`, `EXECUTE ON DBMS_LOGMNR_D`, `SELECT ANY TABLE`, `FLASHBACK ANY TABLE`이 모두 부여되지 않았음을 확인하였다.
  - `VERDANDI_RECONCILE`: `FREEPDB1`(`con_id` 3) 로컬 사용자, 프로파일 `verdandi_reconcile_p`(`SESSIONS_PER_USER 1`).
    - 보유 권한: `CREATE SESSION`, `LOT`, `INSPECTION`, `DEFECT`에 대한 `SELECT` 및 `FLASHBACK`, `SYS.V_$DATABASE`에 대한 `SELECT`이다.
  - `VERDANDI_MONITOR`: `FREEPDB1`(`con_id` 3) 로컬 사용자, 프로파일 `verdandi_monitor_p`(`SESSIONS_PER_USER 1`).
    - 보유 권한: `CREATE SESSION`, `SYS.V_$DATABASE`, `V_$LOG`, `V_$ARCHIVED_LOG`에 대한 `SELECT`이다.
- 원천 설정값 검증:
  - `log_mode`: `ARCHIVELOG`
  - `supplemental_log_data_min`: `YES`
  - `force_logging`: `NO`
  - `db_recovery_file_dest_size`: `8 GB`
  - `undo_retention`: `900`
  - 온라인 리두 그룹: 4개 (각 200 MB)
  - supplemental logging: `LOT`, `INSPECTION`, `DEFECT`, `MES_AUDIT`에 대해 `ALL COLUMN LOGGING` 적용을 확인하였다.

## 5. 중단과 철수
- 비정상 종료 시 자원 해제 시간:
  - 대사기 강제 종료: 대사기 세션은 0.23 s 만에 소멸하였고, 원천 읽기 허가(lease)는 프로세스 종료 후 8.98 s 만에 해제되었다.
  - 수집기 강제 종료: 수집기 세션은 0.22 s, 수집기가 점유하던 LogMiner 세션은 0.22 s 만에 해제되었다.
  - 제어기 감시자 강제 종료: 기존 1개 유지되던 감시자 세션이 0.22 s 만에 소멸하였다.
  - 종료 후 15 s 동안 감사 로그에 Verdandi 관련 동작이 0건 기록되었고 잔류 세션도 0개임을 확인하였다.
- 철수 절차 및 검증:
  - 각 계정이 활성 세션을 1개씩 보유한 상태(`sqlplus`에서 `DBMS_SESSION.SLEEP` 실행)에서 철수를 진행하였다.
  - 활성 세션 해제: 각 세션에 대해 `ALTER SYSTEM KILL SESSION '<sid>,<serial#>' IMMEDIATE`를 실행하였다. Oracle은 `ORA-00031 session marked for kill`을 반환하였으나, `v$session` 조회 결과 0.22 s 만에 모든 세션이 정리되었다.
  - 계정 및 프로파일 삭제:
    - `FREEPDB1` 컨테이너: `DROP USER verdandi_reconcile CASCADE`, `DROP USER verdandi_monitor CASCADE`, `DROP PROFILE verdandi_reconcile_p`, `DROP PROFILE verdandi_monitor_p` 실행 성공하였다.
    - `CDB$ROOT` 컨테이너: `DROP USER C##VERDANDI_CAPTURE CASCADE`, `DROP PROFILE C##VERDANDI_CAPTURE_P` 실행 성공하였다.
  - 철수 완료 후 원천 상태: Verdandi 관련 계정, 프로파일, 세션, 소유 객체가 모두 0개임을 확인하였다.
  - Oracle 공식 문서에 명시된 바와 같이 활성 세션이 연결된 계정에 대해 `DROP USER`를 실행하면 `ORA-01940` 오류가 발생하므로, `docs/SOURCE-DBA-CHECKLIST-ORACLE.md`는 세션을 먼저 종료한 후 계정을 삭제하도록 적었다 (이번 확인에서는 활성 세션 상태에서의 삭제 실패를 직접 유도하지는 않았다). 본 실행 전 단독 사전 확인에서도 동일한 결과가 도출되었다.
  - 확인 종료 후 복구: `mes_env_oracle.py accounts` 명령을 실행하여 계정 환경을 정상 복구하였다.

## 6. 실행 중 발견하여 고친 것
1. 결함 1: 원천 컨테이너 재시작 시 TCPS 미유지 현상
   - 현상: 첫 복구 실행은 오프라인 단계에서 원천 컨테이너를 재시작하였고(이 실행은 결함 2로 중단), 이어진 두 번째 실행의 수집기가 시작 시 TLS 핸드셰이크에 실패하여 연결되지 못하였다.
   - 원인: Oracle 컨테이너 이미지에서 `listener.ora`와 `sqlnet.ora`는 `oradata/dbconfig` 디렉터리 내부 파일을 가리키는 심볼릭 링크이며 엔트리포인트가 기동 시마다 이를 다시 링크하도록 구성되어 있다. 이전 구성 스크립트에서 `sed -i`를 사용함에 따라 `listener.ora` 심볼릭 링크가 일반 파일로 대체되었고, 컨테이너 기동 시 엔트리포인트에 의해 해당 파일이 삭제되었다.
   - 조치: `sed -i --follow-symlinks` 옵션을 적용하여 심볼릭 링크 대상을 직접 수정하도록 변경하고, `WALLET_LOCATION` 항목이 파일당 1회만 추가되도록 보완하여 컨테이너에 재적용하였다. 이후 복구 실행과 검증 묶음의 recovery 부문에서 컨테이너를 재시작한 뒤에도 수집기가 2484 포트의 TCPS로 다시 연결되었다.
2. 결함 2: 원천 인스턴스 기동 중 `wait_source` 프로세스 조기 종료 현상
   - 현상: 첫 복구 실행 도중 Oracle 인스턴스가 기동 중인 상태(`ORA-01034`)에서 `wait_source` 루프가 전체 프로세스를 즉시 종료시켰다.
   - 원인: `experiments/vslice/vslice.py`의 `oracle_rows` 함수가 오류 감지 시 예외를 던지지 않고 `sys.exit`를 호출하여 재시도 루프가 이를 포착하지 못하였다.
   - 조치: `oracle_rows`가 `sys.exit` 대신 예외(`Exception`)를 던지도록 수정하여 재시도 루프가 인스턴스 완전 기동 시점까지 정상적으로 대기를 지속하도록 개선하였다.
3. 결함 3: 첫 원천 작업 목록 실행 시 `inventory_no_write_statement` 판정 실패 현상
   - 현상: 첫 원천 작업 목록 실행에서 `inventory_no_write_statement` 확인 항목이 `False`로 판정되었다.
   - 원인: `DBMS_LOGMNR` 패키지의 내부 재귀 SQL이 `SYS.LOGMNR_GT_*$` 임시 테이블들에 대해 `DELETE` 등의 DML을 실행하여 문장 로그에 기록되었다.
   - 조치: `DBA_TABLES` 조회를 통해 해당 테이블들이 `SYS` 소유의 세션 전용 글로벌 임시 테이블(`TEMPORARY = Y`, `DURATION = SYS$SESSION`)임을 확인하였다. 이를 영구 객체에 대한 쓰기와 구분하여 고유한 `session_temp_write` 유형으로 원천 작업 목록에 분류하고, 검증 기준을 '영구 객체 쓰기 없음'으로 정립하였다. 아울러 재귀 문장이 상위 PL/SQL 호출과 문장 ID를 공유하므로 문장 텍스트별로도 고유하게 집계하도록 보완하였다.
- 추가 기록: 감사 로그의 `LOGOFF BY CLEANUP` 동작은 문장이 아닌 세션 수준 행위로 분류하여 처리하였다.

## 7. 관측
- 대사기 순회 속도와 유휴 원천의 특성:
  - 예산 기준 최소 소요 시간은 42.3 s였으나 실제 1회 전체 순회에는 621.3 s가 소요되었다.
  - 5,000행 단위 청크마다 싱크가 해당 위치까지 원천이 유휴 상태임을 검증("via quiet")하기 위해 3~5 s의 대기 시간이 발생하였다.
  - `OracleMain`의 유휴 증명은 하트비트 오프셋 SCN에 의존하며, 이는 마이닝된 트랜잭션의 커밋이 발생할 때에만 전진한다.
  - 쓰기 부하가 멈춘 상태에서는 데이터베이스의 다음 커밋까지 수 초가 걸리므로, 유휴 원천에서는 순회가 예산 범위 안에서 느리게 진행되었다(유휴 증명의 이 동작은 `OracleMain` 주석과 `docs/ORACLE-COLLECTOR-20261113.md`에 기술되어 있다).
- Unified Auditing 순수 모드 특성:
  - Unified Auditing이 순수 모드(`pure mode`)로 동작하였다.
  - Oracle 23ai/26ai에서는 플러시 프로시저를 별도로 호출하지 않아도 감사 기록이 즉시 가시화되었다.
  - 단일 문장이 접근한 객체마다 각각 1건의 감사 기록이 생성되었다.
  - 권한이 없어 거부된 읽기 시도는 `return_code 2004`로 기록되는데, 이번 실행에서는 0건으로 관측되었다.
  - 데이터베이스에 `CDB_AUDIT_UNIFIED_ENABLED_POLICIES` 뷰가 존재하지 않으므로, 활성화된 정책은 각 컨테이너의 `AUDIT_UNIFIED_ENABLED_POLICIES`를 통해 개별 확인해야 함을 확인하였다.
- 세션 강제 종료 응답:
  - `ALTER SYSTEM KILL SESSION ... IMMEDIATE` 명령은 `ORA-00031`을 반환하였으나, 실제 `v$session` 상에서는 0.22 s 만에 세션이 즉각 정리되었다.
- 제어기 스냅샷 허가 발급 상태:
  - 인벤토리 실행에서 수집기에 대한 제어기의 스냅샷 읽기 허가는 `governor_mode DEGRADED` 상태에서 발급되었다(그 상태의 원인은 이번에 확인하지 않았다).

## 8. 변경 파일
- `src/capture_metrics_oracle.go`: Oracle 환경에서 제어기 수집 지표를 수집하는 루프를 구현하고 `current_scn`, 최저 잔류 SCN, `wal_status`, `sink_lag_scn`을 매 초 산출하도록 추가하였다.
- `src/capture_metrics_oracle_test.go`: `TestIsOracleDSN`, `TestSCNValue`, `TestOracleRedoStatus`, `TestSourcePositionSCN` 등 Oracle 수집 지표 관련 단위 시험을 추가하였다.
- `src/capture_metrics.go`: `oracle://` DSN에 대해 Oracle 지표 수집 루프로 분기하고 이벤트에 `source_engine: oracle`을 전달하도록 수정하였다.
- `src/capture_metrics_mysql.go`: 10진수 SCN에 대해 `oracle-scn` 계열을 부여하여 동일 계열 간에만 최신성을 비교하도록 `sourcePosition`을 보완하였다.
- `src/internal/control/capture.go`: Oracle SCN 지연을 전달하기 위한 `SinkLagSCN` 필드(`json:"sink_lag_scn"`)를 추가하였다.
- `src/go.mod`: Oracle 데이터베이스 연결 드라이버인 `github.com/sijms/go-ora/v2 v2.9.0` 종속성을 추가하였다.
- `src/go.sum`: `github.com/sijms/go-ora/v2` 드라이버의 체크섬 항목을 갱신하였다.
- `experiments/vslice/mes_env_oracle.py`: `FREEPDB1` 전용 감시자 계정 `verdandi_monitor` 생성 정의를 추가하고 TLS 구성 시 `listener.ora` 심볼릭 링크를 보존하도록 수정하였다.
- `experiments/cdc/engine_oraclemes.py`: 일반 리스너 기반의 `monitor_dsn` 설정과 인스턴스 정상 종료 대기 시간(`-t 120`)을 반영하였다.
- `experiments/vslice/vslice.py`: Unified Auditing 기반 문장 로그, `v$session` 및 `v$logmnr_session` 조회, SCN 위치 비교, `wait_source` 대기 및 `oracle_rows` 예외 처리 등 Oracle 하네스 분기를 구현하였다.
- `experiments/vslice/s5_recovery.py`: `--engine oraclemes` 인자 처리 및 엔진 정의 정지 옵션을 반영하였다.
- `experiments/vslice/v2_inventory_withdraw_oracle.py`: Oracle 원천에 특화된 작업 목록 생성 및 자원 철수 검증 스크립트를 신규 작성하였다.
- `experiments/vslice/core_check.py`: `--engine oraclemes` 지원, Oracle 별칭 매핑, 원천 작업 목록 스크립트 연결 및 Oracle 관련 단위 시험 실행을 추가하였다.
- `src/task_service.go`: `sourcePosition`이 다루는 값 설명 주석에 Oracle SCN을 추가하였다.
- `experiments/vslice/results/core-check-oracle.json`, `experiments/vslice/results/core-check-inventory-oracle.md`: 검증 묶음 요약과 생성된 원천 작업 목록이다.
- `docs/SOURCE-DBA-CHECKLIST-ORACLE.md`: Oracle 원천 DBA 작업 목록을 신규 작성하였다.
- `docs/ENGINE-ENVIRONMENT-NOTES.md`, `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`: 관측 항목, 하네스 수정 표, 6단계 결과를 추가하였다.

## 9. 한계와 후속 항목
- 노트북 단일 컨테이너 환경에서 부문별 1회 실행된 등록 외 확인이다.
- 원천 지연시간 영향 평가는 본 확인에 포함되지 않았으며 단계 4 항목으로 분리하여 다룬다.
- 원천에 미치는 감사 정책 오버헤드 비용은 측정되지 않았다 (3개 계정의 모든 동작에 대한 감사는 확인 실행 중에만 한시적으로 활성화되었다).
- 하네스 공통 변경 사항 적용 후 PostgreSQL 및 MySQL 확인 묶음의 재실행은 수행되지 않았다 (공통 변경부는 Oracle 전용 분기, PostgreSQL/MySQL에서 이미 소문자인 테이블명의 `_bare` 소문자화, Oracle 전용 `oracle_rows` 예외 처리 등에 한정되며 전 패키지 Go 단위 시험은 통과하였다).
- Go 구성요소(대사기, 감시자)의 Oracle 연결 시 TLS 적용은 미수행 상태이며 일반 리스너를 사용하였다 (`go-ora` 드라이버의 DSN 기반 TLS 지원을 활용하는 것은 후속 과제로 둔다).
- Standby(Data Guard) 또는 RAC(Real Application Clusters) 구성은 본 확인 범위에 포함되지 않았다.
- 장시간 중단 시 필요한 보관 리두 로그(archived redo log) 보존은 원천 DBA의 보존 정책 영역이다 (제어기는 `wal_status lost`로 보고하고, 수집기는 다음 시작 시 `GAP`을 기록한 뒤 재동기화한다).
- Oracle 환경에서의 대사기 R1~R8 규칙 검증은 단계 7에서 수행될 예정이다.

## 10. `hybrid` 재실행 (2026-11-14)

### 10.1 실행 조건

- PR #46에서 `OracleMain`의 `log.mining.strategy`를 `online_catalog`에서 `hybrid`로 바꿨다. `online_catalog`에서는 `ALTER TABLE ADD` 뒤 대량 UPDATE 한 건을 LogMiner가 재구성하지 못해 수집기가 매 시작마다 같은 SCN에서 멈췄다. `docs/ORACLE-APPROVAL-APPLY-20261113.md` 9절이 이 재실행을 이전 결과를 `hybrid`로 승계하는 후속 항목으로 두었다.
- origin/main `697170f`에서 빌드한 `verdandi-fanout.exe`, `verdandi-cdc.exe`(`D:/vs/obin`)와 `src/intake-pg` 컴파일 결과를 사용했다.
- 명령은 0절과 같다: `python experiments/vslice/core_check.py <out-dir> --bin-dir D:/vs/obin --engine oraclemes`. 원천 컨테이너, 계정, TCPS 연결 경로는 0절과 같다.
- 공유 측정 잠금 `D:/vs/measure.lock`을 잡은 상태에서 실행했다.
- 원시 데이터는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-core-hybrid-2/`이다. 요약은 `experiments/vslice/results/core-check-oracle-hybrid.json`이고, 원천 작업 목록은 `experiments/vslice/results/core-check-inventory-oracle-hybrid.md`이다. 1~9절이 가리키는 `core-check-oracle.json`, `core-check-inventory-oracle.md`는 `online_catalog` 기록으로 그대로 둔다.
- 원천 데이터가 앞선 확인(R1~R8, 재수집 수명 주기, 승인 적용 등)을 거치며 늘었다. 보존 대상 3개 테이블 합계가 846,279행(1~9절)에서 1,114,084행(이번 recovery 및 대사기 순회 기준)으로 늘었다. 이 때문에 시간과 문장 수는 직접 비교하기보다 행 수와 실행 시간에 비례하는지로 본다.
- 첫 시도(`oracle-core-hybrid-1`)는 모든 부문이 수집기 시작 단계에서 끝났다. 원인은 새 작업 트리에 git에 없는 TCPS 신뢰 저장소 `experiments/vslice/tls/oracle-truststore.p12`가 없어서, `OracleMain`이 `ssl_truststore ... is not readable`로 연결 전에 거부했기 때문이다. 같은 서버 인증서로 만든 기존 신뢰 저장소를 복사한 뒤 두 번째 시도(`oracle-core-hybrid-2`)를 실행했다. 이는 기본 모드(`verify_identity`)가 신뢰 저장소 없이 평문으로 넘어가지 않는다는 것을 다시 보여준 것이기도 하다.

### 10.2 결과 비교

| 항목 | online_catalog (1~9절) | hybrid (이번) |
| :--- | :--- | :--- |
| 7개 약속 판정 | 7개 `PASS` | 7개 `PASS` |
| 부문별 소요(s) | unit 5.3, budget 340.0, cut 639.7, recovery 482.5, inventory 811.0 | unit 4.6, budget 416.0, cut 732.4, recovery 543.4, inventory 1,149.1 |
| 무예산 `U` 최고 속도 | 40,400 rows/s | 43,385 rows/s |
| 로컬 예산 10,000 `L` 최고 속도 | 10,102 rows/s (1.01x) | 10,089 rows/s (1.009x) |
| 제어기 예산 8,000 `C` 최고 속도 / 대기 | 8,079 rows/s (1.01x) / `SOURCE_READ_BUSY` 29.1 s, 대기 중 전송 0 바이트 | 8,081 rows/s (1.01x) / `SOURCE_READ_BUSY` 28.2 s, 대기 중 전송 0 바이트 |
| 예산 미설정 `N` | `BUDGET_NOT_SET` exit 2, 수집 세션 미개방 | 같음 |
| cut | 6개(4개 live) 일치, 반복 요청 시 등록된 cut 반환, `open_gap` 거부, `GAP_RESYNCED` 1건, 재확인 일치 | 같음 |
| 소비자 1/3/6 동시 실행 40 s 동안 수집 계정 감사 문장 | 456~504건 | 490/490/476건 (감시자 39건, 신규 연결 0, 업무 테이블 읽기 0, LogMiner 세션 1) |
| 수집기 강제 종료 3회 | 쓰기 7,501 커밋, 누락·상이·추가 0, 중복 63건 건너뜀, 따라잡기 29.7 s, 초기 스냅샷 1회 | 쓰기 7,501 커밋, 누락·상이·추가 0, 중복 28건 건너뜀, 따라잡기 35.1 s, 초기 스냅샷 1회 |
| 오프라인 거부 | `NOT_YET_RETAINED`, `SNAPSHOT_OLDER_THAN_REQUIRED`, 예산 내 오프라인 소비자 성공 | 같음 (`required 8549422` > 보존 8549421, 스냅샷 `8429370 < 8481231`) |
| inventory 초기 동기화 / 따라잡기 | 78.2 s / 29.0 s | 100.0 s / 132.2 s |
| 대사기 1바퀴(예산 20,000 rows/s) | 846,279행 621.3 s (예산 기준 최소 42.3 s) | 1,114,084행 826.2 s (예산 기준 최소 55.7 s), 불일치 0, 거부 0 |
| 감사 문장(inventory 부문) | 수집 12,722 / 대사기 355 / 감시자 769 | 수집 17,746 / 대사기 463 / 감시자 1,095 |
| 수집 계정 세션 임시 쓰기(`session_temp_write`) | 12건 | 24건 (대상은 `SYS.LOGMNR_GT_*$`로 같음) |
| 강제 종료 후 해제 | 대사기 세션 0.23 s, 원천 읽기 허가 8.98 s, 수집기 0.22 s, LogMiner 세션 0.22 s, 감시자 0.22 s | 대사기 세션 0.23 s, 원천 읽기 허가 9.65 s, 수집기 0.23 s, LogMiner 세션 0.22 s, 감시자 0.23 s |
| 철수 후 잔여 계정·프로파일·세션·소유 객체 | 0개 | 0개 |
| 카탈로그(계정, 프로파일, 권한, 원천 설정) | — | 1~9절 기록과 한 줄도 다르지 않음 |

### 10.3 달라진 점과 관측

- LogMiner 호출 형태는 같다. 두 실행 모두 `DBMS_LOGMNR.START_LOGMNR`를 `DICT_FROM_ONLINE_CATALOG + NO_ROWID_IN_STMT` 옵션으로 불렀다(이번 872회). 즉 `hybrid`도 평소 마이닝은 온라인 카탈로그로 하고, 재구성하지 못한 이벤트만 Debezium의 스키마 이력으로 처리한다(`OracleMain` 클래스 주석의 설명과 같다). `DBMS_LOGMNR_D.BUILD` 호출은 없고, 수집 계정에 쓰기 권한을 더하지 않았다.
- 수집 계정 문장 형태 차이: `online_catalog` 실행에만 `SYS.KU$_TABPROP_VIEW` 조회 5종(각 4회)과 `DBMS_METADATA.SET_TRANSFORM_PARAM` 호출(4회)이 있었다. `hybrid` 실행에만 `DBMS_LOGMNR.END_LOGMNR` 호출(8회), `COMMIT`(8회), 그리고 `SYS.LOGMNR_GT_*$` 테이블에 대한 `DELETE` 문장 형태 4종(각 8회)이 새로 나타났다(`online_catalog` 실행의 세션 임시 쓰기 12건은 다른 문장 형태였다). 이 차이의 원인은 이번에 확인하지 않았다. 판정에는 영향이 없다: `inventory_no_write_statement`(영구 객체 쓰기 없음), `inventory_temp_writes_logminer_only`, `inventory_reads_approved_tables_only` 모두 통과했다.
- 시간과 문장 수 증가는 원천 행 수와 실행 시간 증가와 비슷한 비율이다. 대사기 1바퀴는 행 수 1.32배에 시간 1.33배였다. inventory 부문 수집 계정 문장 수는 1.39배, 실행 시간은 1.42배였다.
- inventory 따라잡기 132.2 s는 수집 지연이 아니다. 하네스는 3 s 대기 후 싱크·원천 검증 조회를 하는데, 첫 조회에서 이미 일치했다(`catchup.jsonl`에 1행). 132.2 s는 그 검증 조회 1회의 길이다. `online_catalog` 실행의 29.0 s도 첫 조회에서 일치한 것이다. 검증 조회가 길어진 원인은 이번에 확인하지 않았다.
- 제어기의 수집기 스냅샷 원천 읽기 허가는 이번에도 `governor_mode DEGRADED` 상태에서 발급되었다(대사기 원천 읽기 허가는 `NORMAL`). 원인은 1~9절과 마찬가지로 확인하지 않았다.

### 10.4 판단과 남은 항목

- `hybrid` 수집기에서도 7개 약속이 모두 `PASS`였고, 계정·권한·원천 설정은 바뀌지 않았다. 따라서 1~9절의 약속 판정과 원천 DBA 점검 목록(`docs/SOURCE-DBA-CHECKLIST-ORACLE.md`)은 현재 수집기에도 적용된다. 수치는 이번 실행의 원천 규모 기준으로 10.2절을 따른다.
- 이번 재실행은 핵심 확인 묶음만 다시 돌렸다. dose-response, R1~R8, 재수집 수명 주기, 스키마 승인 확인은 `hybrid`로 다시 실행하지 않았다(스키마 승인 적용 확인은 PR #46에서 이미 `hybrid`로 실행했다).
- 1~9절의 한계(노트북 단일 컨테이너, 부문별 1회 실행, 지연시간 영향은 단계 4, 감사 정책 오버헤드 미측정, Go 구성요소 일반 리스너 사용, Data Guard·RAC 제외)는 그대로다.
- 새 작업 트리에서 실행하려면 `experiments/vslice/tls/oracle-truststore.p12`가 있어야 한다(`mes_env_oracle.py tls`가 만들며 git에 없다).
